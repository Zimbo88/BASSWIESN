# BASSWIESN 6.0.0 · 🇸🇮 Slovenščina

[🌐 Vseh 28 jezikov](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Radijske sprejemnike Bose SoundTouch upravljajte s telefonom ali računalnikom. BASSWIESN deluje v domačem omrežju. Strežnik naj ostane vklopljen, brskalnik pa lahko zaprete. Projekt je neodvisen od podjetja Bose.

## Nova namestitev

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Strežnik in radie povežite v isto zasebno omrežje. Vrat ne odpirajte v internet. Za prenos paketa in izdelavo slike Docker potrebujete internet. Celoten blok prilepite v Bash. Datoteka se pred razširitvijo preveri. Poskusna storitev za posodobitve ostane izklopljena.

**[Je program že nameščen?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne zaganjajte drugega izvoda. Ustavite storitev, varnostno kopirajte `.env` + `data/` in sledite navodilom za posodobitev.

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

## Nastavitev prvega radia

1. Po zagonu odprite na primer `http://192.168.1.50:1328`. Vzorčni naslov IP zamenjajte z naslovom strežnika, ne radia.
2. V začetnih nastavitvah zaženite iskanje. Preverite prostor in točen profil. Za pomembne spremembe je potrebno popolno ujemanje: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Neznane kombinacije so na voljo le za branje.
3. Spremembi zaslona in zagonskega logotipa sta izbirni, a pri združljivih modelih že označeni. Če želite ohraniti trenutno vdelano programsko opremo, odstranite obe kljukici. Prejšnje spremembe ostanejo.
4. Preglejte predogled, potrdite in počakajte na rezultat za vsak radio. Poslan ukaz še ni potrditev spremembe.

## Poslušanje glasbe

**Easy:** na daljinskem upravljalniku izberite prostor, preverite glasnost in zaženite postajo. Postaje dodelite šestim tipkam ali združite prostore s funkcijo Multiroom. Nato znova preverite glasnost.

**Standard → Predstavnost/NAS:** omogočite knjižnico [DLNA](../DLNA_GUIDE.md), povežite predstavnostni strežnik in dodajte skladbo med postaje. Dokler je knjižnica omogočena, jo od tam lahko predvajate tudi v načinu Easy. Datoteka ostane na napravi NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) deluje v časovno omejenih preizkusnih sejah, brez stalnega sprejemnika. Tudi nameščanje posodobitev prek brskalnika je poskusno.

Manjka radio? Preverite omrežje in ponovite iskanje. Če ni zvoka, preverite glasnost in vir. Gumb **?** odpre pomoč za trenutno stran.

[Spremembe](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
