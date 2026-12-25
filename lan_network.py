"""Native LAN discovery and direct TCP transport for the new protocol."""

import asyncio
import logging
import socket
import time
from dataclasses import dataclass

from lan_protocol import (
    CHAT_PORT, DISCOVERY_PORT, MAX_MESSAGE_BYTES, ProtocolError, VERSION,
    decode, encode, new_id,
)

LOGGER = logging.getLogger(__name__)
PEER_TIMEOUT = 16
IO_TIMEOUT = 5


@dataclass(frozen=True)
class Peer:
    peer_id: str
    name: str
    host: str
    port: int
    seen: float
    fast_share: bool = False


class Discovery(asyncio.DatagramProtocol):
    def __init__(self, node):
        self.node = node

    def connection_made(self, transport):
        self.node.discovery = transport

    def datagram_received(self, data, address):
        try:
            msg = decode(data)
            if msg["type"] != "hello" or msg["peer_id"] == self.node.peer_id:
                return
            peer = Peer(msg["peer_id"], msg["name"], address[0],
                        msg["port"], time.monotonic(), msg.get("fast_share", False))
            self.node.peers[peer.peer_id] = peer
            self.node.on_peers_changed()
            if not msg.get("reply", False):
                self.node.discovery.sendto(self.node.discovery_message(reply=True), address)
        except ProtocolError:
            LOGGER.debug("Ignored malformed discovery packet from %s", address[0])

    def error_received(self, exc):
        self.node.on_error(f"Felfedezési hiba: {exc}")


class LanNode:
    def __init__(self, name, on_message, on_peers_changed, on_error):
        self.name = name.strip()
        self.peer_id = new_id()
        self.on_message = on_message
        self.on_peers_changed = on_peers_changed
        self.on_error = on_error
        self.peers = {}
        self.server = None
        self.discovery = None
        self.discovery_task = None
        self.port = None
        self.discovery_port = None
        self.connections = set()
        self.on_rtc_offer = None
        self.on_fast_offer = None

    async def start(self, host="", port=CHAT_PORT, discovery=True,
                    discovery_port=DISCOVERY_PORT):
        encode({"version": VERSION, "type": "hello", "peer_id": self.peer_id,
                "name": self.name, "port": port or 1})
        self.server = await asyncio.start_server(
            self._receive, host, port, limit=1024 * 1024 + 1
        )
        self.port = self.server.sockets[0].getsockname()[1]
        if discovery:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.setblocking(False)
                    sock.bind(("", discovery_port))
                    self.discovery_port = sock.getsockname()[1]
                    await asyncio.get_running_loop().create_datagram_endpoint(
                        lambda: Discovery(self), sock=sock
                    )
                except BaseException:
                    sock.close()
                    raise
                self.discovery_task = asyncio.create_task(self._announce())
            except BaseException:
                await self.close()
                raise

    def discovery_message(self, reply=False):
        message = {"version": VERSION, "type": "hello", "peer_id": self.peer_id,
                   "name": self.name, "port": self.port, "fast_share": True}
        if reply:
            message["reply"] = True
        return encode(message)

    async def _announce(self):
        while True:
            self.discovery.sendto(
                self.discovery_message(), ("255.255.255.255", self.discovery_port)
            )
            now = time.monotonic()
            stale = [key for key, peer in self.peers.items() if now - peer.seen > PEER_TIMEOUT]
            for key in stale:
                del self.peers[key]
            if stale:
                self.on_peers_changed()
            await asyncio.sleep(5)

    async def _read(self, reader, timeout=IO_TIMEOUT):
        try:
            data = await asyncio.wait_for(reader.readline(), timeout)
        except ValueError as exc:
            raise ProtocolError("Message is too large") from exc
        if not data.endswith(b"\n"):
            raise ProtocolError("Incomplete message")
        return decode(data[:-1])

    async def _receive(self, reader, writer):
        self.connections.add(writer)
        try:
            msg = await self._read(reader)
            if msg["type"] == "fast_offer":
                address = writer.get_extra_info("peername")
                peer = self.peers.get(msg["peer_id"])
                if self.on_fast_offer and peer and peer.host == address[0]:
                    await self.on_fast_offer(reader, writer, msg, peer)
                else:
                    writer.write(b'{"type":"reject","error":"A partner nem elerheto"}\n')
                    await asyncio.wait_for(writer.drain(), IO_TIMEOUT)
                return
            if msg["type"] == "rtc_offer":
                address = writer.get_extra_info("peername")
                peer = self.peers.get(msg["peer_id"])
                response = None
                if self.on_rtc_offer and peer and peer.host == address[0]:
                    response = await self.on_rtc_offer(peer, msg["sdp"])
                reply = {"version": VERSION, "type": "rtc_answer" if response else "rtc_reject",
                         "peer_id": self.peer_id}
                if response:
                    reply["sdp"] = response
                writer.write(encode(reply))
                await asyncio.wait_for(writer.drain(), IO_TIMEOUT)
                return
            if msg["type"] != "chat":
                raise ProtocolError("Expected chat message")
            address = writer.get_extra_info("peername")
            self.on_message(msg, address[0])
            writer.write(encode({"version": VERSION, "type": "ack",
                                 "message_id": msg["message_id"]}))
            await asyncio.wait_for(writer.drain(), IO_TIMEOUT)
        except (ProtocolError, OSError, asyncio.TimeoutError) as exc:
            LOGGER.warning("Incoming message failed: %s", exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                LOGGER.debug("Error closing incoming connection", exc_info=True)
            self.connections.discard(writer)

    async def exchange_rtc_offer(self, peer, sdp):
        data = encode({"version": VERSION, "type": "rtc_offer", "peer_id": self.peer_id,
                       "sdp": sdp})
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(peer.host, peer.port, limit=MAX_MESSAGE_BYTES + 1),
            IO_TIMEOUT,
        )
        try:
            writer.write(data)
            await asyncio.wait_for(writer.drain(), IO_TIMEOUT)
            response = await self._read(reader, timeout=30)
            if response.get("peer_id") != peer.peer_id or response["type"] != "rtc_answer":
                raise ProtocolError("A partner elutasította a biztonságos kapcsolatot")
            return response["sdp"]
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                LOGGER.debug("Error closing signaling connection", exc_info=True)

    async def send_chat(self, peer, text):
        message = {"version": VERSION, "type": "chat", "peer_id": self.peer_id,
                   "message_id": new_id(), "name": self.name, "text": text}
        data = encode(message)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(peer.host, peer.port, limit=MAX_MESSAGE_BYTES + 1),
            IO_TIMEOUT,
        )
        try:
            writer.write(data)
            await asyncio.wait_for(writer.drain(), IO_TIMEOUT)
            ack = await self._read(reader)
            if ack["type"] != "ack" or ack["message_id"] != message["message_id"]:
                raise ProtocolError("Invalid delivery acknowledgement")
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                LOGGER.debug("Error closing outgoing connection", exc_info=True)

    async def close(self):
        if self.discovery_task:
            self.discovery_task.cancel()
            try:
                await self.discovery_task
            except asyncio.CancelledError:
                pass
            self.discovery_task = None
        if self.discovery:
            self.discovery.close()
            self.discovery = None
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
        for writer in list(self.connections):
            writer.close()
        for writer in list(self.connections):
            try:
                await writer.wait_closed()
            except OSError:
                LOGGER.debug("Error closing connection", exc_info=True)
