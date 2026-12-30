# BASSWIESN 6.0.0 · 🇵🇱 Polski

[🌐 Wszystkie 28 języków](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Steruj radiami Bose SoundTouch z telefonu lub komputera. BASSWIESN działa w sieci domowej. Serwer musi pozostać włączony, ale możesz zamknąć przeglądarkę. Projekt jest niezależny od firmy Bose.

## Pierwsza instalacja

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Podłącz serwer i radia do tej samej sieci prywatnej. Nie udostępniaj portów w internecie. Do pobrania pakietu i zbudowania obrazu potrzebny jest internet. Wklej cały blok do powłoki Bash. Plik zostanie sprawdzony przed rozpakowaniem. Eksperymentalna usługa aktualizacji pozostanie wyłączona.

**[Masz już BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nie uruchamiaj drugiej instancji. Zatrzymaj usługę, wykonaj kopię zapasową `.env` + `data/` i postępuj zgodnie z instrukcją aktualizacji.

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

## Konfiguracja pierwszego radia

1. Po uruchomieniu otwórz np. `http://192.168.1.50:1328`. Zastąp przykładowy adres IP adresem serwera, nie radia.
2. W konfiguracji rozpocznij wyszukiwanie. Sprawdź pomieszczenie i dokładny profil. Zmiany krytyczne wymagają pełnej zgodności: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Nieznane kombinacje są dostępne tylko do odczytu.
3. Układ wyświetlacza i logo startowe są opcjonalne, ale domyślnie zaznaczone w zgodnych modelach. Odznacz obie opcje, aby zachować obecne oprogramowanie radia. Nie cofnie to wcześniejszych zmian.
4. Sprawdź podgląd, potwierdź i poczekaj na wynik dla każdego radia. Samo wysłanie polecenia nie potwierdza zmiany.

## Słuchanie muzyki

**Easy:** wybierz pomieszczenie na pilocie, sprawdź głośność i włącz stację. Przypisz stacje do sześciu przycisków pamięci lub połącz pomieszczenia w Multiroom. Ponownie sprawdź głośność.

**Standard → Multimedia/NAS:** włącz bibliotekę [DLNA](../DLNA_GUIDE.md), połącz się z serwerem multimediów i dodaj utwór do stacji. Dopóki biblioteka jest włączona, możesz go stamtąd odtwarzać także w Easy. Plik pozostaje na serwerze NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) działa w ograniczonych czasowo sesjach testowych. Nie tworzy stałego odbiornika. Instalowanie aktualizacji z przeglądarki również jest eksperymentalne.

Brakuje radia? Sprawdź sieć i wyszukaj ponownie. Jeśli nic nie słychać, sprawdź głośność i źródło. Przycisk **?** otwiera pomoc dla bieżącej strony.

[Zmiany](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
