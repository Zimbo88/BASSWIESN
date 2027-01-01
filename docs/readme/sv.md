# BASSWIESN 6.0.0 · 🇸🇪 Svenska

[🌐 Alla 28 språk](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Spara din favoritkanal på knapp **1** på köksradion. I morgon bitti räcker det att trycka på **1**. Mobilen kan ligga kvar i sovrummet.

Med BASSWIESN kan du styra dina Bose SoundTouch-radioapparater i webbläsaren på mobilen, surfplattan eller datorn. Du behöver inte installera någon app på mobilen. BASSWIESN är ett fristående projekt utan koppling till Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Exempel med tre rum"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Fjärrkontroll i mobilen med sex sparade stationer"></a>
</p>

## Det här kan du göra

- **Easy:** Välj rum, ställ in volymen och lyssna på en radiokanal. Du bestämmer vilken kanal som ska ligga på var och en av radions sex knappar.
- **Multiroom:** Gruppera köket och vardagsrummet för att höra samma program i båda rummen. Kontrollera sedan volymen på varje radio.
- **Skärm:** På modeller som stöder det kan du välja vad som ska visas, till exempel klockan eller låttitel och artist om kanalen skickar den informationen.
- **Din egen musik:** Aktivera [DLNA](../DLNA_GUIDE.md)-biblioteket under **Standard → Media/NAS**, anslut din medieserver och lägg till en låt bland stationerna. Därifrån kan du spela låten även i Easy så länge biblioteket är aktiverat. Filen ligger kvar på nätverksdisken.

## Vad behöver du hemma?

En Raspberry Pi eller Linux-dator på samma hemnätverk som radioapparaterna. Låt datorn vara på när du lyssnar. Du kan stänga webbläsaren. Du behöver internet för installationen och för att lyssna på webbradio. Öppna inga portar mot internet.

Du kan ställa in vissa versioner av SoundTouch 20, 30 och Portable. Om BASSWIESN inte känner igen den exakta versionen kan du se informationen om radion men inte ändra inställningarna.

**[Redan installerat?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Starta inte en andra kopia. Stoppa BASSWIESN, säkerhetskopiera `.env` + `data/` och följ uppdateringsguiden.

<details>
<summary>Installera för första gången på en Raspberry Pi eller dator</summary>

Du behöver minst 2 GiB ledigt diskutrymme. Systemkrav: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Klistra in hela blocket i en Bash-terminal på datorn. Kommandona kontrollerar filen innan den packas upp. Den experimentella uppdateringstjänsten förblir avstängd.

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

Det går att ändra konfigurationen på SoundTouch 20/30 (SCM, SM2) och Portable (SCM) med fast programvara `27.0.6.46330.5043500`.

</details>

## Lyssna på din första kanal

1. Öppna `http://192.168.1.50:1328` i webbläsaren. Byt ut IP-adressen i exemplet mot adressen till din Pi eller dator, inte radions adress. Behåll port 1328.
2. Starta sökningen i installationsguiden. Kontrollera rum och modell.
3. På kompatibla radioapparater är ändringarna av skärmen och startlogotypen förvalda. Välj **Utan ändringar** för att behålla nuvarande programvara på alla valda radioapparater. Tidigare ändringar finns då kvar.
4. Läs igenom sammanfattningen, bekräfta och vänta på resultatet för varje radio. Öppna fjärrkontrollen i **Easy**, kontrollera volymen och välj en kanal.

**Inget ljud?** Kontrollera rum, volym och ljudkälla. Se efter om ljudet är avstängt och prova en annan kanal. Saknas en radio? Kontrollera att den är på samma nätverk som din Pi eller dator och sök igen. Tryck på **?** för att få hjälp med sidan du är på.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) går bara att prova under en begränsad tid, utan permanent mottagare. Att installera uppdateringar via webbläsaren är också en testfunktion.

[Ändringar](../../CHANGELOG.md) · [Installationsguide](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
