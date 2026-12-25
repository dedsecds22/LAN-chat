import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lan_fastshare import FastShare, MAX_FILE, scan_source
from lan_network import LanNode, Peer
from lan_protocol import VERSION, encode, new_id


class FastShareTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.destination = self.root / "destination"
        self.destination.mkdir()
        self.offered = asyncio.Event()
        self.messages = []
        self.sender = LanNode("Sender", lambda *_: None, lambda: None, self.fail)
        self.receiver = LanNode("Receiver", lambda *_: None, lambda: None, self.fail)
        await self.sender.start(host="127.0.0.1", port=0, discovery=False)
        await self.receiver.start(host="127.0.0.1", port=0, discovery=False)
        self.sender_peer = Peer(self.sender.peer_id, "Sender", "127.0.0.1", self.sender.port, 0)
        self.receiver_peer = Peer(self.receiver.peer_id, "Receiver", "127.0.0.1", self.receiver.port, 0)
        self.receiver.peers[self.sender.peer_id] = self.sender_peer
        self.tx = FastShare(self.sender, lambda: None, self.messages.append)
        self.rx = FastShare(self.receiver, self.offered.set, self.messages.append)
        self.receiver.on_fast_offer = self.rx.receive

    async def asyncTearDown(self):
        await self.rx.close()
        await self.tx.close()
        await self.sender.close()
        await self.receiver.close()
        self.temp.cleanup()

    async def transfer(self, path, accept=True):
        task = asyncio.create_task(self.tx.send(self.receiver_peer, path))
        await asyncio.wait_for(self.offered.wait(), 5)
        self.rx.answer(str(self.destination) if accept else None)
        return task

    async def test_folder_stream_preserves_nested_and_empty_directories(self):
        source = self.root / "folder"
        (source / "sub" / "empty").mkdir(parents=True)
        (source / "top.txt").write_bytes(b"hello")
        (source / "sub" / "big.bin").write_bytes(bytes(range(256)) * 10000)
        task = await self.transfer(source)
        await asyncio.wait_for(task, 20)
        self.assertEqual((self.destination / "folder" / "top.txt").read_bytes(), b"hello")
        self.assertEqual((self.destination / "folder" / "sub" / "big.bin").read_bytes(),
                         (source / "sub" / "big.bin").read_bytes())
        self.assertTrue((self.destination / "folder" / "sub" / "empty").is_dir())
        self.assertTrue(any("befejezve" in message for message in self.messages))

    async def test_rejection_does_not_create_files(self):
        source = self.root / "file.bin"
        source.write_bytes(b"abc")
        task = await self.transfer(source, accept=False)
        with self.assertRaisesRegex(ValueError, "elutasította"):
            await task
        self.assertEqual(list(self.destination.iterdir()), [])

    async def test_existing_file_is_not_overwritten(self):
        source = self.root / "file.bin"
        source.write_bytes(b"new")
        target = self.destination / source.name
        target.write_bytes(b"existing")
        task = await self.transfer(source)
        with self.assertRaises((ValueError, ConnectionError, OSError)):
            await task
        self.assertEqual(target.read_bytes(), b"existing")

    async def test_path_traversal_is_rejected(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.receiver.port)
        writer.write(encode({"version": VERSION, "type": "fast_offer",
                             "peer_id": self.sender.peer_id, "id": new_id(),
                             "name": "folder", "folder": True, "size": 1, "entries": 1}))
        await writer.drain()
        await asyncio.wait_for(self.offered.wait(), 5)
        self.rx.answer(str(self.destination))
        self.assertIn(b"accept", await reader.readline())
        writer.write(b'{"type":"entry","path":"../escape","directory":false,"size":1}\n')
        await writer.drain()
        self.assertIn(b"error", await asyncio.wait_for(reader.readline(), 5))
        self.assertFalse((self.destination / "escape").exists())
        writer.close()
        await writer.wait_closed()

    async def test_interrupted_transfer_leaves_visible_partial_file(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.receiver.port)
        writer.write(encode({"version": VERSION, "type": "fast_offer",
                             "peer_id": self.sender.peer_id, "id": new_id(),
                             "name": "partial.bin", "folder": False, "size": 20, "entries": 1}))
        await writer.drain()
        await asyncio.wait_for(self.offered.wait(), 5)
        self.rx.answer(str(self.destination))
        self.assertIn(b"accept", await reader.readline())
        writer.write(b'{"type":"entry","path":"partial.bin","directory":false,"size":20}\n123')
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        for _ in range(100):
            if self.rx.incoming is None:
                break
            await asyncio.sleep(.01)
        self.assertIsNone(self.rx.incoming)
        self.assertEqual((self.destination / "partial.bin").read_bytes(), b"123")
        self.assertTrue(any("sikertelen" in message for message in self.messages))

    async def test_sender_disconnect_clears_pending_offer(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.receiver.port)
        writer.write(encode({"version": VERSION, "type": "fast_offer",
                             "peer_id": self.sender.peer_id, "id": new_id(),
                             "name": "file.bin", "folder": False, "size": 1, "entries": 1}))
        await writer.drain()
        await asyncio.wait_for(self.offered.wait(), 5)
        writer.close()
        await writer.wait_closed()
        for _ in range(100):
            if self.rx.incoming is None:
                break
            await asyncio.sleep(.01)
        self.assertIsNone(self.rx.incoming)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_ten_gib_boundary_and_unsafe_names(self):
        file = self.root / "file"
        file.write_bytes(b"x")
        original = Path.stat

        def fake_stat(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if path == file:
                return type("Info", (), {"st_size": MAX_FILE, "st_mode": info.st_mode})()
            return info

        with patch.object(Path, "stat", fake_stat):
            self.assertEqual(scan_source(file)[2], MAX_FILE)
        def too_large(path, *args, **kwargs):
            info = fake_stat(path, *args, **kwargs)
            if path == file:
                return type("Info", (), {"st_size": MAX_FILE + 1, "st_mode": info.st_mode})()
            return info
        with patch.object(Path, "stat", too_large):
            with self.assertRaises(ValueError):
                scan_source(file)
        with self.assertRaises(ValueError):
            from lan_fastshare import _component
            _component("..")
