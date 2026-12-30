# Mono und Stereo im Browser vergleichen

Im LAB unter **Kanaltest im Browser** zuerst die Lautstärke des
Wiedergabegeräts niedrig einstellen und dann **Stereo und Mono vergleichen**
drücken. Der Vergleich dauert knapp zwei Sekunden:

1. **Stereo:** Ein tieferer Prüfton beginnt links, ein höherer rechts.
   Die Töne überlappen sich kurz.
2. **Mono:** Dieselben Töne laufen noch einmal. Beide Ausgänge erhalten
   denselben Mittelwert aus linkem und rechtem Kanal: `(L + R) / 2`.

Mit **Stopp** oder **Vorschau stumm** lässt sich der Vergleich abbrechen.
Das Aufheben der Stummschaltung startet ihn nicht neu. Wird die Ansicht
geschlossen oder der Tab ausgeblendet, endet die Vorschau ebenfalls.

Der Browser erzeugt die Prüftöne lokal mit Web Audio. Sie enthalten keine
Musik, laden keine Dateien und benötigen weder Mikrofon noch Serverzugriff.
Die maximale digitale Amplitude ist auf 0,016 begrenzt. Die hörbare
Lautstärke hängt vom Ausgabegerät ab. Dessen Lautstärke, Stummschaltung
und Kanalzuordnung bleiben unverändert.

Der Test schaltet **kein SoundTouch-Radio** um und prüft nicht, ob es einen
Mono-Modus unterstützt. Ein einzelner Lautsprecher oder eine bereits aktive
Mono-Ausgabe am Computer kann den Unterschied unhörbar machen.

Offline prüfen: `.venv/bin/python -m pytest -q tests/test_smart_stereo_browser.py`.
Die Tests rendern in Chromium und WebKit ausschließlich in den Speicher.
