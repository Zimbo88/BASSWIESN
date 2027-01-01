# BASSWIESN 6.0.0 · 🇸🇮 Slovenščina

[🌐 Vseh 28 jezikov](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**Jutri zjutraj pritisnite tipko 1 na radiu in prisluhnite najljubši postaji.** Z BASSWIESN jo lahko že danes shranite na eno od šestih tipk na radiu Bose SoundTouch. Dovolj je brskalnik na telefonu. Posebne aplikacije ne potrebujete.

BASSWIESN je neodvisen projekt, ki ni povezan s podjetjem Bose. Deluje doma na računalniku Raspberry Pi ali drugem računalniku z Linuxom. Med poslušanjem naj računalnik ostane vklopljen, brskalnik pa lahko zaprete.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Primer pregleda treh prostorov"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Daljinski upravljalnik v telefonu s šestimi shranjenimi postajami"></a>
</p>

## Kaj lahko počnete

- **Easy:** na telefonu izberite sobo, zamenjajte postajo in prilagodite glasnost.
- **Multiroom:** poslušajte isto oddajo v kuhinji in dnevni sobi. Po združitvi preverite glasnost v vsaki sobi.
- **Zaslon:** pri podprtih modelih lahko izberete, kaj naj prikazuje, na primer naslov skladbe, izvajalca ali uro.
- **Vaša glasba:** imate skladbe na omrežnem disku (NAS)? V meniju **Standard → Predstavnost/NAS** vklopite knjižnico [DLNA](../DLNA_GUIDE.md), povežite predstavnostni strežnik in dodajte posamezno skladbo med postaje. Dokler je knjižnica vklopljena, jo lahko predvajate tudi v načinu Easy. Datoteka ostane na disku.

## Prva namestitev

Povežite telefon, radio in računalnik v isto domače omrežje. Za namestitev in poslušanje spletnih postaj potrebujete internet.

**[Je program že nameščen?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne zaganjajte drugega izvoda. Ustavite storitev, varnostno kopirajte `.env` + `data/` in sledite navodilom za posodobitev.

<details>
<summary>Namestitev na Raspberry Pi ali računalnik: zahteve in ukazi</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · vsaj 2 GiB prostora na disku · Bash, curl, tar, sha256sum

Strežnik in radie povežite v isto zasebno omrežje. Vrat ne odpirajte v internet. Za prenos paketa in izdelavo slike Docker potrebujete internet. Celoten blok prilepite v Bash. Datoteka se pred razširitvijo preveri. Poskusna storitev za posodobitve ostane izklopljena.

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
<summary>Ali lahko nastavim svoj radio?</summary>

Za spremembe osnovnih nastavitev se morata model in različica programske opreme natančno ujemati s podprtimi: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Pri neznanih kombinacijah si lahko podatke samo ogledate.

</details>

## Do prve radijske postaje

1. V brskalnik vnesite naslov računalnika, na katerem deluje BASSWIESN, na primer `http://192.168.1.50:1328`. Naslov IP iz primera zamenjajte z naslovom računalnika in ne radia.
2. V začetnih nastavitvah zaženite iskanje in preverite, ali ste izbrali radio v pravi sobi.
3. Pri združljivih modelih sta spremembi prikaza na zaslonu in zagonskega logotipa že izbrani. Če želite na vseh izbranih radiih ohraniti trenutno programsko opremo in prejšnje spremembe, izberite **Brez sprememb**.
4. Preglejte spremembe in jih potrdite. Počakajte na ponovni zagon in preverite rezultat za vsak radio posebej.
5. V načinu **Easy** preverite glasnost in izberite postajo. Če vam je všeč, jo shranite na prosto tipko.

**Ne slišite ničesar?** Preverite, ali ste izbrali pravo sobo in ali je zvok utišan. Poskusite z drugo postajo. Če radia ni na seznamu, preverite povezavo z omrežjem in ponovite iskanje. Z gumbom **?** odprete pomoč za trenutno stran.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) je na voljo le za časovno omejene preizkuse, ne kot stalni sprejemnik. Tudi nameščanje posodobitev iz brskalnika je še poskusno.

[Spremembe](../../CHANGELOG.md) · [Navodila za nastavitev](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
