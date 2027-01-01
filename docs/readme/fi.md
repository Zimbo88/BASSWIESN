# BASSWIESN 6.0.0 · 🇫🇮 Suomi

[🌐 Kaikki 28 kieltä](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Tallenna suosikkikanavasi keittiön radion painikkeeseen **1**. Huomenaamulla riittää, että painat ykköstä. Puhelimen voit jättää makuuhuoneeseen.

BASSWIESN tekee puhelimesta, tabletista tai tietokoneesta Bose SoundTouch -radioidesi kaukosäätimen. Käytät sitä selaimessa, joten puhelimeen ei tarvitse asentaa sovellusta. BASSWIESN on Bosesta riippumaton projekti.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Esimerkki kolmen huoneen näkymästä"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Puhelimen kaukosäädin ja kuusi tallennettua kanavaa"></a>
</p>

## Mitä voit tehdä?

- **Easy:** Valitse huone, säädä äänenvoimakkuutta ja kuuntele radiota. Päätät itse, minkä kanavan tallennat kuhunkin radion kuudesta pikavalintapainikkeesta.
- **Multiroom:** Yhdistä keittiön ja olohuoneen radiot ryhmäksi, niin kuulet saman ohjelman molemmissa huoneissa. Tarkista sen jälkeen kummankin radion äänenvoimakkuus.
- **Näyttö:** Jos malli tukee toimintoa, voit valita näytölle vaikkapa kellonajan tai kappaleen nimen ja esittäjän, jos kanava lähettää nämä tiedot.
- **Oma musiikki:** Ota [DLNA](../DLNA_GUIDE.md)-kirjasto käyttöön kohdassa **Standard → Media/NAS**, yhdistä kotisi mediapalvelin ja lisää kappale asemaluetteloon. Voit kuunnella kappaletta sieltä myös Easy-tilassa, kun kirjasto on käytössä. Tiedosto säilyy verkkolevyllä.

## Mitä tarvitset kotona?

Tarvitset Raspberry Pi -laitteen tai Linux-tietokoneen samaan kotiverkkoon radioiden kanssa. Pidä laite käynnissä kuuntelun ajan. Selaimen voit sulkea. Tarvitset internetyhteyden asennukseen ja nettiradion kuunteluun. Älä avaa portteja internetiin.

Voit määrittää tiettyjen SoundTouch 20-, 30- ja Portable-mallien asetuksia. Jos BASSWIESN ei tunnista tarkkaa versiota, voit vain katsella radion tietoja.

**[Onko ohjelma jo asennettu?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Älä käynnistä toista kopiota. Pysäytä BASSWIESN, varmuuskopioi `.env` + `data/` ja noudata päivitysohjetta.

<details>
<summary>Ensiasennus Raspberry Pi -laitteeseen tai tietokoneeseen</summary>

Varaa vähintään 2 GiB vapaata levytilaa. Järjestelmävaatimukset: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Liitä koko komentosarja laitteen Bash-päätteeseen. Komennot tarkistavat ladatun tiedoston ennen purkamista. Kokeellinen päivityspalvelu jää pois käytöstä.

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

Asetuksia voi muuttaa seuraavissa malleissa, kun laiteohjelmiston versio on `27.0.6.46330.5043500`: SoundTouch 20/30 (SCM, SM2) ja Portable (SCM).

</details>

## Kuuntele ensimmäistä kanavaa

1. Avaa selaimessa `http://192.168.1.50:1328`. Korvaa esimerkin IP-osoite Raspberry Pi -laitteesi tai tietokoneesi osoitteella, älä radion osoitteella. Jätä porttinumeroksi 1328.
2. Käynnistä haku käyttöönoton yhteydessä. Tarkista huone ja malli.
3. Yhteensopivissa radioissa näytön ja käynnistyslogon muutokset on valittu valmiiksi. Jos haluat säilyttää kaikkien valittujen radioiden nykyisen laiteohjelmiston, valitse **Ei muutoksia**. Aiemmat muutokset säilyvät.
4. Lue yhteenveto, vahvista ja odota kunkin radion tulosta. Avaa kaukosäädin **Easy**-tilassa, tarkista äänenvoimakkuus ja valitse kanava.

**Eikö ääntä kuulu?** Tarkista huone, äänenvoimakkuus ja äänilähde. Varmista, ettei mykistys ole päällä, ja kokeile toista kanavaa. Jos radio puuttuu, varmista, että se on samassa verkossa kuin Raspberry Pi tai tietokone, ja käynnistä haku uudelleen. Saat sivukohtaista apua painamalla **?**.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) on käytössä vain rajatun kokeilun ajan. Radiosta ei tule pysyvää vastaanotinta. Myös päivitysten asennus selaimesta on kokeellinen toiminto.

[Muutokset](../../CHANGELOG.md) · [Käyttöönotto](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
