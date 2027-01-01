# BASSWIESN 6.0.0 · 🇭🇺 Magyar

[🌐 Mind a 28 nyelv](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Mentsd el kedvenc rádióadódat a konyhai rádió **1-es** gombjára. Holnap reggel elég megnyomnod az egyest. A telefonodat akár a hálószobában is hagyhatod.

A BASSWIESN segítségével a telefonodról, táblagépedről vagy számítógépedről vezérelheted a Bose SoundTouch rádióidat. Elég megnyitnod a böngészőt, a telefonodra nem kell alkalmazást telepítened. A BASSWIESN a Bose vállalattól független projekt.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Példa három helyiség áttekintésére"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Telefonos távirányító hat mentett rádióállomással"></a>
</p>

## Mire használhatod?

- **Easy:** Válassz szobát, állítsd be a hangerőt, és indíts el egy állomást. Te döntöd el, melyik adó szólaljon meg a rádió hat programgombjának egyikét megnyomva.
- **Multiroom:** Fogd össze egy csoportba a konyha és a nappali rádióját, hogy mindkét helyen ugyanazt a műsort hallgasd. Utána mindkét rádión ellenőrizd a hangerőt.
- **Kijelző:** A megfelelő modelleken kiválaszthatod, hogy mi jelenjen meg a kijelzőn. Például az idő vagy a dal címe és előadója, ha az állomás ezeket az adatokat is elküldi.
- **Saját zenéid:** A **Standard → Média/NAS** menüben kapcsold be a [DLNA](../DLNA_GUIDE.md)-könyvtárat, csatlakoztasd az otthoni médiaszervert, és adj hozzá egy zeneszámot az állomásokhoz. Amíg a könyvtár aktív, onnan Easy módban is lejátszhatod. A fájl a hálózati meghajtón marad.

## Mire lesz szükséged otthon?

Egy Raspberry Pi-re vagy Linuxot futtató számítógépre, amely ugyanahhoz az otthoni hálózathoz csatlakozik, mint a rádiók. Zenehallgatás közben hagyd bekapcsolva a gépet. A böngészőt bezárhatod. A telepítéshez és az internetes rádióadók hallgatásához internetkapcsolat kell. Ne nyiss meg portokat az internet felé.

A SoundTouch 20, 30 és Portable egyes változatait állíthatod be. Ha a BASSWIESN nem ismeri fel a pontos verziót, csak a rádió adatait nézheted meg, a beállításait nem módosíthatod.

**[Már telepítetted?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne indíts el egy második példányt. Állítsd le a BASSWIESN-t, készíts biztonsági másolatot a következőkről: `.env` + `data/`. Kövesd a frissítési útmutatót.

<details>
<summary>Első telepítés Raspberry Pi-re vagy számítógépre</summary>

Legalább 2 GiB szabad lemezterületre lesz szükséged. Rendszerkövetelmények: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Másold be a teljes parancssort a gép Bash termináljába. A parancsok kicsomagolás előtt ellenőrzik a letöltött fájlt. A kísérleti frissítési szolgáltatás kikapcsolva marad.

```bash
(
set -eu
release=https://github.com/Zimbo88/BASSWIESN/releases/download/v6.0.0
archive=basswiesn-docker-release-6.0.0.tar.gz
mkdir "$HOME/basswiesn-6.0.0"
cd "$HOME/basswiesn-6.0.0"
curl -fL --retry 3 -o "$archive" "$release/$archive"
curl -fL --retry 3 -o SHA256SUMS "$release/SHA256SUMS"
sha256sum -c SHA256SUMS
tar -xzf "$archive"
cd basswiesn-release
./install.sh --no-updater
)
```

A beállítások a SoundTouch 20/30 (SCM, SM2) és Portable (SCM) modelleken módosíthatók, ha a készülék szoftververziója `27.0.6.46330.5043500`.

</details>

## Indítsd el az első állomást

1. Nyisd meg a böngészőben ezt a címet: `http://192.168.1.50:1328`. A példában szereplő IP-cím helyett a Raspberry Pi vagy a számítógép címét add meg, ne a rádióét. A 1328-as portot hagyd meg.
2. A beállításoknál indítsd el a keresést. Ellenőrizd a szobát és a rádió típusát.
3. A támogatott modelleken a kijelző és az indítási logó módosítása előre be van jelölve. Ha az összes kijelölt rádión meg szeretnéd tartani a jelenlegi szoftvert, válaszd a **Módosítások nélkül** lehetőséget. A korábbi módosítások megmaradnak.
4. Nézd át az összefoglalót, erősítsd meg a változtatásokat, majd várd meg az eredményt minden rádiónál. **Easy** módban nyisd meg a távirányítót, ellenőrizd a hangerőt, és válassz egy állomást.

**Nincs hang?** Ellenőrizd a szobát, a hangerőt és a hangforrást. Nézd meg, nincs-e elnémítva a rádió, és próbálj ki másik adót. Hiányzik egy rádió? Ellenőrizd, hogy ugyanazon a hálózaton van-e, mint a Raspberry Pi vagy a számítógép, majd keress újra. A **?** gomb az aktuális oldal súgóját nyitja meg.

**LAB:** Az [AirPlay 2](../airplay-timed-runtime.md) csak korlátozott ideig próbálható ki, nem hoz létre állandó vevőt. A frissítések böngészőből történő telepítése is kísérleti funkció.

[Változások](../../CHANGELOG.md) · [Beállítási útmutató](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
