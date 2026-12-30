# BASSWIESN 6.0.0 · 🇸🇰 Slovenčina

[🌐 Všetkých 28 jazykov](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Ovládajte rádiá Bose SoundTouch z telefónu alebo počítača. BASSWIESN funguje v domácej sieti. Server musí zostať zapnutý, prehliadač môžete zatvoriť. Projekt je nezávislý od spoločnosti Bose.

## Nová inštalácia

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Pripojte server aj rádiá k rovnakej súkromnej sieti. Nesprístupňujte porty z internetu. Na stiahnutie balíka a vytvorenie obrazu potrebujete internet. Vložte celý blok do prostredia Bash. Súbor sa pred rozbalením overí. Experimentálna služba aktualizácií zostane vypnutá.

**[Už máte BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nespúšťajte druhú inštanciu. Zastavte službu, zálohujte `.env` + `data/` a postupujte podľa návodu na aktualizáciu.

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

## Nastavenie prvého rádia

1. Po spustení otvorte napríklad `http://192.168.1.50:1328`. Vzorovú IP adresu nahraďte adresou servera, nie rádia.
2. V sprievodcovi nastavením spustite vyhľadávanie. Skontrolujte miestnosť a presný profil. Kritické zmeny vyžadujú zhodu: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Neznáme kombinácie sú len na čítanie.
3. Úpravy displeja a úvodného loga sú voliteľné, no na podporovaných modeloch sú vopred začiarknuté. Ak chcete ponechať súčasný firmvér, zrušte obe voľby. Predchádzajúce zmeny zostanú zachované.
4. Skontrolujte náhľad, potvrďte akciu a počkajte na výsledok pre každé rádio. Odoslanie príkazu nepotvrdzuje zmenu.

## Prehrávanie hudby

**Easy:** v diaľkovom ovládaní vyberte miestnosť, skontrolujte hlasitosť a spustite stanicu. Priraďte stanice šiestim tlačidlám predvolieb alebo zoskupte miestnosti cez Multiroom. Znova skontrolujte hlasitosť.

**Standard → Médiá/NAS:** zapnite knižnicu [DLNA](../DLNA_GUIDE.md), pripojte mediálny server a pridajte skladbu medzi stanice. Kým je knižnica zapnutá, môžete ju odtiaľ prehrávať aj v režime Easy. Súbor zostáva na NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) funguje v časovo obmedzených testovacích reláciách, nie ako trvalý prijímač. Aj inštalácia aktualizácií cez prehliadač je experimentálna.

Chýba rádio? Skontrolujte sieť a vyhľadajte ho znova. Ak nepočuť zvuk, skontrolujte hlasitosť a zdroj. Tlačidlo **?** otvorí pomocníka pre aktuálnu stránku.

[Zmeny](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
