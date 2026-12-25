import asyncio
import socket
import unittest
from unittest.mock import Mock

from lan_network import Discovery, LanNode, Peer
from lan_protocol import ProtocolError, decode, encode, new_id


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.received = []
        self.receiver = LanNode(
            "Fogadó", lambda msg, host: self.received.append((msg, host)),
            lambda: None, self.fail,
        )
        self.sender = LanNode("Küldő", lambda *_: None, lambda: None, self.fail)
        await self.receiver.start(host="127.0.0.1", port=0, discovery=False)
        await self.sender.start(host="127.0.0.1", port=0, discovery=False)

    async def asyncTearDown(self):
        await self.sender.close()
        await self.receiver.close()

    async def test_chat_is_received_and_acknowledged(self):
        peer = Peer(self.receiver.peer_id, self.receiver.name, "127.0.0.1",
                    self.receiver.port, 0)
        await self.sender.send_chat(peer, "Szia!")
        self.assertEqual(len(self.received), 1)
        self.assertEqual(self.received[0][0]["text"], "Szia!")
        self.assertEqual(self.received[0][0]["peer_id"], self.sender.peer_id)

    async def test_invalid_message_is_not_delivered(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.receiver.port)
        writer.write(b'{"version":1,"type":"chat"}\n')
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
        writer.close()
        await writer.wait_closed()
        self.assertEqual(self.received, [])

    async def test_invalid_message_rejected_before_connection(self):
        peer = Peer(self.receiver.peer_id, self.receiver.name, "127.0.0.1",
                    self.receiver.port, 0)
        with self.assertRaises(ProtocolError):
            await self.sender.send_chat(peer, "")

    async def test_udp_discovery_receives_valid_announcement(self):
        found = asyncio.Event()
        node = LanNode("Local", lambda *_: None, found.set, self.fail)
        await node.start(host="127.0.0.1", port=0, discovery_port=0)
        foreign_id = new_id()
        packet = encode({"version": 1, "type": "hello", "peer_id": foreign_id,
                         "name": "Partner", "port": 12345})
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.sendto(packet, ("127.0.0.1", node.discovery_port))
            await asyncio.wait_for(found.wait(), 2)
            self.assertEqual(node.peers[foreign_id].host, "127.0.0.1")
            self.assertEqual(node.peers[foreign_id].port, 12345)
            self.assertFalse(node.peers[foreign_id].fast_share)
        finally:
            sock.close()
            await node.close()

    async def test_existing_peer_learns_new_peer_when_only_one_broadcast_arrives(self):
        for announce_first in (True, False):
            with self.subTest(announce_first=announce_first):
                first_found = asyncio.Event()
                second_found = asyncio.Event()
                first = LanNode("First", lambda *_: None, first_found.set, self.fail)
                second = LanNode("Second", lambda *_: None, second_found.set, self.fail)
                try:
                    await first.start(host="127.0.0.1", port=0, discovery_port=0)
                    await second.start(host="127.0.0.1", port=0, discovery_port=0)
                    sender, receiver = (first, second) if announce_first else (second, first)
                    sender.discovery.sendto(
                        sender.discovery_message(), ("127.0.0.1", receiver.discovery_port)
                    )
                    await asyncio.wait_for(first_found.wait(), 2)
                    await asyncio.wait_for(second_found.wait(), 2)
                    self.assertEqual(second.peers[first.peer_id].port, first.port)
                    self.assertEqual(first.peers[second.peer_id].port, second.port)
                    self.assertTrue(first.peers[second.peer_id].fast_share)
                    self.assertTrue(second.peers[first.peer_id].fast_share)
                finally:
                    await first.close()
                    await second.close()

    async def test_discovery_reply_is_not_answered_again(self):
        node = LanNode("Local", lambda *_: None, lambda: None, self.fail)
        node.port = 1234
        node.discovery = Mock()
        listener = Discovery(node)
        address = ("127.0.0.1", 45678)
        foreign = {"version": 1, "type": "hello", "peer_id": new_id(),
                   "name": "Partner", "port": 1234}
        listener.datagram_received(encode(foreign), address)
        data, destination = node.discovery.sendto.call_args.args
        self.assertEqual(destination, address)
        self.assertIs(decode(data)["reply"], True)
        node.discovery.sendto.reset_mock()
        foreign["reply"] = True
        listener.datagram_received(encode(foreign), address)
        node.discovery.sendto.assert_not_called()
        self.assertIn(foreign["peer_id"], node.peers)


if __name__ == "__main__":
    unittest.main()
