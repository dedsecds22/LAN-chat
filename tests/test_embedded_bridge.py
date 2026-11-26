import asyncio
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aiohttp

from web import bridge_discovery, desktop_webrtc, signaling


def unused_port(kind):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class EmbeddedBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        Path(self.directory.name, "index.html").write_text("embedded web", encoding="utf-8")
        self.port = unused_port(socket.SOCK_STREAM)
        self.client_port = unused_port(socket.SOCK_DGRAM)
        self.discovery_port = unused_port(socket.SOCK_DGRAM)
        self.original_create_app = signaling.create_app
        patches = (
            patch.object(signaling, "DEFAULT_WEB_BUILD", Path(self.directory.name)),
            patch.object(bridge_discovery, "CLIENT_PORT", self.client_port),
            patch.object(bridge_discovery, "BRIDGE_PORT", self.discovery_port),
            patch.object(desktop_webrtc, "CLIENT_PORT", self.client_port),
            patch.object(desktop_webrtc, "BRIDGE_PORT", self.discovery_port),
            patch.object(signaling, "create_app", side_effect=lambda *args: self.original_create_app(
                *args, room_port=0)),
        )
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.server = signaling.EmbeddedBridge()
        self.addAsyncCleanup(self.server.stop)

    async def test_serves_web_discovery_and_shutdown_then_restarts(self):
        client = desktop_webrtc.MultiWebRTCClient("Windows", lambda: None, lambda *_: None,
                                                  lambda _: None)
        await client.start()
        self.addAsyncCleanup(client.close)
        await self.server.start(self.port)

        async def registered():
            while client.self_id is None:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(registered(), 3)
        origin = f"http://127.0.0.1:{self.port}"
        async with aiohttp.ClientSession() as session:
            async with session.get(origin) as response:
                self.assertEqual(await response.text(), "embedded web")
            async with session.ws_connect(f"{origin}/signal", headers={"Origin": origin}) as ws:
                await ws.send_json({"type": "register", "name": "Böngésző"})
                self.assertEqual((await ws.receive_json())["type"], "registered")
                self.assertEqual((await ws.receive_json())["type"], "peers")
                await self.server.stop()
                async def wait_for_close():
                    while True:
                        event = await ws.receive()
                        if event.type != aiohttp.WSMsgType.TEXT:
                            return event.type
                self.assertEqual(await asyncio.wait_for(wait_for_close(), 3), aiohttp.WSMsgType.CLOSE)
        await self.server.start(self.port)
        await self.server.stop()

    async def test_failed_start_releases_discovery_and_can_retry(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
            blocker.bind(("0.0.0.0", self.port))
            blocker.listen()
            with self.assertRaises(OSError):
                await self.server.start(self.port)
            self.assertIsNone(self.server.runner)
        await self.server.start(self.port)
        self.assertIsNotNone(self.server.runner)

    async def test_missing_web_build_is_reported(self):
        with patch.object(signaling, "DEFAULT_WEB_BUILD", Path(self.directory.name) / "missing"):
            with self.assertRaises(FileNotFoundError):
                await self.server.start(self.port)
        self.assertIsNone(self.server.runner)

    async def test_discovery_port_conflict_is_reported_and_recoverable(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
            blocker.bind(("0.0.0.0", self.discovery_port))
            with self.assertRaises(OSError):
                await self.server.start(self.port)
            self.assertIsNone(self.server.runner)
        await self.server.start(self.port)
