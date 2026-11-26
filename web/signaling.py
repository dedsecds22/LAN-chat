"""Experimental WebRTC signaling and LAN public-room service."""

import argparse
import asyncio
import json
import logging
import uuid
from pathlib import Path

from aiohttp import WSMsgType, web

if __package__:
    from .bridge_discovery import start_bridge_discovery
    from .room import ROOM_PORT, Room, validate_room_message
else:
    from bridge_discovery import start_bridge_discovery
    from room import ROOM_PORT, Room, validate_room_message

LOGGER = logging.getLogger(__name__)
MAX_SIGNAL_BYTES = 65536
MAX_PEERS = 64
REGISTRATION_TIMEOUT = 10
DEFAULT_WEB_BUILD = (Path(__file__).parent / "lan_webrtc" / "examples" /
                     "lan_webrtc_example" / "build" / "web")
DEFAULT_PORT = 8765


class Signaling:
    def __init__(self):
        self.peers = {}
        self.connections = set()
        self.room = None
        self.room_tasks = set()

    def incoming_room(self, message):
        task = asyncio.create_task(self.publish_room(message))
        self.room_tasks.add(task)
        task.add_done_callback(self.room_tasks.discard)

    async def publish_room(self, message):
        for item in list(self.peers.values()):
            if item.get("platform") != "windows" and not item["ws"].closed:
                try:
                    await item["ws"].send_json(message)
                except ConnectionResetError:
                    LOGGER.info("Peer disconnected while publishing room message")

    async def shutdown(self, _):
        if self.room is not None:
            self.room.close()
        for ws in list(self.connections):
            if ws.prepared:
                await ws.close(code=1001, message=b"Server shutting down")
        if self.room_tasks:
            await asyncio.gather(*self.room_tasks)

    async def publish_peers(self):
        listing = [{"id": peer_id, "name": item["name"],
                    **({"platform": item["platform"]} if item.get("platform") else {})}
                   for peer_id, item in self.peers.items()]
        for item in list(self.peers.values()):
            if not item["ws"].closed:
                try:
                    await item["ws"].send_json({"type": "peers", "peers": listing})
                except ConnectionResetError:
                    LOGGER.info("Peer disconnected while publishing peer list")

    async def websocket(self, request):
        # Browsers may otherwise initiate a WebSocket from an unrelated website.
        origin = request.headers.get("Origin")
        expected = f"{request.scheme}://{request.host}"
        if origin != expected:
            raise web.HTTPForbidden(text="Origin mismatch")
        if len(self.connections) >= MAX_PEERS:
            raise web.HTTPServiceUnavailable(text="Too many peers")
        ws = web.WebSocketResponse(max_msg_size=MAX_SIGNAL_BYTES, heartbeat=30)
        self.connections.add(ws)
        peer_id = uuid.uuid4().hex
        registered = False
        try:
            await ws.prepare(request)
            try:
                first = await asyncio.wait_for(ws.receive(), REGISTRATION_TIMEOUT)
            except asyncio.TimeoutError:
                await ws.close(code=1008, message=b"Registration timed out")
                return ws
            if first.type != WSMsgType.TEXT:
                await ws.close(code=1008, message=b"Registration required")
                return ws
            try:
                registration = json.loads(first.data)
            except json.JSONDecodeError:
                await ws.close(code=1003, message=b"Invalid JSON")
                return ws
            name = registration.get("name") if isinstance(registration, dict) else None
            platform = registration.get("platform") if isinstance(registration, dict) else None
            if (not isinstance(registration, dict) or registration.get("type") != "register"
                    or not isinstance(name, str) or not name.strip() or len(name) > 64
                    or platform not in (None, "windows")):
                await ws.close(code=1008, message=b"Invalid registration")
                return ws
            self.peers[peer_id] = {"name": name.strip(), "ws": ws, "platform": platform}
            registered = True
            await ws.send_json({"type": "registered", "id": peer_id})
            await self.publish_peers()
            async for event in ws:
                if event.type != WSMsgType.TEXT:
                    if event.type == WSMsgType.ERROR:
                        LOGGER.warning("WebSocket error: %s", ws.exception())
                    break
                try:
                    message = json.loads(event.data)
                except json.JSONDecodeError:
                    await ws.close(code=1003, message=b"Invalid JSON")
                    break
                if not isinstance(message, dict):
                    await ws.close(code=1003, message=b"Invalid message")
                    break
                kind = message.get("type")
                if kind == "room":
                    try:
                        room_message = validate_room_message({
                            "type": "room", "id": uuid.uuid4().hex,
                            "name": self.peers[peer_id]["name"], "text": message.get("text"),
                        })
                        self.room.send(room_message)
                    except (ValueError, OSError, ConnectionError) as exc:
                        await ws.send_json({"type": "room_error", "message": str(exc)})
                    else:
                        await self.publish_room({**room_message, "from": peer_id})
                    continue
                destination = message.get("to")
                data = message.get("data")
                if (kind not in ("offer", "answer", "candidate", "reject")
                        or not isinstance(destination, str)
                        or destination == peer_id
                        or destination not in self.peers
                        or not isinstance(data, dict)):
                    await ws.send_json({"type": "error", "message": "Invalid signal or peer",
                                        "to": destination if isinstance(destination, str) else None})
                    continue
                try:
                    await self.peers[destination]["ws"].send_json(
                        {"type": kind, "from": peer_id, "data": data}
                    )
                except ConnectionResetError:
                    LOGGER.info("Peer disconnected before signal delivery")
                    await ws.send_json({"type": "error", "message": "Peer disconnected",
                                        "to": destination})
        finally:
            self.connections.discard(ws)
            if registered:
                self.peers.pop(peer_id, None)
                await self.publish_peers()
        return ws


def create_app(static_dir=None, discovery_host=None, discovery_port=None, room_port=ROOM_PORT):
    signaling = Signaling()
    app = web.Application(client_max_size=MAX_SIGNAL_BYTES)
    app.on_shutdown.append(signaling.shutdown)
    async def room_context(_):
        signaling.room = Room(signaling.incoming_room, lambda message: LOGGER.error("%s", message),
                              port=room_port)
        await signaling.room.start()
        try:
            yield
        finally:
            signaling.room.close()

    app.cleanup_ctx.append(room_context)
    if discovery_host is not None:
        async def discovery_context(_):
            discovery = await start_bridge_discovery(discovery_port, discovery_host)
            try:
                yield
            finally:
                await discovery.close()

        app.cleanup_ctx.append(discovery_context)
    app.router.add_get("/signal", signaling.websocket)
    if static_dir is not None:
        static_dir = Path(static_dir).resolve()
        if not (static_dir / "index.html").is_file():
            raise FileNotFoundError(f"Web build not found: {static_dir}")

        async def index(_):
            return web.FileResponse(static_dir / "index.html")

        app.router.add_get("/", index)
        app.router.add_static("/", static_dir, follow_symlinks=False)
    return app


class EmbeddedBridge:
    """Run the same bridge as the CLI within the desktop application's event loop."""

    def __init__(self):
        self.runner = None

    async def start(self, port):
        if self.runner is not None:
            raise RuntimeError("A szerver már fut")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("A port 1 és 65535 közötti szám legyen")
        app = create_app(DEFAULT_WEB_BUILD, "0.0.0.0", port)
        runner = web.AppRunner(app)
        try:
            await runner.setup()
            await web.TCPSite(runner, "0.0.0.0", port).start()
        except BaseException:
            await runner.cleanup()
            raise
        self.runner = runner

    async def stop(self):
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None


def main():
    parser = argparse.ArgumentParser(description="LAN WebRTC signaling prototype")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Listen address (use 0.0.0.0 for a trusted LAN)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--static-dir", type=Path, default=DEFAULT_WEB_BUILD)
    parser.add_argument("--signaling-only", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    LOGGER.warning("HTTP signaling has no authentication; use only on a trusted LAN.")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    web.run_app(create_app(None if args.signaling_only else args.static_dir,
                           args.host, args.port),
                host=args.host, port=args.port)


if __name__ == "__main__":
    main()
