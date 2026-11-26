"""Best-effort LAN broadcast transport for the public room."""

import asyncio
import json
import logging
import socket
import time
import uuid

LOGGER = logging.getLogger(__name__)
ROOM_PORT = 1238
MAX_PACKET = 32768
MAX_TEXT = 4096
MAX_NAME = 64
SEEN_LIMIT = 4096
SEEN_SECONDS = 120


def validate_room_message(value):
    if not isinstance(value, dict) or value.get("type") != "room":
        raise ValueError("Invalid room message")
    identifier = value.get("id")
    try:
        if not isinstance(identifier, str) or uuid.UUID(hex=identifier).hex != identifier:
            raise ValueError("Invalid room message ID")
    except (ValueError, AttributeError) as exc:
        raise ValueError("Invalid room message ID") from exc
    for field, limit in (("name", MAX_NAME), ("text", MAX_TEXT)):
        text = value.get(field)
        if not isinstance(text, str) or not text.strip() or len(text) > limit:
            raise ValueError(f"Invalid room {field}")
    return {"type": "room", "id": identifier, "name": value["name"], "text": value["text"]}


class Room(asyncio.DatagramProtocol):
    def __init__(self, on_message, on_error, port=ROOM_PORT):
        self.on_message = on_message
        self.on_error = on_error
        self.port = port
        self.transport = None
        self.seen = {}

    async def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setblocking(False)
            sock.bind(("", self.port))
            self.port = sock.getsockname()[1]
            await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, sock=sock)
        except BaseException:
            sock.close()
            raise

    def connection_made(self, transport):
        self.transport = transport

    def remember(self, identifier):
        now = time.monotonic()
        self.seen = {key: expiry for key, expiry in self.seen.items() if expiry > now}
        if identifier in self.seen:
            return False
        if len(self.seen) >= SEEN_LIMIT:
            self.seen.pop(next(iter(self.seen)))
        self.seen[identifier] = now + SEEN_SECONDS
        return True

    def send(self, value):
        value = validate_room_message(value)
        if self.transport is None:
            raise ConnectionError("A közös szoba hálózata nem érhető el")
        try:
            data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("Az üzenet nem kódolható") from exc
        if len(data) > MAX_PACKET:
            raise ValueError("A közös üzenet túl nagy")
        self.remember(value["id"])
        self.transport.sendto(data, ("255.255.255.255", self.port))

    def datagram_received(self, data, address):
        try:
            if len(data) > MAX_PACKET:
                raise ValueError("Room message too large")
            value = validate_room_message(json.loads(data.decode("utf-8")))
        except (ValueError, UnicodeDecodeError):
            LOGGER.debug("Ignored invalid room packet from %s", address[0])
            return
        if self.remember(value["id"]):
            self.on_message(value)

    def error_received(self, exc):
        self.on_error(f"Közös szoba hálózati hiba: {exc}")

    def close(self):
        if self.transport is not None:
            self.transport.close()
            self.transport = None
