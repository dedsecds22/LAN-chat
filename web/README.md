# LAN Chat webes prototípus

A webes kliens Flet-alapú, a WebRTC adatcsatornát saját Flutter/Flet vezérlő
kezeli. A böngészők és a Flet asztali kliens ugyanahhoz a jelzésközvetítőhöz csatlakoznak, majd
közvetlen, titkosított WebRTC-adatcsatornán cseveg a privát partnerekkel.
A már felépített privát adatcsatorna a közvetítő leállása után is működhet.
A külön közös LAN-szoba üzeneteit viszont a híd továbbítja.

**Felfedezés:** a böngésző nem használhat UDP-broadcastot, ezért a közvetítő
URL-jét ott továbbra is kézzel kell megnyitni. A közvetítő UDP-n hirdeti magát;
a frissített asztali Flet-kliens automatikusan az első elérhető hídhoz
csatlakozik. A privát webes partnerlistában csak az ugyanahhoz a hídhoz
csatlakozott felhasználók láthatók. A hídfelfedezés IPv4-et használ; egy gépen egy híd használhatja a
felfedezési portot. Az eredeti `lan_chat.py` protokoll nem kompatibilis.
Böngészős képernyőmegosztást ez a változat nem tartalmaz. A külön
[kísérleti Android-kliens](../android/README.md) ugyanezt a hidat használja;
Android–böngésző együttműködésen még további eszközös próbák szükségesek.

## Indítás a Windows-kliensből

Indítsd a `lan_chat_flet.py` alkalmazást, válaszd a **Szerver** fület, majd a
**Szerver indítása** gombot. A port alapértelmezésben 8765. A megjelenített
LAN-címet nyisd meg a böngészőben; több cím esetén a megfelelő hálózati
adapter címét válaszd. A szerver a kliens bezárásakor leáll. Ha a webes build
hiányzik, előbb az alábbi buildparancsokat kell lefuttatni. A beépített szerver
az összes IPv4-interfészen hallgat, ezért csak megbízható LAN-on használd.

## Telepítés, build és külön indítás Windowson

Flutter 3.29.x, Python és Git szükséges. A buildhez Windows Fejlesztői mód kell.
A projekt Flet 0.28.3-at használ; a build a kompatibilitás miatt a Dart `web`
csomag 1.1.1-es verzióját rögzíti.

```powershell
python -m pip install -r web\requirements.txt
$env:PATH="$env:USERPROFILE\flutter\3.29.2\bin;$env:PATH"
$env:PYTHONUTF8="1"
Push-Location web\lan_webrtc\examples\lan_webrtc_example
flet build web --no-rich-output
Pop-Location
python web\signaling.py --host 0.0.0.0
```

Az asztali gépen telepítsd a `requirements-flet.txt` függőségeit, majd indítsd
a `lan_chat_flet.py` fájlt. Más Flutter-telepítésnél a PATH-ot a megfelelő `bin` könyvtárra állítsd.
A közvetítő alapértelmezett portja 8765, a `--port` paraméterrel módosítható.
Nyisd meg a gép LAN-IP-címét mindkét böngészőben, például
`http://192.168.1.10:8765/`. Engedélyezni kell a híd TCP-portját, a hídfelfedezés
UDP 1236 és 1237 portjait és a közvetlen WebRTC UDP-forgalmat a tűzfalon.
A közös szobához a hídon és a Windows-klienseken az UDP 1238 broadcastot is
engedélyezni kell.
Önálló parancssori indításnál alapértelmezésben a híd csak localhoston hallgat;
más gépekhez a fenti `--host 0.0.0.0` szükséges. A beépített szerver viszont
eleve minden IPv4-interfészen hallgat. A jelenlegi Flet web build Pyodide-ot CDN-ről tölt
le, ezért az első betöltéshez internetkapcsolat is szükséges.

Ha a böngésző `.local` ICE-címe nem oldható fel, az asztali kliens a
böngészőtől érkező ellenőrző csomagokra vár; az adatcsatorna megnyitásáig a
kódjóváhagyó gomb inaktív marad. Ha 30 másodperc után sem sikerül kapcsolódni,
ellenőrizd a közvetlen UDP-forgalmat, a tűzfalat és a hálózati kliensizolációt.
Az mDNS-feloldási naplóüzenet önmagában nem feltétlenül jelent hibát.

Adj meg nevet mindkét oldalon. Az egyik oldalon válaszd ki a partnert és
kattints a **Kapcsolódás** gombra; az asztali oldalon a WebRTC-vel jelölt
partnert kiválasztva a **Kapcsolódás / EasyShare** gombot használd. A megjelenő kódot külön, megbízható csatornán
hasonlítsátok össze, és csak egyezés esetén hagyjátok jóvá mindkét oldalon.
Az üzenetküldés mindkét jóváhagyás után engedélyezett. A kézbesítési
visszajelzés a partner alkalmazásának visszaigazolása, nem olvasási igazolás.
Több partnerrel egyidejűleg is kapcsolatban maradhatsz: válts a partnerlistában
és építsd fel külön a következő kapcsolatot. A beszélgetések és piszkozatok
partnerenként külön vannak, az üzenet csak a kiválasztott partnerhez megy.
Az új kapcsolat ellenőrzőkódját külön kell összehasonlítani és jóváhagyni;
egy partner bontása nem szakítja meg a többi kapcsolatot. A másik partnertől
érkező üzenetet vagy kérést a kapcsolatpanel jelzi. Az EasyShare és a
Windows-műveletek mindig a kiválasztott partnerhez tartoznak.

## Közös LAN-szoba

Csatlakozás után a partnerlistában válaszd a **Közös LAN-szoba** elemet.
A szobában a frissített Windows-kliensek és a hídhoz csatlakozó böngészők
külön kapcsolat és kód nélkül együtt írhatnak. Másik híd böngészői is elérhetők,
ha a hidak ugyanazokat az UDP-broadcastokat fogadják. A híd leállásakor a
böngészős szoba nem működik, de a Windows-kliensek egymással tovább írhatnak.
A szoba csak szöveges üzenetekhez való; a privát beszélgetések és engedélyek
változatlanok.

**A közös szoba nem titkosított és nem hitelesített**, a nevek hamisíthatók;
csak megbízható LAN-on, nem érzékeny tartalommal használd. Az UDP-broadcast
nem garantálja a kézbesítést, és nem feltétlenül jut át tűzfalon, kliensizoláción
vagy alhálózatok között. Az előzmények nem tárolódnak, és csatlakozás előtti
üzeneteket nem kapnak meg az új résztvevők. Frissítsd és indítsd újra a hidat
és a Windows-klienseket, majd frissítsd a böngészőoldalakat.

A kapcsolat, a beszélgetés és a megosztás külön panelen jelenik meg; telefonon
a panelek görgethetők, az üzenetmező alul marad. A Windows vezérlési és
képernyőkép-műveletei a **Windows-műveletek** alatt nyithatók meg.

Az **EasyShare: fájl küldése** a felépült kapcsolatban kódjóváhagyás nélkül is
használható. A fogadó minden fájlt külön fogad el, majd böngészőben a **Fájl
letöltése** gombbal ment. Böngészőből frissített Windows-kliensre legfeljebb
10 GiB küldhető; böngészős fogadásnál a korlát 100 MiB, mert a fogadás
ideiglenesen memóriát használ. Nagy fájlhoz elegendő lemezterület és stabil
kapcsolat szükséges; megszakítás után az átvitel nem folytatható. A partner neve nem
hitelesített, ezért kizárólag várt fájlt fogadj el megbízható hálózaton.
Részletek: [asztali útmutató](../README-FLET.md).

Frissített Windows-partnernél a webes kliens **Vezérlés kérése** gombja külön
billentyűvezérlési engedélyt kér. A fogadó engedélyezheti vagy elutasíthatja,
és később bármikor visszavonhatja. Engedélyezés után 1–5 billentyűből álló
kombinációt vagy egy előre megadott shortcutot lehet küldeni. A híd
újraindítása és a weboldal frissítése szükséges az új felülethez. Részletek:
[README-FLET.md](../README-FLET.md).

A többpartneres működéshez indítsd újra a frissített Windows-klienseket és a
jelzésközvetítőt, majd frissítsd a weboldalt minden böngészőben. A régebbi
kliensek továbbra is csak egy WebRTC-partnert kezelnek egyszerre.

A böngésző külön engedélyt kérhet a Windows-partner teljes asztalának
képernyőképeihez. A fogadó minden monitort érintő, ismételhető kérést
engedélyez, és azt bármikor visszavonhatja. A megkapott képek nem kerülnek
automatikusan mentésre; az előnézet törölhető, de a már átadott képek nem
vonhatók vissza. A böngésző a saját képernyőjét nem osztja meg. A képeken
érzékeny adatok lehetnek; a HTTP-s prototípusban ezek védelme nem garantált.

## Biztonság

Ez **HTTP-s, nem hitelesített prototípus**, kizárólag megbízható LAN-on,
tesztadatokkal használható. A WebRTC adatcsatorna titkosított, de a HTTP-n
letöltött alkalmazáskódot és a jelzésközvetítést hálózati támadó módosíthatja;
így a kód összehasonlítása sem nyújt megbízható védelmet. Érzékeny adatokhoz
hitelesített HTTPS és biztonságos telepítés szükséges. A billentyűvezérlés
programokat és parancsokat is elindíthat a fogadó gépen; csak megbízható félnek
és hálózaton engedélyezd.

## Tesztek

```powershell
python -m unittest discover -s web\tests -v
python -m pip install -r web\requirements-test.txt
python web\browser_test.py -v
python -m web.desktop_browser_test -v
# Opcionális, lassú 100 MiB feletti böngésző–Windows átvitel:
$env:EASYSHARE_LARGE_TEST="1"
python -m web.desktop_browser_test -v
Remove-Item Env:EASYSHARE_LARGE_TEST
```

A böngészőtesztek lefordított web buildet és Chrome-ot igényelnek; a natív
integrációs teszthez az asztali függőségek is szükségesek. Az automatikus
Chrome-keresés Windowson működik. Másutt a `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`
környezeti változóval megadható a Chromium elérési útja, vagy telepíthető a
Playwright saját böngészője.
