# LAN Chat Android – kísérleti natív kliens

Az alkalmazás Flet-alapú, natív Flutter WebRTC adatcsatornát használ. A
Windows-kliens Szerver fülén indított vagy külön futtatott webes hídhoz
csatlakozik: automatikus UDP-felfedezéssel vagy a híd címének és portjának
kézi megadásával. A privát chathez a két eszközön össze kell hasonlítani és
jóvá kell hagyni az ellenőrzőkódot; több partnerrel külön kapcsolat tartható.
A közös szoba a hídon keresztül érhető el.

Az EasyShare a kapcsolat kódjának jóváhagyása nélkül is felajánlható, de
a fogadónak minden fájlt külön el kell fogadnia és ki kell választania a
mentés helyét. Az Android-küldés és -fogadás korlátja egyaránt 10 GiB.
A rendszer dokumentumválasztója által biztosított adatfolyamot használja, a
teljes fájlt nem tölti memóriába és az alkalmazás nem másolja azt előzetesen
gyorsítótárba. A fájlszolgáltató saját korlátozásokat alkalmazhat; a fogadási
célhelyen elegendő szabad hely szükséges. A küldő fájlszolgáltatónak a fájl
méretét is meg kell adnia. Meglévő dokumentum kiválasztása a
rendszer jóváhagyása után felülírhatja azt; megszakításkor részleges dokumentum
maradhat. Az átvitel nem folytatható; nagy fájlnál tartsd az alkalmazást
előtérben és a hálózatot aktívan. A WebRTC-alapú átvitel sebessége a hálózattól
és a fájlszolgáltatótól függ. A Windows-partnertől külön engedéllyel billentyűküldés és
képernyőkép kérhető; az Android eszköz nem fogad ilyen hozzáférést.

Csak megbízható LAN-on használd: a híd HTTP/WebSocket kapcsolata és a közös
szoba nem titkosított és nem hitelesített. Az Android alkalmazás a helyi,
HTTP-s híd miatt engedélyezi a cleartext hálózati forgalmat. A privát
adatcsatorna WebRTC titkosítást használ, de a partner hitelességét csak a
független csatornán összehasonlított kód ellenőrzése védi.

**Állapot:** kísérleti változat. Samsung SM-T500 / Android 12 eszközön
ellenőrizve: LAN-hídfelfedezés, Windows-partnerrel kétirányú privát chat,
kétirányú EasyShare és a Windows-műveletek protokollja szimulált billentyűvel
és képernyőképpel, továbbá a közös szoba kétirányú üzenetei LAN-on.
Az új, nagy fájlokat folyamatosan kezelő változatban Samsung SM-A256B /
Android 16 eszközön 50 MiB feletti fájlok átvitele
mindkét irányban sikerült a Windows-klienssel. A teljes 10 GiB-os átvitel
még nincs ellenőrizve. Hálózati hiba után a hídkereső újranyitja a lezárt
UDP-foglalatot és újrapróbálkozik; a kapcsolat helyreállása a hálózattól függ.
Más készülékeken, a böngészős partnerrel és több egyidejű
privát kapcsolattal még további próbák szükségesek. Az UDP-felfedezést egyes
Wi-Fi-hálózatok blokkolhatják; ilyenkor használd a kézi címet. Az alkalmazás
jelenlegi cél-SDK-ja mellett az Android INTERNET és ACCESS_NETWORK_STATE
normál engedélye szükséges. A
függőségek a csomaghoz Bluetooth (Android 11-ig) és hangbeállítás-módosítás
normál engedélyt is hozzáadnak, bár ez a kliens nem használ hangot vagy
Bluetoothot; ezek nem futásidőben kért veszélyes engedélyek. Android 17-re
és 37-es cél-SDK-ra váltáskor a
helyi hálózati futásidejű engedélyt külön meg kell valósítani.

Ellenőrzés Flutter 3.29.2-vel:

```powershell
$env:PATH="$env:USERPROFILE\flutter\3.29.2\bin;$env:PATH"
Push-Location android\src\flutter\lan_android
flutter analyze
flutter test
Pop-Location
```

ARM64 APK build, megfelelően telepített JDK-val és Android SDK-val:

```powershell
flet build apk android\examples\lan_android_example --arch arm64-v8a --android-permissions android.permission.INTERNET=True
```

A saját aláírókulcs nélkül készített Flet-build debug kulccsal aláírt,
kizárólag tesztelésre való APK; nem kiadásra szánt csomag.
