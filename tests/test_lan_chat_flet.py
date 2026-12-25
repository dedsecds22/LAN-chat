import asyncio
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path

import lan_chat_flet
from lan_network import Peer
from web.screenshot import ScreenshotSession
from web.easyshare import EasyShare


class FakePage:
    def __init__(self):
        self.overlay = []
        self.width = 1200

    def add(self, *controls):
        self.root = controls[0]
        found = {}

        def visit(control):
            if getattr(control, "data", None):
                found[control.data] = control
            for child in getattr(control, "controls", []) or []:
                visit(child)
            for child in getattr(control, "tabs", []) or []:
                visit(child)
            content = getattr(control, "content", None)
            if isinstance(content, lan_chat_flet.ft.Control):
                visit(content)

        for control in controls:
            visit(control)
        self.found = found
        keys = [None, None, "login-row", "status", "peers", "chat-area", "input-row",
                None, "web-info", None, "web-buttons", "control-info", "control-buttons",
                "key-row", "screen-info", "screen-buttons", "easy-info", "easy-buttons"]
        self.controls = [found.get(key) for key in keys]

    def update(self):
        pass

    def run_thread(self, handler, *args):
        raise AssertionError("A WebRTC approval handler must not run in a worker thread")


class FakeNode:
    last = None

    def __init__(self, name, on_message, on_peers_changed, on_error):
        FakeNode.last = self
        self.name = name
        self.on_message = on_message
        self.peers = {"a": Peer("a", "Partner", "127.0.0.1", 1, 0)}
        self.sent = []
        self.closed = False

    async def start(self):
        pass

    async def send_chat(self, peer, text):
        self.sent.append((peer, text))

    async def close(self):
        self.closed = True


class FakeWebClient:
    last = None

    def __init__(self, name, on_change, on_message, on_status):
        FakeWebClient.last = self
        self.on_change = on_change
        self.peers = {"w": "Web partner", "v": "Other web partner"}
        self.remote_id = None
        self.remote_name = None
        self.pc = None
        self.self_id = "self"
        self.code = None
        self.local_approved = False
        self.channel = None
        self.sent = []
        self.direct = False
        self.ready = False
        self.remote_windows = True
        self.control_requested = False
        self.control_incoming = False
        self.control_allowed = False
        self.control_granted = False
        self.screenshot = ScreenshotSession(self)
        self.easyshare = EasyShare(self)
        self.on_status = on_status

    async def start(self):
        self.loop = asyncio.get_running_loop()

    async def connect_peer(self, peer):
        self.remote_id = peer
        self.remote_name = self.peers[peer]
        self.pc = object()
        self.channel = SimpleNamespace(readyState="open", send=lambda _: None)
        self.code = "AAAA-BBBB-CCCC-DDDD"
        self.on_change()

    def approve(self):
        if asyncio.get_running_loop() is not self.loop:
            raise RuntimeError("Approval used the wrong event loop")
        self.local_approved = True
        self.on_change()

    async def send_chat(self, text):
        self.sent.append(text)

    def request_control(self):
        self.control_requested = True
        self.on_change()

    def answer_control(self, allow):
        self.control_incoming = False
        self.control_allowed = allow
        self.on_change()

    def revoke_control(self):
        self.control_allowed = False
        self.on_change()

    async def send_keys(self, keys):
        self.sent.append(keys)

    async def close(self):
        pass

    async def accept_direct_offer(self, peer, sdp):
        return None


class FakeBridge:
    def __init__(self, name, on_change, on_message, on_status):
        self.name = name
        self.on_change = on_change
        self.on_message = on_message
        self.on_status = on_status
        self.peers = {"w": "Web partner", "v": "Other web partner"}
        self.self_id = "self"
        self.sessions = {}

    async def start(self):
        pass

    async def connect_peer(self, peer):
        client = FakeWebClient(self.name, self.on_change, self.on_message, self.on_status)
        client.peers = self.peers
        self.sessions[f"web:{peer}"] = client
        await client.start()
        await client.connect_peer(peer)

    async def accept_direct_offer(self, peer, sdp):
        return None

    async def close(self):
        for session in self.sessions.values():
            await session.close()


class FakeRoom:
    last = None

    def __init__(self, on_message, on_error):
        FakeRoom.last = self
        self.on_message = on_message
        self.sent = []

    async def start(self):
        pass

    def send(self, message):
        self.sent.append(message)

    def close(self):
        pass


class FakeEmbeddedBridge:
    last = None

    def __init__(self):
        FakeEmbeddedBridge.last = self
        self.runner = None
        self.ports = []
        self.fail_start = False

    async def start(self, port):
        self.ports.append(port)
        if self.fail_start:
            raise OSError("port foglalt")
        self.runner = object()

    async def stop(self):
        self.runner = None


class FletTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name, value in (("Room", FakeRoom), ("EmbeddedBridge", FakeEmbeddedBridge)):
            patcher = patch.object(lan_chat_flet, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_server_tab_start_stop_and_close_without_chat_login(self):
        page = FakePage()
        await lan_chat_flet.main(page)
        self.assertEqual([tab.text for tab in page.root.controls[1].tabs], ["Chat", "Szerver"])
        port = page.found["server-port"]
        start = page.found["server-start"]
        stop = page.found["server-stop"]
        status = page.found["server-status"]
        port.value = "65536"
        await start.on_click(None)
        self.assertIn("1 és 65535", status.value)
        self.assertEqual(FakeEmbeddedBridge.last.ports, [])
        port.value = "8877"
        FakeEmbeddedBridge.last.fail_start = True
        await start.on_click(None)
        self.assertIn("port foglalt", status.value)
        self.assertFalse(start.disabled)
        FakeEmbeddedBridge.last.fail_start = False
        await start.on_click(None)
        self.assertIn("fut", status.value)
        self.assertTrue(port.disabled)
        self.assertIn("127.0.0.1:8877", page.found["server-urls"].value)
        await stop.on_click(None)
        self.assertIn("leállt", status.value)
        self.assertFalse(port.disabled)
        await start.on_click(None)
        await page.on_disconnect(None)
        self.assertIsNone(FakeEmbeddedBridge.last.runner)

    async def test_closing_while_server_starts_stops_it(self):
        started = asyncio.Event()
        proceed = asyncio.Event()

        class SlowBridge(FakeEmbeddedBridge):
            async def start(self, port):
                started.set()
                await proceed.wait()
                await super().start(port)

        page = FakePage()
        with patch.object(lan_chat_flet, "EmbeddedBridge", SlowBridge):
            await lan_chat_flet.main(page)
            task = asyncio.create_task(page.found["server-start"].on_click(None))
            await started.wait()
            closing = asyncio.create_task(page.on_disconnect(None))
            await asyncio.sleep(0)
            proceed.set()
            await asyncio.gather(task, closing)
            self.assertIsNone(FakeEmbeddedBridge.last.runner)

    async def test_server_tab_does_not_send_chat_shortcuts(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            peers.value = "a"
            await peers.on_change(None)
            entry = page.controls[6].controls[0]
            entry.value = "Piszkozat"
            tabs = page.root.controls[1]
            tabs.selected_index = 1
            event = SimpleNamespace(ctrl=True, key="Enter")
            await page.on_keyboard_event(event)
            self.assertEqual(entry.value, "Piszkozat")
            self.assertEqual(FakeNode.last.sent, [])
            tabs.selected_index = 0
            await page.on_keyboard_event(event)
            self.assertEqual(FakeNode.last.sent[0][1], "Piszkozat")
            await page.on_disconnect(None)

    async def test_room_and_private_messages_have_separate_histories(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            entry, send = page.controls[6].controls
            peers.value = lan_chat_flet.ROOM_KEY
            await peers.on_change(None)
            entry.value = "Közös"
            await send.on_click(None)
            self.assertEqual(FakeRoom.last.sent[0]["text"], "Közös")
            FakeRoom.last.on_message({"name": "Másik", "text": "Helló mindenkinek"})
            self.assertIn("Helló mindenkinek", page.controls[5].content.controls[-1].value)
            peers.value = "a"
            await peers.on_change(None)
            self.assertEqual(page.controls[5].content.controls, [])
            entry.value = "Privát piszkozat"
            peers.value = lan_chat_flet.ROOM_KEY
            await peers.on_change(None)
            self.assertEqual(entry.value, "")
            self.assertIn("Közös", page.controls[5].content.controls[0].value)
            peers.value = "a"
            await peers.on_change(None)
            self.assertEqual(entry.value, "Privát piszkozat")
            await page.on_disconnect(None)

    async def test_private_history_and_drafts_follow_selected_partner(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            entry, send = page.controls[6].controls
            peers.value = "web:w"
            await peers.on_change(None)
            await page.controls[10].controls[0].on_click(None)
            first = FakeWebClient.last
            entry.value = "Elsőnek"
            await send.on_click(None)
            entry.value = "Első piszkozat"
            peers.value = "web:v"
            await peers.on_change(None)
            self.assertEqual(entry.value, "")
            self.assertEqual(page.controls[5].content.controls, [])
            await page.controls[10].controls[0].on_click(None)
            second = FakeWebClient.last
            entry.value = "Másodiknak"
            await send.on_click(None)
            self.assertEqual(first.sent, ["Elsőnek"])
            self.assertEqual(second.sent, ["Másodiknak"])
            self.assertNotIn("Elsőnek", page.controls[5].content.controls[-1].value)
            peers.value = "web:w"
            await peers.on_change(None)
            self.assertEqual(entry.value, "Első piszkozat")
            self.assertIn("Elsőnek", page.controls[5].content.controls[-1].value)
            await page.on_disconnect(None)

    async def test_input_rows_have_no_runtime_key_and_resize_keeps_layout(self):
        page = FakePage()
        await lan_chat_flet.main(page)
        for index in (2, 6, 13):
            self.assertIsNone(page.controls[index].key)
        layout = page.root.controls[1].tabs[0].content
        original = layout.content
        page.width = 1100
        await page.on_resize(None)
        self.assertIs(layout.content, original)
        page.width = 500
        await page.on_resize(None)
        self.assertIsNot(layout.content, original)

    async def test_resizing_preserves_chat_draft_and_selected_peer(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            page.controls[4].value = "a"
            entry = page.controls[6].controls[0]
            entry.value = "Piszkozat"
            for width in (500, 1200):
                page.width = width
                await page.on_resize(None)
                self.assertEqual(page.controls[4].value, "a")
                self.assertEqual(entry.value, "Piszkozat")
                self.assertFalse(entry.disabled)
            await page.on_disconnect(None)

    async def test_connect_send_and_receive(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode) as factory, \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            login_row, status, peers, chat, input_row = (
                page.controls[2], page.controls[3], page.controls[4],
                page.controls[5], page.controls[6],
            )
            username, connect = login_row.controls
            entry, send = input_row.controls
            username.value = "Teszt"
            await connect.on_click(None)
            self.assertIn("1 elérhető partner", status.value)
            peers.value = "a"
            entry.value = "Szia"
            await send.on_click(None)
            self.assertIn("[kézbesítve]", chat.content.controls[-1].value)
            node = factory.last
            self.assertEqual(node.sent[0][1], "Szia")
            node.on_message({"peer_id": "a", "name": "Partner", "text": "Helló"}, "127.0.0.1")
            self.assertIn("Helló", chat.content.controls[-1].value)
            await page.on_disconnect(None)
            self.assertTrue(node.closed)

    async def test_control_buttons_follow_session_and_selected_peer(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            peers.value = "web:w"
            await peers.on_change(None)
            await page.controls[10].controls[0].on_click(None)
            client = FakeWebClient.last
            client.ready = True
            client.on_change()
            request, allow, _, revoke = page.controls[12].controls
            self.assertFalse(request.disabled)
            await request.on_click(None)
            client.control_incoming = True
            client.on_change()
            self.assertFalse(allow.disabled)
            await allow.on_click(None)
            self.assertTrue(client.control_allowed)
            self.assertFalse(revoke.disabled)
            await revoke.on_click(None)
            self.assertFalse(client.control_allowed)
            client.control_granted = True
            client.on_change()
            keys, _, send = page.controls[13].controls
            self.assertFalse(send.disabled)
            peers.value = "a"
            await peers.on_change(None)
            self.assertTrue(send.disabled)
            peers.value = "web:w"
            await peers.on_change(None)
            keys.value = "ctrl+c"
            await send.on_click(None)
            self.assertEqual(client.sent, [["ctrl", "c"]])
            await page.on_disconnect(None)

    async def test_select_and_approve_web_peer(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            dropdown = page.controls[4]
            dropdown.value = "web:w"
            await dropdown.on_change(None)
            connect_web, approve, _ = page.controls[10].controls
            self.assertFalse(connect_web.disabled)
            await connect_web.on_click(None)
            self.assertIn("AAAA-BBBB-CCCC-DDDD", page.controls[8].value)
            self.assertFalse(approve.disabled)
            page._index = {"approve": approve}
            await lan_chat_flet.ft.Page.on_event_async(
                page, SimpleNamespace(target="approve", name="click", data="")
            )
            self.assertTrue(approve.disabled)
            entry, send = page.controls[6].controls
            entry.value = "Szia web"
            await send.on_click(None)
            self.assertEqual(FakeWebClient.last.sent, ["Szia web"])
            self.assertIn("[kézbesítve]", page.controls[5].content.controls[-1].value)
            await page.on_disconnect(None)

    async def test_screenshot_controls_and_selected_partner(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            peers.value = "web:w"
            await peers.on_change(None)
            await page.controls[10].controls[0].on_click(None)
            client = FakeWebClient.last
            client.ready = True
            client.on_change()
            request, allow, _, revoke, capture, clear = page.controls[15].controls
            await request.on_click(None)
            self.assertTrue(client.screenshot.requested)
            client.screenshot.incoming = True
            client.on_change()
            await allow.on_click(None)
            self.assertTrue(client.screenshot.allowed)
            self.assertIn("minden monitorról", page.controls[14].value)
            await revoke.on_click(None)
            client.screenshot.granted = True
            client.on_change()
            peers.value = "a"
            await peers.on_change(None)
            self.assertTrue(capture.disabled)
            peers.value = "web:w"
            await peers.on_change(None)
            with patch.object(client.screenshot, "request_image", return_value=b"synthetic"):
                await capture.on_click(None)
            self.assertTrue(clear.visible)
            self.assertEqual(page.controls[5].content.controls[-1].src_base64, "c3ludGhldGlj")
            await clear.on_click(None)
            self.assertFalse(clear.visible)

    async def test_easyshare_routes_file_selection_and_consent(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            peers.value = "web:w"
            await peers.on_change(None)
            await page.controls[10].controls[0].on_click(None)
            client = FakeWebClient.last
            send, accept, reject = page.controls[17].controls
            self.assertFalse(send.disabled)
            with patch.object(page.overlay[0], "pick_files"), \
                    patch.object(client.easyshare, "offer") as offer:
                await send.on_click(None)
                await page.overlay[0].on_result(SimpleNamespace(files=[SimpleNamespace(path="test.bin")]))
                offer.assert_called_once_with("test.bin")
            client.easyshare.handle({"type": "easy_offer", "id": "test", "name": "x.bin", "size": 1})
            self.assertTrue(accept.visible)
            self.assertTrue(reject.visible)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "x.bin"
                with patch.object(page.overlay[1], "save_file"):
                    await accept.on_click(None)
                await page.overlay[1].on_result(SimpleNamespace(path=str(path)))
                self.assertTrue(path.exists())
                client.easyshare.reset()
                self.assertFalse(path.exists())

    async def test_fast_share_folder_picker_and_capability(self):
        page = FakePage()
        with patch.object(lan_chat_flet, "LanNode", FakeNode), \
             patch.object(lan_chat_flet, "MultiWebRTCClient", FakeBridge):
            await lan_chat_flet.main(page)
            username, connect = page.controls[2].controls
            username.value = "Teszt"
            await connect.on_click(None)
            peers = page.controls[4]
            peers.value = "a"
            await peers.on_change(None)
            button = page.found["fast-folder"]
            self.assertTrue(button.disabled)
            node = FakeNode.last
            node.peers["a"] = Peer("a", "Partner", "127.0.0.1", 1, 0, True)
            await peers.on_change(None)
            self.assertFalse(button.disabled)
            share = node.on_fast_offer.__self__
            with patch.object(page.overlay[3], "get_directory_path") as picker, \
                    patch.object(share, "send") as send:
                await button.on_click(None)
                picker.assert_called_once()
                await page.overlay[3].on_result(SimpleNamespace(path="folder"))
                send.assert_awaited_once_with(node.peers["a"], "folder")
            share.incoming = {"id": "request", "name": "folder", "folder": True, "size": 7}
            share.incoming_peer = "Partner"
            share.decision = asyncio.get_running_loop().create_future()
            share.on_change()
            accept = page.found["fast-accept"]
            self.assertTrue(accept.visible)
            self.assertIn("Partner", page.found["fast-info"].value)
            with patch.object(page.overlay[4], "get_directory_path") as picker:
                await accept.on_click(None)
                picker.assert_called_once()
                await page.overlay[4].on_result(SimpleNamespace(path="destination"))
                self.assertEqual(share.decision.result(), "destination")
            await page.on_disconnect(None)
