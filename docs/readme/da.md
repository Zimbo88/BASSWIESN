# BASSWIESN 6.0.0 · 🇩🇰 Dansk

[🌐 Alle 28 sprog](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Gem din yndlingsstation på knap **1** på køkkenradioen. I morgen tidlig kan du nøjes med at trykke på **1**, selv om telefonen stadig ligger inde i soveværelset.

BASSWIESN gør din telefon, tablet eller computer til en fjernbetjening til dine Bose SoundTouch-radioer. Du bruger bare browseren og behøver ikke at installere en app på telefonen. BASSWIESN er et uafhængigt projekt uden tilknytning til Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Eksempel med tre rum"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Fjernbetjening på mobilen med seks gemte stationer"></a>
</p>

## Det kan du bruge BASSWIESN til

- **Easy:** Vælg rum, skru op eller ned, og lyt til en station. Du bestemmer selv, hvilken station der skal ligge på hver af radioens seks knapper.
- **Multiroom:** Gruppér radioerne i køkkenet og stuen, så du kan følge med i samme udsendelse begge steder. Tjek lydstyrken på hver radio bagefter.
- **Skærm:** På de modeller, der understøtter det, kan du vælge at se f.eks. klokken eller titel og kunstner, hvis stationen sender oplysningerne.
- **Din egen musik:** Slå [DLNA](../DLNA_GUIDE.md)-biblioteket til under **Standard → Medier/NAS**, tilslut din medieserver, og føj et nummer til stationerne. Så længe biblioteket er slået til, kan du også afspille nummeret derfra i Easy. Filen bliver på netværksdrevet.

## Hvad skal du bruge derhjemme?

En Raspberry Pi eller en Linux-computer på samme private netværk som radioerne. Lad den være tændt, mens du lytter. Du kan godt lukke browseren. Du skal bruge internet til installationen og til netradio. Åbn ikke porte mod internettet.

Du kan sætte bestemte udgaver af SoundTouch 20, 30 og Portable op. Genkender BASSWIESN ikke den nøjagtige version, kan du se oplysninger om radioen, men ikke ændre dens indstillinger.

**[Allerede installeret?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Start ikke en ekstra kopi. Stop BASSWIESN, tag en sikkerhedskopi af `.env` + `data/`, og følg opdateringsvejledningen.

<details>
<summary>Første installation på en Raspberry Pi eller pc</summary>

Du skal have mindst 2 GiB ledig diskplads. Krav: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Indsæt hele blokken i en Bash-terminal på computeren. Kommandoerne kontrollerer filen, før den pakkes ud. Den eksperimentelle opdateringstjeneste forbliver slået fra.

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

Du kan ændre opsætningen på SoundTouch 20/30 (SCM, SM2) og Portable (SCM) med firmware `27.0.6.46330.5043500`.

</details>

## Lyt til den første station

1. Åbn `http://192.168.1.50:1328` i browseren. Erstat eksemplets IP-adresse med adressen på din Pi eller pc, ikke radioens. Behold port 1328.
2. Start søgningen i opsætningen, og tjek rum og model.
3. På kompatible radioer er ændringer af skærm og opstartslogo valgt på forhånd. Vælg **Uden rettelser** for at beholde den nuværende firmware på alle valgte radioer. Tidligere ændringer bevares.
4. Gennemgå oversigten, bekræft, og vent på resultatet for hver radio. Åbn fjernbetjeningen i **Easy**, tjek lydstyrken, og vælg en station.

**Ingen lyd?** Tjek rum, lydstyrke og lydkilde. Se efter, om lyden er slået fra, og prøv en anden station. Mangler en radio, så tjek, at den er på samme netværk som din Pi eller pc, og søg igen. Tryk på **?** for at få hjælp til den aktuelle side.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) kan kun afprøves i et begrænset tidsrum. Du får ikke en fast modtager. Installation af opdateringer via browseren er også på forsøgsstadiet.

[Ændringer](../../CHANGELOG.md) · [Opsætningsvejledning](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
