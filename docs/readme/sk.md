# BASSWIESN 6.0.0 · 🇸🇰 Slovenčina

[🌐 Všetkých 28 jazykov](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Uložte si obľúbenú stanicu pod tlačidlo **1** na rádiu v kuchyni. Zajtra pri raňajkách stačí stlačiť jednotku. Telefón môžete nechať v spálni.

S BASSWIESN môžete ovládať rádiá Bose SoundTouch z telefónu, tabletu alebo počítača. Stačí otvoriť prehliadač, do telefónu si nemusíte inštalovať aplikáciu. BASSWIESN je nezávislý projekt bez prepojenia so spoločnosťou Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Ukážkový prehľad troch miestností"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Ovládač v telefóne so šiestimi uloženými stanicami"></a>
</p>

## Čo všetko môžete robiť?

- **Easy:** Vyberte miestnosť, nastavte hlasitosť a pustite si stanicu. Sami určíte, ktorú stanicu spustí každé zo šiestich tlačidiel na rádiu.
- **Multiroom:** Spojte rádiá v kuchyni a obývačke do skupiny, aby ste v oboch miestnostiach počuli rovnakú reláciu. Potom skontrolujte hlasitosť na každom rádiu.
- **Displej:** Pri podporovaných modeloch si vyberiete, čo sa má zobraziť. Napríklad čas alebo názov skladby a meno interpreta, ak stanica tieto údaje vysiela.
- **Vlastná hudba:** V časti **Standard → Médiá/NAS** zapnite knižnicu [DLNA](../DLNA_GUIDE.md), pripojte domáci mediálny server a pridajte skladbu medzi stanice. Kým je knižnica zapnutá, môžete si odtiaľ skladbu pustiť aj v režime Easy. Súbor zostane na sieťovom disku.

## Čo potrebujete doma?

Raspberry Pi alebo počítač s Linuxom v rovnakej domácej sieti ako rádiá. Počas počúvania ho nechajte zapnutý. Prehliadač môžete zavrieť. Na inštaláciu a počúvanie internetových staníc potrebujete pripojenie na internet. Nesprístupňujte porty z internetu.

Nastaviť môžete vybrané verzie SoundTouch 20, 30 a Portable. Ak BASSWIESN nerozpozná presnú verziu, môžete si údaje o rádiu iba prezerať, nie meniť nastavenia.

**[Už máte BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nespúšťajte druhú kópiu. Zastavte BASSWIESN, zálohujte `.env` + `data/` a postupujte podľa návodu na aktualizáciu.

<details>
<summary>Prvá inštalácia na Raspberry Pi alebo počítači</summary>

Pripravte si aspoň 2 GiB voľného miesta na disku. Požiadavky: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Vložte celý blok do terminálu Bash na tomto zariadení. Príkazy pred rozbalením overia stiahnutý súbor. Experimentálna služba aktualizácií zostane vypnutá.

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

Zmeny konfigurácie podporujú modely SoundTouch 20/30 (SCM, SM2) a Portable (SCM) s firmvérom `27.0.6.46330.5043500`.

</details>

## Pustite si prvú stanicu

1. V prehliadači otvorte `http://192.168.1.50:1328`. Namiesto vzorovej IP adresy zadajte adresu Raspberry Pi alebo počítača, nie rádia. Port 1328 ponechajte.
2. V sprievodcovi nastavením spustite vyhľadávanie. Skontrolujte miestnosť a model.
3. Na podporovaných rádiách sú úpravy displeja a úvodného loga vopred začiarknuté. Ak chcete ponechať súčasný firmvér na všetkých vybraných rádiách, zvoľte **Bez úprav**. Predchádzajúce zmeny zostanú zachované.
4. Prejdite si súhrn, potvrďte zmeny a počkajte na výsledok pre každé rádio. V režime **Easy** otvorte diaľkové ovládanie, skontrolujte hlasitosť a vyberte stanicu.

**Nič nepočuť?** Skontrolujte miestnosť, hlasitosť a zdroj zvuku. Overte, či zvuk nie je vypnutý, a vyskúšajte inú stanicu. Chýba rádio v zozname? Skontrolujte, či je v rovnakej sieti ako Raspberry Pi alebo počítač, a vyhľadajte ho znova. Tlačidlo **?** otvorí pomocníka pre aktuálnu stránku.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) si môžete vyskúšať len na obmedzený čas. Nevytvorí trvalý prijímač. Aj inštalácia aktualizácií cez prehliadač je experimentálna.

[Zmeny](../../CHANGELOG.md) · [Návod na nastavenie](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
