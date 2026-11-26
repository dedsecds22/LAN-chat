"""Permission-gated, bounded screenshot transfer over an approved data channel."""

import asyncio
import base64
import binascii
import io
import json
import logging
import sys
import uuid

from PIL import Image, ImageGrab, UnidentifiedImageError
from aiortc.exceptions import InvalidStateError

LOGGER = logging.getLogger(__name__)
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 40_000_000
CHUNK_BYTES = 8192
BUFFER_LIMIT = 256 * 1024
TRANSFER_TIMEOUT = 45


def capture_desktop():
    if sys.platform != "win32":
        raise ValueError("Képernyőkép csak Windowson készíthető")
    with ImageGrab.grab(all_screens=True) as image:
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("A teljes asztal felbontása túl nagy")
        with image.convert("RGB") as rgb, io.BytesIO() as output:
            rgb.save(output, format="JPEG", quality=80)
            data = output.getvalue()
    if not data or len(data) > MAX_BYTES:
        raise ValueError("A képernyőkép meghaladja a 8 MiB méretkorlátot")
    return data


def validate_image(data):
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "JPEG" or image.width * image.height > MAX_PIXELS:
                raise ValueError("Érvénytelen vagy túl nagy képernyőkép")
            image.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Érvénytelen képernyőkép") from exc


class ScreenshotSession:
    def __init__(self, client):
        self.client = client
        self.requested = False
        self.incoming = False
        self.allowed = False
        self.granted = False
        self.send_task = None
        self.receive_id = None
        self.receive_future = None
        self.receive_size = None
        self.receive_buffer = bytearray()
        self.receive_index = 0

    def _send(self, message):
        self.client.channel.send(json.dumps(message))

    def request_permission(self):
        if not self.client.ready or not self.client.remote_windows or self.requested or self.granted:
            raise ValueError("A képernyőkép-engedély nem kérhető")
        self._send({"type": "screenshot_permission_request"})
        self.requested = True
        self.client.on_status("Várakozás a képernyőkép-engedélyre.")
        self.client.on_change()

    def answer(self, allow):
        if not self.client.ready or not self.incoming:
            raise ValueError("Nincs megválaszolható képernyőkép-kérés")
        self._send({"type": "screenshot_permission_granted" if allow
                    else "screenshot_permission_denied"})
        self.incoming = False
        self.allowed = allow
        self.client.on_status("Képernyőkép-megosztás engedélyezve." if allow
                              else "Képernyőkép-megosztás elutasítva.")
        self.client.on_change()

    def revoke(self):
        if not self.allowed:
            raise ValueError("Nincs aktív képernyőkép-engedély")
        self.allowed = False
        self._cancel_send()
        self.client.on_change()
        if self.client.channel and self.client.channel.readyState == "open":
            self._send({"type": "screenshot_permission_revoked"})
        self.client.on_status("A képernyőkép-megosztás visszavonva.")

    async def request_image(self):
        if not self.client.ready or not self.granted or self.receive_future:
            raise ValueError("A képernyőkép nem kérhető")
        request_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.receive_id = request_id
        self.receive_future = future
        self.receive_size = None
        self.receive_buffer.clear()
        self.receive_index = 0
        self.client.on_change()
        try:
            self._send({"type": "screenshot_capture", "id": request_id})
            return await asyncio.wait_for(future, TRANSFER_TIMEOUT)
        finally:
            self.receive_id = None
            self.receive_future = None
            self.receive_size = None
            self.receive_buffer.clear()
            self.client.on_change()

    def _fail_receive(self, reason):
        if self.receive_future and not self.receive_future.done():
            self.receive_future.set_exception(ConnectionError(reason))

    async def _send_image(self, request_id, channel):
        try:
            await asyncio.wait_for(self._transfer(request_id, channel), TRANSFER_TIMEOUT)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.exception("Screenshot capture or transfer failed")
            if self.client.channel is channel and channel.readyState == "open":
                try:
                    channel.send(json.dumps({"type": "screenshot_error", "id": request_id,
                                             "error": str(exc)[:200]}))
                except (InvalidStateError, OSError) as send_exc:
                    LOGGER.warning("Could not report screenshot failure: %s", send_exc)
            self.client.on_status(f"Képernyőkép-hiba: {exc}")
        finally:
            if self.send_task is asyncio.current_task():
                self.send_task = None
                self.client.on_change()

    async def _transfer(self, request_id, channel):
        data = await asyncio.to_thread(capture_desktop)
        if not self.allowed or self.client.channel is not channel or not self.client.ready:
            return
        if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_BYTES:
            raise ValueError("Érvénytelen képernyőképméret")
        self._send({"type": "screenshot_begin", "id": request_id, "size": len(data)})
        for index, offset in enumerate(range(0, len(data), CHUNK_BYTES)):
            while channel.bufferedAmount > BUFFER_LIMIT:
                await asyncio.sleep(0.02)
                if not self.allowed or self.client.channel is not channel or not self.client.ready:
                    return
            if not self.allowed or self.client.channel is not channel or not self.client.ready:
                return
            encoded = base64.b64encode(data[offset:offset + CHUNK_BYTES]).decode("ascii")
            self._send({"type": "screenshot_chunk", "id": request_id,
                        "index": index, "data": encoded})
            await asyncio.sleep(0)
        if self.allowed and self.client.channel is channel and self.client.ready:
            self._send({"type": "screenshot_end", "id": request_id})
            self.client.on_status("Képernyőkép elküldve.")

    def handle(self, value):
        kind = value.get("type")
        if not isinstance(kind, str) or not kind.startswith("screenshot_"):
            return False
        if not self.client.ready:
            raise ValueError("Képernyőképhez jóváhagyott kapcsolat szükséges")
        if kind == "screenshot_permission_request":
            if sys.platform != "win32" or self.incoming or self.allowed:
                self._send({"type": "screenshot_permission_denied"})
            else:
                self.incoming = True
                self.client.on_status(f"{self.client.remote_name} képernyőkép-engedélyt kér.")
                self.client.on_change()
        elif kind in ("screenshot_permission_granted", "screenshot_permission_denied"):
            if not self.requested:
                raise ValueError("Váratlan képernyőkép-engedély")
            self.requested = False
            self.granted = kind == "screenshot_permission_granted"
            self.client.on_status("A partner engedélyezte a képernyőképeket." if self.granted
                                  else "A partner elutasította a képernyőképeket.")
            self.client.on_change()
        elif kind == "screenshot_permission_revoked":
            if not self.granted:
                raise ValueError("Váratlan képernyőkép-visszavonás")
            self.granted = False
            self._fail_receive("A partner visszavonta a képernyőkép-engedélyt")
            self.client.on_status("A partner visszavonta a képernyőkép-engedélyt.")
            self.client.on_change()
        elif kind == "screenshot_capture":
            request_id = value.get("id")
            if not isinstance(request_id, str) or not 1 <= len(request_id) <= 64:
                raise ValueError("Érvénytelen képernyőkép-azonosító")
            if not self.allowed or self.send_task:
                self._send({"type": "screenshot_error", "id": request_id,
                            "error": "A képernyőkép nem engedélyezett vagy foglalt"})
            else:
                self.send_task = asyncio.create_task(self._send_image(request_id, self.client.channel))
                self.client.on_status("Képernyőkép készítése és küldése...")
                self.client.on_change()
        elif kind in ("screenshot_begin", "screenshot_chunk", "screenshot_end", "screenshot_error"):
            self._receive(value)
        else:
            raise ValueError("Ismeretlen képernyőkép-üzenet")
        return True

    def _receive(self, value):
        if not self.receive_future or value.get("id") != self.receive_id:
            LOGGER.warning("Unexpected screenshot transfer message")
            return
        if self.receive_future.done():
            return
        kind = value["type"]
        if kind == "screenshot_error":
            self._fail_receive(f"Képernyőkép-hiba: {str(value.get('error', 'ismeretlen hiba'))[:200]}")
        elif kind == "screenshot_begin":
            size = value.get("size")
            if self.receive_size is not None or type(size) is not int or not 1 <= size <= MAX_BYTES:
                raise ValueError("Érvénytelen képernyőképméret")
            self.receive_size = size
        elif kind == "screenshot_chunk":
            raw = value.get("data")
            if (self.receive_size is None or type(value.get("index")) is not int
                    or value.get("index") != self.receive_index
                    or not isinstance(raw, str) or len(raw) > 10924):
                raise ValueError("Érvénytelen képernyőképrészlet")
            try:
                chunk = base64.b64decode(raw, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("Érvénytelen képernyőképrészlet") from exc
            if not chunk or len(chunk) > CHUNK_BYTES or len(self.receive_buffer) + len(chunk) > self.receive_size:
                raise ValueError("Érvénytelen képernyőképrészlet")
            self.receive_buffer.extend(chunk)
            self.receive_index += 1
        elif kind == "screenshot_end":
            if self.receive_size is None or len(self.receive_buffer) != self.receive_size:
                raise ValueError("Hiányos képernyőkép")
            data = bytes(self.receive_buffer)
            validate_image(data)
            self.receive_future.set_result(data)

    def reset(self, reason):
        self.requested = self.incoming = self.allowed = self.granted = False
        self._cancel_send()
        self._fail_receive(reason)

    def _cancel_send(self):
        task = self.send_task
        self.send_task = None
        if task:
            task.cancel()
