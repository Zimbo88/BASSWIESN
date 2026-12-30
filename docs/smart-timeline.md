# LAB · WLAN, Multiroom und Latenz

Die Zeitleiste wertet **gespeicherte Meldungen** aus. Sie fragt keine Geräte ab und
ändert weder WLAN noch Gruppen, Latenz oder Wiedergabe. Sie ist kein Live-Monitor
und misst keinen akustischen Zeitversatz zwischen Lautsprechern.

## Bedienung

1. Einen möglichst kurzen, chronologischen Ausschnitt aus einem Radio wählen.
   Für einen Vergleich pro Radio je eine Datei aus demselben Zeitraum verwenden.
   Zugangsdaten, Adressen und private Metadaten vorher entfernen.
2. In LAB den Text einfügen oder bis zu vier UTF-8-Dateien wählen (insgesamt
   256 KiB). Die Reihenfolge der Auswahl bestimmt die Nummern „Radio 1“ usw.
3. „Zeitleiste auswerten“ sendet die Inhalte je Datei einzeln an den eigenen
   BASSWIESN-Server. Die Auswahl allein löst keine Anfrage aus. Die Auswertung
   speichert die Inhalte nicht. „Eingaben löschen“ leert Felder und Ergebnis.
4. Die letzte **gemeldete** Zonenuhr je Datei vergleichen. Darunter die
   Zeitleisten aufklappen und die Zeilen im eigenen Original nachschlagen.
   Ein fehlender Befund bedeutet „unbekannt“, nicht „störungsfrei“.

## Eingaben und Befunde

Unter **Weitere Systemmeldungen** erscheinen vollständige
HSM-Protokollzeilen von BoseApp, für die die Zeitleiste keinen eigenen
Eintrag erzeugt. Die Liste zeigt Anzahl, erste und letzte Zeilennummer
je Kategorie, keine Namen aus dem Protokoll. Sie zählt Vorkommen, nicht
unabhängige Vorfälle. Auch ein mehrfach gemeldeter Status kann normal sein.
Die separate Analyse zusammenhängender Ereignisse kann dieselben Zeilen
beispielsweise für einen Standby-Wechsel auswerten.

Die Kategorien unterscheiden Systemsteuerung, Displaysteuerung und
WLAN-Einrichtung. Bei der Systemsteuerung steht etwa KEY für einen
Tastenvorgang. Ein langer Tastendruck beweist weder einen zweiten
Programmplatz noch eine erfolgreiche Speicherung. AUDIO bezeichnet eine
Audiomeldung und ist kein Nachweis hörbarer Musik.

Das ist **kein vollständiger Katalog** der internen Nachrichten. Ein
Vergleich der Firmwarefamilie 27.0.6 ergab je 547 verschiedene eigenständige
Namen in elf BoseApp-Abbildern (ASCII-Zeichenketten nach dem Muster
`^EVT_[A-Z0-9_]+$`, je Abbild dedupliziert). Ein Name im Programm sagt
nichts darüber aus, ob das jeweilige Modell die Nachricht erzeugt, ob
sie protokolliert wird oder wie sie verarbeitet wird. APServer,
BatteryMonitor und XML-Updates verwenden auch ganz andere Formate.

- **Akku:** Fehler beim Lesen von Temperatur, Spannung, Restladung,
  Herstellerkennung, Fehlercode und Netzteilsignal bleiben von einem
  tatsächlich gemeldeten Fehlerzustand getrennt. Eine nicht lesbare
  Temperatur ist keine Überhitzung, ein fehlender Fehlercode keine
  Entwarnung. Die Meldung über das Verlassen des Überspannungszustands
  wird nicht als neuer Fehler gezählt. Siehe auch
  [Grenzen der Akkudiagnose](firmware-accessories.md#what-a-battery-software-check-tells-you).

- **WLAN:** XML-Dokument `networkInfo` mit `interfaces/interface`, `updates`
  mit direktem `connectionStateUpdated` oder ein einzelnes solches Ereignis.
  Alternativ vollständige XML-Frames je Protokollzeile. Die Attribute `state`,
  `signal` und `up` folgen den Firmware-Deskriptoren
  `SoundTouchInterface/NetworkService.proto` und `Updates.proto`.
  Signalstufen sind Kategorien, keine dBm oder Prozentwerte. Die Zeitleiste
  erkennt auch CONNECTED/DISCONNECTED-Meldungen von `wpa_supplicant` und
  `SendConnectionState` von BoseApp. Die Nummer und die Bezeichnung müssen
  übereinstimmen. Die gespiegelte IoT-Meldung wird nicht erneut gezählt.
  Mehrere Schnittstellen einer Antwort sind keine zeitliche Abfolge.
  Eine aktive WLAN-Station neben einer ungenutzten Schnittstelle bedeutet
  deshalb keine Trennung. Für die aktuelle Momentaufnahme gibt es im
  [Radio-Inspektor](firmware-lab.md#inspect-wi-fi) die Taste „WLAN prüfen“.
- **Wiederverbindung:** Mehrere Trennmeldungen ohne zwischenzeitliche
  Rückkehr zählen als ein Vorgang. Ein Funk- oder Moduswechsel oder ein
  unbekannter Zustand beendet die Zuordnung. `NETWORK_WIFI_CONNECTED`
  zusammen mit `DOWN` meldet noch keine Netzwerkbereitschaft. Erst eine
  spätere Verbindungsmeldung ohne negatives Netzwerkflag kann die
  Trennungsfolge abschließen. Auch das belegt keinen Internetzugriff.
  Der Signalvergleich berücksichtigt nur vergleichbare Stufen desselben
  Abschnitts. Ein schwaches Signal beweist keinen Kanalwechsel.
- **Netzwerk allgemein:** NetManager-Linkstatus 02/06 legt das Übertragungsmedium
  nicht fest. Für vollständige Netzwerk-Wiederverbindungen, Standby-Abbau und
  die mehrstufige Uhr-/Pufferfehlerfolge wird die vorhandene native Loganalyse
  auf kurzen, nicht als XML erkannten Zeilen (bis 1024 Zeichen) verwendet.
- **Zonenuhr:** Für native APServer-Protokolle sind Prozessnummer und Komponente
  nötig. `ClockSyncStateUpdate` und `SendClockSyncState` verwenden die Zustände
  aus `ClockSyncMsgDefinitions.proto`: CHECKING_SYNC, SYNC_REQUIRED, SYNC_OK,
  COMM_FAILURE. Eine fehlgeschlagene Zeitabfrage ist allein kein Nachweis
  eines verlorenen Gleichlaufs. Auch mehrere SYNC_OK belegen weder eine
  gemeinsame Gruppe noch zeitgleichen Ton. Wechselt die Zeitreferenz, gilt
  der bisherige Synchronstatus nicht für die neue Referenz. Aktuelle Rollen
  und Pufferzustände lassen sich unter [Multiroom beobachten](firmware-lab.md#observe-multiroom)
  gesondert vergleichen. NTP und AirPlay-PTP sind getrennt.
- **Stummschaltung:** Eine Anforderung und die spätere Rückmeldung sind
  zwei verschiedene Ereignisse. Eine allgemeine Meldung belegt weder eine
  Bedienung am Radio noch eine interne Stummschaltung. Die Zeitleiste trennt
  beide nur bei eindeutiger Kennzeichnung. Ein Verstärkerfehler oder eine
  Audiosperre des Akkus ist ein eigener Befund. Vergleiche die Meldungen mit
  der [Prüfung am betroffenen Radio](firmware-lab.md#playing-but-no-sound).
  Ein Hinweis aus einem Firmware-Textmuster allein ist kein Gerätebeleg.
- **Audio:** APSyncElement meldet z. B. eine Latenzpause, eine Erhöhung bei
  NODATA + OOS, Rückstand mit Neuverbindung oder PLAYBACK STABLE.
  Delta und neuer Wert bleiben Rohwerte ohne unterstellte Einheit.
  Pufferwarnung, Unterlauf, gefüllter Puffer, RTSP-Aktivität und stabile
  Wiedergabe werden getrennt angezeigt. Ein Stillstandszähler beweist keine
  hörbare Pause. Eine zeitliche Folge beweist keine Ursache.

## Multiroom-Puffer lesen

1. Suche nach „Puffergröße gesetzt“. Der erste Wert ist die Ausgangslage.
   Nur eine geänderte Kapazität zählt als Größenänderung. Die Mindestreserve
   kann sich separat ändern. Beides sind Vorgaben, keine Füllstände.
2. Der Verweis auf eine direkt benachbarte Gruppenmeldung hilft beim
   Vergleich mit dem ersten Beitritt oder letzten Austritt. Für diese beiden
   Meldungen sind die Firmware-Formate bekannt. Das ist keine Bestätigung
   der tatsächlichen Gruppenzusammensetzung oder der Ursache eines Aussetzers.
3. „Knapp“, „Leer“ und „Unterlauf“ sind verschiedene Meldungen. „Wieder
   gefüllt“ setzt mindestens eine davon und danach eine Füllmeldung im
   selben Wiedergabeablauf voraus. Ein neuer Prozess, neuer Download,
   Rollenwechsel oder Pufferreset unterbricht den Vergleich.

## Zeit und Grenzen

Maßgeblich ist die Eingabereihenfolge. ISO-Zeitstempel am Zeilenanfang
und englische Syslog-Datumsangaben werden angezeigt. Nur bei aufsteigenden
ISO-Zeitstempeln mit gleichem Zeitzonenbezug erscheint der Abstand in Sekunden.
Das ist ein Abstand zwischen Meldungen, **keine gemessene Ausfallzeit**.
Geräteuhren können springen. Prozesswechsel unterbrechen die Zuordnung von
APServer-Meldungen. Die Auswertung verifiziert keine Geräteidentität oder
Sitzungszugehörigkeit; gemischte Gerätekennungen in erkannten XML-Frames
werden abgelehnt. Keine Dateien verschiedener Radios zusammenkopieren.

Der LAB-Endpunkt `POST /api/lab/smart/timeline` erwartet JSON mit genau dem
Textfeld `text`. Pro Anfrage gelten zusätzlich 20.000 Zeilen, 32.768 Zeichen
pro Zeile und 512 erkannte Ereignisse. Größere Ausschnitte aufteilen.
Zurückgegeben werden nur bekannte Meldungstypen, Zeilen, Zeitangaben,
ausgewählte Messwerte und Zähler, keine Rohprotokolle, Gerätekennungen,
Dateinamen, SSIDs oder Adressen.
