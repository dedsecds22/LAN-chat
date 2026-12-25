# LAN Chat – Flet asztali prototípus

Ez a külön indítható asztali prototípus **nem helyettesíti** a meglévő
`lan_chat.py` programot. Az új protokoll nem kompatibilis a régi klienssel.

## Indítás Windowson

```powershell
python -m pip install -r requirements-flet.txt
python lan_chat_flet.py
```

Két gépen indítsd el az alkalmazást ugyanazon a LAN-on. A tűzfalnak engednie
kell az UDP 1235 és 1238, valamint a TCP 1234 portokat. Az alkalmazás folyamatosan figyeli a
bejelentkezéseket, öt másodpercenként broadcast csomagot küld, és a fogadott
bejelentésre közvetlen UDP-választ küld. Így akkor is kölcsönösen felfedezhetik
egymást a frissített kliensek, ha a broadcast csak az egyik irányba jut el,
feltéve hogy a közvetlen UDP-válasz is átjut. Mindkét gépen érdemes frissíteni
a klienst. Egy partner kb. 16 másodperc után tűnik el, ha nem
érkezik újabb csomag. Egyes Wi-Fi-hálózatok blokkolják a kliensek közötti
kommunikációt vagy a broadcastot.

Az ablakban külön helyen található a kapcsolat, a beszélgetés és a megosztás.
Keskeny ablaknál a panelek egymás alá kerülnek és görgethetők.

## Beépített webes szerver

A **Szerver** fülön a chatbe való belépés nélkül is elindítható és
leállítható a webes felületet kiszolgáló jelzésközvetítő. Alapértelmezett
TCP-portja 8765, indítás előtt módosítható. A megjelenített LAN-címek közül
a hálózatnak megfelelőt nyisd meg a böngészős eszközön; több hálózati
adapter esetén több cím is megjelenhet. A szerver az összes IPv4-interfészen
hallgat. A kliens bezárásakor leáll; leállítása megszakítja a böngészők
közös szobáját és az új kapcsolatok jelzését, de a már felépült közvetlen
WebRTC-kapcsolatok fennmaradhatnak.

A webes buildnek rendelkezésre kell állnia; ha hiányzik, készítsd el a
[webes build leírása](web/README.md) szerint. Engedélyezd a választott
TCP-portot, valamint az UDP 1236–1238 portokat és a közvetlen WebRTC-forgalmat.
Másik futó híd ugyanazon a gépen portütközést okozhat. Az automatikus
hídfelfedezés továbbra is az első elérhető hídhoz csatlakozik.
**HTTP és hitelesítés nélkül** csak megbízható LAN-on, nem érzékeny
adatokhoz használd.

Válassz partnert, majd az Enter vagy a Ctrl+Enter billentyűvel küldj üzenetet.
A „kézbesítve” azt jelenti, hogy a partner alkalmazása fogadta az üzenetet és
visszaigazolta; nem jelenti azt, hogy a felhasználó elolvasta.

Több partnerrel is fenntarthatsz kapcsolatot. A partnerlistában váltva külön
beszélgetést és piszkozatot látsz; a privát küldés csak a kiválasztott
partnernek szól. A nem kiválasztott partnertől érkező
üzenetekről és kérésekről az állapotszöveg tájékoztat.

## Közös LAN-szoba

A csatlakozás után válaszd a **Közös LAN-szoba** elemet a partnerlistában.
Ebben a külön beszélgetésben minden futó, frissített Windows-kliens és a
webes hídhoz csatlakozó böngésző írhat; nem kell személyenként kapcsolódni
vagy kódot jóváhagyni. A privát üzenetek, piszkozatok és jogosultságok
elkülönülnek. Csak az alkalmazáshoz csatlakozott kliensek vesznek részt,
nem automatikusan a hálózat minden eszköze.

Windows között a szoba webes híd nélkül is működik UDP 1238 broadcaston.
A böngészőkhöz futó webes híd szükséges, amely az üzeneteket a LAN és a
webes kliensek között továbbítja. A szoba nem titkosított és nem hitelesített:
bárki olvashatja, küldhet üzenetet és nevet hamisíthat az elérhető hálózaton.
Csak megbízható LAN-on, nem érzékeny adatokkal használd. A broadcast nem
garantálja a kézbesítést; tűzfal, Wi-Fi-kliensizoláció vagy eltérő alhálózat
akadályozhatja. Az „elküldve” nem kézbesítési visszaigazolás. Az előzmény
csak az aktuális futás alatt, az érkezéstől kezdve látható; nincs visszajátszás.

## Webes partner

Indítsd el a beépített szervert vagy a [külön webes hidat](web/README.md),
és a böngészőben nyisd meg a címét.
Az asztali kliens az első felfedezett hídhoz automatikusan csatlakozik; több híd
esetén nincs kézi választó, ezért a kívánt híd legyen elérhető elsőként.
Engedélyezd a híd TCP-portját, az UDP 1236 és 1237 hídfelfedezési portokat és
a WebRTC UDP-forgalmat. A böngészős partner a listában „WebRTC” jelölést kap.
Válaszd ki, majd kattints a **Kapcsolódás / EasyShare** gombra. A megjelenő kódot külön
csatornán hasonlítsátok össze, és mindkét oldalon hagyjátok jóvá. Csak ezután
lehet üzenetet küldeni. A már felépült közvetlen kapcsolat a híd leállítása
után is működik, de új partnerek kereséséhez és új kapcsolat építéséhez híd kell.
Másik partnerhez válts a listában, és építs fel külön kapcsolatot; az
ellenőrzőkódot és az engedélyeket partnerenként kell jóváhagyni. Egy kapcsolat
bontása nem bontja a többit. Az EasyShare és a Windows-műveletek mindig a
kiválasztott kapcsolatra vonatkoznak.

## Windows billentyűvezérlés

Frissítsd és indítsd újra a Windows-klienseket a fenti telepítési paranccsal.
Windows–Windows esetén a felfedezett asztali partnert kiválasztva a
**Kapcsolódás / EasyShare** közvetlenül épül fel, webes híd nélkül. Webes
küldőhöz a frissített híd és webes build is szükséges. A partnerlistában egy
Windows-gép asztali és WebRTC partnerként is megjelenhet.

1. Az ellenőrzőkódot külön csatornán hasonlítsátok össze, és mindkét oldalon
   hagyjátok jóvá a kapcsolatot.
2. A küldő válassza a **Vezérlés kérése** gombot. A Windows-fogadó külön
   **Vezérlés engedélyezése** gombbal dönthet; ez billentyűk küldését engedi,
   amellyel programok és parancsok is indíthatók.
3. Küldhető például `ctrl c`, vagy választható egy előre megadott shortcut.
   Egy művelet 1–5, szóközzel vagy `+` jellel elválasztott billentyű;
   külön műveletek között legalább 0,2 másodperc szükséges. A fogadó aktív
   ablaka kapja a billentyűket.
4. A fogadó a **Vezérlés visszavonása** gombbal bármikor letilthatja az újabb
   kéréseket. Az engedély a kapcsolat bontásakor megszűnik, nem tartós.

A visszaigazolás a billentyűküldő hívás sikerét jelzi, nem garantálja, hogy a
Windows vagy a célalkalmazás feldolgozta azt. A biztonságos asztal, a
magasabb jogosultságú ablakok és egyes rendszerbillentyűk korlátozottak lehetnek.
Tesztelj először üres, nem érzékeny ablakban. A hagyományos asztali chat a
biztonságos kapcsolat mellett is a régi, nem titkosított TCP-csatornát használja.

## Windows képernyőképek

Frissített asztali vagy webes kliensből, a biztonságos kapcsolat jóváhagyása
után kérhető külön **Képernyőkép-engedély** egy Windows-partnertől. A fogadó
engedélyezheti vagy elutasíthatja; ez a billentyűvezérléstől független engedély.
Engedélyezés után a **Képernyőkép kérése** mindig új felvételt kér a teljes
Windows-asztalról, az összes monitorral együtt. A fogadó a megosztás tényét
folyamatosan látja, és a **Képernyőkép-engedély visszavonása** gombbal
megszüntetheti; a kapcsolat bontásakor az engedély automatikusan megszűnik.

A képen jelszavak, üzenetek és egyéb személyes adatok is láthatók lehetnek;
csak megbízható partnernek engedélyezd. A visszavonás leállítja az újabb
képrészletek küldésre előkészítését, de a már pufferelt vagy továbbított
adatokat és megkapott képeket nem tudja visszahívni. A kép nem kerül
automatikusan fájlba; az előnézet a
**Képernyőkép törlése** gombbal távolítható el. A JPEG-átvitel korlátja
8 MiB és 40 millió pixel. A böngésző csak Windows-képet kérhet, saját
képernyőjét nem osztja meg. A tesztek mesterséges képet használnak.

## EasyShare fájlküldés

Válaszd ki a partnert és építsd fel a kapcsolatot. Az **EasyShare: fájl
küldése** gombhoz nem kell összehasonlítani vagy jóváhagyni az ellenőrzőkódot.
A fogadó minden egyes fájlt külön fogad el vagy utasít el; Windowson a mentés
helyét is kiválasztja. Létező fájl nem írható felül. Megszakításkor a részleges
fájl törlődik. A böngészőben a fogadott fájl a **Fájl letöltése** gombbal
menthető; a felhasználó által elindított letöltés végső sikerét a program nem
ellenőrzi.

Windowsra Windowsról vagy böngészőből legfeljebb 10 GiB-os fájl küldhető.
Böngészős fogadásnál a korlát 100 MiB: a böngésző a fogadott fájlt ideiglenesen
memóriában tartja, ezért a ténylegesen elérhető méret eszközfüggő lehet.
Mindkét oldalt frissíteni kell; nagy fájlokhoz elegendő szabad lemezterület és
stabil kapcsolat szükséges, megszakítás után az átvitel nem folytatható.
Egyszerre egy fájl küldhető kapcsolatonként.
A billentyűvezérlés és a képernyőkép továbbra is külön engedélyhez és a
kölcsönös kódjóváhagyáshoz kötött.

**Az EasyShare nem hitelesíti a partnert**: a név hamisítható, és a HTTP-n
letöltött webes alkalmazás is módosítható. Csak megbízható LAN-on használd,
és csak várt fájlokat fogadj el; az elfogadás nem ellenőrzi a fájl biztonságát.

## Biztonság és tervezett folytatás

Az eredeti új asztali TCP-chat **nem titkosítja a forgalmat és nem hitelesíti a partnereket**:
a felhasználónév és a visszaigazolás is hamisítható. Csak megbízható LAN-on,
nem érzékeny üzenetekhez használd. A WebRTC titkosított, de a HTTP-s webes
prototípus és a jelzésközvetítés nem hitelesített: ezt is csak megbízható LAN-on,
tesztadatokkal használd. A billentyűvezérlés teljes hatással lehet az aktív
Windows-munkamenetre; kizárólag megbízható félnek engedélyezd, és az
ellenőrzőkódot ténylegesen ellenőrizd. HTTP-n a letöltött webes kód is
módosítható, ezért az engedélyezés megbízhatatlan hálózaton nem biztonságos.
### Gyors Windows–Windows fájl- és mappaküldés

Válaszd ki a felderített Windows-partnert, majd a **Gyors fájlküldés** vagy
**Mappa küldése** gombot. Mindkét kliensnek támogatnia kell ezt a funkciót.
A fogadó külön elfogadja a kérést, és célmappát választ; a fájl vagy a teljes
mappa ott jön létre. Meglévő fájlok és mappák nem íródnak felül. Átviteli
hiba után részleges fájlok maradhatnak, folytatás nincs. Egy fájl legfeljebb
10 GiB, egy mappa összesen legfeljebb 1 TiB és 100 000 bejegyzés lehet;
szimbolikus link és junction nem küldhető.

A közvetlen TCP 1234-es átvitel **nem titkosított és nem hitelesített**, és
nem kér ellenőrzőkódot; csak megbízható hálózaton használd. A korábbi WebRTC
EasyShare továbbra is rendelkezésre áll más platformokhoz.

Nincs közvetlen parancssori interfész. A külön [Android-kliens](android/README.md)
kísérleti állapotú; részletek és tesztelési korlátok a saját leírásában.

A további fejlesztésekhez szükséges a hitelesítés és a teljes kommunikáció
biztonságossá tétele.
A böngészős WebRTC-prototípus részletes leírása: [web/README.md](web/README.md).
A rendszerengedélyek és a felhasználói hozzájárulás önmagukban nem garantálják,
hogy egy biztonsági termék nem jelöli meg az alkalmazást.

## Tesztek

```powershell
python -m unittest discover -s tests -v
```
