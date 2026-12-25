# LAN Chat

[Magyar](README.hu.md)

LAN Chat is a local-network chat application with a Windows desktop client,
a browser client and an experimental native Android client. The application
interfaces are currently in Hungarian.

> **Use only on a trusted LAN, with non-sensitive data.** The Windows TCP chat
> and shared room are neither encrypted nor authenticated. The HTTP signaling
> bridge and web application are not authenticated; an attacker on the network
> can modify the web client or signaling. WebRTC data channels are encrypted,
> but this does not make the entire system secure.

## Features

- IPv4 UDP broadcast discovery; private conversations with multiple peers and a
  separate shared LAN room.
- Browser and Android peers use direct WebRTC data channels after discovery
  through the bridge. The browser requires the bridge URL; Android also supports
  automatic bridge discovery and a manual address.
- EasyShare transfers files after the recipient accepts each offer. It does
  **not** require verification-code approval and does not authenticate the
  sender. Receive limits: Windows and Android 10 GiB, browser 100 MiB.
  Android streams files using the system document picker without loading the
  whole file into memory. Transfers cannot be resumed. A failed Android
  download can leave a partial document; selecting an existing document may
  overwrite it after the system's confirmation.
- Updated Windows clients can also send files and complete folders directly
  over TCP without a WebRTC connection. This faster transfer is **unencrypted
  and unauthenticated**: use it only on a trusted LAN. The receiver approves
  each offer and chooses a destination folder. Individual files are limited to
  10 GiB; a folder may contain up to 100,000 entries and 1 TiB in total.
  Empty folders are preserved; symbolic links and junctions are rejected.
  Existing files or folders are never overwritten. On failure, partial files
  may remain in the destination and transfers cannot be resumed.
- Windows keyboard shortcuts and screenshots require a verified connection and
  separate permission from the receiving Windows user. Android and browser
  clients cannot expose their own screen or keyboard for remote control.

## Downloads

See [GitHub Releases](https://github.com/dedsecds22/LAN-chat/releases) for the
Windows x64 ZIP, Android ARM64 APK and browser build. Extract the Windows ZIP
and run `LANChat.exe` inside the extracted folder; keep its accompanying files.
The executable is unsigned. The Android APK is signed with a debug key and is
for testing, not production distribution. A platform or security product may
warn about these packages.

The browser ZIP contains static files, not a signaling server. The Windows ZIP
already includes them. To use the browser ZIP with a source checkout, extract it
and run `python web\signaling.py --host 0.0.0.0 --static-dir <extracted-folder>`
after installing `web\requirements.txt`.

The Android client has been tested with Windows on Samsung SM-T500 / Android 12
and SM-A256B / Android 16. Files over 50 MiB were transferred in both
directions on the latter; a full 10 GiB transfer has not yet been tested.
Android–browser interoperability, simultaneous Android peer sessions and other
devices still need additional testing.

## Quick start

1. Connect the devices to the same trusted IPv4 LAN. Allow the application
   through the firewall and disable Wi-Fi client isolation if needed.
2. Open the Windows app. To connect browser or Android clients, open the
   **Szerver** tab and start the bridge. The default port is 8765.
3. Open the displayed LAN URL in the browser, or enter a name in the Android
   app and start discovery. Android can also enter the bridge address and port.
4. For WebRTC private chat and Windows operations, compare the displayed
   verification codes over a separate trusted channel and approve on both
   devices. File offers require separate recipient acceptance even without a
   verification code. The shared room does not require peer approval.
5. To send a file or folder quickly between updated Windows clients, select the
   discovered Windows peer, then use **Gyors fájlküldés** or **Mappa küldése**.
   The receiver accepts the offer and selects a destination folder. This uses
   TCP 1234 and does not require the signaling bridge or verification code.
   Older Windows clients do not support this transfer; update both ends.

Windows clients discover each other using UDP 1235 and exchange traditional
chat over TCP 1234. The room uses UDP 1238. Bridge discovery uses UDP
1236/1237; the bridge uses TCP 8765 by default, and WebRTC needs direct UDP
traffic on dynamically selected ports. The browser build loads Pyodide from a
CDN on first load, so initial browser startup also requires internet access.
The legacy `lan_chat.py` protocol is not compatible with the Flet client.

## Run and build from source

The current build was made on Windows with Python 3.14, Flutter 3.29.2 and
Flet 0.28.3. Install Python dependencies and start the desktop client:

```powershell
python -m pip install -r requirements-flet.txt
python lan_chat_flet.py
```

The source checkout does not include generated browser files. Build them before
starting the embedded bridge or building the Windows executable. Adjust the
Flutter path for your installation:

```powershell
python -m pip install -r web\requirements.txt
$env:PATH="$env:USERPROFILE\flutter\3.29.2\bin;$env:PATH"
$env:PYTHONUTF8="1"
Push-Location web\lan_webrtc\examples\lan_webrtc_example
flet build web --no-rich-output
Pop-Location
```

For the Windows bundle, install PyInstaller and run:

```powershell
python -m pip install pyinstaller
.\build_windows.ps1
```

The output is `dist\LANChat`; the built web client is included. See
[web/README.md](web/README.md) for standalone bridge and browser instructions,
and [android/README.md](android/README.md) for Android build requirements,
permissions and limitations.

## Tests

```powershell
python -m unittest discover -s tests -v
python -m unittest discover -s web\tests -v
Push-Location android\src\flutter\lan_android
flutter analyze
flutter test
Pop-Location
```

Additional browser integration tests and their dependencies are documented in
[web/README.md](web/README.md).
