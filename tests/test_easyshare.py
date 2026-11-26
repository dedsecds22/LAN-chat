import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from web.easyshare import EasyShare


class EasyShareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent = []
        channel = SimpleNamespace(readyState="open", send=lambda value: self.sent.append(json.loads(value)))
        self.client = SimpleNamespace(channel=channel, remote_name="Partner",
                                      on_status=lambda _: None, on_change=lambda: None)
        self.share = EasyShare(self.client)

    def tearDown(self):
        self.share.reset()

    async def test_offer_validation_consent_and_partial_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "received.bin"
            with self.assertRaises(ValueError):
                self.share.handle({"type": "easy_offer", "id": "a", "name": "../x", "size": 1})
            with self.assertRaises(ValueError):
                self.share.handle({"type": "easy_offer", "id": "a", "name": "x", "size": 10 * 1024**3 + 1})
            self.share.handle({"type": "easy_offer", "id": "a", "name": "x", "size": 10 * 1024**3})
            self.assertFalse(path.exists())
            self.share.answer(str(path))
            self.assertEqual(self.sent[-1]["type"], "easy_accept")
            self.share.handle({"type": "easy_chunk", "id": "a", "index": 0, "data": "YQ=="})
            self.assertTrue(path.exists())
            self.share.reset()
            self.assertFalse(path.exists())

    async def test_send_limit_at_ten_gib(self):
        source = Path("large.bin")
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=10 * 1024**3)), \
                patch.object(Path, "is_file", return_value=True):
            self.share.offer(source)
            self.assertEqual(self.sent[-1]["size"], 10 * 1024**3)
            task = self.share.send_task
            self.share.reset()
            await asyncio.gather(task, return_exceptions=True)
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=10 * 1024**3 + 1)), \
                patch.object(Path, "is_file", return_value=True):
            with self.assertRaisesRegex(ValueError, "10 GiB"):
                self.share.offer(source)

    async def test_no_overwrite_and_invalid_chunks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "existing.bin"
            path.write_bytes(b"existing")
            self.share.handle({"type": "easy_offer", "id": "a", "name": "x", "size": 1})
            with self.assertRaises(FileExistsError):
                self.share.answer(str(path))
            self.assertEqual(path.read_bytes(), b"existing")
            path = Path(directory) / "new.bin"
            self.share.answer(str(path))
            with self.assertRaises(ValueError):
                self.share.handle({"type": "easy_chunk", "id": "a", "index": 1, "data": "YQ=="})
            self.share.reset()
            self.assertFalse(path.exists())

    async def test_timeout_removes_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "partial"
            self.share.handle({"type": "easy_offer", "id": "a", "name": "x", "size": 10})
            self.share.answer(str(path))
            self.share._timeout()
            self.assertFalse(path.exists())
            self.assertEqual(self.sent[-1]["type"], "easy_error")
