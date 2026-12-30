# BASSWIESN 6.0.0 · 🇭🇷 Hrvatski

[🌐 Svih 28 jezika](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Upravljajte uređajima Bose SoundTouch s telefona ili računala. BASSWIESN radi u kućnoj mreži. Poslužitelj mora ostati uključen, ali preglednik možete zatvoriti. Projekt je neovisan o tvrtki Bose.

## Nova instalacija

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Povežite poslužitelj i radijske prijamnike s istom privatnom mrežom. Ne otvarajte priključke prema internetu. Za preuzimanje paketa i izradu Docker slike potreban je internet. Zalijepite cijeli blok u Bash. Datoteka se provjerava prije raspakiravanja, a eksperimentalna usluga ažuriranja ostaje isključena.

**[Već je instalirano?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne pokrećite drugi primjerak. Zaustavite uslugu, sigurnosno kopirajte `.env` + `data/` i slijedite upute za ažuriranje.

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

## Postavljanje prvog radija

1. Nakon pokretanja otvorite, primjerice, `http://192.168.1.50:1328`. Zamijenite IP adresu iz primjera adresom poslužitelja, a ne radija.
2. U početnom postavljanju pokrenite pretraživanje. Provjerite prostoriju i točan profil. Za važne promjene potrebno je potpuno podudaranje: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Nepoznate su kombinacije dostupne samo za čitanje.
3. Promjene zaslona i logotipa pri pokretanju neobvezne su, ali su unaprijed označene na kompatibilnim modelima. Uklonite obje kvačice kako biste zadržali trenutačni firmver. Prethodne promjene ostaju.
4. Pregledajte promjene, potvrdite ih i pričekajte rezultat za svaki radio. Slanje naredbe nije potvrda da je izvršena.

## Slušanje glazbe

**Easy:** na daljinskom upravljaču odaberite prostoriju, provjerite glasnoću i pokrenite postaju. Dodijelite postaje šesterim tipkama ili grupirajte prostorije funkcijom Multiroom. Ponovno provjerite glasnoću.

**Standard → Mediji/NAS:** uključite biblioteku [DLNA](../DLNA_GUIDE.md), povežite medijski poslužitelj i dodajte skladbu među postaje. Dok je biblioteka uključena, odande je možete slušati i u načinu Easy. Datoteka ostaje na NAS uređaju.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) radi u vremenski ograničenim probnim sesijama bez stalnog prijamnika. Instalacija ažuriranja putem preglednika također je eksperimentalna.

Nedostaje radio? Provjerite mrežu i ponovite pretraživanje. Ako nema zvuka, provjerite glasnoću i izvor. Gumb **?** prikazuje pomoć za trenutačnu stranicu.

[Promjene](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
