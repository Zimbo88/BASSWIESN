# BASSWIESN 6.0.0 · 🇳🇱 Nederlands

[🌐 Alle 28 talen](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Bedien je Bose SoundTouch-radio’s vanaf je telefoon of computer. BASSWIESN draait op je thuisnetwerk. De server moet aan blijven, maar je kunt de browser sluiten. Dit project is onafhankelijk van Bose.

## Nieuwe installatie

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Verbind de server en de radio’s met hetzelfde privénetwerk. Stel geen poorten open voor internet. Je hebt internet nodig om het pakket te downloaden en de Docker-image te bouwen. Plak het hele blok in Bash. Het bestand wordt vóór het uitpakken gecontroleerd. De experimentele updateservice blijft uit.

**[Al geïnstalleerd?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Start geen tweede exemplaar. Stop de service, maak een back-up van `.env` + `data/` en volg de updatehandleiding.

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

## Je eerste radio instellen

1. Open na het opstarten bijvoorbeeld `http://192.168.1.50:1328`. Vervang het voorbeeldadres door het IP-adres van de server, niet dat van de radio.
2. Start bij het instellen zelf de zoekopdracht. Controleer de kamer en het exacte profiel. Voor kritieke wijzigingen moet alles overeenkomen: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Onbekende combinaties zijn alleen-lezen.
3. Schermindeling en opstartlogo zijn optioneel, maar staan bij geschikte modellen al aangevinkt. Vink beide uit om de huidige firmware te behouden. Eerdere wijzigingen blijven staan.
4. Bekijk het overzicht, bevestig en wacht op het resultaat per radio. Een verzonden opdracht bewijst nog niet dat de wijziging is uitgevoerd.

## Muziek afspelen

**Easy:** kies een kamer op de afstandsbediening, controleer het volume en start een zender. Koppel zenders aan de zes voorkeuzetoetsen of groepeer kamers via Multiroom. Controleer daarna de volumes opnieuw.

**Standard → Media/NAS:** zet de [DLNA](../DLNA_GUIDE.md)-bibliotheek aan, verbind de mediaserver en voeg een nummer toe aan de zenders. Zolang de bibliotheek aanstaat kun je het daar ook in Easy afspelen. Het bestand blijft op de NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) werkt alleen tijdens tijdelijke testsessies. Er is geen permanente ontvanger. Ook updates installeren via de browser is experimenteel.

Ontbreekt een radio? Controleer het netwerk en zoek opnieuw. Geen geluid? Controleer het volume en de bron. Kies **?** voor uitleg over het huidige scherm.

[Wijzigingen](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
