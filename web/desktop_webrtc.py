"""Native WebRTC client for the browser signaling and data-channel protocol."""

import asyncio
import hashlib
import json
import logging
import re
import socket
import sys
import time
import uuid

import aiohttp
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from .bridge_discovery import BRIDGE_PORT, CLIENT_PORT, INTERVAL, QUERY
from .screenshot import ScreenshotSession
from .easyshare import EasyShare

LOGGER = logging.getLogger(__name__)
FINGERPRINT = re.compile(r"^a=fingerprint:sha-256 ([0-9a-fA-F:]+)\r?$",
                         re.MULTILINE | re.IGNORECASE)


def execute_keys(keys):
    if sys.platform != "win32":
        raise ValueError("Billentyűvezérlés csak Windowson érhető el")
    import pyautogui

    if (not isinstance(keys, list) or not 1 <= len(keys) <= 5
            or any(not isinstance(key, str) or key not in pyautogui.KEYBOARD_KEYS
                   for key in keys)):
        raise ValueError("Érvénytelen billentyűkombináció")
    pyautogui.hotkey(*keys)


def verification_code(local_sdp, remote_sdp):
    def fingerprint(sdp):
        values = {value.replace(":", "").lower() for value in FINGERPRINT.findall(sdp)}
        if len(values) != 1 or not re.fullmatch(r"[0-9a-f]{64}", next(iter(values))):
            raise ValueError("Érvénytelen WebRTC tanúsítvány-ujjlenyomat")
        return next(iter(values))

    value = ":".join(sorted((fingerprint(local_sdp), fingerprint(remote_sdp))))
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16].upper()
    return "-".join(digest[i:i + 4] for i in range(0, 16, 4))


def browser_sdp(sdp):
    # Chrome retains only the last fingerprint when it normalizes a remote SDP.
    return "".join(line for line in sdp.splitlines(keepends=True)
                   if not line.lower().startswith("a=fingerprint:")
                   or line.lower().startswith("a=fingerprint:sha-256 "))


def incoming_browser_sdp(sdp):
    lines = sdp.splitlines(keepends=True)
    if any(line.lower().startswith("a=candidate:") and
           len(parts := line.split()) >= 8 and
           parts[4].lower().endswith(".local") and parts[7].lower() == "host"
           for line in lines):
        # Allow authenticated peer-reflexive ICE checks until the connection timer expires.
        return "".join(line for line in lines if line.strip().lower() != "a=end-of-candidates")
    return sdp


class Discovery(asyncio.DatagramProtocol):
    def __init__(self, client):
        self.client = client
        self.transport = None
        self.task = None

    def connection_made(self, transport):
        self.transport = transport
        self.task = asyncio.create_task(self.query())

    async def query(self):
        while True:
            self.transport.sendto(QUERY, ("127.0.0.1", BRIDGE_PORT))
            self.transport.sendto(QUERY, ("255.255.255.255", BRIDGE_PORT))
            await asyncio.sleep(INTERVAL)

    def datagram_received(self, data, address):
        if len(data) > 1024:
            return
        try:
            value = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            return
        if (not isinstance(value, dict) or value.get("protocol") != "lan-chat-bridge"
                or value.get("type") != "bridge" or value.get("version") != 1
                or type(value.get("port")) is not int or not 1 <= value["port"] <= 65535):
            return
        self.client.found_bridge(address[0], value["port"])

    def error_received(self, exc):
        self.client.on_status(f"Hídkeresési hiba: {exc}")

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.transport:
            self.transport.close()


class WebRTCClient:
    def __init__(self, name, on_change, on_message, on_status):
        self.name = name
        self.on_change = on_change
        self.on_message = on_message
        self.on_status = on_status
        self.peers = {}
        self.self_id = None
        self.remote_id = None
        self.remote_name = None
        self.code = None
        self.local_approved = False
        self.remote_approved = False
        self.pc = None
        self.channel = None
        self.ws = None
        self.session = None
        self.discovery = None
        self.signal_task = None
        self.connecting = False
        self.closing = False
        self.pending = {}
        self.connection_timer = None
        self.failed_bridges = {}
        self.direct = False
        self.remote_windows = False
        self.platforms = {}
        self.control_requested = False
        self.control_incoming = False
        self.control_allowed = False
        self.control_granted = False
        self.control_pending = {}
        self.next_control_at = 0.0
        self.screenshot = ScreenshotSession(self)
        self.easyshare = EasyShare(self)

    async def start(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setblocking(False)
            sock.bind(("", CLIENT_PORT))
            _, self.discovery = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: Discovery(self), sock=sock
            )
        except BaseException:
            sock.close()
            await self.session.close()
            raise

    def found_bridge(self, host, port):
        if self.closing or self.connecting or self.ws is not None:
            return
        now = time.monotonic()
        self.failed_bridges = {key: expiry for key, expiry in self.failed_bridges.items()
                               if expiry > now}
        if (host, port) in self.failed_bridges:
            return
        self.connecting = True
        self.signal_task = asyncio.create_task(self._signal_loop(host, port))

    async def _signal_loop(self, host, port):
        origin = f"http://{host}:{port}"
        reason = "A híd kapcsolata megszakadt; újrakeresés."
        try:
            async with self.session.ws_connect(
                f"{origin}/signal", headers={"Origin": origin}, heartbeat=30
            ) as ws:
                self.ws = ws
                registration = {"type": "register", "name": self.name}
                if sys.platform == "win32":
                    registration["platform"] = "windows"
                await ws.send_json(registration)
                async for event in ws:
                    if event.type == aiohttp.WSMsgType.TEXT:
                        value = json.loads(event.data)
                        if not isinstance(value, dict):
                            raise ValueError("Érvénytelen jelzés")
                        await self._handle_signal(value)
                    elif event.type == aiohttp.WSMsgType.ERROR:
                        raise ConnectionError(str(ws.exception()))
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError) as exc:
            if not self.closing:
                LOGGER.warning("Signaling connection failed: %s", exc)
                reason = f"A híd nem érhető el: {exc}; újrakeresés."
        finally:
            if not self.closing:
                if len(self.failed_bridges) >= 128:
                    self.failed_bridges.pop(next(iter(self.failed_bridges)))
                self.failed_bridges[(host, port)] = time.monotonic() + 10
            self.ws = None
            self.self_id = None
            self.peers.clear()
            self.platforms.clear()
            self.connecting = False
            if not self.closing:
                self.on_status(reason)
                self.on_change()

    async def signal(self, kind, peer, data):
        if self.ws is None or self.ws.closed:
            raise ConnectionError("A jelzésközvetítő nem érhető el")
        await self.ws.send_json({"type": kind, "to": peer, "data": data})

    def _new_connection(self, peer, direct=False, name=None):
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.pc = pc
        self.remote_id = peer
        self.direct = direct
        self.remote_windows = direct or self.platforms.get(peer) == "windows"
        self.remote_name = name or self.peers.get(peer, peer)
        self.connection_timer = asyncio.get_running_loop().call_later(
            30, lambda: asyncio.create_task(self.reset("A kapcsolatépítés időtúllépés miatt sikertelen."))
        )

        @pc.on("datachannel")
        def on_channel(channel):
            if self.pc is pc and self.channel is None:
                self._attach(channel)
            else:
                channel.close()

        @pc.on("connectionstatechange")
        async def state_changed():
            if self.pc is pc and pc.connectionState in ("failed", "closed"):
                await self.reset("A közvetlen kapcsolat megszakadt.")

        self.on_change()
        return pc

    def _attach(self, channel):
        self.channel = channel

        @channel.on("open")
        def opened():
            if self.channel is channel:
                if self.connection_timer:
                    self.connection_timer.cancel()
                    self.connection_timer = None
                self.on_change()

        @channel.on("close")
        def closed():
            if self.channel is channel:
                asyncio.create_task(self.reset("A közvetlen kapcsolat lezárult."))

        @channel.on("message")
        def message(data):
            if self.channel is not channel:
                return
            try:
                if not isinstance(data, str) or len(data) > 16000:
                    raise ValueError("Érvénytelen adat")
                value = json.loads(data)
                if not isinstance(value, dict):
                    raise ValueError("Érvénytelen üzenet")
                kind = value.get("type")
                if kind == "approved":
                    self.remote_approved = True
                    self.on_status("A partner jóváhagyta a kapcsolatot.")
                    self.on_change()
                elif (kind == "chat" and self.ready and isinstance(value.get("id"), str)
                      and isinstance(value.get("text"), str) and len(value["text"]) <= 4096):
                    self.on_message(self.remote_name, value["text"])
                    channel.send(json.dumps({"type": "ack", "id": value["id"]}))
                elif kind == "ack" and self.ready and isinstance(value.get("id"), str):
                    future = self.pending.get(value["id"])
                    if future is None or future.done():
                        raise ValueError("Ismeretlen visszaigazolás")
                    future.set_result(None)
                elif self.ready and kind == "control_request":
                    if sys.platform != "win32" or self.control_incoming or self.control_allowed:
                        channel.send(json.dumps({"type": "control_denied"}))
                    else:
                        self.control_incoming = True
                        self.on_status(f"{self.remote_name} billentyűvezérlést kér.")
                        self.on_change()
                elif self.ready and kind in ("control_granted", "control_denied", "control_revoked"):
                    if kind == "control_granted" and self.control_requested:
                        self.control_granted = True
                        self.control_requested = False
                        self.on_status("A partner engedélyezte a billentyűvezérlést.")
                    elif kind == "control_denied" and self.control_requested:
                        self.control_requested = False
                        self.on_status("A partner elutasította a billentyűvezérlést.")
                    elif kind == "control_revoked" and self.control_granted:
                        self.control_granted = False
                        self.on_status("A partner visszavonta a billentyűvezérlést.")
                    else:
                        raise ValueError("Váratlan vezérlési válasz")
                    self.on_change()
                elif self.ready and kind == "control_keys":
                    self._receive_keys(value)
                elif self.ready and kind == "control_result":
                    request_id = value.get("id")
                    if not isinstance(request_id, str) or not isinstance(value.get("ok"), bool):
                        raise ValueError("Érvénytelen vezérlési visszajelzés")
                    future = self.control_pending.get(request_id)
                    if future is not None and not future.done():
                        if value["ok"]:
                            future.set_result(None)
                        else:
                            future.set_exception(ValueError(str(value.get("error", "Sikertelen művelet"))))
                    else:
                        LOGGER.warning("Unexpected control result: %s", request_id)
                elif self.easyshare.handle(value):
                    pass
                elif self.screenshot.handle(value):
                    pass
                else:
                    raise ValueError("Nem engedélyezett üzenet")
            except (ValueError, TypeError, OSError) as exc:
                asyncio.create_task(self.reset(f"Hibás üzenet: {exc}"))

        # A remotely created channel may have opened before its event handler was attached.
        if channel.readyState == "open":
            opened()

    @property
    def ready(self):
        return (self.local_approved and self.remote_approved and self.channel is not None
                and self.channel.readyState == "open")

    def _set_code(self, pc):
        self.code = verification_code(pc.localDescription.sdp, pc.remoteDescription.sdp)
        self.on_status("Hasonlítsátok össze az ellenőrzőkódot másik csatornán.")
        self.on_change()

    async def connect_peer(self, peer):
        if self.pc is not None or peer not in self.peers:
            raise ValueError("A partner nem elérhető vagy már van kapcsolat")
        pc = self._new_connection(peer)
        try:
            self._attach(pc.createDataChannel("chat"))
            await pc.setLocalDescription(await pc.createOffer())
            if self.pc is pc:
                await self.signal("offer", peer, {"sdp": browser_sdp(pc.localDescription.sdp)})
        except Exception:
            if self.pc is pc:
                await self.reset("A kapcsolatépítés sikertelen.")
            raise

    async def connect_direct(self, node, peer):
        if self.closing or self.pc is not None:
            raise ValueError("Már van aktív WebRTC-kapcsolat")
        pc = self._new_connection(peer.peer_id, direct=True, name=peer.name)
        try:
            self._attach(pc.createDataChannel("chat"))
            await pc.setLocalDescription(await pc.createOffer())
            answer = await node.exchange_rtc_offer(peer, pc.localDescription.sdp)
            if self.pc is pc:
                await pc.setRemoteDescription(RTCSessionDescription(answer, "answer"))
                if self.pc is pc:
                    self._set_code(pc)
        except Exception:
            if self.pc is pc:
                await self.reset("A közvetlen kapcsolatépítés sikertelen.")
            raise

    async def accept_direct_offer(self, peer, sdp):
        if self.closing or self.pc is not None:
            return None
        pc = self._new_connection(peer.peer_id, direct=True, name=peer.name)
        try:
            await pc.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
            await pc.setLocalDescription(await pc.createAnswer())
            if self.pc is pc:
                self._set_code(pc)
                return pc.localDescription.sdp
        except Exception as exc:
            LOGGER.warning("Direct WebRTC offer failed: %s", exc)
            if self.pc is pc:
                await self.reset(f"Kapcsolódási hiba: {exc}")
        return None

    async def _handle_signal(self, value):
        kind = value.get("type")
        if self.direct and kind in ("answer", "reject"):
            return
        if kind == "registered" and isinstance(value.get("id"), str):
            self.self_id = value["id"]
            self.on_status("Csatlakozva a webes hídhoz.")
        elif kind == "peers" and isinstance(value.get("peers"), list):
            self.peers = {item["id"]: item["name"] for item in value["peers"]
                          if isinstance(item, dict) and isinstance(item.get("id"), str)
                          and isinstance(item.get("name"), str) and item["id"] != self.self_id}
            self.platforms = {item["id"]: item.get("platform") for item in value["peers"]
                              if isinstance(item, dict) and isinstance(item.get("id"), str)}
            self.on_change()
        elif kind == "error":
            if self.direct:
                self.on_status(f"Jelzési hiba: {value.get('message')}")
            else:
                await self.reset(f"Jelzési hiba: {value.get('message')}")
        elif kind == "reject" and value.get("from") == self.remote_id:
            await self.reset("A partner elutasította a kapcsolatot.")
        elif kind == "offer":
            peer, data = value.get("from"), value.get("data")
            if not isinstance(peer, str) or not isinstance(data, dict):
                raise ValueError("Érvénytelen ajánlat")
            if self.pc is not None or peer not in self.peers:
                await self.signal("reject", peer, {})
                return
            pc = self._new_connection(peer)
            try:
                if not isinstance(data.get("sdp"), str):
                    raise ValueError("Hiányzó ajánlat")
                await pc.setRemoteDescription(RTCSessionDescription(incoming_browser_sdp(data["sdp"]), "offer"))
                await pc.setLocalDescription(await pc.createAnswer())
                if self.pc is pc:
                    self._set_code(pc)
                    await self.signal("answer", peer, {"sdp": browser_sdp(pc.localDescription.sdp)})
            except Exception as exc:
                LOGGER.warning("Incoming WebRTC offer failed: %s", exc)
                if self.pc is pc:
                    await self.reset(f"Kapcsolódási hiba: {exc}")
        elif kind == "answer" and value.get("from") == self.remote_id and self.pc:
            pc = self.pc
            try:
                data = value.get("data")
                if not isinstance(data, dict) or not isinstance(data.get("sdp"), str):
                    raise ValueError("Hiányzó válasz")
                await pc.setRemoteDescription(RTCSessionDescription(incoming_browser_sdp(data["sdp"]), "answer"))
                if self.pc is pc:
                    self._set_code(pc)
            except Exception as exc:
                LOGGER.warning("WebRTC answer failed: %s", exc)
                if self.pc is pc:
                    await self.reset(f"Kapcsolódási hiba: {exc}")

    def approve(self):
        if not self.code or not self.channel or self.channel.readyState != "open":
            raise ValueError("A kapcsolat még nem áll készen a jóváhagyásra")
        self.channel.send(json.dumps({"type": "approved"}))
        self.local_approved = True
        self.on_status("Mindkét fél jóváhagyta." if self.ready else "Várakozás a partnerre...")
        self.on_change()

    def request_control(self):
        if not self.ready or not self.remote_windows or self.control_requested or self.control_granted:
            raise ValueError("A vezérlés nem kérhető")
        self.channel.send(json.dumps({"type": "control_request"}))
        self.control_requested = True
        self.on_status("Várakozás a partner vezérlési engedélyére.")
        self.on_change()

    def answer_control(self, allow):
        if not self.ready or not self.control_incoming:
            raise ValueError("Nincs megválaszolható vezérlési kérés")
        self.channel.send(json.dumps({"type": "control_granted" if allow else "control_denied"}))
        self.control_incoming = False
        self.control_allowed = allow
        self.on_status("Billentyűvezérlés engedélyezve." if allow else "Vezérlés elutasítva.")
        self.on_change()

    def revoke_control(self):
        if not self.control_allowed:
            raise ValueError("Nincs aktív vezérlési engedély")
        self.control_allowed = False
        self.on_change()
        if self.channel and self.channel.readyState == "open":
            self.channel.send(json.dumps({"type": "control_revoked"}))
        self.on_status("A billentyűvezérlés visszavonva.")

    def _receive_keys(self, value):
        request_id = value.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 64:
            raise ValueError("Érvénytelen műveletazonosító")
        try:
            if not self.control_allowed:
                raise ValueError("A vezérlés nincs engedélyezve")
            now = time.monotonic()
            if now < self.next_control_at:
                raise ValueError("Túl sok billentyűkérés")
            self.next_control_at = now + 0.2
            execute_keys(value.get("keys"))
            response = {"type": "control_result", "id": request_id, "ok": True}
        except Exception as exc:
            LOGGER.warning("Remote key operation failed: %s", exc)
            response = {"type": "control_result", "id": request_id, "ok": False,
                        "error": str(exc)[:200]}
        self.channel.send(json.dumps(response))

    async def send_keys(self, keys):
        if not self.ready or not self.control_granted:
            raise ValueError("A partner nem engedélyezte a vezérlést")
        if (not isinstance(keys, list) or not 1 <= len(keys) <= 5
                or any(not isinstance(key, str) or not key or len(key) > 24 for key in keys)):
            raise ValueError("Adj meg 1–5 billentyűt")
        request_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.control_pending[request_id] = future
        try:
            self.channel.send(json.dumps({"type": "control_keys", "id": request_id, "keys": keys}))
            await asyncio.wait_for(future, 15)
        finally:
            self.control_pending.pop(request_id, None)

    async def send_chat(self, text):
        if not self.ready or not text.strip() or len(text) > 4096:
            raise ValueError("Az üzenet nem küldhető")
        message_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[message_id] = future
        try:
            self.channel.send(json.dumps({"type": "chat", "id": message_id, "text": text}))
            await asyncio.wait_for(future, 15)
        finally:
            self.pending.pop(message_id, None)

    async def reject(self):
        try:
            if not self.direct and self.remote_id and self.ws and not self.ws.closed:
                await self.signal("reject", self.remote_id, {})
        finally:
            await self.reset("Kapcsolat lezárva.")

    async def reset(self, reason):
        pc, self.pc = self.pc, None
        channel, self.channel = self.channel, None
        if self.connection_timer:
            self.connection_timer.cancel()
            self.connection_timer = None
        self.remote_id = self.remote_name = self.code = None
        self.local_approved = self.remote_approved = False
        self.direct = self.remote_windows = False
        self.control_requested = self.control_incoming = False
        self.control_allowed = self.control_granted = False
        self.next_control_at = 0.0
        self.screenshot.reset(reason)
        self.easyshare.reset()
        for future in list(self.pending.values()) + list(self.control_pending.values()):
            if not future.done():
                future.set_exception(ConnectionError(reason))
        if pc:
            if pc.sctp:
                # Let the DTLS shutdown datagram be dispatched before closing ICE.
                await pc.sctp.stop()
                await pc.sctp.transport.stop()
                await asyncio.sleep(0)
            await pc.close()
        elif channel:
            channel.close()
        if not self.closing:
            self.on_status(reason)
            self.on_change()

    async def close(self):
        self.closing = True
        if self.discovery:
            await self.discovery.close()
        if self.ws:
            await self.ws.close()
        if self.signal_task:
            self.signal_task.cancel()
            try:
                await self.signal_task
            except asyncio.CancelledError:
                pass
        await self.reset("Leállítás")
        if self.session:
            await self.session.close()


class _PeerSession(WebRTCClient):
    def __init__(self, owner, on_change, on_message, on_status):
        super().__init__(owner.name, on_change, on_message, on_status)
        self.owner = owner

    async def signal(self, kind, peer, data):
        await self.owner.signal(kind, peer, data)


class MultiWebRTCClient(WebRTCClient):
    """Share discovery and signaling while keeping each peer's session independent."""

    def __init__(self, name, on_change, on_message, on_status):
        super().__init__(name, on_change, on_message, on_status)
        self.sessions = {}

    def _session(self, key):
        if self.closing:
            raise ConnectionError("A kliens leállítás alatt áll")
        if key in self.sessions:
            raise ValueError("A partnerrel már van kapcsolat")
        session = _PeerSession(
            self,
            lambda: self._session_changed(key, session),
            lambda sender, text: self.on_message(key, sender, text),
            lambda status: self.on_status(f"{session.remote_name or key}: {status}"),
        )
        session.peers = self.peers
        session.platforms = self.platforms
        session.ws = self.ws
        self.sessions[key] = session
        return session

    def _session_changed(self, key, session):
        if session.pc is None and self.sessions.get(key) is session:
            self.sessions.pop(key)
        self.on_change()

    async def connect_peer(self, peer):
        if peer not in self.peers:
            raise ValueError("A partner nem elérhető")
        session = self._session(f"web:{peer}")
        try:
            await session.connect_peer(peer)
        except asyncio.CancelledError:
            await session.reset("A kapcsolatépítés megszakadt.")
            raise
        except Exception:
            if self.sessions.get(f"web:{peer}") is session:
                self.sessions.pop(f"web:{peer}")
            raise

    async def connect_direct(self, node, peer):
        session = self._session(peer.peer_id)
        try:
            await session.connect_direct(node, peer)
        except asyncio.CancelledError:
            await session.reset("A kapcsolatépítés megszakadt.")
            raise
        except Exception:
            if self.sessions.get(peer.peer_id) is session:
                self.sessions.pop(peer.peer_id)
            raise

    async def accept_direct_offer(self, peer, sdp):
        if self.closing or peer.peer_id in self.sessions:
            return None
        session = self._session(peer.peer_id)
        try:
            answer = await session.accept_direct_offer(peer, sdp)
        except asyncio.CancelledError:
            await session.reset("A kapcsolatépítés megszakadt.")
            raise
        if answer is None and self.sessions.get(peer.peer_id) is session:
            self.sessions.pop(peer.peer_id)
        return answer

    async def _handle_signal(self, value):
        if self.closing:
            return
        kind = value.get("type")
        if kind in ("registered", "peers"):
            await super()._handle_signal(value)
            for session in self.sessions.values():
                session.peers = self.peers
                session.platforms = self.platforms
                session.ws = self.ws
            self.on_change()
            return
        peer = value.get("from")
        if kind == "error":
            peer = value.get("to")
            session = self.sessions.get(f"web:{peer}")
            if session:
                await session.reset(f"Jelzési hiba: {value.get('message')}")
            else:
                self.on_status(f"Jelzési hiba: {value.get('message')}")
            return
        if not isinstance(peer, str):
            raise ValueError("Érvénytelen jelzés")
        key = f"web:{peer}"
        session = self.sessions.get(key)
        if kind == "offer" and session is None:
            if peer not in self.peers:
                await self.signal("reject", peer, {})
                return
            session = self._session(key)
        if session is not None:
            await session._handle_signal(value)

    async def close(self):
        self.closing = True
        for session in list(self.sessions.values()):
            session.closing = True
            await session.reset("Leállítás")
        self.sessions.clear()
        await super().close()
