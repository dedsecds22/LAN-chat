"""End-to-end browser test. Build the web client before running this file."""

import os
import re
import socket
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestServer
from playwright.async_api import TimeoutError as PlaywrightTimeoutError, async_playwright

if __package__:
    from . import bridge_discovery, signaling
    from .signaling import create_app
    from .room import Room
else:
    import bridge_discovery
    import signaling
    from signaling import create_app
    from room import Room


ROOT = Path(__file__).parent / "lan_webrtc" / "examples" / "lan_webrtc_example" / "build" / "web"


async def focus_input(page, label):
    await page.get_by_role("textbox", name=label).click()
    await page.wait_for_function("""label => {
        const input = document.activeElement;
        return input && input.tagName === 'INPUT' &&
            input.getAttribute('aria-label') === label && input.autocomplete === 'on';
    }""", arg=label)


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    async def test_embedded_server_serves_browser_and_closes_it(self):
        def unused_port(kind):
            with socket.socket(socket.AF_INET, kind) as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

        port = unused_port(socket.SOCK_STREAM)
        discovery_port = unused_port(socket.SOCK_DGRAM)
        client_port = unused_port(socket.SOCK_DGRAM)
        original_create_app = signaling.create_app
        server = signaling.EmbeddedBridge()
        with patch.object(bridge_discovery, "BRIDGE_PORT", discovery_port), \
             patch.object(bridge_discovery, "CLIENT_PORT", client_port), \
             patch.object(signaling, "create_app", side_effect=lambda *args: original_create_app(
                 *args, room_port=0)):
            try:
                await server.start(port)
                playwright = await async_playwright().start()
                try:
                    chrome = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
                    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
                    if not executable and chrome.is_file():
                        executable = str(chrome)
                    browser = await playwright.chromium.launch(headless=True, executable_path=executable)
                    try:
                        page = await browser.new_page()
                        await page.goto(f"http://127.0.0.1:{port}/")
                        await page.get_by_role("textbox", name="Felhasználónév").wait_for(timeout=90000)
                        await focus_input(page, "Felhasználónév")
                        await page.keyboard.type("Böngésző")
                        await page.get_by_role("button", name="Csatlakozás", exact=True).click()
                        await page.get_by_text("Csatlakozva a jelzésközvetítőhöz.").wait_for()
                        await server.stop()
                        await page.get_by_text("A jelzésközvetítő kapcsolata megszakadt.").wait_for()
                    finally:
                        await browser.close()
                finally:
                    await playwright.stop()
            finally:
                await server.stop()

    async def test_public_room_with_two_browsers_and_native_peer(self):
        import asyncio

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("", 0))
        port = sock.getsockname()[1]
        sock.close()
        server = TestServer(create_app(ROOT, room_port=port))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        received = []
        arrived = asyncio.Event()
        def on_room(message):
            received.append(message)
            arrived.set()
        native = Room(on_room, self.fail, port=port)
        await native.start()
        self.addCleanup(native.close)
        playwright = await async_playwright().start()
        self.addAsyncCleanup(playwright.stop)
        chrome = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if not executable and chrome.is_file():
            executable = str(chrome)
        browser = await playwright.chromium.launch(headless=True, executable_path=executable)
        self.addAsyncCleanup(browser.close)
        alice, bob = [await browser.new_page() for _ in range(2)]
        for page, name in ((alice, "Alice"), (bob, "Bob")):
            await page.goto(str(server.make_url("/")))
            await page.get_by_role("textbox", name="Felhasználónév").wait_for(timeout=90000)
            await focus_input(page, "Felhasználónév")
            await page.keyboard.type(name)
            await page.get_by_role("button", name="Csatlakozás", exact=True).click()
            await page.get_by_text("Csatlakozva a jelzésközvetítőhöz.").wait_for()
            await page.get_by_role("button", name="Partner", exact=True).click()
            await page.get_by_text("Közös LAN-szoba", exact=True).last.click()
        await focus_input(alice, "Üzenet")
        await alice.keyboard.type("Helló mindenkinek")
        await alice.get_by_role("button", name="Küldés", exact=True).click()
        await alice.get_by_text(re.compile(r"Te: Helló mindenkinek$")).wait_for()
        await bob.get_by_text(re.compile(r"Alice: Helló mindenkinek$")).wait_for()
        await asyncio.wait_for(arrived.wait(), 3)
        self.assertEqual(received[0]["text"], "Helló mindenkinek")
        native.send({"type": "room", "id": uuid.uuid4().hex,
                     "name": "Windows", "text": "Szia web"})
        for page in (alice, bob):
            await page.get_by_text(re.compile(r"Windows: Szia web$")).wait_for()
        await bob.get_by_role("button", name="Közös LAN-szoba", exact=True).click()
        await bob.get_by_text("Alice", exact=True).last.click()
        self.assertEqual(await bob.get_by_text(re.compile(r"Windows: Szia web$")).count(), 0)
        native.send({"type": "room", "id": uuid.uuid4().hex,
                     "name": "Windows", "text": "Háttérben"})
        await bob.get_by_text("Új üzenet a közös szobában.").wait_for()
        await bob.get_by_role("button", name="Alice", exact=True).click()
        await bob.get_by_text("Közös LAN-szoba", exact=True).last.click()
        await bob.get_by_text(re.compile(r"Windows: Háttérben$")).wait_for()
        await server.close()
        await bob.get_by_text("A jelzésközvetítő kapcsolata megszakadt.").wait_for()
        self.assertTrue(await bob.get_by_role("textbox", name="Üzenet").is_disabled())

    async def test_three_peers_keep_private_independent_sessions(self):
        server = TestServer(create_app(ROOT, room_port=0))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        playwright = await async_playwright().start()
        self.addAsyncCleanup(playwright.stop)
        chrome = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if not executable and chrome.is_file():
            executable = str(chrome)
        browser = await playwright.chromium.launch(headless=True, executable_path=executable)
        self.addAsyncCleanup(browser.close)
        alice, bob, charlie = [await browser.new_page() for _ in range(3)]
        for page, name in ((alice, "Alice"), (bob, "Bob"), (charlie, "Charlie")):
            await page.goto(str(server.make_url("/")))
            field = page.get_by_role("textbox", name="Felhasználónév")
            await field.wait_for(timeout=90000)
            await field.click()
            await page.keyboard.type(name)
            await page.get_by_role("button", name="Csatlakozás", exact=True).click()
            await page.get_by_text("Csatlakozva a jelzésközvetítőhöz.").wait_for()

        async def select(page, current, target):
            await page.get_by_role("button", name=current, exact=True).click()
            await page.get_by_text(target, exact=True).last.click()

        async def approve(first, second):
            pattern = re.compile(r"Ellenőrzőkód: [0-9A-F]{4}(?:-[0-9A-F]{4}){3}")
            a, b = first.get_by_text(pattern), second.get_by_text(pattern)
            await a.wait_for(timeout=30000)
            await b.wait_for(timeout=30000)
            self.assertEqual(await a.text_content(), await b.text_content())
            await first.get_by_role("button", name="Kód egyezik, engedélyezem").click()
            await second.get_by_role("button", name="Kód egyezik, engedélyezem").click()
            await first.get_by_text("Mindkét fél jóváhagyta a kapcsolatot.").wait_for()
            await second.get_by_text("Mindkét fél jóváhagyta a kapcsolatot.").wait_for()

        async def send(page, text):
            await focus_input(page, "Üzenet")
            await page.keyboard.type(text)
            await page.get_by_role("button", name="Küldés", exact=True).click()
            await page.get_by_text(re.compile(re.escape(text) + r" \[kézbesítve\]$")).wait_for()

        await select(alice, "Partner", "Bob")
        await alice.get_by_role("button", name="Kapcsolódás", exact=True).click()
        await approve(alice, bob)
        await send(alice, "Csak Bob")
        await bob.get_by_text(re.compile(r"Alice: Csak Bob$")).wait_for()

        await select(charlie, "Partner", "Alice")
        await charlie.get_by_role("button", name="Kapcsolódás", exact=True).click()
        await alice.get_by_text(re.compile(r"Charlie: .*")).first.wait_for()
        await select(alice, "Bob", "Charlie")
        await approve(alice, charlie)
        self.assertEqual(await alice.get_by_text(re.compile(r"Csak Bob")).count(), 0)
        await server.close()
        await alice.get_by_text("A jelzésközvetítő kapcsolata megszakadt.", exact=True).wait_for()
        await send(charlie, "Csak Alice")
        await alice.get_by_text(re.compile(r"Charlie: Csak Alice$")).wait_for()
        self.assertEqual(await bob.get_by_text(re.compile(r"Csak Alice")).count(), 0)
        await select(alice, "Charlie", "Bob")
        await alice.get_by_text(re.compile(r"Te: Csak Bob \[kézbesítve\]$")).wait_for()
        self.assertEqual(await alice.get_by_text(re.compile(r"Csak Alice")).count(), 0)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "from-charlie.bin"
            saved = Path(directory) / "received.bin"
            source.write_bytes(b"background transfer")
            async with charlie.expect_file_chooser() as chooser:
                await charlie.get_by_role("button", name="EasyShare: fájl küldése").click()
            await (await chooser.value).set_files(str(source))
            await alice.get_by_text(re.compile(r"Charlie: EasyShare: .*fájlt küldene")).first.wait_for()
            await select(alice, "Bob", "Charlie")
            await alice.get_by_role("button", name="Fájl elfogadása").click()
            await alice.get_by_role("button", name="Fájl letöltése").wait_for()
            async with alice.expect_download() as downloaded:
                await alice.get_by_role("button", name="Fájl letöltése").click()
            await (await downloaded.value).save_as(saved)
            self.assertEqual(saved.read_bytes(), source.read_bytes())
        await select(alice, "Charlie", "Bob")
        await alice.get_by_role("button", name="Elutasítás / bontás").click()
        await select(alice, "Bob", "Charlie")
        await send(alice, "Másik kapcsolat él")
        await charlie.get_by_text(re.compile(r"Alice: Másik kapcsolat él$")).wait_for()

    async def test_paired_direct_chat_continues_without_signaling(self):
        server = TestServer(create_app(ROOT, room_port=0))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        playwright = await async_playwright().start()
        self.addAsyncCleanup(playwright.stop)
        chrome = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe"
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if not executable and chrome.is_file():
            executable = str(chrome)
        browser = await playwright.chromium.launch(headless=True, executable_path=executable)
        self.addAsyncCleanup(browser.close)
        try:
            alice = await browser.new_page()
            bob = await browser.new_page()
            url = str(server.make_url("/"))

            async def register(page, name):
                await page.goto(url)
                field = page.get_by_role("textbox", name="Felhasználónév")
                await field.wait_for(timeout=90000)
                await field.click()
                await page.keyboard.type(name)
                await page.get_by_role("button", name="Csatlakozás").click()
                await page.get_by_text("Csatlakozva a jelzésközvetítőhöz.").wait_for()

            await register(alice, "Alice")
            await register(bob, "Bob")
            dropdown = alice.get_by_role("button", name="Partner", exact=True)
            await dropdown.click()
            await alice.get_by_text("Bob", exact=True).last.click()
            await alice.get_by_role("button", name="Kapcsolódás").click()

            code_pattern = re.compile(r"Ellenőrzőkód: [0-9A-F]{4}(?:-[0-9A-F]{4}){3}")
            alice_code = alice.get_by_text(code_pattern)
            bob_code = bob.get_by_text(code_pattern)
            await alice_code.wait_for(timeout=30000)
            await bob_code.wait_for(timeout=30000)
            self.assertEqual(await alice_code.text_content(), await bob_code.text_content())
            alice_input = alice.get_by_role("textbox", name="Üzenet")
            bob_input = bob.get_by_role("textbox", name="Üzenet")
            self.assertTrue(await alice_input.is_disabled())
            self.assertTrue(await bob_input.is_disabled())

            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "share.bin"
                saved = Path(directory) / "received.bin"
                contents = bytes(range(256)) * 1200
                source.write_bytes(contents)
                async with alice.expect_file_chooser() as chooser:
                    await alice.get_by_role("button", name="EasyShare: fájl küldése").click()
                await (await chooser.value).set_files(str(source))
                await bob.get_by_role("button", name="Fájl elfogadása").click()
                await bob.get_by_role("button", name="Fájl letöltése").wait_for()
                async with bob.expect_download() as downloaded:
                    await bob.get_by_role("button", name="Fájl letöltése").click()
                await (await downloaded.value).save_as(saved)
                self.assertEqual(saved.read_bytes(), contents)
                self.assertTrue(await alice_input.is_disabled())
                self.assertTrue(await bob_input.is_disabled())

            await alice.get_by_role("button", name="Kód egyezik, engedélyezem").click()
            self.assertTrue(await alice_input.is_disabled())
            self.assertTrue(await bob_input.is_disabled())
            await bob.get_by_role("button", name="Kód egyezik, engedélyezem").click()
            await alice.get_by_text("Mindkét fél jóváhagyta a kapcsolatot.").wait_for()
            await bob.get_by_text("Mindkét fél jóváhagyta a kapcsolatot.").wait_for()

            await server.close()
            await alice.get_by_text("A jelzésközvetítő kapcsolata megszakadt.").wait_for()
            await bob.get_by_text("A jelzésközvetítő kapcsolata megszakadt.").wait_for()
            await focus_input(alice, "Üzenet")
            await alice.keyboard.type("P2P after shutdown")
            await alice.get_by_role("button", name="Küldés", exact=True).click()
            try:
                await bob.get_by_text(re.compile(r"Alice: P2P after shutdown$")).wait_for(timeout=10000)
                await alice.get_by_text(re.compile(r"Te: P2P after shutdown \[kézbesítve\]$")).wait_for(timeout=10000)
                await focus_input(bob, "Üzenet")
                await bob.keyboard.type("Reply after shutdown")
                await bob.get_by_role("button", name="Küldés", exact=True).click()
                await alice.get_by_text(re.compile(r"Bob: Reply after shutdown$")).wait_for(timeout=10000)
                await bob.get_by_text(re.compile(r"Te: Reply after shutdown \[kézbesítve\]$")).wait_for(timeout=10000)
            except PlaywrightTimeoutError:
                print("Alice semantics:", ascii(await alice.locator("flt-semantics").all_text_contents()))
                print("Bob semantics:", ascii(await bob.locator("flt-semantics").all_text_contents()))
                raise
        finally:
            await server.close()


if __name__ == "__main__":
    unittest.main()
