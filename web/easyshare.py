"""Code-free, per-file-consent transfers over an existing WebRTC data channel."""

import asyncio
import base64
import binascii
import json
import logging
import uuid
from pathlib import Path
from aiortc.exceptions import InvalidStateError

LOGGER = logging.getLogger(__name__)
MAX_FILE = 10 * 1024 * 1024 * 1024
CHUNK_SIZE = 8192
WINDOW = 32
TIMEOUT = 120


class EasyShare:
    def __init__(self, client):
        self.client = client
        self.incoming = None
        self.outgoing = None
        self.send_task = None
        self.response = None
        self.remote_error = None
        self.file = None
        self.path = None
        self.received = 0
        self.index = 0
        self.timer = None

    def _arm_timeout(self):
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(TIMEOUT, self._timeout)

    def _timeout(self):
        if not self.incoming:
            return
        request_id = self.incoming["id"]
        try:
            self._send({"type": "easy_error", "id": request_id, "error": "Időtúllépés"})
        except (ConnectionError, InvalidStateError) as exc:
            LOGGER.warning("Could not report EasyShare timeout: %s", exc)
        self._discard()
        self.client.on_status("EasyShare: a fogadás időtúllépés miatt megszakadt.")
        self.client.on_change()

    def _send(self, value):
        channel = self.client.channel
        if not channel or channel.readyState != "open":
            raise ConnectionError("Az EasyShare-kapcsolat nem érhető el")
        channel.send(json.dumps(value, ensure_ascii=True))

    def offer(self, path):
        if self.outgoing or self.incoming:
            raise ValueError("Már folyamatban van fájlátvitel")
        path = Path(path)
        size = path.stat().st_size
        name = path.name
        if not path.is_file() or size > MAX_FILE or not name or len(name) > 255:
            raise ValueError("Érvénytelen fájl vagy a 10 GiB-os korlátot meghaladó méret")
        request = {"type": "easy_offer", "id": uuid.uuid4().hex, "name": name, "size": size}
        self.outgoing = request
        self.remote_error = None
        try:
            self._send(request)
        except Exception:
            self.outgoing = None
            raise
        self.send_task = asyncio.create_task(self._send_file(path, request))
        self.client.on_status(f"EasyShare: várakozás a fogadásra: {name}")
        self.client.on_change()

    async def _wait_response(self):
        self.response = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(self.response, TIMEOUT)
        finally:
            self.response = None

    async def _send_file(self, path, request):
        channel = self.client.channel
        try:
            answer = await self._wait_response()
            if answer["type"] in ("easy_reject", "easy_error"):
                reason = str(answer.get("error", "A partner elutasította a fájlt."))[:200]
                self.client.on_status(f"EasyShare: {reason}")
                return
            if answer["type"] != "easy_accept":
                raise ValueError("A partner elutasította a fájlt")
            remaining = request["size"]
            index = 0
            with path.open("rb") as source:
                while remaining:
                    for _ in range(WINDOW):
                        if not remaining:
                            break
                        chunk = await asyncio.to_thread(source.read, min(CHUNK_SIZE, remaining))
                        if self.remote_error:
                            self.client.on_status(f"EasyShare-hiba: {self.remote_error}")
                            return
                        if not chunk:
                            raise OSError("A forrásfájl időközben megváltozott")
                        self._send({"type": "easy_chunk", "id": request["id"],
                                    "index": index, "data": base64.b64encode(chunk).decode("ascii")})
                        remaining -= len(chunk)
                        index += 1
                    reply = await self._wait_response()
                    if reply["type"] == "easy_error":
                        self.client.on_status(f"EasyShare-hiba: {reply.get('error', 'fogadás sikertelen')}")
                        return
                    if reply["type"] != "easy_ack" or reply.get("index") != index:
                        raise ValueError("Hibás fájlátviteli visszaigazolás")
                    self.client.on_status(f"EasyShare küldés: {request['size'] - remaining}/{request['size']} bájt")
                if await asyncio.to_thread(source.read, 1):
                    raise OSError("A forrásfájl időközben megváltozott")
            self._send({"type": "easy_end", "id": request["id"], "index": index})
            reply = await self._wait_response()
            if reply["type"] == "easy_error":
                self.client.on_status(f"EasyShare-hiba: {reply.get('error', 'fogadás sikertelen')}")
                return
            if reply["type"] != "easy_complete":
                raise ValueError("A partner nem igazolta a fájl mentését")
            self.client.on_status(f"EasyShare: a fájl megérkezett: {request['name']}")
        except asyncio.CancelledError:
            raise
        except (OSError, ValueError, ConnectionError, asyncio.TimeoutError, InvalidStateError) as exc:
            LOGGER.warning("EasyShare send failed: %s", exc)
            if self.client.channel is channel and channel and channel.readyState == "open":
                try:
                    self._send({"type": "easy_error", "id": request["id"], "error": str(exc)[:200]})
                except (ConnectionError, InvalidStateError) as send_exc:
                    LOGGER.warning("Could not report EasyShare failure: %s", send_exc)
            self.client.on_status(f"EasyShare-hiba: {exc}")
        finally:
            if self.send_task is asyncio.current_task():
                self.send_task = None
                self.outgoing = None
                self.client.on_change()

    def answer(self, path):
        if not self.incoming or self.file:
            raise ValueError("Nincs fogadható fájl")
        request = self.incoming
        if path is None:
            self._send({"type": "easy_reject", "id": request["id"]})
            self.incoming = None
            if self.timer:
                self.timer.cancel()
                self.timer = None
        else:
            self.file = open(path, "xb")
            self.path = Path(path)
            self.received = self.index = 0
            self._arm_timeout()
            try:
                self._send({"type": "easy_accept", "id": request["id"]})
            except Exception:
                self._discard()
                raise
        self.client.on_change()

    def _discard(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.file:
            try:
                self.file.close()
            except OSError:
                LOGGER.exception("Could not close partial EasyShare file")
            self.file = None
        if self.path:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                LOGGER.exception("Could not remove partial EasyShare file")
                self.client.on_status(f"EasyShare: a részleges fájl nem törölhető: {exc}")
            self.path = None
        self.incoming = None

    def handle(self, value):
        kind = value.get("type")
        if not isinstance(kind, str) or not kind.startswith("easy_"):
            return False
        request_id = value.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 64:
            raise ValueError("Érvénytelen fájlátviteli azonosító")
        if kind == "easy_offer":
            name, size = value.get("name"), value.get("size")
            if (not isinstance(name, str) or not name or len(name) > 255 or
                    any(ord(c) < 32 or c in "/\\" for c in name) or
                    type(size) is not int or not 0 <= size <= MAX_FILE):
                raise ValueError("Érvénytelen fájlajánlat")
            if self.incoming or self.outgoing:
                self._send({"type": "easy_reject", "id": request_id})
            else:
                self.incoming = {"id": request_id, "name": name, "size": size}
                self._arm_timeout()
                self.client.on_status(f"EasyShare: {self.client.remote_name} fájlt küldene: {name} ({size} bájt)")
                self.client.on_change()
        elif self.outgoing and request_id == self.outgoing["id"] and kind in (
                "easy_accept", "easy_reject", "easy_ack", "easy_complete", "easy_error"):
            if self.response and not self.response.done():
                self.response.set_result(value)
            elif kind == "easy_error":
                self.remote_error = str(value.get("error", "A fogadás megszakadt"))[:200]
            else:
                raise ValueError("Váratlan fájlátviteli válasz")
        elif self.incoming and request_id == self.incoming["id"]:
            if kind == "easy_error":
                self._discard()
                self.client.on_status(f"EasyShare-hiba: {str(value.get('error', 'ismeretlen'))[:200]}")
                self.client.on_change()
            elif kind == "easy_chunk" and self.file:
                raw, index = value.get("data"), value.get("index")
                if type(index) is not int or index != self.index or not isinstance(raw, str) or len(raw) > 10924:
                    raise ValueError("Érvénytelen fájlrészlet")
                try:
                    chunk = base64.b64decode(raw, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise ValueError("Érvénytelen fájlrészlet") from exc
                if not chunk or len(chunk) > CHUNK_SIZE or self.received + len(chunk) > self.incoming["size"]:
                    raise ValueError("Érvénytelen fájlrészlet")
                self.file.write(chunk)
                self._arm_timeout()
                self.received += len(chunk)
                self.index += 1
                if self.index % WINDOW == 0 or self.received == self.incoming["size"]:
                    self._send({"type": "easy_ack", "id": request_id, "index": self.index})
            elif kind == "easy_end" and self.file:
                if (type(value.get("index")) is not int or value.get("index") != self.index
                        or self.received != self.incoming["size"]):
                    raise ValueError("Hiányos fájl")
                self.file.close()
                self.file = None
                self.path = None
                self.incoming = None
                if self.timer:
                    self.timer.cancel()
                    self.timer = None
                self._send({"type": "easy_complete", "id": request_id})
                self.client.on_status("EasyShare: fájl mentve.")
                self.client.on_change()
            else:
                raise ValueError("Váratlan fájlátviteli üzenet")
        elif kind == "easy_error":
            LOGGER.warning("Late EasyShare error: %s", str(value.get("error"))[:200])
        else:
            raise ValueError("Váratlan fájlátviteli azonosító")
        return True

    def reset(self):
        if self.send_task:
            self.send_task.cancel()
            self.send_task = None
        self.outgoing = None
        self._discard()
