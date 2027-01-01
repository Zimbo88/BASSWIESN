# BASSWIESN 6.0.0 · 🇳🇱 Nederlands

[🌐 Alle 28 talen](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Zet je favoriete zender onder knop **1** van de radio in de keuken. Morgenochtend hoef je bij het ontbijt alleen maar op **1** te drukken. Je telefoon kan gewoon boven blijven liggen.

Met BASSWIESN bedien je je Bose SoundTouch-radio’s in de browser van je telefoon, tablet of computer. Je hoeft geen app op je telefoon te installeren. BASSWIESN is een onafhankelijk project en staat los van Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Voorbeeld met drie kamers"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Afstandsbediening op de telefoon met zes opgeslagen zenders"></a>
</p>

## Wat kun je ermee?

- **Easy:** kies een kamer, regel het volume en luister naar een zender. Je bepaalt zelf welke zender bij elk van de zes knoppen op de radio hoort.
- **Multiroom:** groepeer de keuken en de woonkamer om in beide kamers hetzelfde programma te horen. Controleer daarna het volume per radio.
- **Scherm:** op geschikte radio’s kies je wat er in beeld staat. Bijvoorbeeld de tijd of de titel en artiest als de zender die doorgeeft.
- **Je eigen muziek:** schakel onder **Standard → Media/NAS** de [DLNA](../DLNA_GUIDE.md)-bibliotheek in, verbind je mediaserver en voeg een nummer toe aan de zenders. Zolang de bibliotheek aanstaat kun je het daar ook in Easy afspelen. Het bestand blijft op je netwerkschijf staan.

## Wat heb je thuis nodig?

Een Raspberry Pi of Linux-computer op hetzelfde thuisnetwerk als je radio’s. Laat die computer aanstaan tijdens het luisteren. De browser mag je sluiten. Voor de installatie en internetradio heb je internet nodig. Zet geen poorten open naar het internet.

Je kunt bepaalde uitvoeringen van de SoundTouch 20, 30 en Portable instellen. Herkent BASSWIESN de exacte versie niet? Dan kun je de radiogegevens alleen bekijken en geen instellingen wijzigen.

**[Al geïnstalleerd?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Start geen tweede exemplaar. Stop BASSWIESN, maak een back-up van `.env` + `data/` en volg de updatehandleiding.

<details>
<summary>Voor het eerst installeren op je Raspberry Pi of computer</summary>

Zorg voor minstens 2 GiB vrije schijfruimte. Je hebt ook het volgende nodig: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Plak het hele blok in een Bash-terminal op die computer. De opdrachten controleren het bestand voordat het wordt uitgepakt. De experimentele updateservice blijft uit.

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

Ondersteunde versies voor het wijzigen van de configuratie: SoundTouch 20/30 (SCM, SM2) of Portable (SCM) met firmware `27.0.6.46330.5043500`.

</details>

## Je eerste zender beluisteren

1. Open `http://192.168.1.50:1328` in je browser. Vervang het voorbeeldadres door het IP-adres van de Pi of computer, niet dat van de radio. Laat poort 1328 staan.
2. Start bij het instellen de zoekactie en controleer de kamer en het model.
3. Bij geschikte modellen staan de aanpassingen voor het scherm en het opstartlogo al aangevinkt. Kies **Zonder patches** om de huidige firmware van alle geselecteerde radio’s te behouden. Eerdere wijzigingen blijven dan staan.
4. Bekijk het overzicht, bevestig en wacht op het resultaat per radio. Open in **Easy** de afstandsbediening, controleer het volume en kies een zender.

**Geen geluid?** Controleer de kamer, het volume en de geluidsbron. Kijk of het geluid gedempt is en probeer een andere zender. Ontbreekt een radio? Controleer of die op hetzelfde netwerk zit als de Pi of computer en zoek opnieuw. Via **?** krijg je uitleg bij het huidige scherm.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) werkt alleen tijdens tijdelijke testsessies. Je krijgt geen permanente ontvanger. Ook updates installeren via de browser is nog experimenteel.

[Wijzigingen](../../CHANGELOG.md) · [Installatiehandleiding](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
