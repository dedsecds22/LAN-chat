"""Real browser/native WebRTC integration test. Run as a module from the project root."""

import asyncio
import hashlib
import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright
from PIL import Image

import lan_chat_flet
from web.browser_test import ROOT, focus_input
from web.desktop_webrtc import MultiWebRTCClient, WebRTCClient
from web.signaling import create_app


async def wait_until(predicate, timeout=30):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.05)
    await asyncio.wait_for(wait(), timeout)


async def approve_from_flet(native):
    class Page:
        def __init__(self):
            self.overlay = []

        def add(self, *controls):
            found = {}

            def visit(control):
                if getattr(control, "data", None):
                    found[control.data] = control
                for child in getattr(control, "controls", []) or []:
                    visit(child)
                for child in getattr(control, "tabs", []) or []:
                    visit(child)
                content = getattr(control, "content", None)
                if isinstance(content, lan_chat_flet.ft.Control):
                    visit(content)

            for control in controls:
                visit(control)
            keys = [None, None, "login-row", "status", "peers", "chat-area", "input-row",
                    None, "web-info", None, "web-buttons", "control-info", "control-buttons",
                    "key-row", "screen-info", "screen-buttons", "easy-info", "easy-buttons"]
            self.controls = [found.get(key) for key in keys]

        def update(self):
            pass

        def run_thread(self, handler, *args):
            raise AssertionError("Approval must run on the WebRTC event loop")

    class Node:
        def __init__(self, *_):
            self.peers = {}

        async def start(self):
            pass

    def use_native(name, on_change, on_message, on_status):
        native.on_change = on_change
        native.on_status = on_status
        key = native.remote_id if native.direct else f"web:{native.remote_id}"
        return SimpleNamespace(peers=native.peers, self_id=native.self_id,
                               sessions={key: native}, start=AsyncMock(),
                               close=AsyncMock(), accept_direct_offer=native.accept_direct_offer)

    page = Page()
    with patch.object(lan_chat_flet, "LanNode", Node), \
         patch.object(lan_chat_flet, "Room", return_value=SimpleNamespace(start=AsyncMock(), close=lambda: None)), \
         patch.object(lan_chat_flet, "MultiWebRTCClient", side_effect=use_native), \
         patch.object(native, "start", new=AsyncMock()):
        await lan_chat_flet.main(page)
        username, connect = page.controls[2].controls
        username.value = native.name
        await connect.on_click(None)
        approve = page.controls[10].controls[1]
        page._index = {"approve": approve}
        await lan_chat_flet.ft.Page.on_event_async(
            page, SimpleNamespace(target="approve", name="click", data="")
        )
    return page


async def click_flet(page, button):
    page._index = {"button": button}
    await lan_chat_flet.ft.Page.on_event_async(
        page, SimpleNamespace(target="button", name="click", data="")
    )


class DesktopBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_keeps_two_browser_sessions(self):
        server = TestServer(create_app(ROOT, room_port=0))
        await server.start_server()
        received = []
        native = MultiWebRTCClient("Windows", lambda: None,
                                   lambda *message: received.append(message), lambda _: None)
        await native.start()
        native.found_bridge("127.0.0.1", server.port)
        playwright = await async_playwright().start()
        chrome = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if not executable and chrome.is_file():
            executable = str(chrome)
        browser = await playwright.chromium.launch(headless=True, executable_path=executable)
        try:
            await wait_until(lambda: native.self_id is not None)
            pages = []
            sessions = []
            for name in ("Alice", "Bob"):
                page = await browser.new_page()
                pages.append(page)
                await page.goto(str(server.make_url("/")))
                field = page.get_by_role("textbox", name="Felhasználónév")
                await field.wait_for(timeout=90000)
                await field.click()
                await page.keyboard.type(name)
                await page.get_by_role("button", name="Csatlakozás", exact=True).click()
                await page.get_by_text("Csatlakozva a jelzésközvetítőhöz.").wait_for()
                await page.get_by_role("button", name="Partner", exact=True).click()
                await page.get_by_text("Windows", exact=True).last.click()
                await page.get_by_role("button", name="Kapcsolódás", exact=True).click()
                await wait_until(lambda: any(s.remote_name == name and s.code and s.channel
                                             and s.channel.readyState == "open"
                                             for s in native.sessions.values()))
                session = next(s for s in native.sessions.values() if s.remote_name == name)
                sessions.append(session)
                code = page.get_by_text(re.compile(r"Ellenőrzőkód: [0-9A-F]{4}(?:-[0-9A-F]{4}){3}"))
                await code.wait_for(timeout=30000)
                self.assertEqual(await code.text_content(), f"Ellenőrzőkód: {session.code}")
                session.approve()
                await page.get_by_role("button", name="Kód egyezik, engedélyezem").click()
                await wait_until(lambda: session.ready)
            await server.close()
            await wait_until(lambda: native.ws is None)
            for page, name in zip(pages, ("Alice", "Bob")):
                await focus_input(page, "Üzenet")
                await page.keyboard.type(f"From {name}")
                await page.get_by_role("button", name="Küldés", exact=True).click()
                await wait_until(lambda: any(item[1:] == (name, f"From {name}") for item in received))
            self.assertNotEqual(received[0][0], received[1][0])
            await sessions[0].reject()
            await wait_until(lambda: len(native.sessions) == 1)
            self.assertTrue(sessions[1].ready)
            await sessions[1].send_chat("Only Bob")
            await pages[1].get_by_text(re.compile(r"Windows: Only Bob$")).wait_for()
        finally:
            await native.close()
            await browser.close()
            await playwright.stop()
            await server.close()

    async def test_unresolved_mdns_waits_for_peer_checks(self):
        for native_initiates in (False, True):
            with self.subTest(native_initiates=native_initiates), \
                    patch("aioice.mdns.MDnsProtocol.resolve", new_callable=AsyncMock, return_value=None) as resolve:
                await self.exercise_pair(native_initiates, delayed_answer=True)
                self.assertGreater(resolve.await_count, 0)

    async def test_native_and_browser_both_initiators(self):
        for native_initiates in (True, False):
            with self.subTest(native_initiates=native_initiates):
                await self.exercise_pair(native_initiates)

    async def test_mobile_connection_survives_setup_timeout(self):
        await self.exercise_pair(False, mobile=True)

    async def exercise_pair(self, native_initiates, mobile=False, delayed_answer=False):
        server = TestServer(create_app(ROOT, room_port=0))
        await server.start_server()
        received = []
        statuses = []
        native = WebRTCClient("Windows", lambda: None,
                              lambda name, text: received.append((name, text)),
                              statuses.append)
        await native.start()
        native.found_bridge("127.0.0.1", server.port)
        playwright = await async_playwright().start()
        chrome = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if not executable and chrome.is_file():
            executable = str(chrome)
        browser = await playwright.chromium.launch(headless=True, executable_path=executable)
        try:
            await wait_until(lambda: native.self_id is not None)
            page = await browser.new_page(
                viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
            ) if mobile else await browser.new_page()
            if delayed_answer:
                await page.add_init_script("""(() => {
                    const send = WebSocket.prototype.send;
                    WebSocket.prototype.send = function(message) {
                        const value = JSON.parse(message);
                        if ((value.type === 'offer' || value.type === 'answer') &&
                            !value.data.sdp.includes('a=end-of-candidates')) {
                            value.data.sdp += 'a=end-of-candidates\\r\\n';
                            message = JSON.stringify(value);
                        }
                        return send.call(this, message);
                    };
                    const original = RTCPeerConnection.prototype.setRemoteDescription;
                    RTCPeerConnection.prototype.setRemoteDescription = async function(description) {
                        if (description.type === 'answer') {
                            await new Promise(resolve => setTimeout(resolve, 3000));
                        }
                        return original.call(this, description);
                    };
                })();""")
            await page.goto(str(server.make_url("/")))
            name = page.get_by_role("textbox", name="Felhasználónév")
            await name.wait_for(timeout=90000)
            await name.click()
            await page.keyboard.type("Böngésző")
            await page.get_by_role("button", name="Csatlakozás").click()
            await page.get_by_text("Csatlakozva a jelzésközvetítőhöz.").wait_for()
            await wait_until(lambda: len(native.peers) == 1)
            if native_initiates:
                await native.connect_peer(next(iter(native.peers)))
            else:
                dropdown = page.get_by_role("button", name="Partner", exact=True)
                await dropdown.click()
                await page.get_by_text("Windows", exact=True).last.click()
                await page.get_by_role("button", name="Kapcsolódás").click()

            code = page.get_by_text(re.compile(r"Ellenőrzőkód: [0-9A-F]{4}(?:-[0-9A-F]{4}){3}"))
            try:
                await code.wait_for(timeout=15000)
            except Exception:
                print("Native statuses:", ascii(statuses))
                print("Browser semantics:", ascii(await page.locator("flt-semantics").all_text_contents()))
                raise
            await wait_until(lambda: native.code is not None and native.channel is not None
                             and native.channel.readyState == "open")
            self.assertEqual(await code.text_content(), "Ellenőrzőkód: " + native.code)
            browser_input = page.get_by_role("textbox", name="Üzenet")
            self.assertTrue(await browser_input.is_disabled())
            with self.assertRaises(ValueError):
                await native.send_chat("not approved")
            if delayed_answer:
                await page.get_by_role("button", name="Kód egyezik, engedélyezem").click()
                await wait_until(lambda: native.remote_approved)
                await approve_from_flet(native)
                await wait_until(lambda: native.ready)
                await native.send_chat("mDNS fallback")
                await page.get_by_text(re.compile(r"Windows: mDNS fallback$")).wait_for()
                return
            if not native_initiates:
                with tempfile.TemporaryDirectory() as directory:
                    source = Path(directory) / "out.bin"
                    destination = Path(directory) / "in.bin"
                    download = Path(directory) / "download.bin"
                    contents = bytes(range(256)) * 1300
                    source.write_bytes(contents)
                    native.easyshare.offer(source)
                    await page.get_by_role("button", name="Fájl elfogadása").click()
                    await page.get_by_role("button", name="Fájl letöltése").wait_for()
                    async with page.expect_download() as downloaded:
                        await page.get_by_role("button", name="Fájl letöltése").click()
                    await (await downloaded.value).save_as(download)
                    self.assertEqual(download.read_bytes(), contents)
                    async with page.expect_file_chooser() as chooser:
                        await page.get_by_role("button", name="EasyShare: fájl küldése").click()
                    await (await chooser.value).set_files(str(source))
                    await wait_until(lambda: native.easyshare.incoming is not None)
                    self.assertFalse(destination.exists())
                    native.easyshare.answer(str(destination))
                    await wait_until(lambda: native.easyshare.incoming is None)
                    if not destination.exists():
                        print("Native statuses:", ascii(statuses))
                        print("Browser semantics:", ascii(await page.locator("flt-semantics").all_text_contents()))
                    self.assertEqual(destination.read_bytes(), contents)
                    self.assertFalse(native.ready)
                    if not mobile:
                        boundary = Path(directory) / "boundary.bin"
                        with boundary.open("wb") as file:
                            file.truncate(100 * 1024 * 1024)
                        native.easyshare.offer(boundary)
                        send_task = native.easyshare.send_task
                        await page.get_by_role("button", name="Fájl elutasítása").click()
                        await asyncio.wait_for(send_task, 5)
                        with boundary.open("ab") as file:
                            file.write(b"x")
                        native.easyshare.offer(boundary)
                        send_task = native.easyshare.send_task
                        await asyncio.wait_for(send_task, 5)
                        self.assertTrue(any("100 MiB" in status for status in statuses))
                        async with page.expect_file_chooser() as chooser:
                            await page.get_by_role("button", name="EasyShare: fájl küldése").click()
                        await (await chooser.value).set_files(str(boundary))
                        await wait_until(lambda: native.easyshare.incoming is not None)
                        self.assertEqual(native.easyshare.incoming["size"], 100 * 1024**2 + 1)
                        if os.environ.get("EASYSHARE_LARGE_TEST") == "1":
                            large_destination = Path(directory) / "large-in.bin"
                            native.easyshare.answer(str(large_destination))
                            await wait_until(lambda: native.easyshare.incoming is None, 600)
                            await page.get_by_text("EasyShare: a fájl megérkezett a partnerhez.").wait_for(timeout=30000)
                            with boundary.open("rb") as source_file, large_destination.open("rb") as target_file:
                                self.assertEqual(hashlib.file_digest(source_file, "sha256").digest(),
                                                 hashlib.file_digest(target_file, "sha256").digest())
                        else:
                            native.easyshare.answer(None)
                            await page.get_by_text("EasyShare: a partner elutasította vagy megszakította a fájlt.").wait_for()
                        status_count = len(statuses)
                        with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=10 * 1024**3)), \
                                patch.object(Path, "is_file", return_value=True):
                            native.easyshare.offer(boundary)
                        send_task = native.easyshare.send_task
                        await asyncio.wait_for(send_task, 5)
                        self.assertTrue(any("100 MiB" in status for status in statuses[status_count:]))
                        await page.evaluate("""() => {
                            const original = Object.getOwnPropertyDescriptor(Blob.prototype, 'size').get;
                            Object.defineProperty(File.prototype, 'size', {configurable: true, get() {
                                if (this.name === 'limit.bin') return 10 * 1024 ** 3;
                                if (this.name === 'too-large.bin') return 10 * 1024 ** 3 + 1;
                                return original.call(this);
                            }});
                        }""")
                        limit = Path(directory) / "limit.bin"
                        limit.touch()
                        async with page.expect_file_chooser() as chooser:
                            await page.get_by_role("button", name="EasyShare: fájl küldése").click()
                        await (await chooser.value).set_files(str(limit))
                        await wait_until(lambda: native.easyshare.incoming is not None)
                        self.assertEqual(native.easyshare.incoming["size"], 10 * 1024**3)
                        native.easyshare.answer(None)
                        await page.get_by_text("EasyShare: a partner elutasította vagy megszakította a fájlt.").wait_for()
                        too_large = Path(directory) / "too-large.bin"
                        too_large.touch()
                        async with page.expect_file_chooser() as chooser:
                            await page.get_by_role("button", name="EasyShare: fájl küldése").click()
                        await (await chooser.value).set_files(str(too_large))
                        await page.get_by_text("EasyShare: a fájl legfeljebb 10 GiB lehet.").wait_for()
                        self.assertIsNone(native.easyshare.incoming)
            if native_initiates:
                desktop_page = await approve_from_flet(native)
                self.assertTrue(await browser_input.is_disabled())
                await page.get_by_role("button", name="Kód egyezik, engedélyezem").click()
            else:
                await page.get_by_role("button", name="Kód egyezik, engedélyezem").click()
                await wait_until(lambda: native.remote_approved)
                self.assertFalse(native.ready)
                with self.assertRaises(ValueError):
                    await native.send_chat("only one approval")
                desktop_page = await approve_from_flet(native)
            await wait_until(lambda: native.ready)
            await page.get_by_text("Mindkét fél jóváhagyta a kapcsolatot.").wait_for()
            if mobile or native_initiates:
                await asyncio.sleep(35)
                self.assertTrue(native.ready, f"Native status: {statuses}")
                self.assertIsNone(native.connection_timer)
                self.assertTrue(await browser_input.is_enabled())
            await server.close()
            await page.get_by_text("A jelzésközvetítő kapcsolata megszakadt.").wait_for()
            await native.send_chat("Windows P2P")
            await page.get_by_text(re.compile(r"Windows: Windows P2P$")).wait_for()
            await focus_input(page, "Üzenet")
            await page.keyboard.type("Böngésző P2P")
            await page.get_by_role("button", name="Küldés", exact=True).click()
            await wait_until(lambda: received == [("Böngésző", "Böngésző P2P")])
            await page.get_by_text(re.compile(r"Te: Böngésző P2P \[kézbesítve\]$")).wait_for()
            await page.get_by_text("Windows-műveletek").click()
            request = page.get_by_role("button", name="Vezérlés kérése")
            await request.click()
            await wait_until(lambda: native.control_incoming)
            allow = desktop_page.controls[12].controls[1]
            self.assertFalse(allow.disabled)
            await click_flet(desktop_page, allow)
            self.assertTrue(native.control_allowed)
            self.assertIn("vezérelheti", desktop_page.controls[11].value)
            await page.get_by_text("A Windows-partner engedélyezte a vezérlést.").first.wait_for()
            with patch("web.desktop_webrtc.execute_keys") as execute:
                field = page.get_by_role("textbox", name="Billentyűk (pl. ctrl c)")
                await focus_input(page, "Billentyűk (pl. ctrl c)")
                await page.keyboard.type("ctrl c")
                await page.get_by_role("button", name="Billentyűk küldése").click()
                await page.get_by_text("A partner végrehajtotta a billentyűkombinációt.").wait_for()
                execute.assert_called_once_with(["ctrl", "c"])
                revoke = desktop_page.controls[12].controls[3]
                self.assertFalse(revoke.disabled)
                await click_flet(desktop_page, revoke)
                await page.get_by_text("A partner visszavonta a billentyűvezérlést.").wait_for()
                self.assertTrue(await field.is_disabled())
            with Image.effect_noise((256, 256), 100).convert("RGB") as image, io.BytesIO() as output:
                image.save(output, "JPEG", quality=80)
                synthetic = output.getvalue()
            self.assertGreater(len(synthetic), 8192)
            request_screen = page.get_by_role("button", name="Képernyőkép-engedély kérése")
            await request_screen.click()
            await wait_until(lambda: native.screenshot.incoming)
            await click_flet(desktop_page, desktop_page.controls[15].controls[2])
            await page.get_by_text("A partner elutasította a képernyőképeket.").wait_for()
            await request_screen.click()
            await wait_until(lambda: native.screenshot.incoming)
            await click_flet(desktop_page, desktop_page.controls[15].controls[1])
            await page.get_by_text("A partner engedélyezte a képernyőképeket.").wait_for()
            with patch("web.screenshot.capture_desktop", return_value=synthetic) as capture:
                await page.get_by_role("button", name="Képernyőkép kérése", exact=True).click()
                await page.get_by_text("Képernyőkép megérkezett.").wait_for(timeout=15000)
                await page.get_by_role("button", name="Képernyőkép törlése").wait_for()
                await page.get_by_label("Kapott képernyőkép").wait_for()
                capture.assert_called_once()
            await click_flet(desktop_page, desktop_page.controls[15].controls[3])
            await page.get_by_text("A partner visszavonta a képernyőkép-engedélyt.").wait_for()
            await page.get_by_role("button", name="Képernyőkép törlése").click()
            if mobile:
                for index in range(35):
                    await native.send_chat(f"Mobil üzenet {index}")
                await page.mouse.move(200, 400)
                await page.mouse.wheel(0, 10000)
                await page.get_by_text(re.compile(r"Windows: Mobil üzenet 34$")).wait_for()
                await native.send_chat("Mobil követés")
                await page.get_by_text(re.compile(r"Windows: Mobil követés$")).wait_for()
                await page.mouse.wheel(0, -10000)
                name_field = page.get_by_role("textbox", name="Felhasználónév")
                await name_field.wait_for()
                await native.send_chat("Olvasás közben")
                await page.wait_for_timeout(500)
                self.assertTrue(await name_field.is_visible())
        finally:
            await native.close()
            await browser.close()
            await playwright.stop()
            await server.close()


if __name__ == "__main__":
    unittest.main()
