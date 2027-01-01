# BASSWIESN 6.0.0 · 🇨🇿 Čeština

[🌐 Všech 28 jazyků](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Uložte si oblíbenou stanici pod tlačítko **1** na rádiu v kuchyni. Zítra u snídaně stačí stisknout jedničku. Telefon můžete nechat v ložnici.

S BASSWIESN můžete ovládat rádia Bose SoundTouch z telefonu, tabletu nebo počítače. Stačí otevřít prohlížeč, do telefonu nemusíte instalovat žádnou aplikaci. Jde o nezávislý projekt bez vazby na společnost Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Ukázkový přehled tří místností"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Ovladač v telefonu se šesti uloženými stanicemi"></a>
</p>

## Co všechno můžete dělat?

- **Easy:** Vyberte místnost, nastavte hlasitost a pusťte si stanici. Sami určíte, kterou stanici spustí každé ze šesti tlačítek na rádiu.
- **Multiroom:** Spojte rádia v kuchyni a obýváku do skupiny, ať slyšíte stejný pořad v obou místnostech. Potom zkontrolujte hlasitost na každém rádiu.
- **Displej:** U podporovaných modelů si můžete vybrat, co se zobrazí. Například čas nebo název skladby a interpreta, pokud stanice tyto údaje vysílá.
- **Vlastní hudba:** V části **Standard → Média/NAS** zapněte knihovnu [DLNA](../DLNA_GUIDE.md), připojte domácí mediální server a přidejte skladbu mezi stanice. Dokud je knihovna zapnutá, můžete si ji odtud pustit i v režimu Easy. Soubor zůstává na síťovém disku.

## Co potřebujete doma?

Raspberry Pi nebo počítač s Linuxem ve stejné domácí síti jako rádia. Při poslechu ho nechte zapnutý. Prohlížeč můžete zavřít. Pro instalaci a poslech internetových stanic potřebujete připojení k internetu. Nezpřístupňujte porty z internetu.

Nastavit můžete vybrané verze SoundTouch 20, 30 a Portable. Pokud BASSWIESN přesnou verzi nerozpozná, můžete si údaje o rádiu jen prohlédnout, nikoli měnit nastavení.

**[Už máte BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nespouštějte druhou kopii. Zastavte BASSWIESN, zálohujte `.env` + `data/` a postupujte podle návodu k aktualizaci.

<details>
<summary>První instalace na Raspberry Pi nebo počítači</summary>

Připravte si alespoň 2 GiB volného místa na disku. Požadavky: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Vložte celý blok do terminálu Bash na tomto zařízení. Příkazy ověří stažený soubor před rozbalením. Experimentální služba aktualizací zůstane vypnutá.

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

Změny konfigurace podporují modely SoundTouch 20/30 (SCM, SM2) a Portable (SCM) s firmwarem `27.0.6.46330.5043500`.

</details>

## Pusťte si první stanici

1. V prohlížeči otevřete `http://192.168.1.50:1328`. Ukázkovou IP adresu nahraďte adresou Raspberry Pi nebo počítače, nikoli rádia. Port 1328 ponechte.
2. V průvodci nastavením spusťte vyhledávání. Zkontrolujte místnost a model.
3. U podporovaných rádií jsou úpravy displeje a úvodního loga předem zaškrtnuté. Chcete-li ponechat současný firmware u všech vybraných rádií, zvolte **Bez úprav**. Dřívější úpravy zůstanou zachovány.
4. Projděte si souhrn, potvrďte změny a počkejte na výsledek pro každé rádio. V režimu **Easy** otevřete dálkové ovládání, zkontrolujte hlasitost a vyberte stanici.

**Neslyšíte nic?** Zkontrolujte místnost, hlasitost a zdroj zvuku. Ověřte, zda není zvuk vypnutý, a vyzkoušejte jinou stanici. Chybí vám rádio v seznamu? Ověřte, že je ve stejné síti jako Raspberry Pi nebo počítač, a vyhledejte ho znovu. Tlačítko **?** otevře nápovědu k aktuální stránce.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) si můžete vyzkoušet jen po omezenou dobu. Nevytvoří trvalý přijímač. Instalace aktualizací z prohlížeče je také experimentální.

[Změny](../../CHANGELOG.md) · [Návod k nastavení](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
