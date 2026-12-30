# BASSWIESN 6.0.0 · 🇩🇰 Dansk

[🌐 Alle 28 sprog](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Betjen dine Bose SoundTouch-radioer fra telefonen eller computeren. BASSWIESN kører på hjemmenetværket. Serveren skal være tændt, men du kan lukke browseren. Projektet er uafhængigt af Bose.

## Ny installation

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Slut serveren og radioerne til samme private netværk. Åbn ikke porte mod internettet. Du skal bruge internet til at hente pakken og bygge Docker-imaget. Indsæt hele blokken i Bash. Filen kontrolleres før udpakning, og den eksperimentelle opdateringstjeneste forbliver slået fra.

**[Allerede installeret?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Start ikke en ekstra instans. Stop tjenesten, tag en sikkerhedskopi af `.env` + `data/`, og følg opdateringsvejledningen.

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

## Opsæt den første radio

1. Åbn f.eks. `http://192.168.1.50:1328` efter opstart. Erstat eksemplets IP-adresse med serverens, ikke radioens.
2. Start søgningen i opsætningen. Kontrollér rum og nøjagtig profil. Kritiske ændringer kræver et præcist match: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Ukendte kombinationer kan kun aflæses.
3. Skærmlayout og opstartslogo er valgfri, men er markeret på kompatible modeller. Fjern begge markeringer for at bevare den aktuelle firmware. Det fortryder ikke tidligere ændringer.
4. Gennemgå oversigten, bekræft, og vent på resultatet for hver radio. En afsendt kommando er ikke bevis på en ændring.

## Afspil musik

**Easy:** vælg et rum på fjernbetjeningen, kontrollér lydstyrken, og start en station. Tildel stationer til de seks forvalgsknapper, eller gruppér rum med Multiroom. Kontrollér lydstyrken igen bagefter.

**Standard → Medier/NAS:** slå [DLNA](../DLNA_GUIDE.md)-biblioteket til, tilslut medieserveren, og føj et nummer til stationerne. Så længe biblioteket er aktivt, kan du også afspille nummeret derfra i Easy. Filen bliver på NAS’en.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) kører i tidsbegrænsede testforløb uden en fast modtager. Installation af opdateringer via browseren er også eksperimentel.

Mangler en radio? Kontrollér netværket, og søg igen. Hvis der ikke er lyd, så kontrollér lydstyrke og kilde. Vælg **?** for hjælp til den aktuelle side.

[Ændringer](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
