# BASSWIESN 6.0.0 · 🇩🇪 Deutsch

[🌐 Alle 28 Sprachen](../../README.md#languages) · [English](../../README.md) · [Download](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**Morgens in der Küche einfach auf die 1 drücken und der Lieblingssender läuft.** Mit BASSWIESN belegst du die sechs Tasten deines Bose SoundTouch selbst. Das Handy brauchst du zum Einrichten, danach kann es in der Tasche bleiben.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Raumübersicht mit drei Beispielradios"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Handy-Fernbedienung mit sechs gespeicherten Sendern"></a>
</p>

## Was kann ich damit machen?

- **Radio hören:** Suche einen Internetradiosender, probiere ihn aus und speichere ihn auf einer Taste. Du kannst jedem Radio eigene Favoriten geben oder die Belegung kopieren.
- **Vom Sofa aus bedienen:** Öffne die Fernbedienung im Browser deines Handys, Tablets oder Computers. Wähle einen Raum, ändere die Lautstärke oder schalte das Radio in Standby. Du brauchst keine zusätzliche Handy-App.
- **In mehreren Räumen hören:** Verbinde zum Beispiel Küche und Wohnzimmer unter **Multiroom**. Später kannst du die Gruppe wieder auflösen. Prüfe beim Gruppieren kurz die Lautstärke in beiden Räumen.
- **Den Titel sehen:** Auf passenden Displays kannst du Sender, Uhrzeit und, wenn der Sender die Daten liefert, Titel und Interpret anzeigen lassen.
- **Eigene Musik hören:** Unter **Standard → Medien/NAS** kannst du einzelne Titel von deinem [Musikserver zu Hause](../DLNA_GUIDE.md) zu den Sendern hinzufügen. Die Dateien bleiben auf deinem Netzwerkspeicher.

## Was brauche ich dafür?

Einen Raspberry Pi oder Linux-Rechner im selben Heimnetz wie deine Radios. **Der Rechner muss beim Hören eingeschaltet bleiben.** Das Browserfenster kannst du schließen. Für die Installation und Internetradio brauchst du Internet. Gib BASSWIESN nicht im Internet frei.

Die Einrichtung unterstützt bestimmte Ausführungen von **SoundTouch 20, 30 und Portable**. BASSWIESN prüft das Modell und die Software im Radio. Bei anderen Geräten wie dem SoundTouch 10 kannst du Informationen ansehen, aber die Einrichtung nicht ändern.

<details>
<summary>Welche Geräteversionen passen genau?</summary>

SoundTouch 20 und 30 (SCM oder SM2) sowie SoundTouch Portable (SCM) mit der Firmware `27.0.6.46330.5043500`. Auch die genaue Hardwareausführung muss passen.

</details>

## Los geht’s

**[Schon installiert?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Starte keine zweite Kopie. Stoppe vor einem Update die bisherige Installation und sichere `.env` und `data/`, damit deine Sender und Einstellungen erhalten bleiben.

<details>
<summary><strong>Zum ersten Mal installieren: Befehle für den Raspberry Pi oder Linux-Rechner anzeigen</strong></summary>

Du brauchst 64-Bit-Linux (ARM64 oder x86-64), Docker Engine mit Docker Compose v2, mindestens 2 GiB freien Speicher sowie Bash, curl, tar und sha256sum.

Öffne auf diesem Rechner ein Terminal und füge den ganzen Block ein. Die Befehle laden das Paket herunter, prüfen es vor dem Entpacken und starten BASSWIESN. Bei einer Fehlermeldung nicht fortfahren. Der experimentelle Update-Dienst bleibt aus.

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

1. Öffne im Browser die Adresse, die nach der Installation angezeigt wird, z. B. `http://192.168.1.50:1328`. Ersetze die Beispieladresse vor dem Doppelpunkt durch die IP deines **Rechners**, nicht die des Radios.
2. Starte unter **Einrichtung** die Suche und wähle dein Radio aus. Prüfe Raum und Modell.
3. Bei passenden Radios sind die neue Displayansicht und das Startlogo vorausgewählt. Wenn die Software auf allen ausgewählten Radios unverändert bleiben soll, wähle unter **Einrichtungsart** die Option **Ohne Patches**. Schon installierte Änderungen bleiben erhalten.
4. Lies die Vorschau, bestätige die Einrichtung und warte auf das Ergebnis für jedes Radio. Öffne dann in **Easy** die Fernbedienung, prüfe die Lautstärke und wähle einen Sender.

**Kein Ton?** Prüfe zuerst Raum, Lautstärke und Stummschaltung. Probiere einen zweiten Sender. Fehlt ein Radio, prüfe das gemeinsame Heimnetz und suche erneut. Über **?** bekommst du Hilfe zur aktuellen Seite.

**LAB** ist zum Ausprobieren da. [AirPlay 2](../airplay-timed-runtime.md) funktioniert hier nur in zeitlich begrenzten Tests. Auch die Installation von Updates im Browser ist experimentell.

BASSWIESN ist ein unabhängiges Projekt und kein Angebot von Bose.

[Was ist neu?](../../CHANGELOG.md) · [Einrichtung im Detail](../../SETUP_READ_HERE.md) · [MIT-Lizenz](../../LICENSE)
