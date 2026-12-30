# BASSWIESN 6.0.0 · 🇳🇴 Norsk bokmål

[🌐 Alle 28 språk](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Styr Bose SoundTouch-radioene fra mobilen eller datamaskinen. BASSWIESN kjører på hjemmenettverket. Serveren må være på, men du kan lukke nettleseren. Prosjektet er uavhengig av Bose.

## Ny installasjon

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Koble serveren og radioene til samme private nettverk. Ikke åpne porter mot internett. Du trenger internett for å laste ned pakken og bygge Docker-imaget. Lim inn hele blokken i Bash. Filen kontrolleres før utpakking, og den eksperimentelle oppdateringstjenesten forblir avslått.

**[Allerede installert?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ikke start en ekstra instans. Stopp tjenesten, ta sikkerhetskopi av `.env` + `data/` og følg oppdateringsveiledningen.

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

## Sett opp den første radioen

1. Åpne for eksempel `http://192.168.1.50:1328` etter oppstart. Bytt ut IP-adressen i eksemplet med serverens adresse, ikke radioens.
2. Start søket i oppsettet. Kontroller rommet og den nøyaktige profilen. Kritiske endringer krever fullt samsvar: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Ukjente kombinasjoner kan bare leses av.
3. Skjermoppsett og oppstartslogo er valgfrie, men er forhåndsvalgt på kompatible modeller. Fjern begge avmerkningene for å beholde gjeldende fastvare. Dette angrer ikke tidligere endringer.
4. Se over forhåndsvisningen, bekreft og vent på resultatet for hver radio. En sendt kommando beviser ikke at noe er endret.

## Spill musikk

**Easy:** velg rom på fjernkontrollen, kontroller volumet og start en stasjon. Knytt stasjoner til de seks forhåndsvalgsknappene eller grupper rom med Multiroom. Kontroller volumene på nytt etterpå.

**Standard → Medier/NAS:** aktiver [DLNA](../DLNA_GUIDE.md)-biblioteket, koble til medieserveren og legg et spor til blant stasjonene. Der kan du spille det også i Easy så lenge biblioteket er aktivt. Filen blir på NAS-enheten.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) kjører i tidsbegrensede testøkter uten permanent mottaker. Installasjon av oppdateringer via nettleseren er også eksperimentell.

Mangler en radio? Kontroller nettverket og søk igjen. Hvis det ikke er lyd, sjekk volum og kilde. Velg **?** for hjelp med den aktuelle siden.

[Endringer](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
