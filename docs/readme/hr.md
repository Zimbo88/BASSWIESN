# BASSWIESN 6.0.0 · 🇭🇷 Hrvatski

[🌐 Svih 28 jezika](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**Sutra ujutro pritisnite tipku 1 na radiju i poslušajte omiljenu postaju.** Uz BASSWIESN već je danas možete spremiti na jednu od šest tipki uređaja Bose SoundTouch. Dovoljan vam je preglednik na mobitelu, bez dodatne aplikacije.

BASSWIESN je projekt neovisan o tvrtki Bose. Radi u vašem domu na uređaju Raspberry Pi ili računalu s Linuxom. Dok slušate glazbu, računalo ostavite uključeno. Preglednik možete zatvoriti.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Primjer prikaza triju prostorija"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Daljinski upravljač na telefonu sa šest spremljenih postaja"></a>
</p>

## Što možete raditi

- **Easy:** odaberite prostoriju, promijenite postaju i podesite glasnoću s mobitela.
- **Multiroom:** slušajte istu emisiju u kuhinji i dnevnoj sobi. Nakon povezivanja provjerite glasnoću u svakoj prostoriji.
- **Zaslon:** na podržanim modelima odaberite što želite vidjeti, primjerice naslov pjesme, izvođača ili sat.
- **Vaša glazba:** imate li pjesme na mrežnom disku (NAS), u izborniku **Standard → Mediji/NAS** uključite biblioteku [DLNA](../DLNA_GUIDE.md). Povežite medijski poslužitelj i dodajte pojedinu pjesmu među postaje. Dok je biblioteka uključena, pjesmu možete pokrenuti i u načinu Easy. Datoteka ostaje na disku.

## Prva instalacija

Povežite mobitel, radio i računalo s istom kućnom mrežom. Za instalaciju i internetske postaje treba vam pristup internetu.

**[Već je instalirano?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne pokrećite drugi primjerak. Zaustavite uslugu, sigurnosno kopirajte `.env` + `data/` i slijedite upute za ažuriranje.

<details>
<summary>Instalacija na Raspberry Pi ili računalo: preduvjeti i naredbe</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · najmanje 2 GiB slobodnog prostora · Bash, curl, tar, sha256sum

Povežite poslužitelj i radijske prijamnike s istom privatnom mrežom. Ne otvarajte priključke prema internetu. Za preuzimanje paketa i izradu Docker slike potreban je internet. Zalijepite cijeli blok u Bash. Datoteka se provjerava prije raspakiravanja, a eksperimentalna usluga ažuriranja ostaje isključena.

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

</details>

<details>
<summary>Mogu li postaviti svoj radio?</summary>

Za promjene osnovnih postavki potrebna je točna kombinacija modela i verzije softvera: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Za nepoznate kombinacije dostupan je samo pregled podataka.

</details>

## Kako poslušati prvu postaju

1. U preglednik upišite adresu računala na kojem radi BASSWIESN, primjerice `http://192.168.1.50:1328`. IP adresu iz primjera zamijenite adresom računala, a ne radija.
2. U početnim postavkama pokrenite pretraživanje i provjerite jeste li odabrali radio u pravoj prostoriji.
3. Na podržanim modelima unaprijed su odabrane izmjene prikaza na zaslonu i logotipa pri uključivanju. Odaberite **Bez izmjena** ako želite zadržati postojeći softver svih odabranih radija, uključujući ranije izmjene.
4. Pregledajte promjene i potvrdite ih. Pričekajte da se radio ponovno pokrene pa provjerite rezultat za svaki uređaj.
5. U načinu **Easy** provjerite glasnoću i pokrenite postaju. Sviđa vam se? Spremite je na slobodnu tipku.

**Nema zvuka?** Provjerite odabranu prostoriju i je li zvuk isključen. Isprobajte drugu postaju. Ako radija nema na popisu, provjerite mrežu i ponovite pretraživanje. Za pomoć na trenutačnoj stranici dodirnite **?**.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) dostupan je samo za vremenski ograničene probe, bez stalnog prijamnika. Instaliranje ažuriranja iz preglednika također je eksperimentalno.

[Promjene](../../CHANGELOG.md) · [Upute za postavljanje](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
