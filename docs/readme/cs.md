# BASSWIESN 6.0.0 · 🇨🇿 Čeština

[🌐 Všech 28 jazyků](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Ovládejte rádia Bose SoundTouch z telefonu nebo počítače. BASSWIESN běží v domácí síti. Server musí zůstat zapnutý, prohlížeč můžete zavřít. Projekt je nezávislý na společnosti Bose.

## Nová instalace

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Připojte server i rádia ke stejné soukromé síti. Nezpřístupňujte porty z internetu. Ke stažení balíčku a sestavení obrazu potřebujete internet. Vložte celý blok do prostředí Bash. Soubor se před rozbalením ověří. Experimentální služba aktualizací zůstane vypnutá.

**[Už máte BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nespouštějte druhou instanci. Zastavte službu, zálohujte `.env` + `data/` a postupujte podle návodu k aktualizaci.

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

## Nastavení prvního rádia

1. Po spuštění otevřete například `http://192.168.1.50:1328`. Ukázkovou IP adresu nahraďte adresou serveru, nikoli rádia.
2. V průvodci nastavením spusťte vyhledávání. Zkontrolujte místnost a přesný profil. Kritické změny vyžadují shodu: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Neznámé kombinace jsou jen pro čtení.
3. Úpravy displeje a úvodního loga jsou volitelné, ale u kompatibilních modelů předem zaškrtnuté. Zrušte obě volby, pokud chcete zachovat stávající firmware. Dřívější změny se tím nevrátí zpět.
4. Zkontrolujte náhled, potvrďte akci a vyčkejte na výsledek pro každé rádio. Odeslání příkazu samo o sobě nepotvrzuje změnu.

## Přehrávání hudby

**Easy:** v dálkovém ovládání vyberte místnost, zkontrolujte hlasitost a spusťte stanici. Přiřaďte stanice šesti tlačítkům předvoleb nebo propojte místnosti pomocí Multiroom. Poté znovu zkontrolujte hlasitost.

**Standard → Média/NAS:** zapněte knihovnu [DLNA](../DLNA_GUIDE.md), připojte mediální server a přidejte skladbu mezi stanice. Dokud je knihovna zapnutá, můžete ji odtud přehrát i v režimu Easy. Soubor zůstává na NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) funguje v časově omezených testovacích relacích, ne jako trvalý přijímač. Instalace aktualizací z prohlížeče je také experimentální.

Chybí rádio? Zkontrolujte síť a zopakujte vyhledávání. Pokud není slyšet zvuk, zkontrolujte hlasitost a zdroj. Tlačítko **?** otevře nápovědu k aktuální stránce.

[Změny](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
