# BASSWIESN 6.0.0 · 🇫🇮 Suomi

[🌐 Kaikki 28 kieltä](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Ohjaa Bose SoundTouch -radioita puhelimella tai tietokoneella. BASSWIESN toimii kotiverkossa. Pidä palvelin päällä, mutta voit sulkea selaimen. Projekti on Bosesta riippumaton.

## Uusi asennus

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Yhdistä palvelin ja radiot samaan yksityisverkkoon. Älä avaa portteja internetiin. Tarvitset internetyhteyden paketin lataamiseen ja Docker-levykuvan luomiseen. Liitä koko lohko Bash-komentotulkkiin. Tiedosto tarkistetaan ennen purkamista. Kokeellinen päivityspalvelu jää pois käytöstä.

**[Onko ohjelma jo asennettu?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Älä käynnistä toista kopiota. Pysäytä palvelu, varmuuskopioi `.env` + `data/` ja noudata päivitysohjetta.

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

## Ensimmäisen radion käyttöönotto

1. Avaa käynnistyksen jälkeen esimerkiksi `http://192.168.1.50:1328`. Korvaa esimerkin IP-osoite palvelimen osoitteella, älä radion osoitteella.
2. Käynnistä haku käyttöönotossa. Tarkista huone ja laitteen tarkka profiili. Kriittiset muutokset edellyttävät täsmällistä vastaavuutta: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Tuntemattomien yhdistelmien tietoja voi vain lukea.
3. Näytön asettelu ja käynnistyslogo ovat valinnaisia, mutta ne on esivalittu yhteensopivissa malleissa. Poista molemmat valinnat, jos haluat säilyttää nykyisen laiteohjelmiston. Aiemmat muutokset säilyvät.
4. Tarkista esikatselu, vahvista ja odota kunkin radion tulosta. Komennon lähetys ei vielä vahvista muutosta.

## Musiikin toisto

**Easy:** valitse kaukosäätimestä huone, tarkista äänenvoimakkuus ja käynnistä asema. Tallenna asemia kuuteen pikavalintapainikkeeseen tai yhdistä huoneita Multiroom-toiminnolla. Tarkista äänenvoimakkuudet uudelleen.

**Standard → Media/NAS:** ota [DLNA](../DLNA_GUIDE.md)-kirjasto käyttöön, yhdistä mediapalvelin ja lisää kappale asemaluetteloon. Voit toistaa sen sieltä myös Easy-tilassa, kun kirjasto on käytössä. Tiedosto säilyy NAS-laitteessa.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) toimii määräaikaisissa testi-istunnoissa, ei pysyvänä vastaanottimena. Myös päivitysten asennus selaimesta on kokeellista.

Puuttuuko radio? Tarkista verkko ja hae uudelleen. Jos ääntä ei kuulu, tarkista äänenvoimakkuus ja lähde. Painike **?** avaa kyseisen sivun ohjeen.

[Muutokset](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
