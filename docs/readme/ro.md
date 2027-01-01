# BASSWIESN 6.0.0 · 🇷🇴 Română

[🌐 Toate cele 28 de limbi](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**Mâine dimineață, apasă tasta 1 de pe radio și ascultă postul preferat.** Astăzi îl poți salva pe unul dintre cele șase butoane ale aparatului Bose SoundTouch, direct din browserul telefonului. Nu trebuie să instalezi o aplicație pe telefon.

BASSWIESN este un proiect independent de Bose. Funcționează acasă, pe un Raspberry Pi sau pe un calculator cu Linux. Lasă-l pornit cât asculți muzică. Poți închide browserul.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Exemplu cu trei camere"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Telecomanda pe telefon cu șase posturi salvate"></a>
</p>

## Ce poți face

- **Easy:** alege camera, schimbă postul și reglează volumul de pe canapea.
- **Multiroom:** ascultă același program în bucătărie și în sufragerie. Verifică volumul în fiecare cameră după ce le grupezi.
- **Afișaj:** pe aparatele compatibile poți alege ce vezi pe ecran, de exemplu postul, titlul piesei sau ceasul.
- **Muzica ta:** dacă ai melodii pe o unitate de stocare din rețea (NAS), activează biblioteca [DLNA](../DLNA_GUIDE.md) în **Standard → Media/NAS**. Conectează serverul media și adaugă câte o piesă la posturi. O poți porni și din Easy cât timp biblioteca e activă. Fișierul rămâne pe NAS.

## Prima instalare

Conectează telefonul, calculatorul și radioul la aceeași rețea de acasă. Ai nevoie de internet pentru instalare și pentru posturile online.

**[Ai instalat deja BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nu porni o a doua instanță. Oprește serviciul, fă o copie de siguranță pentru `.env` + `data/` și urmează ghidul de actualizare.

<details>
<summary>Instalare pe Raspberry Pi sau PC: cerințe și comenzi</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · minimum 2 GiB liberi pe disc · Bash, curl, tar, sha256sum

Conectează serverul și radiourile la aceeași rețea privată. Nu expune porturile pe internet. Ai nevoie de internet pentru descărcarea pachetului și crearea imaginii Docker. Lipește tot blocul în Bash. Fișierul este verificat înainte de extragere, iar serviciul experimental de actualizare rămâne dezactivat.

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
<summary>Pot să configurez radioul meu?</summary>

Pentru a modifica setările de bază, modelul și versiunea software trebuie să corespundă exact: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Pentru alte combinații poți consulta informațiile, dar nu poți modifica setările.

</details>

## Primul post, pas cu pas

1. Deschide în browser adresa calculatorului pe care ai instalat BASSWIESN, de exemplu `http://192.168.1.50:1328`. Înlocuiește doar adresa IP cu cea a calculatorului, nu a radioului.
2. Pornește căutarea din pagina de configurare. Verifică dacă ai ales radioul din camera potrivită.
3. Pe modelele compatibile, modificările afișajului și ale siglei de pornire sunt bifate din start. Alege **Fără modificări** pentru a păstra software-ul actual pe toate radiourile selectate, inclusiv modificările anterioare.
4. Verifică ce se va schimba și confirmă. Așteaptă repornirea și rezultatul verificării pentru fiecare aparat.
5. În **Easy**, verifică volumul și pornește un post. Îți place? Salvează-l pe o tastă liberă.

**Nu auzi nimic?** Verifică dacă ai selectat camera potrivită, dacă sunetul e oprit și dacă merge alt post. Dacă radioul nu apare, verifică rețeaua și repetă căutarea. Apasă **?** pentru ajutor.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) este disponibil doar pentru teste cu durată limitată, nu ca receptor permanent. Instalarea actualizărilor din browser este tot în faza de testare.

[Modificări](../../CHANGELOG.md) · [Ghid de instalare](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
