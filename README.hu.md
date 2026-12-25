# LAN Chat

[English](README.md)

A LAN Chat helyi hálózatos csevegő Windows-klienssel, böngészős felülettel és
kísérleti natív Android-változattal. A program felülete jelenleg magyar nyelvű.

> **Csak megbízható LAN-on, nem érzékeny adatokkal használd.** A Windows
> TCP-chat és a közös szoba nem titkosított és nem hitelesített. A HTTP-s híd
> és webalkalmazás sem hitelesített; hálózati támadó módosíthatja a webes
> klienst vagy a jelzést. A WebRTC adatcsatorna titkosított, de ettől az egész
> rendszer nem válik biztonságossá.

## Funkciók

- IPv4 UDP-broadcastos felderítés, többpartneres privát beszélgetések és külön
  közös LAN-szoba.
- A böngészős és Android-partnerek a híd segítségével közvetlen WebRTC
  adatcsatornát építenek. A böngészőben a híd URL-jét meg kell nyitni;
  Androidon automatikus keresés és kézi címmegadás is van.
- Az EasyShare-fájlokat a fogadó egyesével hagyja jóvá. A küldéshez **nem**
  kell a kódot jóváhagyni, és a küldő nincs hitelesítve. Fogadási korlát:
  Windows és Android 10 GiB, böngésző 100 MiB. Az Android a rendszer
  dokumentumválasztójával, folyamatosan olvas és ír, nem tárolja a teljes
  fájlt a memóriában. Megszakított átvitel nem folytatható, Androidon
  részleges dokumentum maradhat; meglévő dokumentum kiválasztása esetén a
  rendszer jóváhagyása után az felülíródhat.
- A frissített Windows-kliensek fájlokat és teljes mappákat közvetlen TCP-n,
  WebRTC-kapcsolat nélkül is küldhetnek. Ez a gyors átvitel **nem titkosított
  és nem hitelesített**, ezért csak megbízható LAN-on használd. A fogadó minden
  ajánlatot jóváhagy és célmappát választ. Egy fájl legfeljebb 10 GiB lehet,
  egy mappában összesen legfeljebb 100 000 bejegyzés és 1 TiB küldhető. Az
  üres mappák megmaradnak; szimbolikus link és junction nem küldhető. Meglévő
  fájlt vagy mappát nem ír felül. Hiba esetén részleges fájlok maradhatnak;
  az átvitel nem folytatható.
- Windows-billentyűk és képernyőképek kizárólag ellenőrzött kapcsolatban,
  a fogadó Windows-felhasználó külön engedélyével kérhetők. Az Android- és
  böngészős kliens saját képernyője és billentyűzete nem vezérelhető távolról.

## Letöltés

A [GitHub Releases](https://github.com/dedsecds22/LAN-chat/releases) tartalmazza
a Windows x64 ZIP-et, az Android ARM64 APK-t és a böngészős buildet. A Windows
ZIP-et csomagold ki, és a mappában indítsd a `LANChat.exe` fájlt; a többi fájl
is szükséges. Az EXE nincs kódaláírással ellátva. Az APK debug kulccsal
aláírt, tesztelésre való, nem végleges terjesztési csomag. A rendszer vagy egy
biztonsági termék figyelmeztetést jeleníthet meg.

A böngészős ZIP statikus fájlokat tartalmaz, jelzésközvetítőt nem; a Windows
ZIP ezeket eleve tartalmazza. Forrásból indított hídhoz a ZIP kicsomagolása és
a `web\requirements.txt` telepítése után használd a
`python web\signaling.py --host 0.0.0.0 --static-dir <kicsomagolt-mappa>`
parancsot.

Az Android-klienst Windows-partnerrel Samsung SM-T500 / Android 12 és
SM-A256B / Android 16 eszközökön teszteltük. Az utóbbin 50 MiB feletti
fájlok átvitele mindkét irányban sikerült; a teljes 10 GiB-os átvitel még
nincs tesztelve. Az Android–böngésző kapcsolat, a több egyidejű Android-partner
és más készülékek még további ellenőrzést igényelnek.

## Gyors kezdés

1. Csatlakoztasd az eszközöket ugyanahhoz a megbízható IPv4 LAN-hoz.
   Engedélyezd az alkalmazást a tűzfalon; szükség esetén kapcsold ki a Wi-Fi
   kliensizolációt.
2. Indítsd a Windows-klienst, majd böngészős vagy Android-kapcsolathoz a
   **Szerver** fülön indítsd a hidat. Az alapértelmezett port 8765.
3. A megjelenített LAN-címet nyisd meg a böngészőben; Androidon add meg a
   nevedet és indítsd a keresést, vagy add meg kézzel a híd címét és portját.
4. WebRTC privát chathez és Windows-műveletekhez a megjelenő kódot külön,
   megbízható csatornán hasonlítsátok össze, és mindkét oldalon hagyjátok jóvá.
   A fájlajánlatot kód nélkül is külön el kell fogadni. A közös szobához nem
   kell partnerenként jóváhagyni a kapcsolatot.
5. Két frissített Windows-kliens között válaszd ki a felderített partnert,
   majd a **Gyors fájlküldés** vagy **Mappa küldése** gombot. A fogadó
   elfogadja az ajánlatot és célmappát választ. A művelet a TCP 1234 portot
   használja, híd és ellenőrzőkód nélkül. Régebbi Windows-klienssel ez nem
   működik; mindkét oldalt frissíteni kell.

A Windows-kliensek UDP 1235-ön találják meg egymást, a hagyományos chat TCP
1234-et használ. A közös szoba UDP 1238-on működik. A hídfelderítés UDP
1236/1237 portot, a híd alapértelmezésben TCP 8765-öt használ; a WebRTC
dinamikusan választott portokon közvetlen UDP-forgalmat igényel. A böngészős
build az első indításkor CDN-ről tölti a Pyodide-ot, ezért ekkor
internetkapcsolat is szükséges. A régi `lan_chat.py` protokoll nem kompatibilis
a Flet-klienssel.

## Indítás és build forrásból

A jelenlegi build Windowson, Python 3.14, Flutter 3.29.2 és Flet 0.28.3
használatával készült. Függőségek telepítése és asztali indítás:

```powershell
python -m pip install -r requirements-flet.txt
python lan_chat_flet.py
```

A generált böngészős fájlok nincsenek a forrásban. A beépített híd vagy a
Windows EXE buildje előtt készítsd el őket; a Flutter elérési útját igazítsd a
saját telepítésedhez:

```powershell
python -m pip install -r web\requirements.txt
$env:PATH="$env:USERPROFILE\flutter\3.29.2\bin;$env:PATH"
$env:PYTHONUTF8="1"
Push-Location web\lan_webrtc\examples\lan_webrtc_example
flet build web --no-rich-output
Pop-Location
```

A Windows-csomaghoz telepítsd a PyInstallert, majd:

```powershell
python -m pip install pyinstaller
.\build_windows.ps1
```

Az eredmény a `dist\LANChat` mappa; tartalmazza a webes klienst is. A külön
híd és a böngészős build részletei: [web/README.md](web/README.md). Az Android
buildhez, engedélyekhez és korlátokhoz: [android/README.md](android/README.md).

## Tesztek

```powershell
python -m unittest discover -s tests -v
python -m unittest discover -s web\tests -v
Push-Location android\src\flutter\lan_android
flutter analyze
flutter test
Pop-Location
```

A böngészős integrációs tesztek leírása és függőségei:
[web/README.md](web/README.md).
