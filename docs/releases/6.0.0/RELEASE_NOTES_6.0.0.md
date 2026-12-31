# BASSWIESN 6.0.0

Start with the [installation instructions](../../../README.md#quick-install).
The [language selector](../../../README.md) opens a guide in any of the 28
interface languages. The About page includes the full project story in each.
Read [Using DLNA](../../DLNA_GUIDE.md) or open the Media/NAS setup guide
to connect a local music library. Automatic updates and AirPlay 2 stay in LAB.

## What changed since the 5.x releases

- On narrow screens the tutorial heading scrolls with the current step,
  so a long heading cannot cover the instructions.
- Conversion of a local ADTS AAC file reports an incomplete final frame
  even if the decoder has already produced some sound.
- The temporary AirPlay receiver leaves a replaced metadata pipe untouched
  and reports that cleanup needs attention. AirPlay 2 remains in LAB.

- **Preset protection:** if a station already occupies another button, the
  write is blocked before the radio can move it. Choose a different station.
- **Restarts:** missing sources alone trigger a short read-only recheck.
  If a radio returns at a different volume, check the level before playback.
  BASSWIESN does not send a volume correction or repeat the restart.

- **Group alarms:** leave volume blank to keep each room’s level. Zero
  is an explicit setting. For independent rooms, check each result if only
  part of the schedule started. Automatic group shutdown is not supported.
- **Listening history:** unreadable timestamps are isolated instead of
  blocking other rooms. The original entries are not silently rewritten.

- **Remotes:** saved presets show their station names when the assignment
  is unambiguous. A confirmed read can update the room's offline indicator
  without another scan. Late results do not replace newer connection or
  title information. A missing mute flag is unknown, not confirmation of sound.
  Checking several rooms at once releases database connections while waiting
  for the radios. A reply from a previous address cannot confirm a new one.
- **Connection history:** a lost connection after standby does not establish
  a playback failure. LAB shows samples from existing background checks.
  No measurements means no verdict. The manual preset check now uses the
  saved playback destination and distinguishes timeouts from HTTP errors.

- **[Radio hub](../../LAB_RADIO_TOOLS.md) (LAB):** review a room’s playback,
  music diary and network history, edit groups or schedule alarms and sleep
  timers. The server runs enabled hub rules even with the browser closed,
  as long as LAB mode stays active. Opening the hub does not search for radios.
- **Search and status:** Music Assistant previews now include different
  result types instead of filling the list with tracks first. A successful
  playback history refresh no longer shows a spurious dashboard error.

- **[Radio tools](../../smart-lab.md) (LAB):** read setup, clock brightness
  and supported mono status. Review battery and amplifier faults or compare
  saved Wi-Fi, zone clock and buffering reports from up to four rooms.
  The last matching station is shown for reference only.
  A failed status read no longer triggers the shutdown for a rejected start.
- **Provider and player:** service reports now recognize the radio's
  availability flag. Both remotes check reported presets and mark explicit
  ads. LAB can request a timeout or metadata policy for one direct stream.
  Seek, notification and mono/stereo previews do not control the radio.
- **Live radio:** if the stream ends, opt-in recovery can select the same
  station once after checking the session. A manual pause or stop takes
  priority. This is not a six-hour timer or a guarantee of gapless playback.
- **Backup stream (LAB):** select a second direct stream saved under the
  same station name. Use it on HTTP 404 or 410, or choose to offer both
  checked streams to the player for one start. Neither replaces a preset.
  A switch during playback is not guaranteed.
- **Listening:** both remotes can show the current preset and time left
  when the source provides enough information. Return from standby is disabled
  in the LAB listening workbench and radio tools because the radio can exceed
  the volume limit as it wakes. Switch it on yourself, check the volume and
  confirm the station under **Listening workbench → Recently listened**.
- **Radio inspector (LAB):** check why a stream stopped, distinguish
  Bluetooth status from stereo assignment, preview balance and browse a
  supported [radio library](../../native-media.md). Favorites stay local.
- **Setup and remotes:** setup waits for the required control endpoints after
  reboot. Each radio has a final report for settings, optional patches and
  server addresses. Switching rooms discards late answers from the previous radio.
  Multiroom reports grouping and station playback separately.
  If a restore reply is lost, reload the page and check the job before
  trying again. A late cancellation reply cannot replace the final result.
- **Daily use:** the mobile menu exposes the pages of the selected mode.
  Alarm previews stay silent. In LAB, an optional evening limit can lower a
  loud room for a station or preset start without raising a quiet one.
- **Diagnosis:** read saved network, provider, stream, playback, metadata
  and reporting checks for each radio without contacting it. Missing
  observations do not count as successful checks.
- **Server storage (LAB → Diagnostics):** preview cleanup and confirm within one
  minute. The server checks retention again and may delete older support bundles.
- **Reconnect:** refreshing a known radio clears its previous waiting period
  when the identity matches. An error reply or a different radio at the old
  address cannot clear it.
- **Display and boot lettering:** **No patches** preserves existing patches.
  Optional installation and removal recheck backups and the reboot. Language
  and standby clock are checked together on supported models. Saving a LAB
  plan is not an installation. See the [patch guide](../../RADIO_PATCHES.md).
  Verified restoration and removal of temporary files are separate results.
- **Local diagnosis:** with admin sign-in enabled, service previews load over
  the signed-in web connection. They do not generate a radio callback.
  The [offline Wi-Fi reader](../../../modules/radio-patches/wifi/README.md#correlate-an-outage-without-contacting-a-router)
  compares channel switches and registrations in a saved log. It does not
  connect to your router or install a repair.
- **DLNA:** In Standard or LAB, open **Media/NAS** and enable the library
  (off by default). Enter a server description URL or start an IPv4 search.
  There is no automatic scan. Connect the server, choose a track and select
  **Add to stations**. While enabled, imported tracks play from **Stations**
  in all three modes, including Easy. The local queue and NAS probes stay in LAB.
- **Formats and display:** Pick a version if your server offers alternatives.
  The relay supports selected MP3, AAC/HE-AAC, FLAC, PCM WAV, M4A (AAC/ALAC),
  Ogg Vorbis and standard WMA files. It checks track identity after a rescan
  and accepts multiple artist credits and cover alternatives. The patched
  display shows DLNA, title, artist and the clock. Finishing a file does not
  trigger live-radio reconnection.
- **AirPlay LAB** stages temporary stations for all selected rooms together.
  It batches logging for radio reads and can stop group creation before
  the first write. Repeated echoes of the same volume step during mute
  are filtered within the feedback window. Buffering is unchanged.
  Offline checks do not establish a faster audible start.
  For new source mismatches, open **Problems & help → Technical details**
  to see which check failed and what the radio reported.

## Known limitations

Earlier supervised setup runs with network credentials retained covered a
SoundTouch 30 SCM, a SoundTouch 20 SM2 and two Portables SCM on firmware
27.0.6.46330.5043500. Preset storage, restart and restoration were checked
on these three device families. Check the volume again after a restart:
firmware may change it. These observations are not a fresh 6.0.0 hardware
certification, a factory reset test, or a test of every variant. In particular,
they do not cover the 20 SCM, 30 SM2 or every individual display/boot patch
and rollback combination. To keep firmware unchanged select **No patches**.

On one SoundTouch 30 running 27.0.6.46330.5043500, short listening tests
confirmed 79 of 84 imported variants of one recording. Four additional test
files were rejected before import. On that exact model and build, BASSWIESN
now blocks the five failed stereo profiles: 24-bit FLAC at 44.1, 48 or 88.2 kHz
and 24-bit PCM WAV at 44.1 or 48 kHz. Choose a 16-bit version. No automatic
conversion takes place. These results do not certify every model or server.
For formats, MP3 bitrates and listening results, open **About** or **Media/NAS**
and expand **Technical specifications · Audio formats**. The [DLNA guide](../../dlna-library.md#verification)
explains the tests. The five restrictions do not apply to 24-bit ALAC.

AirPlay and automatic update installation remain **LAB** features.
Some radios can still report the previous station while waiting for the
new one. A private AirPlay 2 test now supplies the station details first,
keeping audio silent until the radio confirms the new source, playback and
volume. On 30 December 2026, one SoundTouch 30 played Apple Music, showed
the first title, resumed after a pause and displayed the next track.
The radio returned to standby and the temporary receiver closed.

This startup option is off by default and requires a separate test receiver.
Two-room trials with shorter buffering produced an echo. One supervised
long-buffer trial was synchronous. That is not production acceptance.
The normal installation does not start an AirPlay receiver.

## Check the package

Use the archive and `SHA256SUMS` from the same official GitHub release. In
a new directory containing only these files, run each command in order.
Stop if the checksum fails. A checksum alone does not authenticate the sender.

```bash
sha256sum -c SHA256SUMS
tar -xzf basswiesn-docker-release-6.0.0.tar.gz
cd basswiesn-release
```

Follow the [setup guide](../../../SETUP_READ_HERE.md) for your installation.
Back up existing data and configuration before upgrading. Check that the
running application reports 6.0.0 and “Stable Release”.

## Deutsch

[Einstieg und Installation](../../readme/de.md) · Die Geschichte des Projekts
und die DLNA-Einrichtungshilfe sind in allen 28 Sprachen verfügbar.

Auf schmalen Bildschirmen scrollt die Überschrift in der Schrittanleitung
mit, damit sie den Text nicht verdeckt. Bei lokalen AAC-Dateien im ADTS-Format
erkennt die Umwandlung auch ein abgeschnittenes letztes Audiopaket. Wurde
die Metadatenleitung des vorübergehenden AirPlay-Empfängers ausgetauscht,
lässt BASSWIESN sie beim Beenden unangetastet und meldet den Prüfbedarf.

Bei früheren Tests mit erhaltenem WLAN wurden SoundTouch 30 SCM, 20 SM2
und Portable SCM neu eingerichtet. Das ist keine neue Hardwareabnahme für
6.0.0, kein Test eines vollständigen Werksresets und keine Freigabe aller
Einzelpatches. Prüfe nach einem Neustart den Pegel erneut. Wähle **Keine
Patches**, wenn du die Firmware unverändert lassen möchtest.

Nach einem Streamende
kann die aktivierte Wiederverbindung denselben Sender einmal neu auswählen.
Ein bewusstes Pausieren oder Stoppen bleibt erhalten. Das Setup wartet nach
dem Neustart auf die benötigten Radiofunktionen. Beim Raumwechsel verwirft
die Fernbedienung verspätete Antworten des vorherigen Radios.
Wenn die Antwort zum Rückbau fehlt, erst die Seite neu laden und den Auftrag
prüfen. Eine verspätete Abbruchmeldung überschreibt das Ergebnis nicht mehr.
Hinweise verdecken auf dem Smartphone nicht länger die Menüleiste.

Ist der Sender schon auf einer anderen Taste gespeichert, blockiert BASSWIESN
den Schreibvorgang, damit das Radio ihn nicht verschiebt. Fehlen direkt nach
einem Neustart nur einzelne Quellen, prüft BASSWIESN sie erneut. Hat sich
der Pegel geändert, prüfe die Lautstärke vor dem Abspielen direkt am Gerät.
BASSWIESN verändert sie nicht und wiederholt den Neustart nicht.

Bei Gruppenweckern behält jeder Raum seine Lautstärke, wenn du das Feld
leer lässt. Null ist ein ausdrücklich gewählter Wert. Bei getrennten
Räumen siehst du auch nach einem Teilfehler, welche Starts bestätigt sind.
Ein automatisches Abschalten der Gruppe ist nicht vorgesehen.
Unlesbare Zeitangaben im Hörverlauf blockieren die anderen Räume nicht
mehr. Die Originaldaten bleiben erhalten.

Unter **LAB → [Radiozentrale](../../LAB_RADIO_TOOLS.md)** findest du die
Wiedergabe, das Musik-Tagebuch und den Netzwerkverlauf pro Raum. Dort kannst
du Gruppen bearbeiten und Wecker oder Einschlaftimer einrichten. Aktivierte
Regeln laufen auch bei geschlossenem Browser, solange der LAB-Modus aktiv ist.
Das Öffnen startet keine Radiosuche. Die Suche in Music Assistant zeigt
unterschiedliche Trefferarten nebeneinander. Das Dashboard meldet nach dem
erfolgreichen Laden der Wiedergabestatistik keinen falschen Fehler mehr.

Mit aktiver Anmeldung lädt die Oberfläche Dienstvorschau und Anfrageverlauf
über denselben Webzugang. Eine fehlende Vorschau bedeutet keinen Dienstausfall.
Die Abschlussprüfung zeigt Einstellungen, optionale Patches und Serverziele
je Radio. Im Status sind sechs gespeicherte Prüfungen ohne erneute Anfrage
ans Radio abrufbar. Unter LAB → Diagnose gilt die Vorschau zur
Serverbereinigung eine Minute. Erst nach
Bestätigung werden die Aufbewahrungsregeln erneut geprüft; ältere
Supportpakete können dabei gelöscht werden. Im LAB kannst du für einen
Start bei HTTP 404 oder 410 einen zweiten direkten Stream desselben
Sendernamens auswählen. Die Presets bleiben unverändert.
Alternativ kannst du dem Radio für einen Start beide geprüften Streams
anbieten. Ob der Player bei einem Abbruch selbst wechselt, ist noch offen.

Unter **LAB → Radio-Werkzeuge** kannst du Einrichtung, Helligkeit der
Standby-Uhr und, sofern unterstützt, den Mono-Status abfragen. Die
Auswertung erkennt gespeicherte Akku- und Verstärkerfehler und vergleicht
WLAN-, Gruppen- und Puffermeldungen aus bis zu vier Räumen. Ein eindeutig
zugeordneter letzter Sender aus der Radioliste wird nur angezeigt.
Eine fehlgeschlagene Statusabfrage löst keinen Stopp wegen eines vermeintlich
abgelehnten Starts mehr aus.

Die Dienstprüfung erkennt jetzt die Verfügbarkeitsangaben des Radios.
Für einen direkten Stream lassen sich im LAB einmalig Wartezeiten und
Metadatenvorgaben testen. Spulen, Klingel und Mono/Stereo sind Vorschauen
ohne Steuerung am Radio. Beide Fernbedienungen markieren ausdrücklich
gemeldete Werbung und prüfen die vom Radio genannte Presetnummer.

Beide Fernbedienungen zeigen bei eindeutiger Zuordnung die Sendernamen
auf den Presettasten, das aktuelle Preset und bei bekannter Dauer die
Restzeit. Fehlt die Rückmeldung zur Stummschaltung, bleibt sie unbekannt.
Eine bestätigte Verbindung kann die Offline-Anzeige ohne erneute Suche
aufheben. Verspätete Antworten sollen weder eine bestätigte Rückkehr
noch neuere Titelinformationen überschreiben.
Bei gleichzeitiger Abfrage mehrerer Räume bleiben Datenbankverbindungen
nicht während der Wartezeit auf die Radios belegt. Die Antwort der alten
Adresse bestätigt nach einem Adresswechsel nicht den neuen Standort.

Ein Verbindungsverlust nach Standby ist kein Beleg für abgebrochene
Musik. Der Netzwerkverlauf im LAB nutzt vorhandene Hintergrundabfragen.
Ohne Messung bleibt der Zustand unbekannt. Die manuelle Preset-Prüfung
nutzt die gespeicherte Wiedergabeadresse und unterscheidet eine
Zeitüberschreitung von einem HTTP-Fehler.

In der Hör-Werkstatt und den
Radio-Werkzeugen ist die Rückkehr aus dem Standby gesperrt: Beim Aufwachen
kann das Radio die Lautstärkegrenze überschreiten. Schalte es selbst ein,
prüfe die Lautstärke und bestätige den Sender unter **Zuletzt gehört**.
Der Radioinspektor unterscheidet Fehler beim Abspielen von einem
abgelaufenen Inaktivitätstimer. Er zeigt Bluetooth-Status, Stereokanal und
eine Balance-Vorschau, sofern das Gerät diese Werte meldet. Bei passender
Quelle lässt sich die Radiobibliothek durchsuchen. Gespeicherte Favoriten
bleiben in BASSWIESN.

Beim Aktualisieren entfällt die bisherige Wartezeit, sobald sich das richtige
Radio wieder meldet. Bei einer anderen Geräte-ID bleibt die Sperre bestehen.
Das normale Setup behält vorhandene Patches bei. Einbau und Rückbau prüfen
Sicherung und Neustart erneut. Bei Geräten mit Display liest BASSWIESN Sprache
und Standby-Uhr nach der letzten Änderung gemeinsam zurück. Ein gespeicherter
LAB-Plan allein ändert nichts am Radio.
Die Wiederherstellung der Originalanzeige und die anschließende
Speicherbereinigung werden getrennt ausgewiesen.

Mit `tools/wifi_incident.py` kannst du einen vorhandenen WLAN-Export lokal
auswerten. Das Werkzeug verbindet sich nicht mit dem Router. Es zeigt
zeitliche Zusammenhänge, keine bewiesene Fehlerursache.

**Musik vom NAS:** Schalte in Standard oder LAB unter **Musikbibliothek**
die DLNA-Bibliothek ein. Sie ist zunächst ausgeschaltet. Gib die Adresse
der Serverbeschreibung ein oder starte selbst die IPv4-Suche. BASSWIESN
durchsucht das Netz nicht automatisch. Verbinde den Server, wähle einen
Titel und klicke auf **Zur Senderliste hinzufügen**. Solange die Bibliothek
eingeschaltet ist, kannst du gespeicherte Titel auch in Easy abspielen.
Die lokale Warteschlange und die NAS-Diagnose am Radio bleiben im LAB.

Das angepasste Display zeigt DLNA, Titel, Interpret und Uhr. Am Dateiende
wird der Titel nicht automatisch wiederholt. Die Wiederverbindung bleibt
Live-Radio vorbehalten. Bietet der Server mehrere Formate an, wählst du die
Fassung selbst. Je nach Audioprofil sind MP3, AAC/HE-AAC, FLAC, PCM-WAV,
M4A (AAC/ALAC), Ogg Vorbis und Standard-WMA möglich.

Auf einem SoundTouch 30 mit Firmware 27.0.6.46330.5043500 waren beim
kurzen Hörtest 79 von 84 importierten Varianten derselben Aufnahme hörbar.
Vier weitere Testdateien wurden schon vor dem Import abgewiesen. Nur für
diese Modell- und Firmwarekombination sperrt BASSWIESN die fünf
fehlgeschlagenen Stereoprofile: FLAC mit 24 Bit bei 44,1, 48 oder 88,2 kHz
und PCM-WAV mit 24 Bit bei 44,1 oder 48 kHz. Wähle eine 16-Bit-Fassung.
Es gibt keine automatische Umwandlung. Die Ergebnisse gelten nicht pauschal
für andere Radios oder Server. Die fünf Sperren gelten nicht für 24-Bit-ALAC.
Formate, MP3-Bitraten und Hörtestergebnisse findest du unter **Technische
Daten · Audioformate** in **Über BASSWIESN** und in der **Musikbibliothek**.
Weitere Details: [DLNA-Testbericht auf Englisch](../../dlna-library.md#verification).

Beim AirPlay-Test werden die
vorübergehenden Sendereinträge der ausgewählten Räume gemeinsam vorbereitet.
Das LAB bündelt Protokolleinträge zu Lesezugriffen und berücksichtigt einen
Stopp vor der ersten Gruppenänderung. Wiederholte Rückmeldungen derselben
Lautstärkestufe heben die Stummschaltung im kurzen Rückmeldefenster nicht
mehr auf. Der Puffer bleibt gleich; ein schnellerer Tonstart ist nicht belegt.
Bei neuen Abweichungen der AirPlay-Quelle zeigt **Probleme & Hilfe →
Technische Details**, bei welcher Prüfung das Radio welchen Zustand meldete.

Beim Start kann das Radio noch den vorherigen Sender melden, während es auf
die Angaben zum neuen wartet. Im privaten AirPlay-2-Test liefert BASSWIESN
deshalb zuerst die Senderdaten. Der Ton bleibt gesperrt, bis das Radio die
neue Quelle, die Wiedergabe und die Lautstärke bestätigt. Am 30. Dezember
2026 bestätigte ein Hörtest mit Apple Music auf einem SoundTouch 30 die
Wiedergabe und das Fortsetzen nach einer Pause. Die Titelanzeige stimmte
beim ersten Lied und nach dem Titelwechsel. Anschließend kehrte das Radio
in den Standby zurück und BASSWIESN beendete den Testempfänger.

Diese Startoption ist standardmäßig aus und erfordert einen separaten
Testempfänger. Beim Test mit zwei Räumen war mit kurzem Puffer ein Echo
hörbar, mit langem Puffer einmal keines. Das reicht nicht für eine allgemeine
Freigabe. Die normale Installation
startet keinen AirPlay-Empfänger. AirPlay und die automatische
Update-Installation bleiben im LAB.

Vor dem Upgrade Daten und Konfiguration sichern. Das offizielle Installationspaket mit der
zugehörigen Prüfsumme [wie oben beschrieben](#check-the-package) prüfen.
Bei einer Abweichung nicht installieren.
