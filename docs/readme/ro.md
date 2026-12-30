# BASSWIESN 6.0.0 · 🇷🇴 Română

[🌐 Toate cele 28 de limbi](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Controlează radiourile Bose SoundTouch de pe telefon sau calculator. BASSWIESN rulează în rețeaua de acasă. Lasă serverul pornit; poți închide browserul. Proiectul este independent de Bose.

## Instalare nouă

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Conectează serverul și radiourile la aceeași rețea privată. Nu expune porturile pe internet. Ai nevoie de internet pentru descărcarea pachetului și crearea imaginii Docker. Lipește tot blocul în Bash. Fișierul este verificat înainte de extragere, iar serviciul experimental de actualizare rămâne dezactivat.

**[Ai instalat deja BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nu porni o a doua instanță. Oprește serviciul, fă o copie de siguranță pentru `.env` + `data/` și urmează ghidul de actualizare.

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

## Configurarea primului radio

1. După pornire, deschide de exemplu `http://192.168.1.50:1328`. Înlocuiește adresa IP din exemplu cu adresa serverului, nu cu cea a radioului.
2. Pornește căutarea în pagina de configurare. Verifică încăperea și profilul exact. Modificările critice necesită o potrivire exactă: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Pentru combinații necunoscute este permisă doar citirea.
3. Modificările afișajului și siglei de pornire sunt opționale, dar sunt bifate implicit pe modelele compatibile. Debifează ambele opțiuni pentru a păstra firmware-ul curent. Modificările anterioare nu sunt anulate.
4. Verifică previzualizarea, confirmă și așteaptă rezultatul fiecărui radio. Trimiterea comenzii nu confirmă aplicarea ei.

## Redarea muzicii

**Easy:** alege camera în telecomandă, verifică volumul și pornește un post. Asociază posturi celor șase butoane de presetare sau grupează camerele cu Multiroom. Verifică din nou volumul.

**Standard → Media/NAS:** activează biblioteca [DLNA](../DLNA_GUIDE.md), conectează serverul media și adaugă o piesă la posturi. Cât timp biblioteca este activă, poți reda piesa de acolo inclusiv în Easy. Fișierul rămâne pe NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) funcționează în sesiuni de testare cu durată limitată, fără receptor permanent. Instalarea actualizărilor din browser este de asemenea experimentală.

Lipsește un radio? Verifică rețeaua și repetă căutarea. Dacă nu se aude nimic, verifică volumul și sursa. Butonul **?** deschide ajutorul pentru pagina curentă.

[Modificări](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
