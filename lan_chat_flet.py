"""First-stage Flet desktop client for the new LAN chat protocol."""

import asyncio
import base64
import ipaddress
import logging
import socket
import uuid
from datetime import datetime

import flet as ft
from aiortc.exceptions import InvalidStateError

from lan_fastshare import FastShare
from lan_network import LanNode
from lan_protocol import MAX_NAME_LENGTH, MAX_TEXT_LENGTH, ProtocolError
from web.desktop_webrtc import MultiWebRTCClient
from web.room import Room
from web.signaling import DEFAULT_PORT, EmbeddedBridge

logging.basicConfig(level=logging.INFO)
LOGGER = logging.getLogger(__name__)
ROOM_KEY = "__lan_room__"


def server_addresses(port):
    addresses = set()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
            address = ipaddress.IPv4Address(item[4][0])
            if not address.is_loopback and not address.is_unspecified:
                addresses.add(str(address))
    except OSError as exc:
        LOGGER.warning("Could not enumerate LAN addresses: %s", exc)
    lines = [f"Ezen a gépen: http://127.0.0.1:{port}/"]
    lines.extend(f"LAN: http://{address}:{port}/" for address in sorted(addresses))
    if not addresses:
        lines.append("LAN-cím nem található automatikusan; ellenőrizd az ipconfig paranccsal.")
    return "\n".join(lines)


async def main(page: ft.Page):
    page.title = "LAN Chat"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(use_material3=True, color_scheme_seed="#1A73E8",
                          font_family="Segoe UI")
    page.bgcolor = "#F6F8FC"
    page.padding = 0
    node = None
    bridge = None
    web_client = None
    room = None
    fastshare = None
    server = EmbeddedBridge()
    server_lock = asyncio.Lock()
    closing = False

    server_port = ft.TextField(label="TCP-port", value=str(DEFAULT_PORT), width=160,
                               max_length=5, data="server-port")
    server_status = ft.Text("A szerver nem fut.", data="server-status", selectable=True)
    server_urls = ft.Text("", data="server-urls", selectable=True)
    server_start = ft.ElevatedButton("Szerver indítása", data="server-start")
    server_stop = ft.ElevatedButton("Szerver leállítása", disabled=True, data="server-stop")

    username = ft.TextField(label="Felhasználónév", max_length=MAX_NAME_LENGTH, expand=True)
    status = ft.Text("Add meg a felhasználónevedet a csatlakozáshoz.", data="status",
                     color="#3C4043", selectable=True)
    peers = ft.Dropdown(label="Partner", options=[], data="peers")
    messages = ft.ListView(expand=True, spacing=8, auto_scroll=True)
    entry = ft.TextField(
        label="Üzenet", expand=True, max_length=MAX_TEXT_LENGTH, disabled=True
    )
    send_button = ft.ElevatedButton("Küldés", disabled=True)
    connect_button = ft.ElevatedButton("Csatlakozás")
    web_connect = ft.ElevatedButton("Kapcsolódás / EasyShare", disabled=True)
    web_approve = ft.ElevatedButton("Kód egyezik, engedélyezem", disabled=True)
    web_reject = ft.TextButton("Webes kapcsolat bontása", disabled=True)
    web_info = ft.Text("Webes híd keresése...", data="web-info", selectable=True)
    control_info = ft.Text("Billentyűvezérlés nincs engedélyezve.", data="control-info")
    request_control = ft.ElevatedButton("Vezérlés kérése", disabled=True)
    allow_control = ft.ElevatedButton("Vezérlés engedélyezése", disabled=True)
    deny_control = ft.TextButton("Vezérlés elutasítása", disabled=True)
    revoke_control = ft.ElevatedButton("Vezérlés visszavonása", disabled=True)
    keys = ft.TextField(label="Billentyűk (pl. ctrl c)", width=250, disabled=True)
    shortcut = ft.Dropdown(label="Shortcut", width=220, disabled=True, options=[
        ft.dropdown.Option(key="ctrl c", text="Másolás (Ctrl+C)"),
        ft.dropdown.Option(key="ctrl v", text="Beillesztés (Ctrl+V)"),
        ft.dropdown.Option(key="alt tab", text="Ablakváltás (Alt+Tab)"),
        ft.dropdown.Option(key="win d", text="Asztal (Win+D)"),
        ft.dropdown.Option(key="ctrl shift esc", text="Feladatkezelő"),
    ])
    send_keys = ft.ElevatedButton("Billentyűk küldése", disabled=True)
    control_buttons = ft.Row([request_control, allow_control, deny_control, revoke_control],
                             wrap=True, data="control-buttons")
    key_row = ft.Row([keys, shortcut, send_keys], wrap=True, data="key-row")
    screen_info = ft.Text("Képernyőkép-megosztás nincs engedélyezve.", data="screen-info")
    screen_request = ft.ElevatedButton("Képernyőkép-engedély kérése", disabled=True)
    screen_allow = ft.ElevatedButton("Képernyőképek engedélyezése", disabled=True)
    screen_deny = ft.TextButton("Képernyőképek elutasítása", disabled=True)
    screen_revoke = ft.ElevatedButton("Képernyőkép-engedély visszavonása", disabled=True)
    screen_capture = ft.ElevatedButton("Képernyőkép kérése", disabled=True)
    screen_clear = ft.TextButton("Képernyőkép törlése", visible=False)
    screen_buttons = ft.Row([screen_request, screen_allow, screen_deny,
                             screen_revoke, screen_capture, screen_clear], wrap=True, visible=False,
                            data="screen-buttons")
    histories = {}
    history_names = {}
    previews = {}
    drafts = {}
    displayed_peer = None
    active_permissions = ft.Text(color="#A50E0E", size=12)
    easy_info = ft.Text("EasyShare: kód nélkül, csak megbízható hálózaton.", data="easy-info")
    easy_send = ft.ElevatedButton("EasyShare: fájl küldése", disabled=True)
    easy_accept = ft.ElevatedButton("Fájl elfogadása", visible=False)
    easy_reject = ft.TextButton("Fájl elutasítása", visible=False)
    easy_buttons = ft.Row([easy_send, easy_accept, easy_reject], wrap=True, data="easy-buttons")
    easy_source = ft.FilePicker()
    easy_destination = ft.FilePicker()
    page.overlay.extend([easy_source, easy_destination])
    easy_source_channel = None
    easy_destination_offer = None
    fast_file = ft.FilePicker()
    fast_folder = ft.FilePicker()
    fast_destination = ft.FilePicker()
    page.overlay.extend([fast_file, fast_folder, fast_destination])
    fast_selected_peer = None
    fast_selected_offer = None
    fast_info = ft.Text("Windows gyors átvitel: titkosítatlan, csak megbízható LAN-on.",
                        data="fast-info")
    fast_send_file = ft.ElevatedButton("Gyors fájlküldés", disabled=True, data="fast-file")
    fast_send_folder = ft.ElevatedButton("Mappa küldése", disabled=True, data="fast-folder")
    fast_accept = ft.ElevatedButton("Gyors átvitel elfogadása", visible=False, data="fast-accept")
    fast_reject = ft.TextButton("Gyors átvitel elutasítása", visible=False, data="fast-reject")

    def show_message(peer_key, sender, text, suffix=""):
        line = ft.Text(f"{datetime.now():%H:%M:%S}  {sender}: {text}{suffix}", selectable=True)
        histories.setdefault(peer_key, []).append(line)
        if peers.value == peer_key:
            messages.controls = list(histories[peer_key])
        page.update()
        return line

    def refresh_peers():
        nonlocal web_client, displayed_peer
        if node is None:
            return
        selected = peers.value
        peers.options = [ft.dropdown.Option(key=ROOM_KEY, text="Közös LAN-szoba")] + [
            ft.dropdown.Option(key=peer.peer_id, text=f"{peer.name} ({peer.host})")
            for peer in sorted(node.peers.values(), key=lambda item: (item.name, item.host))
        ]
        web_peers = bridge.peers if bridge else {}
        peers.options.extend(
            ft.dropdown.Option(key=f"web:{peer_id}", text=f"{name} (WebRTC)")
            for peer_id, name in sorted(web_peers.items(), key=lambda item: item[1])
        )
        for remote_key, session in (bridge.sessions.items() if bridge else ()):
            if remote_key not in [option.key for option in peers.options]:
                peers.options.append(ft.dropdown.Option(
                    key=remote_key, text=f"{session.remote_name} (WebRTC)"
                ))
            if selected is None:
                peers.value = remote_key
                selected = remote_key
        valid_options = {option.key for option in peers.options}
        for key, name in history_names.items():
            if key not in valid_options:
                peers.options.append(ft.dropdown.Option(key=key, text=f"{name} (nem elérhető)"))
        valid = {option.key for option in peers.options}
        if selected not in valid:
            peers.value = None
            selected = None
        if selected != displayed_peer:
            if displayed_peer is not None:
                drafts[displayed_peer] = entry.value or ""
            entry.value = drafts.get(selected, "")
            displayed_peer = selected
        web_client = bridge.sessions.get(selected) if bridge else None
        messages.controls = list(histories.get(selected, []))
        remote_selected = bool(web_client and web_client.remote_id and selected == (
            web_client.remote_id if web_client.direct else f"web:{web_client.remote_id}"
        ))
        web_connect.disabled = not (
            bridge and web_client is None and selected
            and ((selected.startswith("web:") and selected[4:] in web_peers)
                 or selected in node.peers)
        )
        web_approve.disabled = not (
            web_client and web_client.code and not web_client.local_approved
            and web_client.channel and web_client.channel.readyState == "open"
        )
        web_reject.disabled = not (web_client and web_client.pc)
        request_control.disabled = not (
            web_client and web_client.ready and web_client.remote_windows
            and remote_selected
            and not web_client.control_requested and not web_client.control_granted
        )
        allow_control.disabled = deny_control.disabled = not (
            web_client and web_client.ready and web_client.control_incoming
        )
        revoke_control.disabled = not (web_client and web_client.control_allowed)
        keys.disabled = shortcut.disabled = send_keys.disabled = not (
            web_client and web_client.ready and web_client.control_granted and remote_selected
        )
        request_control.visible = bool(web_client and web_client.ready and web_client.remote_windows
                                       and not web_client.control_granted)
        allow_control.visible = deny_control.visible = bool(web_client and web_client.control_incoming)
        revoke_control.visible = bool(web_client and web_client.control_allowed)
        control_buttons.visible = any(button.visible for button in control_buttons.controls)
        key_row.visible = bool(web_client and web_client.control_granted)
        if web_client and web_client.control_allowed:
            control_info.value = f"{web_client.remote_name} vezérelheti a billentyűzetet. Bármikor visszavonható."
        elif web_client and web_client.control_incoming:
            control_info.value = (f"{web_client.remote_name} billentyűvezérlést kér ezen a gépen. "
                                  "Ezzel programokat és parancsokat is indíthat.")
        elif web_client and web_client.control_granted:
            control_info.value = f"{web_client.remote_name} engedélyezte a vezérlést."
        else:
            control_info.value = "Billentyűvezérlés nincs engedélyezve."
        screen = web_client.screenshot if web_client else None
        screen_request.visible = bool(web_client and web_client.ready and web_client.remote_windows
                                      and screen and not screen.granted)
        screen_request.disabled = not (screen_request.visible and remote_selected and not screen.requested)
        screen_allow.visible = screen_deny.visible = bool(screen and screen.incoming)
        screen_allow.disabled = screen_deny.disabled = not (screen and screen.incoming and web_client.ready)
        screen_revoke.visible = bool(screen and screen.allowed)
        screen_revoke.disabled = not (screen and screen.allowed)
        screen_capture.visible = bool(screen and screen.granted)
        screen_capture.disabled = not (
            screen and screen.granted and web_client.ready and remote_selected
            and screen.receive_future is None
        )
        if screen and screen.allowed:
            screen_info.value = f"{web_client.remote_name} képernyőképet kérhet minden monitorról."
        elif screen and screen.incoming:
            screen_info.value = (f"{web_client.remote_name} képernyőkép-engedélyt kér minden monitorhoz. "
                                 "A képen személyes adatok is látszhatnak.")
        elif screen and screen.granted:
            screen_info.value = f"{web_client.remote_name} engedélyezte a képernyőképeket."
        else:
            screen_info.value = "Képernyőkép-megosztás nincs engedélyezve."
        share = web_client.easyshare if web_client else None
        easy_open = bool(web_client and web_client.channel and web_client.channel.readyState == "open")
        easy_send.disabled = not (easy_open and remote_selected and not share.incoming and not share.outgoing)
        easy_accept.visible = easy_reject.visible = bool(share and share.incoming and not share.file)
        fast_send_file.disabled = fast_send_folder.disabled = not (
            fastshare and not fastshare.outgoing and selected in node.peers
            and node.peers[selected].fast_share
        )
        fast_accept.visible = fast_reject.visible = bool(
            fastshare and fastshare.incoming and fastshare.decision
            and not fastshare.decision.done()
        )
        if fast_accept.visible:
            offer = fastshare.incoming
            kind = "mappát" if offer["folder"] else "fájlt"
            fast_info.value = (f"Gyors átvitel: {fastshare.incoming_peer} {kind} küldene: {offer['name']} "
                               f"({offer['size']} bájt). A partner nem hitelesített; "
                               "az átvitel nem titkosított.")
        elif selected in node.peers and not node.peers[selected].fast_share:
            fast_info.value = ("A partner nem támogatja a gyors átvitelt. "
                               "Mindkét Windows-klienst frissíteni kell.")
        else:
            fast_info.value = "Windows gyors átvitel: titkosítatlan, csak megbízható LAN-on."
        if share and share.incoming and not share.file:
            offer = share.incoming
            easy_info.value = (f"EasyShare: {web_client.remote_name} fájlt küldene: "
                               f"{offer['name']} ({offer['size']} bájt). A név nem hitelesített.")
        else:
            easy_info.value = "EasyShare: kód nélkül, csak megbízható hálózaton."
        if web_client and web_client.remote_id:
            web_info.value = (f"Biztonságos partner: {web_client.remote_name} · "
                              f"Ellenőrzőkód: {web_client.code or 'kapcsolat építése...'}")
        else:
            web_info.value = "Webes híd: csatlakozva" if bridge and bridge.self_id else "Webes híd keresése..."
        screen_clear.visible = selected in previews
        screen_buttons.visible = any(button.visible for button in screen_buttons.controls)
        permissions = []
        for session in (bridge.sessions.values() if bridge else ()):
            if session.control_allowed:
                permissions.append(f"{session.remote_name}: billentyűvezérlés engedélyezve")
            if session.screenshot.allowed:
                permissions.append(f"{session.remote_name}: képernyőkép engedélyezve")
            if (session.control_incoming or session.screenshot.incoming
                    or (session.easyshare.incoming and not session.easyshare.file)):
                permissions.append(f"{session.remote_name}: kérés vár válaszra")
        active_permissions.value = "\n".join(permissions)
        page.update()

    def incoming(message, host):
        key = message["peer_id"]
        history_names[key] = message["name"]
        show_message(key, f"{message['name']} ({host})", message["text"])
        if peers.value != key:
            status.value = f"Új üzenet: {message['name']}"
        refresh_peers()

    def incoming_web(key, sender, text):
        history_names[key] = sender
        show_message(key, sender, text)
        if peers.value != key:
            status.value = f"Új üzenet: {sender}"
        refresh_peers()

    def incoming_room(message):
        show_message(ROOM_KEY, message["name"], message["text"])
        if peers.value != ROOM_KEY:
            status.value = f"Új üzenet a közös szobában: {message['name']}"
            page.update()

    def network_error(message):
        LOGGER.error("%s", message)
        status.value = message
        page.update()

    def web_status(message):
        status.value = message
        page.update()

    async def connect(_):
        nonlocal node, bridge, room, fastshare
        name = (username.value or "").strip()
        if not name:
            status.value = "A felhasználónév nem lehet üres."
            page.update()
            return
        connect_button.disabled = True
        page.update()
        candidate = LanNode(name, incoming, refresh_peers, network_error)
        try:
            await candidate.start()
        except (OSError, ProtocolError) as exc:
            LOGGER.exception("Could not start LAN service")
            status.value = f"Nem sikerült elindítani a hálózatot: {exc}"
            connect_button.disabled = False
            page.update()
            return
        candidate_room = Room(incoming_room, network_error)
        try:
            await candidate_room.start()
        except OSError as exc:
            await candidate.close()
            LOGGER.exception("Could not start LAN room")
            status.value = f"Nem sikerült elindítani a közös szobát: {exc}"
            connect_button.disabled = False
            page.update()
            return
        node = candidate
        room = candidate_room
        fastshare = FastShare(node, refresh_peers, web_status)
        node.on_fast_offer = fastshare.receive
        bridge = MultiWebRTCClient(name, refresh_peers, incoming_web, web_status)
        try:
            await bridge.start()
        except OSError as exc:
            LOGGER.error("Web bridge discovery failed: %s", exc)
            status.value = f"A webes híd keresése nem indult: {exc}"
        else:
            status.value = f"Csatlakozva · {len(node.peers)} elérhető partner"
        node.on_rtc_offer = bridge.accept_direct_offer
        username.disabled = True
        entry.disabled = False
        send_button.disabled = False
        refresh_peers()

    async def send(_):
        if node is None:
            return
        text = (entry.value or "").strip()
        selected = peers.value or ""
        peer = node.peers.get(selected)
        web_selected = selected.startswith("web:")
        if (peer is None and not web_selected and selected != ROOM_KEY) or not text:
            status.value = "Válassz partnert és írj üzenetet."
            page.update()
            return
        entry.value = ""
        if selected == ROOM_KEY:
            try:
                room.send({"type": "room", "id": uuid.uuid4().hex,
                           "name": node.name, "text": text})
                show_message(ROOM_KEY, "Te", text, "  [elküldve]")
            except (OSError, ValueError, ConnectionError) as exc:
                LOGGER.warning("Room message failed: %s", exc)
                entry.value = text
                status.value = f"Közös üzenet küldése sikertelen: {exc}"
                page.update()
            return
        if web_selected:
            target = web_client.remote_name if web_client else bridge.peers.get(selected[4:], selected)
        else:
            target = peer.name
        line = show_message(selected, f"Te → {target}", text, "  [küldés...]")
        try:
            if web_selected:
                if web_client is None or web_client.remote_id != selected[4:]:
                    raise ValueError("Előbb kapcsolódj a kiválasztott webes partnerhez")
                await web_client.send_chat(text)
            else:
                await node.send_chat(peer, text)
            line.value = f"{line.value[:-len('  [küldés...]')]}  [kézbesítve]"
        except (OSError, asyncio.TimeoutError, ProtocolError, ValueError, ConnectionError,
                InvalidStateError) as exc:
            LOGGER.warning("Sending chat failed: %s", exc)
            line.value = f"{line.value[:-len('  [küldés...]')]}  [sikertelen: {exc}]"
        page.update()

    async def start_server(_):
        async with server_lock:
            if closing or server.runner is not None:
                return
            try:
                port = int((server_port.value or "").strip())
                if not 1 <= port <= 65535:
                    raise ValueError("A port 1 és 65535 közötti szám legyen.")
            except ValueError:
                server_status.value = "A port 1 és 65535 közötti szám legyen."
                page.update()
                return
            server_start.disabled = server_port.disabled = True
            server_status.value = "Szerver indítása..."
            page.update()
            try:
                await server.start(port)
            except (OSError, ValueError, RuntimeError) as exc:
                LOGGER.exception("Could not start embedded bridge")
                if not closing:
                    server_status.value = f"A szerver nem indult: {exc}"
                    server_start.disabled = server_port.disabled = False
                    page.update()
                return
            if not closing:
                server_status.value = "A szerver fut. A böngészők a lenti címen csatlakozhatnak."
                server_urls.value = server_addresses(port)
                server_stop.disabled = False
                page.update()

    async def stop_server(_):
        async with server_lock:
            if closing or server.runner is None:
                return
            server_stop.disabled = True
            server_status.value = "Szerver leállítása..."
            page.update()
            try:
                await server.stop()
            except (OSError, RuntimeError) as exc:
                LOGGER.exception("Could not stop embedded bridge")
                if not closing:
                    server_status.value = f"A szerver leállítása sikertelen: {exc}"
                    server_stop.disabled = False
                    page.update()
                return
            if not closing:
                server_status.value = "A szerver leállt."
                server_urls.value = ""
                server_start.disabled = server_port.disabled = False
                page.update()

    async def disconnected(_):
        nonlocal closing
        closing = True
        async with server_lock:
            await server.stop()
        if room is not None:
            room.close()
        if bridge is not None:
            await bridge.close()
        if fastshare is not None:
            await fastshare.close()
        if node is not None:
            await node.close()

    async def connect_web(_):
        try:
            if peers.value.startswith("web:"):
                await bridge.connect_peer(peers.value[4:])
            else:
                await bridge.connect_direct(node, node.peers[peers.value])
        except Exception as exc:
            LOGGER.exception("WebRTC connection failed")
            network_error(f"WebRTC-kapcsolódási hiba: {exc}")

    async def approve_web(_):
        try:
            web_client.approve()
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Jóváhagyási hiba: {exc}")

    async def reject_web(_):
        try:
            await web_client.reject()
        except (OSError, ConnectionError) as exc:
            network_error(f"Nem sikerült értesíteni a partnert: {exc}")

    async def request_keys(_):
        try:
            expected = (web_client.remote_id if web_client.direct else f"web:{web_client.remote_id}")
            if peers.value != expected:
                raise ValueError("Válaszd ki az aktív kapcsolat partnerét")
            web_client.request_control()
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Vezérlési hiba: {exc}")

    async def answer_keys(allow):
        try:
            web_client.answer_control(allow)
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Vezérlési hiba: {exc}")

    async def approve_keys(_):
        await answer_keys(True)

    async def deny_keys(_):
        await answer_keys(False)

    async def revoke_keys(_):
        try:
            web_client.revoke_control()
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Vezérlési hiba: {exc}")

    async def send_remote_keys(_):
        try:
            expected = (web_client.remote_id if web_client.direct else f"web:{web_client.remote_id}")
            if peers.value != expected:
                raise ValueError("Válaszd ki az aktív kapcsolat partnerét")
            value = (keys.value or shortcut.value or "").strip().lower()
            await web_client.send_keys(value.replace("+", " ").split())
            web_status("A partner végrehajtotta a billentyűkombinációt.")
        except (ValueError, ConnectionError, asyncio.TimeoutError, InvalidStateError) as exc:
            network_error(f"Billentyűküldési hiba: {exc}")

    async def choose_shortcut(_):
        keys.value = shortcut.value
        page.update()

    def require_screen_target():
        if web_client is None:
            raise ValueError("Válaszd ki az aktív kapcsolat partnerét")
        expected = (web_client.remote_id if web_client.direct else f"web:{web_client.remote_id}")
        if peers.value != expected:
            raise ValueError("Válaszd ki az aktív kapcsolat partnerét")

    async def request_screen_permission(_):
        try:
            require_screen_target()
            web_client.screenshot.request_permission()
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Képernyőkép-hiba: {exc}")

    async def answer_screen(allow):
        try:
            web_client.screenshot.answer(allow)
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Képernyőkép-hiba: {exc}")

    async def allow_screen(_):
        await answer_screen(True)

    async def deny_screen(_):
        await answer_screen(False)

    async def revoke_screen(_):
        try:
            web_client.screenshot.revoke()
        except (ValueError, ConnectionError, InvalidStateError) as exc:
            network_error(f"Képernyőkép-hiba: {exc}")

    async def capture_screen(_):
        try:
            require_screen_target()
            peer_key = peers.value
            session = web_client
            web_status("Képernyőkép kérése...")
            image = await session.screenshot.request_image()
            screen_preview = previews.setdefault(
                peer_key, ft.Image(width=600, height=240, fit=ft.ImageFit.CONTAIN,
                                   semantics_label="Kapott képernyőkép"))
            screen_preview.src_base64 = base64.b64encode(image).decode("ascii")
            history = histories.setdefault(peer_key, [])
            if screen_preview not in history:
                history.append(screen_preview)
            refresh_peers()
            web_status("Képernyőkép megérkezett.")
        except (ValueError, ConnectionError, asyncio.TimeoutError, InvalidStateError) as exc:
            network_error(f"Képernyőkép-hiba: {exc}")

    async def clear_screen(_):
        screen_preview = previews.pop(peers.value, None)
        if screen_preview in histories.get(peers.value, []):
            histories[peers.value].remove(screen_preview)
        refresh_peers()

    async def choose_easy(_):
        nonlocal easy_source_channel
        try:
            require_screen_target()
            easy_source_channel = web_client.channel
            easy_source.pick_files(allow_multiple=False)
        except (ValueError, ConnectionError) as exc:
            network_error(f"EasyShare-hiba: {exc}")

    async def easy_source_result(event):
        nonlocal easy_source_channel
        if not event.files:
            easy_source_channel = None
            return
        try:
            require_screen_target()
            if web_client.channel is not easy_source_channel:
                raise ValueError("A kapcsolat a fájlválasztás közben megváltozott")
            if not event.files[0].path:
                raise ValueError("A kiválasztott fájl nem érhető el")
            web_client.easyshare.offer(event.files[0].path)
        except (ValueError, OSError, ConnectionError, InvalidStateError) as exc:
            network_error(f"EasyShare-hiba: {exc}")
        finally:
            easy_source_channel = None

    async def accept_easy(_):
        nonlocal easy_destination_offer
        if web_client.easyshare.incoming:
            easy_destination_offer = (web_client.channel, web_client.easyshare.incoming["id"])
            easy_destination.save_file(file_name=web_client.easyshare.incoming["name"])

    async def easy_destination_result(event):
        nonlocal easy_destination_offer
        try:
            require_screen_target()
            share = web_client.easyshare
            if (not share.incoming or easy_destination_offer != (web_client.channel, share.incoming["id"])):
                raise ValueError("A fájlajánlat a mentési hely kiválasztása közben megszűnt")
            web_client.easyshare.answer(event.path)
        except (ValueError, OSError, ConnectionError, InvalidStateError) as exc:
            network_error(f"EasyShare-hiba: {exc}")
        finally:
            easy_destination_offer = None

    async def reject_easy(_):
        try:
            web_client.easyshare.answer(None)
        except (ValueError, OSError, ConnectionError, InvalidStateError) as exc:
            network_error(f"EasyShare-hiba: {exc}")

    def selected_fast_peer():
        if node is None or peers.value not in node.peers:
            raise ValueError("Válassz elérhető Windows-partnert")
        peer = node.peers[peers.value]
        if not peer.fast_share:
            raise ValueError("A partner nem támogatja a gyors átvitelt")
        return peer

    async def choose_fast_file(_):
        nonlocal fast_selected_peer
        try:
            fast_selected_peer = selected_fast_peer().peer_id
            fast_file.pick_files(allow_multiple=False)
        except ValueError as exc:
            network_error(f"Gyors átvitel: {exc}")

    async def choose_fast_folder(_):
        nonlocal fast_selected_peer
        try:
            fast_selected_peer = selected_fast_peer().peer_id
            fast_folder.get_directory_path()
        except ValueError as exc:
            network_error(f"Gyors átvitel: {exc}")

    async def send_fast_path(path):
        nonlocal fast_selected_peer
        try:
            if not path:
                return
            peer = selected_fast_peer()
            if peer.peer_id != fast_selected_peer:
                raise ValueError("A kiválasztott partner megváltozott")
            await fastshare.send(peer, path)
        except (ValueError, OSError, ConnectionError, asyncio.TimeoutError) as exc:
            network_error(f"Gyors átvitel sikertelen: {exc}")
        finally:
            fast_selected_peer = None

    async def fast_file_result(event):
        nonlocal fast_selected_peer
        if event.files and not event.files[0].path:
            fast_selected_peer = None
            network_error("Gyors átvitel: a kiválasztott fájl nem érhető el.")
            return
        await send_fast_path(event.files[0].path if event.files else None)

    async def fast_folder_result(event):
        await send_fast_path(event.path)

    async def accept_fast(_):
        nonlocal fast_selected_offer
        if fastshare and fastshare.incoming:
            fast_selected_offer = fastshare.incoming["id"]
            fast_destination.get_directory_path()

    async def fast_destination_result(event):
        nonlocal fast_selected_offer
        try:
            if (not fastshare or not fastshare.incoming
                    or fastshare.incoming["id"] != fast_selected_offer):
                raise ValueError("Az átviteli ajánlat már nem érvényes")
            if event.path:
                fastshare.answer(event.path)
        except ValueError as exc:
            network_error(f"Gyors átvitel: {exc}")
        finally:
            fast_selected_offer = None

    async def reject_fast(_):
        try:
            fastshare.answer(None)
        except ValueError as exc:
            network_error(f"Gyors átvitel: {exc}")

    async def key_pressed(event):
        if tabs.selected_index == 0 and event.ctrl and event.key == "Enter" and not entry.disabled:
            await send(event)

    connect_button.on_click = connect
    send_button.on_click = send
    entry.on_submit = send
    page.on_keyboard_event = key_pressed
    page.on_disconnect = disconnected
    server_start.on_click = start_server
    server_stop.on_click = stop_server
    async def peer_changed(_):
        refresh_peers()

    peers.on_change = peer_changed
    web_connect.on_click = connect_web
    web_approve.on_click = approve_web
    web_reject.on_click = reject_web
    request_control.on_click = request_keys
    allow_control.on_click = approve_keys
    deny_control.on_click = deny_keys
    revoke_control.on_click = revoke_keys
    send_keys.on_click = send_remote_keys
    shortcut.on_change = choose_shortcut
    screen_request.on_click = request_screen_permission
    screen_allow.on_click = allow_screen
    screen_deny.on_click = deny_screen
    screen_revoke.on_click = revoke_screen
    screen_capture.on_click = capture_screen
    screen_clear.on_click = clear_screen
    easy_source.on_result = easy_source_result
    easy_destination.on_result = easy_destination_result
    easy_send.on_click = choose_easy
    easy_accept.on_click = accept_easy
    easy_reject.on_click = reject_easy
    fast_file.on_result = fast_file_result
    fast_folder.on_result = fast_folder_result
    fast_destination.on_result = fast_destination_result
    fast_send_file.on_click = choose_fast_file
    fast_send_folder.on_click = choose_fast_folder
    fast_accept.on_click = accept_fast
    fast_reject.on_click = reject_fast
    login_row = ft.Row([username, connect_button], vertical_alignment=ft.CrossAxisAlignment.START,
                       data="login-row")
    chat_area = ft.Container(content=messages, expand=True, bgcolor="#F8FAFD",
                             border=ft.border.all(1, "#E4E8EF"), border_radius=12,
                             padding=16, data="chat-area")
    input_row = ft.Row([entry, send_button], data="input-row")
    web_buttons = ft.Row([web_connect, web_approve, web_reject], wrap=True, data="web-buttons")

    def heading(text, color="#1A73E8"):
        return ft.Text(text, size=13, weight=ft.FontWeight.BOLD, color=color)

    def panel(content, width=None, expand=None, height=None):
        return ft.Container(content=content, width=width, expand=expand, height=height,
                            bgcolor="#FFFFFF", padding=20, border_radius=16,
                            border=ft.border.all(1, "#E2E7EF"))

    connection_panel = panel(ft.Column([
        heading("KAPCSOLAT"),
        ft.Text("Csatlakozás", size=20, weight=ft.FontWeight.BOLD, color="#202124"),
        login_row,
        ft.Container(content=status, bgcolor="#F1F6FE", border_radius=10, padding=12),
        active_permissions,
        ft.Divider(color="#E8EAED"),
        heading("PARTNER"),
        peers,
        web_info,
        ft.Text("A chathez és vezérléshez külön csatornán ellenőrizd a kódot.",
                size=12, color="#5F6368"),
        web_buttons,
        ft.Container(
            content=ft.Text(
                "A közös szoba és a hagyományos asztali chat nem titkosított. A nevek nem hitelesítettek. "
                "Csak megbízható hálózaton használd.",
                size=12, color="#7C4A03"),
            bgcolor="#FEF7E0", border_radius=10, padding=12),
    ], scroll=ft.ScrollMode.AUTO, spacing=12, expand=True))
    chat_panel = panel(ft.Column([
        heading("ÜZENETEK"),
        ft.Text("Beszélgetés", size=20, weight=ft.FontWeight.BOLD, color="#202124"),
        ft.Text("Válaszd a közös szobát vagy egy privát partnert.", size=12, color="#5F6368"),
        chat_area,
        input_row,
        ft.Text("Enter vagy Ctrl+Enter: küldés", size=12, color="#5F6368"),
    ], spacing=10, expand=True), expand=True)
    tools_panel = panel(ft.Column([
        heading("MEGOSZTÁS", "#188038"),
        ft.Text("EasyShare", size=20, weight=ft.FontWeight.BOLD, color="#202124"),
        easy_info, easy_buttons,
        fast_info, ft.Row([fast_send_file, fast_send_folder, fast_accept, fast_reject], wrap=True),
        ft.Divider(color="#E8EAED"),
        heading("WINDOWS-MŰVELETEK", "#A50E0E"),
        ft.Text("Billentyűvezérlés", size=16, weight=ft.FontWeight.W_600),
        control_info, control_buttons, key_row,
        ft.Divider(color="#E8EAED"),
        ft.Text("Képernyőkép", size=16, weight=ft.FontWeight.W_600),
        screen_info, screen_buttons,
    ], scroll=ft.ScrollMode.AUTO, spacing=12, expand=True))
    header = ft.Container(
        bgcolor="#FFFFFF", padding=ft.padding.symmetric(horizontal=24, vertical=14),
        border=ft.border.only(bottom=ft.BorderSide(1, "#E2E7EF")),
        content=ft.Row([
            ft.Container(width=12, height=12, bgcolor="#4285F4", border_radius=6),
            ft.Container(width=12, height=12, bgcolor="#EA4335", border_radius=6),
            ft.Container(width=12, height=12, bgcolor="#FBBC04", border_radius=6),
            ft.Container(width=12, height=12, bgcolor="#34A853", border_radius=6),
            ft.Text("LAN Chat", size=22, weight=ft.FontWeight.BOLD, color="#202124"),
            ft.Text("Helyi kapcsolatok", size=13, color="#5F6368"),
        ], spacing=6, wrap=True),
    )
    layout = ft.Container(expand=True, padding=16)
    narrow_layout = None

    def update_layout():
        nonlocal narrow_layout
        narrow = (getattr(page, "width", None) or 1200) < 950
        if narrow == narrow_layout:
            return
        narrow_layout = narrow
        if narrow:
            connection_panel.width = tools_panel.width = None
            connection_panel.height = 420
            tools_panel.height = 420
            chat_panel.expand = False
            chat_panel.height = 420
            layout.content = ft.Column([connection_panel, chat_panel, tools_panel],
                                       spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)
        else:
            connection_panel.width = 300
            tools_panel.width = 320
            connection_panel.height = tools_panel.height = chat_panel.height = None
            chat_panel.expand = True
            layout.content = ft.Row([connection_panel, chat_panel, tools_panel],
                                    spacing=12, vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                                    expand=True)

    async def resized(_):
        update_layout()
        page.update()

    page.on_resize = resized
    update_layout()
    server_panel = ft.Container(
        padding=16,
        content=ft.Column([
            panel(ft.Column([
                heading("SZERVER"),
                ft.Text("Webes szerver", size=20, weight=ft.FontWeight.BOLD, color="#202124"),
                ft.Text("A szerver a böngészős felületet és a jelzésközvetítőt indítja. "
                        "A chathez nem szükséges bejelentkezni.",
                        color="#5F6368"),
                ft.Row([server_port, server_start, server_stop], wrap=True),
                ft.Container(content=server_status, bgcolor="#F1F6FE", border_radius=10, padding=12),
                server_urls,
                ft.Text("A megfelelő LAN-címet nyisd meg a másik eszközön. "
                        "A tűzfalnak engednie kell a TCP-portot, valamint az UDP 1236–1238 portokat.",
                        color="#5F6368"),
                ft.Container(content=ft.Text(
                    "HTTP, hitelesítés nélkül: csak megbízható LAN-on, nem érzékeny adatokhoz. "
                    "A szerver leáll a kliens bezárásakor.",
                    size=12, color="#7C4A03"), bgcolor="#FEF7E0", border_radius=10, padding=12),
            ], spacing=12)),
        ], scroll=ft.ScrollMode.AUTO, expand=True),
    )
    tabs = ft.Tabs(tabs=[
        ft.Tab(text="Chat", content=layout),
        ft.Tab(text="Szerver", content=server_panel),
    ], expand=True, selected_index=0, data="main-tabs")
    page.add(ft.Column([header, tabs], spacing=0, expand=True))


if __name__ == "__main__":
    ft.app(target=main)
