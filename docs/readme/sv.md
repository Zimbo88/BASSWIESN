# BASSWIESN 6.0.0 · 🇸🇪 Svenska

[🌐 Alla 28 språk](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Styr dina Bose SoundTouch-radioapparater från mobilen eller datorn. BASSWIESN körs i hemnätverket. Låt servern vara på; du kan stänga webbläsaren. Projektet är fristående från Bose.

## Ny installation

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Anslut server och radioapparater till samma privata nätverk. Öppna inga portar mot internet. Du behöver internet för att hämta paketet och bygga Docker-avbildningen. Klistra in hela blocket i Bash. Filen kontrolleras innan den packas upp. Den experimentella uppdateringstjänsten är avstängd.

**[Redan installerat?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Starta inte en andra instans. Stoppa tjänsten, säkerhetskopiera `.env` + `data/` och följ uppdateringsguiden.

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

## Ställ in den första radion

1. Öppna till exempel `http://192.168.1.50:1328` när servern har startat. Byt ut IP-adressen mot serverns adress, inte radions.
2. Starta sökningen i installationsguiden. Kontrollera rummet och den exakta profilen. Kritiska ändringar kräver en exakt matchning: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Okända kombinationer kan bara läsas av.
3. Skärmlayout och startlogotyp är valfria men förvalda för kompatibla modeller. Avmarkera båda för att behålla nuvarande firmware. Tidigare ändringar återställs inte.
4. Granska förhandsvisningen, bekräfta och invänta resultatet för varje radio. Ett skickat kommando visar inte att ändringen genomförts.

## Spela musik

**Easy:** välj rum i fjärrkontrollen, kontrollera volymen och starta en station. Tilldela stationer till de sex förvalsknapparna eller gruppera rum med Multiroom. Kontrollera sedan volymerna igen.

**Standard → Media/NAS:** aktivera [DLNA](../DLNA_GUIDE.md)-biblioteket, anslut medieservern och lägg till ett spår bland stationerna. Där kan du spela det även i Easy så länge biblioteket är aktivt. Filen ligger kvar på NAS-enheten.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) körs i tidsbegränsade testsessioner, utan permanent mottagare. Installation av uppdateringar via webbläsaren är också experimentell.

Saknas en radio? Kontrollera nätverket och sök igen. Om ljud saknas, kontrollera volym och källa. Välj **?** för hjälp med den aktuella sidan.

[Ändringar](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
