# BASSWIESN 6.0.0 · 🇵🇱 Polski

[🌐 Wszystkie 28 języków](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Przypisz ulubioną stację do przycisku **1** w radiu w kuchni. Jutro przy śniadaniu wystarczy nacisnąć jedynkę. Telefon może zostać w sypialni.

Dzięki BASSWIESN telefon, tablet lub komputer może służyć jako pilot do radia Bose SoundTouch. Wystarczy przeglądarka, nie musisz instalować aplikacji na telefonie. BASSWIESN to niezależny projekt, niezwiązany z firmą Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Przykładowy widok trzech pomieszczeń"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Pilot na telefonie z sześcioma zapisanymi stacjami"></a>
</p>

## Co możesz zrobić?

- **Easy:** wybierz pokój, ustaw głośność i włącz stację. Samodzielnie wybierasz stację dla każdego z sześciu przycisków radia.
- **Multiroom:** połącz w grupę radia w kuchni i salonie, żeby słuchać tej samej audycji w obu pomieszczeniach. Potem sprawdź głośność każdego radia.
- **Wyświetlacz:** w zgodnych modelach możesz wybrać, co ma się wyświetlać, np. godzina albo tytuł i wykonawca utworu, jeśli stacja podaje te dane.
- **Własna muzyka:** w **Standard → Multimedia/NAS** włącz bibliotekę [DLNA](../DLNA_GUIDE.md), połącz się z domowym serwerem multimediów i dodaj utwór do listy stacji. Dopóki biblioteka jest włączona, możesz go stamtąd odtwarzać także w trybie Easy. Plik zostaje na dysku sieciowym.

## Czego potrzebujesz w domu?

Wystarczy Raspberry Pi lub komputer z Linuksem w tej samej sieci domowej co radia. Musi być włączony podczas słuchania, ale przeglądarkę możesz zamknąć. Do instalacji i słuchania radia internetowego potrzebujesz internetu. Nie otwieraj portów na dostęp z internetu.

Możesz skonfigurować wybrane wersje SoundTouch 20, 30 i Portable. Jeśli BASSWIESN nie rozpozna dokładnej wersji, możesz tylko wyświetlić informacje o radiu, bez zmiany ustawień.

**[Masz już BASSWIESN?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Nie uruchamiaj drugiej kopii. Zatrzymaj BASSWIESN, wykonaj kopię zapasową `.env` + `data/` i postępuj zgodnie z instrukcją aktualizacji.

<details>
<summary>Pierwsza instalacja na Raspberry Pi lub komputerze</summary>

Przygotuj co najmniej 2 GiB wolnego miejsca na dysku. Wymagania: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Wklej cały blok do terminala Bash na tym urządzeniu. Polecenia sprawdzą pobrany plik przed rozpakowaniem. Eksperymentalna usługa aktualizacji pozostanie wyłączona.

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

Obsługiwane wersje do zmiany konfiguracji: SoundTouch 20/30 (SCM, SM2) lub Portable (SCM) z oprogramowaniem `27.0.6.46330.5043500`.

</details>

## Włącz pierwszą stację

1. Otwórz w przeglądarce `http://192.168.1.50:1328`. Zastąp przykładowy adres IP adresem Raspberry Pi lub komputera, nie radia. Zostaw port 1328.
2. Rozpocznij wyszukiwanie w kreatorze konfiguracji. Sprawdź pomieszczenie i model.
3. W zgodnych modelach zmiany wyglądu wyświetlacza i logo startowego są domyślnie zaznaczone. Aby zachować obecne oprogramowanie wszystkich wybranych odbiorników, wybierz **Bez poprawek**. Wcześniejsze zmiany zostaną zachowane.
4. Sprawdź podsumowanie, potwierdź i poczekaj na wynik dla każdego radia. W trybie **Easy** otwórz pilota, sprawdź głośność i wybierz stację.

**Nie słychać muzyki?** Sprawdź pokój, głośność i źródło dźwięku. Upewnij się, że radio nie jest wyciszone, i wypróbuj inną stację. Jeśli na liście brakuje radia, sprawdź, czy jest w tej samej sieci co Raspberry Pi lub komputer, i ponów wyszukiwanie. Przycisk **?** otwiera pomoc dla bieżącej strony.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) działa tylko podczas ograniczonych czasowo sesji testowych, nie jako stały odbiornik. Instalowanie aktualizacji z przeglądarki również jest funkcją eksperymentalną.

[Zmiany](../../CHANGELOG.md) · [Instrukcja konfiguracji](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
