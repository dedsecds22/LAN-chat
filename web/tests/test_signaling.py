import asyncio
import socket
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from aiohttp import WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from web.signaling import create_app
from web.room import Room


class SignalingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = TestClient(TestServer(create_app(room_port=0)))
        await self.client.start_server()
        self.origin = str(self.client.make_url("/")).rstrip("/")

    async def asyncTearDown(self):
        await self.client.close()

    async def connect_peer(self, name):
        ws = await self.client.ws_connect("/signal", headers={"Origin": self.origin})
        await ws.send_json({"type": "register", "name": name})
        registered = await ws.receive_json()
        self.assertEqual(registered["type"], "registered")
        return ws, registered["id"]

    async def test_offer_is_forwarded_and_chat_is_rejected(self):
        first, first_id = await self.connect_peer("Alice")
        await first.receive_json()
        second, second_id = await self.connect_peer("Bob")
        await first.receive_json()
        await second.receive_json()
        await first.send_json({"type": "offer", "to": second_id, "data": {"sdp": "offer"}})
        self.assertEqual(await second.receive_json(),
                         {"type": "offer", "from": first_id, "data": {"sdp": "offer"}})
        await second.send_json({"type": "reject", "to": first_id, "data": {}})
        self.assertEqual(await first.receive_json(),
                         {"type": "reject", "from": second_id, "data": {}})
        await first.send_json({"type": "chat", "to": second_id, "data": {"text": "secret"}})
        error = await first.receive_json()
        self.assertEqual(error["type"], "error")
        self.assertEqual(error["to"], second_id)
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(second.receive(), 0.1)
        await second.close()
        peers = await first.receive_json()
        self.assertEqual(peers["peers"], [{"id": first_id, "name": "Alice"}])
        await first.close()

    async def test_public_room_relays_between_browsers_and_native_without_approval(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("", 0))
        port = sock.getsockname()[1]
        sock.close()
        client = TestClient(TestServer(create_app(room_port=port)))
        await client.start_server()
        room_messages = []
        received = asyncio.Event()
        def on_room(message):
            room_messages.append(message)
            received.set()
        native = Room(on_room, self.fail, port=port)
        await native.start()
        try:
            origin = str(client.make_url("/")).rstrip("/")
            browser = await client.ws_connect("/signal", headers={"Origin": origin})
            await browser.send_json({"type": "register", "name": "Web"})
            await browser.receive_json()
            await browser.receive_json()
            other = await client.ws_connect("/signal", headers={"Origin": origin})
            await other.send_json({"type": "register", "name": "Másik web"})
            await other.receive_json()
            await browser.receive_json()
            await other.receive_json()
            await browser.send_json({"type": "room", "text": "Webről"})
            echo = await asyncio.wait_for(browser.receive_json(), 3)
            forwarded = await asyncio.wait_for(other.receive_json(), 3)
            await asyncio.wait_for(received.wait(), 3)
            self.assertEqual((echo["name"], echo["text"]), ("Web", "Webről"))
            self.assertEqual(forwarded["text"], "Webről")
            self.assertEqual(room_messages[0]["text"], "Webről")
            native.send({"type": "room", "id": uuid.uuid4().hex,
                         "name": "Windows", "text": "Asztalról"})
            incoming = await asyncio.wait_for(browser.receive_json(), 3)
            other_incoming = await asyncio.wait_for(other.receive_json(), 3)
            self.assertEqual((incoming["name"], incoming["text"]), ("Windows", "Asztalról"))
            self.assertEqual(other_incoming["id"], incoming["id"])
            await browser.send_json({"type": "room", "text": ""})
            self.assertEqual((await browser.receive_json())["type"], "room_error")
            await browser.close()
            await other.close()
        finally:
            native.close()
            await client.close()

    async def test_foreign_origin_is_rejected(self):
        with self.assertRaises(WSServerHandshakeError) as error:
            await self.client.ws_connect("/signal", headers={"Origin": "http://example.test"})
        self.assertEqual(error.exception.status, 403)

    async def test_idle_registration_is_closed(self):
        with patch("web.signaling.REGISTRATION_TIMEOUT", 0.05):
            ws = await self.client.ws_connect("/signal", headers={"Origin": self.origin})
            event = await asyncio.wait_for(ws.receive(), 1)
            self.assertEqual(event.type.name, "CLOSE")
            self.assertEqual(ws.close_code, 1008)

    async def test_shutdown_closes_active_websocket(self):
        ws, _ = await self.connect_peer("Alice")
        await ws.receive_json()
        await self.client.server.close()
        event = await asyncio.wait_for(ws.receive(), 2)
        self.assertEqual(event.type.name, "CLOSE")

    async def test_static_site_requires_build_and_serves_index(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                create_app(directory)
            Path(directory, "index.html").write_text("web test", encoding="utf-8")
            client = TestClient(TestServer(create_app(directory, room_port=0)))
            await client.start_server()
            try:
                response = await client.get("/")
                self.assertEqual(await response.text(), "web test")
            finally:
                await client.close()


if __name__ == "__main__":
    unittest.main()
