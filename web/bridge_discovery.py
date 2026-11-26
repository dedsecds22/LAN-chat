"""Discovery for the signaling bridge, separate from desktop chat discovery."""

import asyncio
import json
import logging
import socket

LOGGER = logging.getLogger(__name__)
CLIENT_PORT = 1236
BRIDGE_PORT = 1237
INTERVAL = 5
QUERY = b'{"protocol":"lan-chat-bridge","type":"query","version":1}'


def announcement(port):
    return json.dumps({"protocol": "lan-chat-bridge", "type": "bridge",
                       "version": 1, "port": port}).encode("ascii")


class BridgeDiscovery(asyncio.DatagramProtocol):
    def __init__(self, port, local_only=False):
        self.port = port
        self.local_only = local_only
        self.transport = None
        self.task = None

    def connection_made(self, transport):
        self.transport = transport
        self.task = asyncio.create_task(self.announce())

    async def announce(self):
        while True:
            packet = announcement(self.port)
            self.transport.sendto(packet, ("127.0.0.1", CLIENT_PORT))
            if not self.local_only:
                self.transport.sendto(packet, ("255.255.255.255", CLIENT_PORT))
            await asyncio.sleep(INTERVAL)

    def datagram_received(self, data, address):
        if data == QUERY:
            self.transport.sendto(announcement(self.port), address)

    def error_received(self, exc):
        LOGGER.error("Bridge discovery error: %s", exc)

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.transport:
            self.transport.close()


async def start_bridge_discovery(port, host):
    local_only = host in ("127.0.0.1", "localhost", "::1")
    if ":" in host:
        raise ValueError("Bridge discovery requires an IPv4 listen address")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setblocking(False)
        sock.bind(("127.0.0.1" if local_only else host, BRIDGE_PORT))
        _, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: BridgeDiscovery(port, local_only), sock=sock
        )
        return protocol
    except BaseException:
        sock.close()
        raise
