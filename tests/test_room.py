import asyncio
import json
import socket
import unittest
import uuid

from web.room import Room


class RoomTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_broadcast_reaches_multiple_listeners_and_ignores_duplicates(self):
        messages = [[], [], []]
        events = [asyncio.Event(), asyncio.Event(), asyncio.Event()]
        rooms = []
        try:
            for index in range(3):
                def received(message, i=index):
                    messages[i].append(message)
                    events[i].set()
                room = Room(received, self.fail, port=rooms[0].port if rooms else 0)
                await room.start()
                rooms.append(room)
            value = {"type": "room", "id": uuid.uuid4().hex, "name": "Alice", "text": "Helló"}
            rooms[0].send(value)
            await asyncio.wait_for(asyncio.gather(events[1].wait(), events[2].wait()), 3)
            self.assertEqual(messages[0], [])
            self.assertEqual(messages[1], [value])
            self.assertEqual(messages[2], [value])
            rooms[0].send(value)
            await asyncio.sleep(0.1)
            self.assertEqual(messages[1], [value])
            self.assertEqual(messages[2], [value])
        finally:
            for room in rooms:
                room.close()

    async def test_invalid_packets_and_oversized_text_are_rejected(self):
        received = []
        room = Room(received.append, self.fail, port=0)
        await room.start()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.sendto(json.dumps({"type": "room", "text": "bad"}).encode(),
                            ("127.0.0.1", room.port))
                await asyncio.sleep(0.1)
            finally:
                sock.close()
            self.assertEqual(received, [])
            with self.assertRaises(ValueError):
                room.send({"type": "room", "id": uuid.uuid4().hex,
                           "name": "Alice", "text": "x" * 4097})
        finally:
            room.close()
