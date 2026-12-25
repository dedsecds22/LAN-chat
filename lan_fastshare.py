"""Consent-based, unencrypted streaming transfers between LAN desktop clients."""

import asyncio
import json
import logging
import os
import stat
import time
import uuid
from pathlib import Path, PurePosixPath

from lan_protocol import MAX_MESSAGE_BYTES, VERSION, encode

LOGGER = logging.getLogger(__name__)
MAX_FILE = 10 * 1024**3
MAX_TOTAL = 1024**4
MAX_ENTRIES = 100000
CHUNK = 1024 * 1024
TIMEOUT = 120


def _component(value):
    if (not isinstance(value, str) or not value or len(value) > 255
            or value in (".", "..") or value[-1] in ". "
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in value)):
        raise ValueError("Érvénytelen fájl- vagy mappanév")
    stem = value.split(".", 1)[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} or (
            len(stem) == 4 and stem[:3] in ("COM", "LPT") and stem[3] in "123456789"):
        raise ValueError("Windows alatt fenntartott fájlnév")
    return value


def _reparse(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def scan_source(source):
    source = Path(source)
    _component(source.name)
    if _reparse(source):
        raise ValueError("Szimbolikus link és átirányítás nem küldhető")
    entries = []
    total = 0

    def add(path, relative, directory):
        nonlocal total
        if _reparse(path):
            raise ValueError(f"Szimbolikus link és átirányítás nem küldhető: {path}")
        for part in relative.parts:
            _component(part)
        size = 0 if directory else path.stat().st_size
        if not directory and (not path.is_file() or size > MAX_FILE):
            raise ValueError("Csak legfeljebb 10 GiB méretű fájlok küldhetők")
        total += size
        entries.append((path, relative.as_posix(), directory, size))
        if len(entries) > MAX_ENTRIES or total > MAX_TOTAL:
            raise ValueError("A mappa meghaladja az átviteli korlátot")

    if source.is_file():
        add(source, PurePosixPath(source.name), False)
        folder = False
    elif source.is_dir():
        folder = True
        def walk_error(exc):
            raise exc

        for root, dirs, files in os.walk(source, followlinks=False, onerror=walk_error):
            root = Path(root)
            for name in sorted(dirs):
                path = root / name
                add(path, PurePosixPath(*path.relative_to(source).parts), True)
            for name in sorted(files):
                path = root / name
                add(path, PurePosixPath(*path.relative_to(source).parts), False)
    else:
        raise ValueError("A kiválasztott fájl vagy mappa nem érhető el")
    return source.name, folder, total, entries


async def _read_json(reader):
    try:
        data = await asyncio.wait_for(reader.readline(), TIMEOUT)
        if not data.endswith(b"\n") or len(data) > MAX_MESSAGE_BYTES:
            raise ValueError("Hiányos vagy túl nagy átviteli üzenet")
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("Érvénytelen átviteli üzenet")
        return value
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Érvénytelen átviteli üzenet") from exc


async def _write_json(writer, value):
    data = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
    if len(data) > MAX_MESSAGE_BYTES:
        raise ValueError("Túl hosszú átviteli üzenet")
    writer.write(data)
    await asyncio.wait_for(writer.drain(), TIMEOUT)


class FastShare:
    def __init__(self, node, on_change, on_status):
        self.node = node
        self.on_change = on_change
        self.on_status = on_status
        self.incoming = None
        self.incoming_peer = None
        self.decision = None
        self.outgoing = False
        self.tasks = set()

    def answer(self, destination):
        if not self.decision or self.decision.done():
            raise ValueError("Nincs megválaszolható gyors átviteli kérés")
        self.decision.set_result(destination)

    async def send(self, peer, source):
        if self.outgoing:
            raise ValueError("Már folyamatban van gyors küldés")
        self.outgoing = True
        task = asyncio.current_task()
        self.tasks.add(task)
        self.on_change()
        writer = None
        try:
            name, folder, total, entries = await asyncio.to_thread(scan_source, source)
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(peer.host, peer.port, limit=MAX_MESSAGE_BYTES + 1), 10)
            writer.write(encode({"version": VERSION, "type": "fast_offer",
                                 "peer_id": self.node.peer_id, "id": uuid.uuid4().hex,
                                 "name": name, "folder": folder, "size": total,
                                 "entries": len(entries)}))
            await asyncio.wait_for(writer.drain(), TIMEOUT)
            self.on_status("Gyors küldés: várakozás a fogadó jóváhagyására.")
            response = await _read_json(reader)
            if response.get("type") != "accept":
                raise ValueError(str(response.get("error", "A partner elutasította az átvitelt"))[:200])
            sent, updated = 0, 0.0
            for path, relative, directory, size in entries:
                await _write_json(writer, {"type": "entry", "path": relative,
                                           "directory": directory, "size": size})
                if directory:
                    continue
                if _reparse(path):
                    raise ValueError("A forrás átirányítása megváltozott")
                with path.open("rb") as source_file:
                    remaining = size
                    while remaining:
                        chunk = await asyncio.to_thread(source_file.read, min(CHUNK, remaining))
                        if not chunk:
                            raise OSError("A forrásfájl időközben megváltozott")
                        writer.write(chunk)
                        await asyncio.wait_for(writer.drain(), TIMEOUT)
                        remaining -= len(chunk)
                        sent += len(chunk)
                        if time.monotonic() - updated >= 0.5:
                            self.on_status(f"Gyors küldés: {sent}/{total} bájt")
                            updated = time.monotonic()
                    if await asyncio.to_thread(source_file.read, 1):
                        raise OSError("A forrásfájl időközben megváltozott")
            await _write_json(writer, {"type": "end"})
            response = await _read_json(reader)
            if response.get("type") != "complete":
                raise ValueError(str(response.get("error", "A partner nem igazolta a mentést"))[:200])
            self.on_status(f"Gyors küldés befejezve: {name}")
        finally:
            if writer:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    LOGGER.debug("Could not close transfer", exc_info=True)
            self.outgoing = False
            self.tasks.discard(task)
            self.on_change()

    async def receive(self, reader, writer, offer, host):
        try:
            _component(offer["name"])
        except ValueError as exc:
            await _write_json(writer, {"type": "reject", "error": str(exc)})
            return
        if self.incoming:
            await _write_json(writer, {"type": "reject", "error": "A fogadó másik ajánlattal foglalkozik"})
            return
        task = asyncio.current_task()
        self.tasks.add(task)
        self.incoming = offer
        self.incoming_peer = host.name
        self.decision = asyncio.get_running_loop().create_future()
        self.on_status(f"Gyors átvitel: {host.name} küldene: {offer['name']} ({offer['size']} bájt).")
        self.on_change()
        try:
            disconnect = asyncio.create_task(reader.read(1))
            try:
                done, _ = await asyncio.wait(
                    (self.decision, disconnect), timeout=TIMEOUT,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if disconnect in done:
                    if disconnect.result():
                        raise ValueError("A küldő a jóváhagyás előtt adatot küldött")
                    raise ConnectionError("A küldő bontotta a kapcsolatot")
                if self.decision not in done:
                    raise asyncio.TimeoutError("A fogadás jóváhagyása időtúllépés miatt megszakadt")
                destination = self.decision.result()
            finally:
                if not disconnect.done():
                    disconnect.cancel()
                await asyncio.gather(disconnect, return_exceptions=True)
            if destination is None:
                await _write_json(writer, {"type": "reject", "error": "A fogadó elutasította"})
                return
            destination = Path(destination)
            if not destination.is_dir() or _reparse(destination):
                raise ValueError("A célmappa nem érhető el vagy átirányítás")
            if offer["folder"]:
                root = destination / offer["name"]
                root.mkdir()
            else:
                root = destination
            await _write_json(writer, {"type": "accept"})
            received, updated = 0, 0.0
            directories = {PurePosixPath(".")}
            for index in range(offer["entries"]):
                entry = await _read_json(reader)
                relative = entry.get("path")
                if not isinstance(relative, str) or not relative or len(relative) > 4096:
                    raise ValueError("Érvénytelen relatív útvonal")
                parts = relative.split("/")
                for part in parts:
                    _component(part)
                path = PurePosixPath(*parts)
                is_dir, size = entry.get("directory"), entry.get("size")
                if (entry.get("type") != "entry" or type(is_dir) is not bool
                        or type(size) is not int or not 0 <= size <= MAX_FILE
                        or (is_dir and size) or path.parent not in directories
                        or received + size > offer["size"]):
                    raise ValueError("Érvénytelen fájl- vagy mappaleírás")
                if not offer["folder"] and (index != 0 or is_dir or relative != offer["name"]):
                    raise ValueError("A fájlleírás nem egyezik az ajánlattal")
                target = root.joinpath(*parts)
                parent = root
                for part in parts[:-1]:
                    parent = parent / part
                    if _reparse(parent):
                        raise ValueError("Átirányítás a célmappában")
                if is_dir:
                    target.mkdir()
                    directories.add(path)
                    continue
                with target.open("xb") as file:
                    remaining = size
                    while remaining:
                        chunk = await asyncio.wait_for(reader.read(min(CHUNK, remaining)), TIMEOUT)
                        if not chunk:
                            raise ConnectionError("Az átvitel megszakadt")
                        await asyncio.to_thread(file.write, chunk)
                        remaining -= len(chunk)
                        received += len(chunk)
                        if time.monotonic() - updated >= 0.5:
                            self.on_status(f"Gyors fogadás: {received}/{offer['size']} bájt")
                            updated = time.monotonic()
            end = await _read_json(reader)
            if end.get("type") != "end" or received != offer["size"]:
                raise ValueError("Hiányos átvitel")
            await _write_json(writer, {"type": "complete"})
            self.on_status(f"Gyors fogadás befejezve: {offer['name']}")
        except (OSError, ValueError, ConnectionError, asyncio.TimeoutError) as exc:
            LOGGER.warning("FastShare receive failed: %s", exc)
            self.on_status(f"Gyors fogadás sikertelen: {exc}. A részleges fájlok megmaradhattak.")
            try:
                await _write_json(writer, {"type": "error",
                                           "error": "A fogadás sikertelen; részletek a fogadó gépen."})
            except (OSError, ConnectionError, asyncio.TimeoutError):
                LOGGER.debug("Could not report transfer error", exc_info=True)
        finally:
            self.tasks.discard(task)
            self.incoming = self.incoming_peer = self.decision = None
            self.on_change()

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)
