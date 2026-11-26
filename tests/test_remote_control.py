import asyncio
import json
import tempfile
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from pathlib import Path

from lan_network import LanNode, Peer
from web.desktop_webrtc import MultiWebRTCClient, WebRTCClient, execute_keys
from test_screenshot import synthetic_jpeg


async def wait_for(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), 15)


class MultiConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_signaling_error_only_resets_its_target(self):
        manager = MultiWebRTCClient("First", lambda: None, lambda *_: None, lambda _: None)
        first = SimpleNamespace(reset=AsyncMock())
        second = SimpleNamespace(reset=AsyncMock())
        manager.sessions = {"web:a": first, "web:b": second}
        await manager._handle_signal({"type": "error", "to": "a", "message": "offline"})
        first.reset.assert_awaited_once()
        second.reset.assert_not_awaited()

    async def test_independent_direct_sessions(self):
        received = []
        nodes = [LanNode(name, lambda *_: None, lambda: None, self.fail)
                 for name in ("First", "Second", "Third")]
        first = MultiWebRTCClient("First", lambda: None,
                                  lambda *message: received.append(message), lambda _: None)
        others = [WebRTCClient(name, lambda: None, lambda *_: None, lambda _: None)
                  for name in ("Second", "Third")]
        try:
            for node in nodes:
                await node.start(host="127.0.0.1", port=0, discovery=False)
            peers = [Peer(node.peer_id, node.name, "127.0.0.1", node.port, 0) for node in nodes]
            for node in nodes:
                node.peers = {peer.peer_id: peer for peer in peers if peer.peer_id != node.peer_id}
            nodes[0].on_rtc_offer = first.accept_direct_offer
            for node, client in zip(nodes[1:], others):
                node.on_rtc_offer = client.accept_direct_offer
            for peer in peers[1:]:
                await first.connect_direct(nodes[0], peer)
            await wait_for(lambda: all(client.channel and client.channel.readyState == "open"
                                       for client in others) and
                           all(session.channel and session.channel.readyState == "open"
                               for session in first.sessions.values()))
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source.bin"
                target = Path(directory) / "target.bin"
                source.write_bytes(b"independent files")
                for client in others:
                    client.easyshare.offer(source)
                await wait_for(lambda: all(first.sessions[peer.peer_id].easyshare.incoming
                                           for peer in peers[1:]))
                first.sessions[peers[1].peer_id].easyshare.answer(str(target))
                first.sessions[peers[2].peer_id].easyshare.answer(None)
                await asyncio.gather(*(client.easyshare.send_task for client in others))
                self.assertEqual(target.read_bytes(), source.read_bytes())
                self.assertTrue(all(not first.sessions[peer.peer_id].ready for peer in peers[1:]))
            for peer, client in zip(peers[1:], others):
                self.assertEqual(first.sessions[peer.peer_id].code, client.code)
            first.sessions[peers[1].peer_id].approve()
            others[0].approve()
            await wait_for(lambda: others[0].ready and first.sessions[peers[1].peer_id].ready)
            self.assertFalse(first.sessions[peers[2].peer_id].ready)
            with self.assertRaises(ValueError):
                await first.sessions[peers[2].peer_id].send_chat("not approved")
            first.sessions[peers[2].peer_id].approve()
            others[1].approve()
            await wait_for(lambda: all(client.ready for client in others) and
                           all(session.ready for session in first.sessions.values()))
            await others[0].send_chat("second only")
            await others[1].send_chat("third only")
            self.assertEqual([(item[0], item[2]) for item in received],
                             [(peers[1].peer_id, "second only"), (peers[2].peer_id, "third only")])
            await first.sessions[peers[1].peer_id].reject()
            await wait_for(lambda: peers[1].peer_id not in first.sessions)
            self.assertTrue(first.sessions[peers[2].peer_id].ready)
            await others[1].send_chat("still connected")
            self.assertEqual(received[-1][2], "still connected")
        finally:
            await first.close()
            for client in others:
                await client.close()
            for node in nodes:
                await node.close()


@unittest.skipUnless(sys.platform == "win32", "Windows keyboard control")
class RemoteControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_control_requires_and_revokes_consent(self):
        first_node = LanNode("First", lambda *_: None, lambda: None, self.fail)
        second_node = LanNode("Second", lambda *_: None, lambda: None, self.fail)
        first = WebRTCClient("First", lambda: None, lambda *_: None, lambda _: None)
        second = WebRTCClient("Second", lambda: None, lambda *_: None, lambda _: None)
        await first_node.start(host="127.0.0.1", port=0, discovery=False)
        await second_node.start(host="127.0.0.1", port=0, discovery=False)
        try:
            first_peer = Peer(first_node.peer_id, first_node.name, "127.0.0.1", first_node.port, 0)
            second_peer = Peer(second_node.peer_id, second_node.name, "127.0.0.1", second_node.port, 0)
            first_node.peers[second_peer.peer_id] = second_peer
            second_node.peers[first_peer.peer_id] = first_peer
            first_node.on_rtc_offer = first.accept_direct_offer
            second_node.on_rtc_offer = second.accept_direct_offer
            await first.connect_direct(first_node, second_peer)
            await wait_for(lambda: first.channel and first.channel.readyState == "open"
                           and second.channel and second.channel.readyState == "open")
            self.assertIsNone(first.connection_timer)
            self.assertIsNone(second.connection_timer)
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source.bin"
                target = Path(directory) / "target.bin"
                data = bytes(range(256)) * 1200
                source.write_bytes(data)
                first.easyshare.offer(source)
                await wait_for(lambda: second.easyshare.incoming is not None)
                self.assertFalse(target.exists())
                second.easyshare.answer(str(target))
                task = first.easyshare.send_task
                await asyncio.wait_for(task, 30)
                self.assertEqual(target.read_bytes(), data)
                self.assertFalse(first.ready)
                self.assertFalse(second.ready)
                first.easyshare.offer(source)
                await wait_for(lambda: second.easyshare.incoming is not None)
                second.easyshare.answer(None)
                await asyncio.wait_for(first.easyshare.send_task, 5)
                self.assertIsNotNone(first.pc)
            self.assertEqual(first.code, second.code)
            first.approve()
            second.approve()
            await wait_for(lambda: first.ready and second.ready)

            async def unauthorized():
                future = asyncio.get_running_loop().create_future()
                first.control_pending["rogue"] = future
                first.channel.send(json.dumps({"type": "control_keys", "id": "rogue",
                                               "keys": ["ctrl", "c"]}))
                try:
                    with self.assertRaisesRegex(ValueError, "nincs engedélyezve"):
                        await asyncio.wait_for(future, 5)
                finally:
                    first.control_pending.pop("rogue", None)

            with patch("web.desktop_webrtc.execute_keys") as execute:
                await unauthorized()
                execute.assert_not_called()
                first.request_control()
                await wait_for(lambda: second.control_incoming)
                second.answer_control(False)
                await wait_for(lambda: not first.control_requested)
                self.assertFalse(first.control_granted)
                first.request_control()
                await wait_for(lambda: second.control_incoming)
                second.answer_control(True)
                await wait_for(lambda: first.control_granted)
                await first.send_keys(["ctrl", "c"])
                execute.assert_called_once_with(["ctrl", "c"])
                second.next_control_at = time.monotonic() + 10
                with self.assertRaisesRegex(ValueError, "Túl sok"):
                    await first.send_keys(["ctrl", "v"])
                execute.assert_called_once()
                second.revoke_control()
                await wait_for(lambda: not first.control_granted)
                await unauthorized()
                execute.assert_called_once()
                with self.assertRaises(ValueError):
                    await first.send_keys(["ctrl", "c"])
                first.request_control()
                await wait_for(lambda: second.control_incoming)
                second.answer_control(True)
                await wait_for(lambda: first.control_granted)
                with patch("web.screenshot.capture_desktop", return_value=synthetic_jpeg()) as capture:
                    first.screenshot.request_permission()
                    await wait_for(lambda: second.screenshot.incoming)
                    second.screenshot.answer(True)
                    await wait_for(lambda: first.screenshot.granted)
                    self.assertTrue(first.control_granted)
                    self.assertEqual(await first.screenshot.request_image(), capture.return_value)
                    second.screenshot.revoke()
                    await wait_for(lambda: not first.screenshot.granted)
                    self.assertTrue(first.control_granted)
                await asyncio.wait_for(first.close(), 5)
                await wait_for(lambda: not second.control_allowed)
        finally:
            await asyncio.wait_for(first.close(), 5)
            await asyncio.wait_for(second.close(), 5)
            await asyncio.wait_for(first_node.close(), 5)
            await asyncio.wait_for(second_node.close(), 5)

    def test_invalid_key_does_not_execute(self):
        with patch("pyautogui.hotkey") as hotkey:
            with self.assertRaises(ValueError):
                execute_keys(["not-a-key"])
            hotkey.assert_not_called()


if __name__ == "__main__":
    unittest.main()
