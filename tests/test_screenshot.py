import asyncio
import base64
import io
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from web.screenshot import CHUNK_BYTES, MAX_BYTES, ScreenshotSession


def synthetic_jpeg():
    with Image.effect_noise((256, 256), 100).convert("RGB") as image, io.BytesIO() as output:
        image.save(output, "JPEG", quality=80)
        return output.getvalue()


class ScreenshotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.messages = []
        channel = SimpleNamespace(readyState="open", bufferedAmount=0,
                                  send=lambda data: self.messages.append(json.loads(data)))
        self.client = SimpleNamespace(ready=True, remote_windows=True, remote_name="Partner",
                                      channel=channel, on_status=lambda _: None, on_change=lambda: None)
        self.session = ScreenshotSession(self.client)

    async def test_permission_denial_and_multichunk_receive(self):
        session = self.session
        session.request_permission()
        session.handle({"type": "screenshot_permission_denied"})
        self.assertFalse(session.granted)
        session.request_permission()
        session.handle({"type": "screenshot_permission_granted"})
        self.assertTrue(session.granted)
        image = synthetic_jpeg()
        self.assertGreater(len(image), CHUNK_BYTES)
        task = asyncio.create_task(session.request_image())
        await asyncio.sleep(0)
        request_id = session.receive_id
        session.handle({"type": "screenshot_begin", "id": request_id, "size": len(image)})
        for index, offset in enumerate(range(0, len(image), CHUNK_BYTES)):
            session.handle({"type": "screenshot_chunk", "id": request_id, "index": index,
                            "data": base64.b64encode(image[offset:offset + CHUNK_BYTES]).decode()})
        session.handle({"type": "screenshot_end", "id": request_id})
        self.assertEqual(await task, image)

    async def test_capture_without_permission_is_denied(self):
        with patch("web.screenshot.capture_desktop") as capture:
            self.session.handle({"type": "screenshot_capture", "id": "unauthorized"})
            await asyncio.sleep(0)
            capture.assert_not_called()
        self.assertEqual(self.messages[-1]["type"], "screenshot_error")

    async def test_invalid_messages_and_disconnect(self):
        session = self.session
        session.granted = True
        task = asyncio.create_task(session.request_image())
        await asyncio.sleep(0)
        request_id = session.receive_id
        with self.assertRaises(ValueError):
            session.handle({"type": "screenshot_begin", "id": request_id, "size": MAX_BYTES + 1})
        session.handle({"type": "screenshot_begin", "id": request_id, "size": 20})
        with self.assertRaises(ValueError):
            session.handle({"type": "screenshot_chunk", "id": request_id,
                            "index": False, "data": "YQ=="})
        with self.assertRaises(ValueError):
            session.handle({"type": "screenshot_chunk", "id": request_id,
                            "index": 0, "data": "!!!"})
        session.reset("Kapcsolat megszakadt")
        with self.assertRaisesRegex(ConnectionError, "Kapcsolat megszakadt"):
            await task
        self.assertFalse(session.granted)

    async def test_revoke_cancels_before_start_and_during_capture(self):
        session = self.session
        session.allowed = True
        session.handle({"type": "screenshot_capture", "id": "first"})
        first_task = session.send_task
        session.revoke()
        self.assertIsNone(session.send_task)
        session.allowed = True
        started = threading.Event()
        release = threading.Event()

        def capture():
            started.set()
            if not release.wait(5):
                raise TimeoutError("Test capture was not released")
            return synthetic_jpeg()

        try:
            with patch("web.screenshot.capture_desktop", side_effect=capture):
                session.handle({"type": "screenshot_capture", "id": "second"})
                second_task = session.send_task
                self.assertIsNot(first_task, second_task)
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                session.revoke()
                session.allowed = True
                release.set()
                await asyncio.gather(first_task, second_task, return_exceptions=True)
                await asyncio.sleep(0.05)
            self.assertFalse(any(m["type"].startswith("screenshot_begin") for m in self.messages))
            self.assertIsNone(session.send_task)
        finally:
            release.set()

    async def test_revoke_notifies_pending_receiver(self):
        self.session.granted = True
        task = asyncio.create_task(self.session.request_image())
        await asyncio.sleep(0)
        self.session.handle({"type": "screenshot_permission_revoked"})
        with self.assertRaisesRegex(ConnectionError, "visszavonta"):
            await task
        self.assertFalse(self.session.granted)


if __name__ == "__main__":
    unittest.main()
