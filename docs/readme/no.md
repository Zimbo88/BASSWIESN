# BASSWIESN 6.0.0 · 🇳🇴 Norsk bokmål

[🌐 Alle 28 språk](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Lagre favorittkanalen din på knapp **1** på kjøkkenradioen. I morgen tidlig trenger du bare å trykke på **1**, selv om mobilen ligger igjen på soverommet.

Med BASSWIESN kan du bruke mobilen, nettbrettet eller datamaskinen som fjernkontroll til Bose SoundTouch-radioene dine. Alt skjer i nettleseren, så du trenger ingen egen app på mobilen. BASSWIESN er et uavhengig prosjekt uten tilknytning til Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Eksempel med tre rom"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Fjernkontroll på mobilen med seks lagrede stasjoner"></a>
</p>

## Dette kan du gjøre

- **Easy:** Velg rom, juster volumet og lytt til en radiokanal. Du bestemmer hvilken kanal du vil lagre på hver av de seks knappene på radioen.
- **Multiroom:** Grupper kjøkkenet og stua for å høre det samme programmet i begge rom. Sjekk volumet på hver radio etterpå.
- **Skjerm:** På modeller som støtter det, kan du velge hva som vises, for eksempel klokka eller låttittel og artist hvis kanalen sender denne informasjonen.
- **Din egen musikk:** Slå på [DLNA](../DLNA_GUIDE.md)-biblioteket under **Standard → Medier/NAS**, koble til medieserveren din og legg til en låt blant stasjonene. Der kan du spille den også i Easy så lenge biblioteket er aktivt. Filen blir liggende på nettverksdisken.

## Hva trenger du hjemme?

En Raspberry Pi eller Linux-maskin på samme hjemmenettverk som radioene. La maskinen stå på mens du lytter. Nettleseren kan du lukke. Du trenger internett for å installere BASSWIESN og lytte til nettradio. Ikke åpne porter mot internett.

Du kan sette opp enkelte utgaver av SoundTouch 20, 30 og Portable. Hvis BASSWIESN ikke kjenner igjen den nøyaktige versjonen, kan du lese informasjon om radioen, men ikke endre innstillingene.

**[Allerede installert?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ikke start en ekstra kopi. Stopp BASSWIESN, ta en sikkerhetskopi av `.env` + `data/` og følg oppdateringsveiledningen.

<details>
<summary>Første installasjon på Raspberry Pi eller PC</summary>

Du trenger minst 2 GiB ledig diskplass. Systemkrav: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Lim inn hele blokken i en Bash-terminal på maskinen. Kommandoene kontrollerer filen før den pakkes ut. Den eksperimentelle oppdateringstjenesten forblir avslått.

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

Du kan endre oppsettet på SoundTouch 20/30 (SCM, SM2) og Portable (SCM) med fastvare `27.0.6.46330.5043500`.

</details>

## Lytt til den første kanalen

1. Åpne `http://192.168.1.50:1328` i nettleseren. Bytt ut IP-adressen i eksemplet med adressen til Pi-en eller PC-en, ikke radioens adresse. Behold port 1328.
2. Start søket i oppsettet. Sjekk rom og modell.
3. På kompatible radioer er endringer av skjermoppsett og oppstartslogo valgt på forhånd. Velg **Uten endringer** for å beholde dagens fastvare på alle valgte radioer. Tidligere endringer blir stående.
4. Se gjennom sammendraget, bekreft og vent på resultatet for hver radio. Åpne fjernkontrollen i **Easy**, sjekk volumet og velg en kanal.

**Ingen lyd?** Sjekk rom, volum og lydkilde. Se om lyden er slått av, og prøv en annen kanal. Mangler du en radio? Sjekk at den er på samme nettverk som Pi-en eller PC-en, og søk igjen. Trykk på **?** for å få hjelp til siden du er på.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) er bare tilgjengelig i tidsbegrensede testøkter. Du får ingen permanent mottaker. Det å installere oppdateringer via nettleseren er også en prøvefunksjon.

[Endringer](../../CHANGELOG.md) · [Oppsettsveiledning](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
