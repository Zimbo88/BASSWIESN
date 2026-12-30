# BASSWIESN 6.0.0 · 🇭🇺 Magyar

[🌐 Mind a 28 nyelv](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

A Bose SoundTouch rádiókat telefonról vagy számítógépről vezérelheted. A BASSWIESN az otthoni hálózatodon fut. A kiszolgáló maradjon bekapcsolva, a böngészőt bezárhatod. A projekt független a Bose vállalattól.

## Új telepítés

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

A kiszolgálót és a rádiókat ugyanarra a magánhálózatra csatlakoztasd. Ne nyisd meg a portokat az internet felé. A csomag letöltéséhez és a Docker-képfájl létrehozásához internet kell. Illeszd be a teljes blokkot a Bash parancsértelmezőbe. A fájl ellenőrzése megelőzi a kicsomagolást. A kísérleti frissítési szolgáltatás kikapcsolva marad.

**[Már telepítetted?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne indíts második példányt. Állítsd le a szolgáltatást, készíts biztonsági másolatot a következőkről: `.env` + `data/`. Kövesd a frissítési útmutatót.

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

## Az első rádió beállítása

1. Indítás után nyisd meg például ezt a címet: `http://192.168.1.50:1328`. A példa IP-címe helyett a kiszolgálóét add meg, ne a rádióét.
2. A beállításoknál indítsd el a keresést. Ellenőrizd a helyiséget és a pontos profilt. Kritikus módosításokhoz pontos egyezés kell: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Az ismeretlen kombinációk csak olvashatók.
3. A kijelző és az indítási logó módosítása választható, de a támogatott modelleken előre be van jelölve. A jelenlegi firmware megtartásához töröld mindkét jelölést. A korábbi módosítások megmaradnak.
4. Nézd át az előnézetet, erősítsd meg a műveletet, és várd meg az eredményt minden rádiónál. A parancs elküldése még nem igazolja a módosítást.

## Zenelejátszás

**Easy:** válassz helyiséget a távirányítón, ellenőrizd a hangerőt, majd indíts el egy állomást. A hat programgombhoz állomásokat rendelhetsz, a Multiroom funkcióval pedig helyiségeket csoportosíthatsz. Utána ellenőrizd újra a hangerőt.

**Standard → Média/NAS:** kapcsold be a [DLNA](../DLNA_GUIDE.md)-könyvtárat, csatlakoztasd a médiaszervert, és adj hozzá egy számot az állomásokhoz. Amíg a könyvtár aktív, onnan Easy módban is lejátszhatod. A fájl a NAS-on marad.

**LAB:** az [AirPlay 2](../airplay-timed-runtime.md) csak időkorlátos tesztként működik, nem állandó vevőként. A böngészőből indítható frissítéstelepítés is kísérleti.

Hiányzik egy rádió? Ellenőrizd a hálózatot, majd keress újra. Ha nincs hang, ellenőrizd a hangerőt és a forrást. A **?** gomb az adott oldal súgóját nyitja meg.

[Változások](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
