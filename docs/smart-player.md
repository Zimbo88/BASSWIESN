# Fernbedienung: Presets, Werbung und Spulvorschau

Die Hauptansicht und die kompakte Fernbedienung zeigen die letzte Abfrage
des ausgewählten Radios. **Aktualisieren** liest den Zustand erneut. Ohne
neue Abfrage läuft die angezeigte Zeit nicht weiter.

## Welches Preset ist ausgewählt?

„Radio meldet: Preset 3“ bedeutet, dass das Radio die Nummer im aktuellen
`ContentItem/preset` genannt hat und Quelle, Konto und Inhalt zum aktuell
ausgelesenen Platz 3 passen. Damit lassen sich auch zwei Plätze mit demselben
Inhalt unterscheiden. Ohne gemeldete Nummer erscheint „Auswahl: Preset 3“
nur bei genau einem inhaltlichen Treffer. Bei einer widersprüchlichen,
fehlenden oder ungültigen Zuordnung bleibt die Markierung aus. Die Nummer 0
ist kein Preset. Keine der Anzeigen beweist einen physischen Tastendruck.

Im **LAB → Radio-Inspektor → Nächste Änderung beobachten** kann man die
Auswahl direkt beim Wechsel prüfen. Nach dem Start am Radio ein Preset
wählen. Der Inspektor wartet einmalig auf das erste Ereignis. Meldet
`nowSelectionUpdated` eine Nummer, schließt er die Verbindung und prüft
den gemeldeten Inhalt gegen die laufende Auswahl und den Speicherplatz.
Bei abweichenden Angaben erscheint keine bestätigte Nummer. Eine andere
erste Meldung, etwa eine Lautstärkeänderung, beendet die Beobachtung ebenfalls.
Der Inspektor überträgt keine Rohdaten des Ereignisses in die Anzeige.

## Werbepause

Nur ein ausdrückliches, leeres `isAdvertisement`-Element im aktuellen
Wiedergabestatus löst die Kennzeichnung „Werbung“ aus. Die Fernbedienungen
blenden dabei Musiktitel, Interpret und Titelfortschritt aus. Der Sender
bleibt erkennbar. Sobald die Kennzeichnung beim nächsten Lesen fehlt,
erscheinen wieder die dann gemeldeten Titeldaten. Die Anzeige verändert
weder Ton noch Verlauf, Firmware oder physisches Radiodisplay.

## Nur LAB: Spulen ausprobieren

Bei einem eindeutig identifizierten, laufenden oder pausierten
On-Demand-Titel mit bestätigter Spulfähigkeit und gültiger Laufzeit
erscheint unter dem Fortschritt eine **lokale Vorschau**. Mit dem Regler
und den Tasten −10 s / +10 s lässt sich eine Zielzeit bis zur letzten
vollen Sekunde wählen. Die ausgelesene Position darüber bleibt unverändert.
Beim nächsten Lesen ersetzt der Radiostand die Vorschau. Bei Live-Radio,
Werbung oder fehlender Titel-ID gibt es keinen Spulregler.

**Die Vorschau sendet keinen Sprung an das Radio.** Der rekonstruierte
PlayerService beschreibt zwar `TrackControl` mit `SEEK_TO_TIME` und
`startSecond`, aber keinen verifizierten HTTP-Schreibweg. Die SoundTouch
Web API vom 01.04.2026 beschreibt in §13.1.12 die Auswahlmeldung, jedoch
keinen passenden Spulbefehl. Die App probiert keine vermuteten Endpunkte
aus und meldet das lokale Ziel nie als bestätigte Geräteposition.

Offline prüfen: `.venv/bin/python -m pytest -q tests/test_smart_player.py tests/test_smart_player_browser.py`.
