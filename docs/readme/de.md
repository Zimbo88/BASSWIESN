# BASSWIESN 6.0.0 · 🇩🇪 Deutsch

[🌐 Alle 28 Sprachen](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Steuere deine Bose SoundTouch-Radios vom Handy oder PC aus. BASSWIESN läuft im Heimnetz. Der Server muss eingeschaltet bleiben, den Browser kannst du schließen. Das Projekt ist unabhängig von Bose.

## Neuinstallation

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Verbinde Server und Radios mit demselben privaten Netz. Gib keine Ports im Internet frei. Für Download und Aufbau des Docker-Images brauchst du Internet. Kopiere den ganzen Block in ein Bash-Terminal. Er prüft die Datei vor dem Entpacken und lässt den experimentellen Update-Dienst ausgeschaltet.

**[Schon installiert?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Starte keine zweite Instanz. Sichere bei gestopptem Server `.env` + `data/` und folge der verlinkten Anleitung.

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

## Das erste Radio einrichten

1. Öffne nach dem Start z. B. `http://192.168.1.50:1328`. Ersetze die Beispiel-IP durch die Adresse des Servers, nicht des Radios.
2. Starte die Suche in der Einrichtung selbst. Prüfe Raum und Geräteprofil. Für kritische Änderungen gelten genaue Vorgaben: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Unbekannte Kombinationen bleiben schreibgeschützt.
3. Display und Startlogo sind auf passenden Modellen vorausgewählt, aber optional. Wähle **Keine Patches**, um die Firmware zu belassen. Bereits installierte Änderungen bleiben erhalten.
4. Prüfe die Vorschau, bestätige den Auftrag und warte auf das Prüfergebnis für jedes Radio. Ein gesendeter Befehl allein bestätigt keine Änderung.

## Musik hören

**Easy:** Wähle in der Fernbedienung einen Raum, prüfe die Lautstärke und starte einen Sender. Du kannst die sechs Presettasten belegen und Räume unter Multiroom gruppieren. Prüfe danach die Pegel erneut.

**Standard → Medien/NAS:** Aktiviere die [DLNA](../DLNA_GUIDE.md)-Bibliothek, verbinde deinen Medienserver und füge einen Titel zu den Sendern hinzu. Dort kannst du ihn auch in Easy abspielen, solange die Bibliothek aktiv ist. Die Datei bleibt auf dem NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) läuft nur in einem zeitlich begrenzten Test. Es entsteht kein dauerhafter Empfänger. Auch die Installation von Updates über die Oberfläche ist experimentell.

Fehlt ein Radio? Prüfe, ob es im selben Netz ist, und suche erneut. Bei einem stummen Sender prüfe zuerst Lautstärke und Quelle. Die Hilfe hinter **?** erklärt die jeweilige Ansicht.

[Änderungen](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
