import asyncio
import socket
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestServer

from web import bridge_discovery, desktop_webrtc
from web.signaling import create_app


def unused_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_start_orders_on_same_host(self):
        for bridge_first in (True, False):
            with self.subTest(bridge_first=bridge_first):
                client_port, bridge_port = unused_port(), unused_port()
                found = asyncio.Event()

                class Client:
                    def found_bridge(self, host, port):
                        self.address = (host, port)
                        found.set()

                    def on_status(self, message):
                        raise AssertionError(message)

                client = Client()
                bridge = listener = None
                with patch.object(bridge_discovery, "CLIENT_PORT", client_port), \
                     patch.object(bridge_discovery, "BRIDGE_PORT", bridge_port), \
                     patch.object(desktop_webrtc, "BRIDGE_PORT", bridge_port):
                    try:
                        if bridge_first:
                            bridge = await bridge_discovery.start_bridge_discovery(8765, "127.0.0.1")
                        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                        sock.bind(("127.0.0.1", client_port))
                        sock.setblocking(False)
                        _, listener = await asyncio.get_running_loop().create_datagram_endpoint(
                            lambda: desktop_webrtc.Discovery(client), sock=sock
                        )
                        if not bridge_first:
                            bridge = await bridge_discovery.start_bridge_discovery(8765, "127.0.0.1")
                        await asyncio.wait_for(found.wait(), 2)
                        self.assertEqual(client.address, ("127.0.0.1", 8765))
                    finally:
                        if listener:
                            await listener.close()
                        if bridge:
                            await bridge.close()

    def test_verification_code_validation_and_order(self):
        a = "a=fingerprint:sha-256 " + ":".join(["AA"] * 32) + "\r\n"
        b = "a=fingerprint:sha-256 " + ":".join(["bb"] * 32) + "\r\n"
        self.assertEqual(desktop_webrtc.verification_code(a, b),
                         desktop_webrtc.verification_code(b, a))
        with self.assertRaises(ValueError):
            desktop_webrtc.verification_code(a + b, b)

    def test_mdns_candidates_allow_delayed_peer_checks(self):
        candidate = "a=candidate:1 1 udp 123 browser.local 12345 typ host\r\n"
        end = "a=end-of-candidates\r\n"
        self.assertEqual(desktop_webrtc.incoming_browser_sdp(candidate + end), candidate)
        ipv4 = "a=candidate:1 1 udp 123 192.168.1.2 12345 typ host\r\n"
        self.assertEqual(desktop_webrtc.incoming_browser_sdp(ipv4 + end), ipv4 + end)

    async def test_bridge_answers_broadcast_query(self):
        client_port, bridge_port = unused_port(), unused_port()
        with patch.object(bridge_discovery, "CLIENT_PORT", client_port), \
             patch.object(bridge_discovery, "BRIDGE_PORT", bridge_port):
            bridge = await bridge_discovery.start_bridge_discovery(8765, "0.0.0.0")
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", 0))
            sock.setblocking(False)
            try:
                loop = asyncio.get_running_loop()
                await loop.sock_sendto(sock, bridge_discovery.QUERY,
                                       ("255.255.255.255", bridge_port))
                packet, _ = await asyncio.wait_for(loop.sock_recvfrom(sock, 1024), 2)
                self.assertEqual(packet, bridge_discovery.announcement(8765))
            finally:
                sock.close()
                await bridge.close()

    async def test_client_registers_using_discovered_bridge(self):
        client_port, bridge_port = unused_port(), unused_port()
        server = TestServer(create_app())
        await server.start_server()
        client = desktop_webrtc.WebRTCClient("Test", lambda: None, lambda *_: None,
                                             lambda _: None)
        bridge = None
        with patch.object(bridge_discovery, "CLIENT_PORT", client_port), \
             patch.object(bridge_discovery, "BRIDGE_PORT", bridge_port), \
             patch.object(desktop_webrtc, "CLIENT_PORT", client_port), \
             patch.object(desktop_webrtc, "BRIDGE_PORT", bridge_port):
            try:
                await client.start()
                bridge = await bridge_discovery.start_bridge_discovery(server.port, "127.0.0.1")
                async def wait_for_registration():
                    while client.self_id is None:
                        await asyncio.sleep(0.01)
                await asyncio.wait_for(wait_for_registration(), 2)
            finally:
                await client.close()
                if bridge:
                    await bridge.close()
                await server.close()


if __name__ == "__main__":
    unittest.main()
