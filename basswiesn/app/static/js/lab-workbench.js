/* LAB workbench: local cache only until an explicitly confirmed replay. */
(() => {
  "use strict";
  const panel = document.getElementById("lab-workbench"), api = window.BasswiesnApi;
  if (!panel || !api) return;
  panel.dataset.authoredCopy = "true";
  const words = {
    en: {
      title:"Listening workbench", intro:"LAB · Software-tested; real-radio acceptance is pending. These tools use saved BASSWIESN data, not new radio queries.",
      open:"Open workbench", refresh:"Refresh saved data", device:"Radio", empty:"No unprotected radios saved.",
      busy:"Working…", ready:"Saved data loaded. No radio contacted.", failed:"Could not complete the operation.",
      lab:"Switch to LAB to use this workbench.", diagnosis:"Playback diagnosis", cause:"Cause not established",
      caution:"Observations are clues, not proof of a cause or audible output. There is no automatic retry or reboot.",
      noClues:"No specific warning in the available records. This does not prove the radio is healthy.",
      connection:"Connection and service checks", controlPath:"Direct control", savedIdentity:"Saved identity",
      ASYMMETRIC_CONNECTIVITY:"Reporting succeeded after a direct control failure.",
      netControl:"Check control connectivity and the last known address first.",
      netIdentity:"Verify the radio identity before attempting a change.",
      netProvider:"Check the provider for the selected source. Direct control was reachable.",
      netStream:"Check the stream. The radio and provider last appeared available.",
      netUnknown:"Not enough consistent evidence to isolate the fault.",
      lastReachable:"Reachable", lastFailed:"Failed", oldSample:"Older than 10 minutes",
      savedVerified:"Previously verified", savedUnconfirmed:"Not verified",
      changedIp:"A recent rediscovery confirmed a different address for this radio.",
      inboundReport:"The server recorded an incoming report for this radio after the control failure. This does not confirm playback.",
      channelNote:"Saved observations only. They do not establish a Wi-Fi channel change.",
      timeline:"Event window", hours:"Look back", hour:"hour", hoursPlural:"hours", noEvents:"No recorded events in this window.",
      notices:"Playback and service notices", rawEvents:"Individual events", since:"First notice after playback start",
      repeats:"Listening intervals with similar timing", firstSeen:"First visible notice in each interval, measured from playback start. This is a pattern, not a diagnosis.",
      move:"Move music · Preview", destination:"Destination radio", preview:"Check saved states",
      plan:"Local radio only. Keep the destination volume and leave the source playing until playback there is confirmed. This preview contacts neither radio.",
      from:"Source", to:"Destination", grouping:"Group", noDestination:"Save another eligible radio to compare rooms.",
      LIVE_CHECK_REQUIRED:"Live checks still required", INCOMPLETE:"Insufficient saved data", BLOCKED:"Move blocked",
      moveUnknown:"Unknown", moveOld:"Older than two minutes", moveOffline:"Last reported offline",
      LOCAL_RADIO:"Local station identified", NOT_PLAYING:"No active playback", UNSUPPORTED:"Source not supported",
      STATION_UNCONFIRMED:"Station not confirmed", IDLE:"Last seen in standby", IN_USE:"Already in use",
      SOURCE_HINT:"Possible group at source", TARGET_HINT:"Possible group at destination", BOTH_HINT:"Possible groups at both radios",
      ROOM_PROTECTED:"Protected radio. No preview available.", INVALID_ROOM_PAIR:"Choose two different radios.",
      unassigned:"No unique playback interval", tooMany:"Too many listening intervals to associate notices reliably.",
      noticeHint:"Same code up to five minutes apart in one listening interval. Counts are observations, not audio dropouts.",
      noticeExport:"Export codes and relative times (JSON)", playback:"Playback", provider:"Provider", reporting:"Reporting", trackInfo:"Track information",
      INACTIVITY_RESTRICTION_EXPIRED:"Inactivity deadline reached", INVALID_SOURCE_OBSERVED:"Source not accepted",
      RADIO_INACTIVITY_EXPIRED:"Radio reported an inactivity timeout",
      RADIO_ACCOUNT_SUSPENDED:"Radio reported a suspended account",
      PROVIDER_AUDIO_WITHHELD:"BASSWIESN withheld audio (503). Check safe start volume and mute.",
      PLAYBACK_STALLED:"Playback stalled", PLAYBACK_FAILED:"Playback failed", METADATA_STALE:"Track information out of date",
      truncated:"Limited to the newest records; older entries are not included.",
      metadata:"Metadata origin and freshness", metadataNote:"Stored values, not a live display check. A matching source does not verify the track's session.",
      displayWhy:"Why is there a clock instead of a song?", displayNone:"SoundTouch 10 has no text display.",
      displayOff:"This layout does not request station metadata. Check the title and artist fields in the remote.",
      displayUnknown:"No usable station observation saved.", displaySelection:"The last local station cannot be identified reliably. Do not rely on an earlier song.",
      displayOld:"The saved station text is over two minutes old and is no longer used.",
      displayFailed:"The separate metadata check did not yield usable information.",
      displayInterval:"The stream response did not specify a usable interval for embedded track information.",
      displaySong:"Both title and artist were available in the station cache.",
      displayInfo:"Station text was present but could not be separated into title and artist.",
      displayEmpty:"No complete song information in the last sample. This can happen during announcements.",
      displayFields:"Selected song fields", displayOrigin:"Station data", displayAge:"Sample age (seconds)",
      displayProgramme:"Station programme feed", displayIcy:"Embedded stream text (ICY)",
      displayCustom:"Time is a selected field. Missing fields are skipped.", displayAppend:"The server adds the time to the title.",
      displayFallback:"The server can substitute the time for a missing title.",
      displayNative:"With the optional display patch, a repeated station name without a distinct artist can leave room for a larger clock. This is separate from the standby clock.",
      displayNote:"Station samples are shared. Missing text alone does not mean the audio stream stopped.",
      station_name:"Station", track:"Title", artist:"Artist", album:"Album", genre:"Genre", provenance:"Origin", age:"Age (seconds)",
      artwork:"Artwork reference saved", yes:"Yes", no:"No", unknown:"Unknown", observed:"Observed at",
      recent:"Recently listened", noRecent:"No confirmed listening history.", replay:"Play again · max. 1",
      replayAsk:"Is the radio on and the volume checked? Start playback? The original source and volume are not restored automatically.",
      replayMax:"Maximum start volume", replayLimit:"Check the evening limit on this radio’s remote before starting.",
      replayHint:"Only for an already switched-on radio. Check its volume first.",
      SOURCE_MEMORY_CHANGED:"The last station changed. Refresh and check your selection.",
      replayUnconfirmed:"Playback not confirmed. Check the radio before trying again. No automatic retry.",
      replaySent:"Playback request completed. Review the readback below; audible output is not verified.",
      replayRefreshFailed:"The radio reported playback. Audible output is not verified. Overview not refreshed. Refresh the overview, not the playback request.",
      replayUnavailable:"No current playable station mapping", details:"Readback details", shortcut:"Remote shortcut",
      qr:"Create QR code", qrNote:"Contains this server address and a stable radio ID, no administrator code. Keep it private. Opening the remote can read the radio.",
      qrAlt:"QR code linking to the selected radio remote", openRemote:"Open remote", copyLink:"Copy link", copied:"Link copied.",
      clipboardFailed:"Copy the displayed link manually.", snapshots:"Compare saved states", label:"Snapshot label (optional)",
      capture:"Save current cached state", compare:"Compare with current cache", download:"Download JSON", remove:"Delete snapshot",
      removeAsk:"Delete this local snapshot? The radio is not changed.", noSnapshots:"No snapshots saved. Maximum 10 per radio.",
      snapshotNote:"These snapshots contain only a small diagnostic subset. They are not hardware backups or restore certificates. Times and data age are excluded from comparisons.",
      noDiff:"No content differences in this cached subset. This is not proof of an exact radio restore.", field:"Field", before:"Before", after:"After",
      export:"Export listening times", days:"Days", csv:"Download CSV", csvNote:"UTC; estimated, confirmed history intervals only. No URLs or device IDs. Names may be personal; review before sharing.",
      formats:"Saved stream formats", formatNote:"Saved format hints, not stream probes or hardware playback tests. No conversion is started.",
      noFormats:"No stations saved.", format:"Format", assessment:"Assessment", auto:"Refresh this cache view every 10 seconds while visible",
      snapshotSaved:"Cached snapshot saved locally. No radio contacted.",
      SNAPSHOT_LIMIT:"Snapshot limit reached. Delete an old snapshot first.", SNAPSHOT_INTEGRITY:"Snapshot integrity check failed. It was not compared or exported.",
      STATION_CHANGED:"Station mapping changed. Refresh and confirm again.", STATION_UNAVAILABLE:"The station no longer has a current replay mapping.",
      LAB_MODE_REQUIRED:"LAB mode is required. No operation started.", audio_safety_locked:"Playback is safety-locked. Complete the existing safety check before trying again.",
      CACHED_OFFLINE:"The last saved connection observation was offline.", SOURCE_INVALID:"The saved source was invalid.", STREAM_NOT_ALIVE:"The saved stream observation was not alive.",
      PLAYBACK_ATTENTION:"The saved playback state needs attention.", STOP_OBSERVED:"A stopped/standby state was saved; the reason is unknown.",
      PROVIDER_ATTENTION:"A provider warning was saved; it may be unrelated to current playback.", REPORTING_ONLY:"Reporting needs attention. This alone does not prove an audio failure.",
      TIMER_CONFIGURED:"An inactivity deadline was saved. This does not prove the timer stopped playback.", METADATA_ONLY:"Metadata is stale or belongs to another source; audio may still work.",
      RECENT:"Recent observation", STALE:"Old observation", UNKNOWN:"Unknown", NOT_OBSERVED:"Not observed", SELECTION_MISMATCH:"Different source",
      DIRECT_CANDIDATE:"MP3/AAC candidate; audio unverified", HLS_REQUIRES_ADAPTATION:"HLS: server adaptation needed for this path", FORMAT_UNVERIFIED:"Format not verified"
    },
    de: {
      title:"Hör-Werkstatt", intro:"LAB · Softwaregeprüft; die Abnahme am echten Radio steht aus. Diese Werkzeuge nutzen gespeicherte BASSWIESN-Daten, keine neuen Radioabfragen.",
      open:"Werkstatt öffnen", refresh:"Gespeicherte Daten aktualisieren", device:"Radio", empty:"Keine ungeschützten Radios gespeichert.",
      busy:"Wird bearbeitet …", ready:"Gespeicherte Daten geladen. Kein Radio kontaktiert.", failed:"Der Vorgang konnte nicht abgeschlossen werden.",
      lab:"Für diese Werkstatt in LAB wechseln.", diagnosis:"Wiedergabediagnose", cause:"Ursache nicht belegt",
      caution:"Beobachtungen sind Hinweise, kein Beweis für eine Ursache oder hörbaren Ton. Kein automatischer Wiederholungsversuch oder Neustart.",
      noClues:"Kein konkreter Warnhinweis in den vorhandenen Daten. Das beweist nicht, dass das Radio fehlerfrei ist.",
      connection:"Verbindung und Dienste prüfen", controlPath:"Direkte Steuerung", savedIdentity:"Gespeicherte Identität",
      ASYMMETRIC_CONNECTIVITY:"Nach einem Ausfall der Steuerung war eine Meldung erfolgreich.",
      netControl:"Zuerst die Steuerverbindung und die zuletzt bekannte Adresse prüfen.",
      netIdentity:"Vor Änderungen zuerst die Identität des Radios prüfen.",
      netProvider:"Anbieter der gewählten Quelle prüfen. Die Steuerung war erreichbar.",
      netStream:"Stream prüfen. Radio und Anbieter erschienen zuletzt verfügbar.",
      netUnknown:"Die gespeicherten Angaben reichen zur Eingrenzung nicht aus.",
      lastReachable:"Erreichbar", lastFailed:"Fehlgeschlagen", oldSample:"Älter als 10 Minuten",
      savedVerified:"Früher bestätigt", savedUnconfirmed:"Nicht bestätigt",
      changedIp:"Bei der letzten bestätigten Suche hatte dieses Radio eine andere Adresse als zuvor.",
      inboundReport:"Nach dem Ausfall der Steuerung ging noch eine Meldung für dieses Radio ein. Sie bestätigt keine Wiedergabe.",
      channelNote:"Nur gespeicherte Beobachtungen. Ein WLAN-Kanalwechsel ist damit nicht belegt.",
      timeline:"Ereignisfenster", hours:"Rückblick", hour:"Stunde", hoursPlural:"Stunden", noEvents:"Keine gespeicherten Ereignisse in diesem Zeitraum.",
      notices:"Wiedergabe- und Diensthinweise", rawEvents:"Einzelereignisse", since:"Erster Hinweis nach Wiedergabestart",
      repeats:"Hörintervalle mit ähnlichem Zeitpunkt", firstSeen:"Jeweils die erste sichtbare Meldung seit Wiedergabestart. Das ist ein Muster, keine Diagnose.",
      move:"Musik mitnehmen · Vorschau", destination:"Zielradio", preview:"Gespeicherte Zustände prüfen",
      plan:"Nur für lokale Radiosender. Die Lautstärke am Ziel soll bleiben, die Quelle erst nach bestätigter Wiedergabe am Ziel stoppen. Die Vorschau kontaktiert kein Radio.",
      from:"Quelle", to:"Ziel", grouping:"Gruppe", noDestination:"Für den Vergleich fehlt ein zweites verfügbares Radio.",
      LIVE_CHECK_REQUIRED:"Live-Prüfung noch nötig", INCOMPLETE:"Gespeicherte Daten reichen nicht aus", BLOCKED:"Raumwechsel blockiert",
      moveUnknown:"Unbekannt", moveOld:"Älter als zwei Minuten", moveOffline:"Zuletzt nicht erreichbar",
      LOCAL_RADIO:"Lokaler Sender erkannt", NOT_PLAYING:"Keine laufende Wiedergabe", UNSUPPORTED:"Quelle nicht unterstützt",
      STATION_UNCONFIRMED:"Sender nicht bestätigt", IDLE:"Zuletzt in Standby", IN_USE:"Bereits in Benutzung",
      SOURCE_HINT:"Mögliche Gruppe an der Quelle", TARGET_HINT:"Mögliche Gruppe am Ziel", BOTH_HINT:"Gruppenhinweise bei beiden Radios",
      ROOM_PROTECTED:"Geschütztes Radio. Keine Vorschau möglich.", INVALID_ROOM_PAIR:"Bitte zwei verschiedene Radios wählen.",
      unassigned:"Keine eindeutige Wiedergabezuordnung", tooMany:"Zu viele Hörintervalle für eine verlässliche Zuordnung.",
      noticeHint:"Gleicher Code, höchstens fünf Minuten Abstand, dieselbe Wiedergabe. Gezählt werden Meldungen, keine Tonausfälle.",
      noticeExport:"Codes und relative Zeiten exportieren (JSON)", playback:"Wiedergabe", provider:"Anbieter", reporting:"Berichte", trackInfo:"Titelinformationen",
      INACTIVITY_RESTRICTION_EXPIRED:"Inaktivitätsfrist erreicht", INVALID_SOURCE_OBSERVED:"Quelle nicht akzeptiert",
      RADIO_INACTIVITY_EXPIRED:"Radio meldet abgelaufene Inaktivitätsfrist",
      RADIO_ACCOUNT_SUSPENDED:"Radio meldet eine Kontosperre",
      PROVIDER_AUDIO_WITHHELD:"BASSWIESN hat die Audioadresse zurückgehalten (503). Startlautstärke und Stummschaltung prüfen.",
      PLAYBACK_STALLED:"Wiedergabe stockt", PLAYBACK_FAILED:"Wiedergabe fehlgeschlagen", METADATA_STALE:"Titelinformationen veraltet",
      truncated:"Auf die neuesten Einträge begrenzt; ältere Daten fehlen.",
      metadata:"Metadaten-Herkunft und -Alter", metadataNote:"Gespeicherte Werte, keine Live-Displayprüfung. Eine passende Quelle beweist nicht die Sitzung des Titels.",
      displayWhy:"Warum steht die Uhr statt des Titels da?", displayNone:"Der SoundTouch 10 hat kein Textdisplay.",
      displayOff:"Dieses Layout fordert keine Senderdaten an. Prüfe Titel und Interpret in der Fernbedienung.",
      displayUnknown:"Keine nutzbare Senderbeobachtung gespeichert.", displaySelection:"Der letzte lokale Sender ist nicht sicher zuzuordnen. Ein früherer Titel ist kein verlässlicher Hinweis.",
      displayOld:"Der gespeicherte Sendertext ist über zwei Minuten alt und wird nicht mehr verwendet.",
      displayFailed:"Die separate Metadatenprüfung lieferte keine verwertbaren Informationen.",
      displayInterval:"Die Streamantwort enthielt kein nutzbares Intervall für eingebettete Titelinformationen.",
      displaySong:"Im Senderspeicher lagen Titel und Interpret vor.",
      displayInfo:"Sendertext vorhanden, aber nicht als Titel und Interpret erkennbar.",
      displayEmpty:"Die letzte Stichprobe enthielt keine vollständigen Songdaten. Das kommt etwa bei Moderationen vor.",
      displayFields:"Gewählte Songfelder", displayOrigin:"Senderdaten", displayAge:"Alter der Stichprobe (Sekunden)",
      displayProgramme:"Programmdaten des Senders", displayIcy:"Eingebetteter Streamtext (ICY)",
      displayCustom:"Die Uhr ist ein gewähltes Feld. Fehlende Angaben werden übersprungen.", displayAppend:"Der Server ergänzt die Titelzeile um die Uhrzeit.",
      displayFallback:"Der Server kann einen fehlenden Titel durch die Uhrzeit ersetzen.",
      displayNative:"Mit dem optionalen Display-Patch kann bei doppeltem Sendernamen ohne eigenen Interpreten die große Uhr erscheinen. Die Standby-Uhr ist davon unabhängig.",
      displayNote:"Radios teilen sich die Senderdaten. Fehlender Text allein bedeutet keinen Tonausfall.",
      station_name:"Sender", track:"Titel", artist:"Interpret", album:"Album", genre:"Genre", provenance:"Herkunft", age:"Alter (Sekunden)",
      artwork:"Cover-Verweis gespeichert", yes:"Ja", no:"Nein", unknown:"Unbekannt", observed:"Beobachtet am",
      recent:"Zuletzt gehört", noRecent:"Noch kein bestätigter Hörverlauf.", replay:"Erneut starten · max. 1",
      replayAsk:"Radio eingeschaltet und Lautstärke geprüft? Wiedergabe starten? Die vorherige Quelle und Lautstärke werden nicht automatisch wiederhergestellt.",
      replayMax:"Maximale Startlautstärke", replayLimit:"Bitte zuerst das Abendlimit in der Fernbedienung dieses Radios prüfen.",
      replayHint:"Nur für ein bereits eingeschaltetes Radio. Zuerst die Lautstärke prüfen.",
      SOURCE_MEMORY_CHANGED:"Der letzte Sender hat sich geändert. Bitte aktualisieren und Auswahl prüfen.",
      replayUnconfirmed:"Wiedergabe nicht bestätigt. Vor einem neuen Versuch den Radiozustand prüfen. Keine automatische Wiederholung.",
      replaySent:"Wiedergabeanfrage abgeschlossen. Rückprüfung unten beachten; hörbarer Ton ist nicht bestätigt.",
      replayRefreshFailed:"Das Radio meldet Wiedergabe. Hörbarer Ton ist nicht bestätigt. Übersicht nicht aktualisiert. Bitte nur die Übersicht neu laden, nicht erneut starten.",
      replayUnavailable:"Keine aktuelle abspielbare Senderzuordnung", details:"Rückprüfung im Detail", shortcut:"Fernbedienungs-Direktzugang",
      qr:"QR-Code erzeugen", qrNote:"Enthält diese Serveradresse und die stabile Radio-ID, keinen Administratorcode. Privat halten. Das Öffnen der Fernbedienung kann das Radio abfragen.",
      qrAlt:"QR-Code zur Fernbedienung des ausgewählten Radios", openRemote:"Fernbedienung öffnen", copyLink:"Link kopieren", copied:"Link kopiert.",
      clipboardFailed:"Bitte den angezeigten Link manuell kopieren.", snapshots:"Gespeicherte Zustände vergleichen", label:"Name der Momentaufnahme (optional)",
      capture:"Aktuellen Cache-Zustand speichern", compare:"Mit aktuellem Cache vergleichen", download:"JSON herunterladen", remove:"Momentaufnahme löschen",
      removeAsk:"Diese lokale Momentaufnahme löschen? Das Radio wird nicht verändert.", noSnapshots:"Keine Momentaufnahmen gespeichert. Maximal 10 je Radio.",
      snapshotNote:"Diese Aufnahmen enthalten nur einen kleinen Diagnoseausschnitt. Keine Hardware-Backups oder Restore-Nachweise. Zeitstempel und Datenalter werden beim Vergleich ausgenommen.",
      noDiff:"Keine inhaltlichen Unterschiede in diesem Cache-Ausschnitt. Das beweist keinen exakten Radio-Restore.", field:"Feld", before:"Vorher", after:"Nachher",
      export:"Hörzeiten exportieren", days:"Tage", csv:"CSV herunterladen", csvNote:"UTC; nur geschätzte, bestätigte Hörintervalle. Keine URLs oder Geräte-IDs. Namen können persönlich sein; vor Weitergabe prüfen.",
      formats:"Gespeicherte Streamformate", formatNote:"Gespeicherte Formathinweise, keine Streamprüfung oder Hardware-Wiedergabetests. Es startet keine Umwandlung.",
      noFormats:"Keine Sender gespeichert.", format:"Format", assessment:"Bewertung", auto:"Diese Cache-Ansicht alle 10 Sekunden aktualisieren, solange sichtbar",
      snapshotSaved:"Cache-Momentaufnahme lokal gespeichert. Kein Radio kontaktiert.",
      SNAPSHOT_LIMIT:"Aufnahmegrenze erreicht. Zuerst eine alte Momentaufnahme löschen.", SNAPSHOT_INTEGRITY:"Integritätsprüfung der Aufnahme fehlgeschlagen. Kein Vergleich oder Export.",
      STATION_CHANGED:"Senderzuordnung verändert. Bitte aktualisieren und neu bestätigen.", STATION_UNAVAILABLE:"Der Sender hat keine aktuelle Zuordnung zum erneuten Start.",
      LAB_MODE_REQUIRED:"LAB-Modus erforderlich. Kein Vorgang gestartet.", audio_safety_locked:"Wiedergabe sicherheitsgesperrt. Zuerst die vorhandene Sicherheitsprüfung abschließen.",
      CACHED_OFFLINE:"Die letzte gespeicherte Verbindungsbeobachtung war offline.", SOURCE_INVALID:"Die gespeicherte Quelle war ungültig.", STREAM_NOT_ALIVE:"Der gespeicherte Stream wurde als nicht aktiv beobachtet.",
      PLAYBACK_ATTENTION:"Der gespeicherte Wiedergabestatus benötigt Aufmerksamkeit.", STOP_OBSERVED:"Stopp oder Standby gespeichert; der Grund ist unbekannt.",
      PROVIDER_ATTENTION:"Provider-Warnung gespeichert; sie kann unabhängig von der aktuellen Wiedergabe sein.", REPORTING_ONLY:"Reporting benötigt Aufmerksamkeit. Allein kein Nachweis eines Audiofehlers.",
      TIMER_CONFIGURED:"Inaktivitätsfrist gespeichert. Das beweist keinen Wiedergabestopp durch den Timer.", METADATA_ONLY:"Metadaten veraltet oder von einer anderen Quelle; Audio kann trotzdem funktionieren.",
      RECENT:"Jüngere Beobachtung", STALE:"Ältere Beobachtung", UNKNOWN:"Unbekannt", NOT_OBSERVED:"Nicht beobachtet", SELECTION_MISMATCH:"Andere Quelle",
      DIRECT_CANDIDATE:"MP3-/AAC-Kandidat; Ton unbestätigt", HLS_REQUIRES_ADAPTATION:"HLS: Serveranpassung für diesen Weg nötig", FORMAT_UNVERIFIED:"Format nicht bestätigt"
    },
    fr: {
      replay:"Rejouer · max. 1",
      replayHint:"Radio déjà allumée uniquement. Vérifiez d’abord le volume.",
      replayAsk:"Radio allumée et volume vérifié ? Lancer la lecture ? La source et le volume précédents ne seront pas rétablis automatiquement.",
      replayMax:"Volume maximal au démarrage",
      replayLimit:"Vérifiez d’abord la limite du soir dans la télécommande de cette radio.",
      replayUnconfirmed:"Lecture non confirmée. Vérifiez la radio avant de réessayer. Aucun nouvel essai automatique.",
    },
    es: {
      replay:"Volver a escuchar · máx. 1",
      replayHint:"Solo con la radio ya encendida. Comprueba primero el volumen.",
      replayAsk:"¿Radio encendida y volumen comprobado? ¿Iniciar la reproducción? La fuente y el volumen anteriores no se restauran automáticamente.",
      replayMax:"Volumen inicial máximo",
      replayLimit:"Comprueba antes el límite nocturno en el mando de esta radio.",
      replayUnconfirmed:"Reproducción sin confirmar. Comprueba la radio antes de volver a intentarlo. Sin reintento automático.",
    },
    it: {
      replay:"Riproduci di nuovo · max 1",
      replayHint:"Solo con la radio già accesa. Controlla prima il volume.",
      replayAsk:"Radio accesa e volume verificato? Avviare la riproduzione? La sorgente e il volume precedenti non verranno ripristinati automaticamente.",
      replayMax:"Volume iniziale massimo",
      replayLimit:"Controlla prima il limite serale nel telecomando di questa radio.",
      replayUnconfirmed:"Riproduzione non confermata. Verifica la radio prima di riprovare. Nessun nuovo tentativo automatico.",
    },
    pt: {
      replay:"Ouvir de novo · máx. 1",
      replayHint:"Apenas com o rádio já ligado. Verifique primeiro o volume.",
      replayAsk:"Rádio ligado e volume verificado? Iniciar a reprodução? A fonte e o volume anteriores não são repostos automaticamente.",
      replayMax:"Volume inicial máximo",
      replayLimit:"Verifique primeiro o limite noturno no comando deste rádio.",
      replayUnconfirmed:"Reprodução não confirmada. Verifique o rádio antes de repetir. Sem nova tentativa automática.",
    },
    nl: {
      replay:"Opnieuw afspelen · max. 1",
      replayHint:"Alleen als de radio al aanstaat. Controleer eerst het volume.",
      replayAsk:"Staat de radio aan en is het volume gecontroleerd? Afspelen starten? De vorige bron en het volume worden niet automatisch hersteld.",
      replayMax:"Maximaal startvolume",
      replayLimit:"Controleer eerst de avondlimiet op de afstandsbediening van deze radio.",
      replayUnconfirmed:"Afspelen niet bevestigd. Controleer de radio voordat je het opnieuw probeert. Geen automatische nieuwe poging.",
    },
    da: {
      replay:"Afspil igen · maks. 1",
      replayHint:"Kun når radioen allerede er tændt. Kontrollér lydstyrken først.",
      replayAsk:"Er radioen tændt og lydstyrken kontrolleret? Start afspilning? Tidligere kilde og lydstyrke gendannes ikke automatisk.",
      replayMax:"Maksimal lydstyrke ved start",
      replayLimit:"Kontrollér først aftengrænsen på radioens fjernbetjening.",
      replayUnconfirmed:"Afspilning ikke bekræftet. Kontrollér radioen før et nyt forsøg. Intet automatisk nyt forsøg.",
    },
    sv: {
      replay:"Spela igen · max 1",
      replayHint:"Bara när radion redan är på. Kontrollera volymen först.",
      replayAsk:"Är radion på och volymen kontrollerad? Starta uppspelning? Föregående källa och volym återställs inte automatiskt.",
      replayMax:"Högsta startvolym",
      replayLimit:"Kontrollera först kvällsgränsen på radions fjärrkontroll.",
      replayUnconfirmed:"Uppspelningen är inte bekräftad. Kontrollera radion innan du försöker igen. Inget automatiskt nytt försök.",
    },
    no: {
      replay:"Spill av igjen · maks. 1",
      replayHint:"Bare når radioen allerede er på. Sjekk volumet først.",
      replayAsk:"Er radioen på og volumet kontrollert? Starte avspilling? Forrige kilde og volum gjenopprettes ikke automatisk.",
      replayMax:"Høyeste startvolum",
      replayLimit:"Sjekk først kveldsgrensen på fjernkontrollen til radioen.",
      replayUnconfirmed:"Avspilling ikke bekreftet. Sjekk radioen før nytt forsøk. Ingen automatisk gjentakelse.",
    },
    fi: {
      replay:"Toista uudelleen · enint. 1",
      replayHint:"Vain kun radio on jo päällä. Tarkista äänenvoimakkuus ensin.",
      replayAsk:"Onko radio päällä ja äänenvoimakkuus tarkistettu? Aloitetaanko toisto? Aiempaa lähdettä ja äänenvoimakkuutta ei palauteta automaattisesti.",
      replayMax:"Suurin aloitusäänenvoimakkuus",
      replayLimit:"Tarkista ensin iltaraja radion kaukosäätimestä.",
      replayUnconfirmed:"Toistoa ei vahvistettu. Tarkista radio ennen uutta yritystä. Ei automaattista uutta yritystä.",
    },
    pl: {
      replay:"Odtwórz ponownie · maks. 1",
      replayHint:"Tylko gdy radio jest już włączone. Najpierw sprawdź głośność.",
      replayAsk:"Czy radio jest włączone i sprawdzono głośność? Rozpocząć odtwarzanie? Poprzednie źródło i głośność nie zostaną przywrócone automatycznie.",
      replayMax:"Maksymalna głośność początkowa",
      replayLimit:"Najpierw sprawdź limit wieczorny w pilocie tego radia.",
      replayUnconfirmed:"Odtwarzanie niepotwierdzone. Sprawdź radio przed kolejną próbą. Bez automatycznego ponowienia.",
    },
    cs: {
      replay:"Přehrát znovu · max. 1",
      replayHint:"Pouze když je rádio už zapnuté. Nejprve zkontrolujte hlasitost.",
      replayAsk:"Je rádio zapnuté a hlasitost zkontrolovaná? Spustit přehrávání? Předchozí zdroj a hlasitost se automaticky neobnoví.",
      replayMax:"Maximální počáteční hlasitost",
      replayLimit:"Nejprve zkontrolujte večerní limit na ovladači tohoto rádia.",
      replayUnconfirmed:"Přehrávání nepotvrzeno. Před dalším pokusem zkontrolujte rádio. Bez automatického opakování.",
    },
    sk: {
      replay:"Prehrať znova · max. 1",
      replayHint:"Iba ak je rádio už zapnuté. Najprv skontrolujte hlasitosť.",
      replayAsk:"Je rádio zapnuté a hlasitosť skontrolovaná? Spustiť prehrávanie? Predchádzajúci zdroj a hlasitosť sa automaticky neobnovia.",
      replayMax:"Maximálna počiatočná hlasitosť",
      replayLimit:"Najprv skontrolujte večerný limit na ovládači tohto rádia.",
      replayUnconfirmed:"Prehrávanie nepotvrdené. Pred ďalším pokusom skontrolujte rádio. Bez automatického opakovania.",
    },
    hu: {
      replay:"Újra lejátszás · max. 1",
      replayHint:"Csak már bekapcsolt rádión. Először ellenőrizze a hangerőt.",
      replayAsk:"Bekapcsolta a rádiót és ellenőrizte a hangerőt? Induljon a lejátszás? Az előző forrás és hangerő nem áll vissza automatikusan.",
      replayMax:"Legnagyobb kezdő hangerő",
      replayLimit:"Először ellenőrizze a rádió távirányítóján az esti korlátot.",
      replayUnconfirmed:"A lejátszás nincs megerősítve. Újabb kísérlet előtt ellenőrizze a rádiót. Nincs automatikus újrapróbálkozás.",
    },
    ro: {
      replay:"Redă din nou · max. 1",
      replayHint:"Doar când radioul este deja pornit. Verificați întâi volumul.",
      replayAsk:"Radioul este pornit și volumul verificat? Începeți redarea? Sursa și volumul anterioare nu se restabilesc automat.",
      replayMax:"Volum maxim la pornire",
      replayLimit:"Verificați întâi limita de seară din telecomanda radioului.",
      replayUnconfirmed:"Redare neconfirmată. Verificați radioul înainte de o nouă încercare. Fără reîncercare automată.",
    },
    bg: {
      replay:"Пусни отново · макс. 1",
      replayHint:"Само при вече включено радио. Първо проверете силата на звука.",
      replayAsk:"Включено ли е радиото и проверена ли е силата на звука? Да започне ли възпроизвеждането? Предишният източник и силата на звука не се възстановяват автоматично.",
      replayMax:"Максимална сила на звука при старт",
      replayLimit:"Първо проверете вечерното ограничение в дистанционното на радиото.",
      replayUnconfirmed:"Възпроизвеждането не е потвърдено. Проверете радиото преди нов опит. Без автоматичен повторен опит.",
    },
    hr: {
      replay:"Ponovno reproduciraj · najviše 1",
      replayHint:"Samo ako je radio već uključen. Prvo provjerite glasnoću.",
      replayAsk:"Je li radio uključen i glasnoća provjerena? Pokrenuti reprodukciju? Prethodni izvor i glasnoća ne vraćaju se automatski.",
      replayMax:"Najveća početna glasnoća",
      replayLimit:"Prvo provjerite večernje ograničenje na daljinskom upravljaču radija.",
      replayUnconfirmed:"Reprodukcija nije potvrđena. Provjerite radio prije ponovnog pokušaja. Bez automatskog ponavljanja.",
    },
    sl: {
      replay:"Predvajaj znova · največ 1",
      replayHint:"Samo če je radio že vklopljen. Najprej preverite glasnost.",
      replayAsk:"Ali je radio vklopljen in glasnost preverjena? Zaženem predvajanje? Prejšnji vir in glasnost se ne obnovita samodejno.",
      replayMax:"Največja začetna glasnost",
      replayLimit:"Najprej preverite večerno omejitev na daljinskem upravljalniku radia.",
      replayUnconfirmed:"Predvajanje ni potrjeno. Pred novim poskusom preverite radio. Brez samodejnega ponovnega poskusa.",
    },
    el: {
      replay:"Αναπαραγωγή ξανά · έως 1",
      replayHint:"Μόνο αν το ραδιόφωνο είναι ήδη ενεργό. Ελέγξτε πρώτα την ένταση.",
      replayAsk:"Είναι ενεργό το ραδιόφωνο και ελέγξατε την ένταση; Έναρξη αναπαραγωγής; Η προηγούμενη πηγή και ένταση δεν επανέρχονται αυτόματα.",
      replayMax:"Μέγιστη ένταση κατά την έναρξη",
      replayLimit:"Ελέγξτε πρώτα το βραδινό όριο στο τηλεχειριστήριο του ραδιοφώνου.",
      replayUnconfirmed:"Η αναπαραγωγή δεν επιβεβαιώθηκε. Ελέγξτε το ραδιόφωνο πριν ξαναδοκιμάσετε. Χωρίς αυτόματη επανάληψη.",
    },
    tr: {
      replay:"Yeniden çal · en fazla 1",
      replayHint:"Yalnızca radyo zaten açıksa. Önce ses düzeyini kontrol edin.",
      replayAsk:"Radyo açık mı ve ses düzeyi kontrol edildi mi? Çalma başlatılsın mı? Önceki kaynak ve ses düzeyi otomatik olarak geri yüklenmez.",
      replayMax:"Başlangıçta en yüksek ses düzeyi",
      replayLimit:"Önce bu radyonun kumandasında akşam sınırını kontrol edin.",
      replayUnconfirmed:"Çalma doğrulanmadı. Yeniden denemeden önce radyoyu kontrol edin. Otomatik tekrar yok.",
    },
    ru: {
      replay:"Включить снова · макс. 1",
      replayHint:"Только если радио уже включено. Сначала проверьте громкость.",
      replayAsk:"Радио включено и громкость проверена? Начать воспроизведение? Предыдущий источник и громкость не восстанавливаются автоматически.",
      replayMax:"Максимальная начальная громкость",
      replayLimit:"Сначала проверьте вечерний предел на пульте этого радио.",
      replayUnconfirmed:"Воспроизведение не подтверждено. Проверьте радио перед следующей попыткой. Автоматического повтора не будет.",
    },
    uk: {
      replay:"Відтворити знову · макс. 1",
      replayHint:"Лише якщо радіо вже ввімкнено. Спершу перевірте гучність.",
      replayAsk:"Радіо ввімкнене та гучність перевірена? Почати відтворення? Попереднє джерело та гучність автоматично не відновляться.",
      replayMax:"Максимальна початкова гучність",
      replayLimit:"Спершу перевірте вечірнє обмеження на пульті цього радіо.",
      replayUnconfirmed:"Відтворення не підтверджено. Перевірте радіо перед наступною спробою. Без автоматичного повтору.",
    },
    ja: {
      replay:"もう一度再生 · 上限 1",
      replayHint:"電源が入っているラジオのみです。先に音量を確認してください。",
      replayAsk:"電源は入っていますか？音量を確認しましたか？再生を開始しますか？元の音源と音量には自動で戻りません。",
      replayMax:"開始時の音量上限",
      replayLimit:"先にこのラジオのリモコンで夜間の音量制限を確認してください。",
      replayUnconfirmed:"再生を確認できませんでした。再試行の前にラジオを確認してください。自動再試行はしません。",
    },
    zh: {
      replay:"再次播放 · 上限 1",
      replayHint:"仅适用于已开机的收音机。请先检查音量。",
      replayAsk:"收音机已开机并检查了音量吗？开始播放吗？不会自动恢复之前的音源和音量。",
      replayMax:"起播音量上限",
      replayLimit:"请先在此收音机的遥控器中检查夜间音量限制。",
      replayUnconfirmed:"播放未确认。请先检查收音机再重试。不会自动重试。",
    },
    ko: {
      replay:"다시 재생 · 최대 1",
      replayHint:"이미 켜진 라디오에서만 가능합니다. 먼저 음량을 확인하세요.",
      replayAsk:"라디오가 켜져 있고 음량을 확인하셨나요? 재생을 시작할까요? 이전 소스와 음량은 자동으로 복원되지 않습니다.",
      replayMax:"시작 음량 상한",
      replayLimit:"먼저 이 라디오의 리모컨에서 야간 음량 제한을 확인하세요.",
      replayUnconfirmed:"재생이 확인되지 않았습니다. 다시 시도하기 전에 라디오를 확인하세요. 자동으로 재시도하지 않습니다.",
    },
    th: {
      replay:"เล่นอีกครั้ง · สูงสุด 1",
      replayHint:"เฉพาะวิทยุที่เปิดอยู่แล้ว ตรวจสอบระดับเสียงก่อน",
      replayAsk:"เปิดวิทยุและตรวจสอบระดับเสียงแล้วหรือยัง เริ่มเล่นไหม ระบบจะไม่คืนค่าแหล่งเสียงและระดับเสียงเดิมโดยอัตโนมัติ",
      replayMax:"ระดับเสียงเริ่มต้นสูงสุด",
      replayLimit:"ตรวจสอบขีดจำกัดเสียงช่วงเย็นบนรีโมตวิทยุนี้ก่อน",
      replayUnconfirmed:"ยังไม่ยืนยันการเล่น ตรวจสอบวิทยุก่อนลองอีกครั้ง ระบบจะไม่ลองซ้ำอัตโนมัติ",
    },
    "zh-Hant": {
      replay:"再次播放 · 上限 1",
      replayHint:"僅適用於已開機的收音機。請先檢查音量。",
      replayAsk:"收音機已開機並檢查過音量了嗎？要開始播放嗎？不會自動還原先前的音源和音量。",
      replayMax:"開始播放時的音量上限",
      replayLimit:"請先在此收音機的遙控器上檢查夜間音量限制。",
      replayUnconfirmed:"播放尚未確認。請先檢查收音機再重試。不會自動重試。",
    },
  };
  const s = {opened:false, busy:false, devices:[], device:"", data:null, snapshots:[], formats:null,
    qr:null, diff:null, replay:null, message:"", hours:24, days:7, label:"", auto:false, target:"", transfer:null};
  const t = () => window.BasswiesnI18n.scoped(words);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const active = () => document.body.classList.contains("lab-mode");
  const base = "/api/lab/workbench";
  const route = () => base + "/devices/" + encodeURIComponent(s.device);
  const date = value => value ? new Date(value).toLocaleString(document.documentElement.lang || "en") : t().unknown;
  const label = key => t()[key] || key;
  const button = (action, title, extra="") => '<button class="command" type="button" data-workbench="'+action+'" '+extra+' '+(s.busy?"disabled":"")+'>'+esc(title)+"</button>";
  const paragraph = value => '<p class="muted-copy">'+esc(value)+"</p>";
  function noticeList(notices, w) {
    if(!notices?.series.length) return "";
    const domains={PLAYBACK:w.playback, PROVIDER:w.provider, REPORTING:w.reporting, METADATA:w.trackInfo};
    const elapsed=n=>[Math.floor(n/3600), Math.floor(n/60)%60, n%60].map(v=>String(v).padStart(2,"0")).join(":");
    return '<section id="workbench-notices"><h4>'+esc(w.notices+" · "+notices.event_count)+'</h4>'
      +paragraph(w.noticeHint)+(notices.intervals_truncated?paragraph(w.tooMany):"")
      +(notices.recurrences?.length?'<div id="workbench-repeats"><h5>'+esc(w.repeats)+'</h5>'+paragraph(w.firstSeen)
        +notices.recurrences.map(r=>paragraph((w[r.code]||domains[r.domain]+" · "+r.code)+" · "+r.intervals+"× · "
          +elapsed(r.min_offset_seconds)+" – "+elapsed(r.max_offset_seconds))).join("")+"</div>":"")
      +notices.series.map(row=>{
        const time=row.offset_seconds==null?w.unassigned:w.since+" · "+elapsed(row.offset_seconds);
        const range=date(row.first_at)+(row.count>1?" – "+date(row.last_at):"");
        return '<details data-detail="'+esc(["notice",row.domain,row.code,row.first_at].join(":"))+'"><summary>'
          +esc(row.count+"× "+(w[row.code]||domains[row.domain]+" · "+row.code))
          +'<br><small>'+esc(time)+'</small></summary>'+paragraph(range)
          +'<code>'+esc(row.domain+" / "+row.code)+'</code></details>';
      }).join("")+button("notice-export",w.noticeExport)+"</section><h4>"+esc(w.rawEvents)+"</h4>";
  }
  function connectionPanel(c, w) {
    if(!c) return "";
    const focus={CONTROL_FAILED:w.netControl,IDENTITY_UNCONFIRMED:w.netIdentity,
      PROVIDER_UNAVAILABLE:w.netProvider,STREAM_ONLY:w.netStream};
    const control={REACHABLE:w.lastReachable,FAILED:w.lastFailed,STALE:w.oldSample};
    const identity={VERIFIED:w.savedVerified,UNCONFIRMED:w.savedUnconfirmed};
    const value=(dict,key,fallback=w.unknown)=>Object.hasOwn(dict,key)?dict[key]:fallback;
    return '<details id="workbench-connection"><summary>'+esc(w.connection)+'</summary>'
      +'<strong>'+esc(value(focus,c.focus,w.netUnknown))+'</strong>'
      +'<dl><dt>'+esc(w.controlPath)+'</dt><dd>'+esc(value(control,c.control))+'</dd>'
      +'<dt>'+esc(w.savedIdentity)+'</dt><dd>'+esc(value(identity,c.identity))+'</dd></dl>'
      +(c.address==="CHANGED"?paragraph(w.changedIp):"")
      +(c.inbound_after_failure===true?paragraph(w.inboundReport):"")
      +paragraph(w.channelNote)+'</details>';
  }
  function displayPanel(display, w) {
    if(!display) return "";
    if(display.status==="NO_DISPLAY") return paragraph(w.displayNone);
    const messages={NOT_REQUESTED:w.displayOff,SELECTION_UNCONFIRMED:w.displaySelection,
      STALE:w.displayOld,UNAVAILABLE:w.displayFailed,NO_INTERVAL:w.displayInterval,
      SONG_AVAILABLE:w.displaySong,INFORMATION_ONLY:w.displayInfo,NO_SONG:w.displayEmpty};
    const fields=[display.fields?.includes("title")&&w.track,display.fields?.includes("artist")&&w.artist].filter(Boolean);
    const origin=display.origin==="ICY"?w.displayIcy:display.origin==="ANTENNE_PROGRAMME_API"?w.displayProgramme:"";
    const clock=display.clock==="CUSTOM"?w.displayCustom:display.clock==="APPEND"?w.displayAppend:
      display.clock==="MISSING_TITLE"?w.displayFallback:"";
    const item=(key,value)=>"<dt>"+esc(key)+"</dt><dd>"+esc(value)+"</dd>";
    return '<details id="workbench-display"><summary>'+esc(w.displayWhy)+'</summary>'
      +'<strong>'+esc(Object.hasOwn(messages,display.status)?messages[display.status]:w.displayUnknown)+'</strong>'
      +'<dl>'+item(w.displayFields,fields.join(", ")||"—")+(origin?item(w.displayOrigin,origin):"")
      +(display.cache_age_seconds!=null?item(w.displayAge,display.cache_age_seconds):"")+'</dl>'
      +(clock?paragraph(clock):"")+paragraph(w.displayNative)+paragraph(w.displayNote)+'</details>';
  }
  function transferPanel(w, disabled) {
    const destinations=s.devices.filter(d=>d.id!==s.device);
    const result=s.transfer;
    const states={UNKNOWN:w.moveUnknown,STALE:w.moveOld,OFFLINE:w.moveOffline};
    const describe=code=>Object.hasOwn(states,code)?states[code]:w[code]||w.moveUnknown;
    const fields=result?[[w.from,result.source],[w.to,result.target],[w.grouping,result.group]]:[];
    return '<details id="workbench-transfer"><summary>'+esc(w.move)+'</summary>'+paragraph(w.plan)
      +(destinations.length?'<label>'+esc(w.destination)+'<select id="workbench-target" '+disabled+'><option value="">—</option>'
        +destinations.map(d=>'<option value="'+esc(d.id)+'" '+(d.id===s.target?"selected":"")+'>'+esc(d.name||d.model||"Radio")+"</option>").join("")
        +"</select></label>"+button("transfer",w.preview,s.target?"":"disabled"):paragraph(w.noDestination))
      +'<div id="workbench-transfer-result" role="status">'+(result?"<strong>"+esc(describe(result.status))+"</strong><dl>"
        +fields.map(([name,code])=>"<dt>"+esc(name)+"</dt><dd>"+esc(describe(code))+"</dd>").join("")+"</dl>":"")+"</div></details>";
  }
  function render() {
    const w=t(), disabled=s.busy?"disabled":"", snap=s.data?.snapshot, meta=snap?.metadata;
    panel.innerHTML='<h3>'+w.title+'</h3>'+paragraph(w.intro)
      +button("load", s.opened?w.refresh:w.open)
      +'<p id="workbench-status" role="status" aria-live="polite">'+esc(s.busy?w.busy:s.message)+"</p>";
    if(!s.opened) return;
    panel.innerHTML+='<label>'+w.device+'<select id="workbench-device" '+disabled+'><option value="">—</option>'
      +s.devices.map(d=>'<option value="'+esc(d.id)+'" '+(d.id===s.device?"selected":"")+'>'+esc(d.name || d.model || "Radio")+'</option>').join("")+"</select></label>";
    if(!s.devices.length) panel.innerHTML+=paragraph(w.empty);
    if(s.data && s.device) {
      const last=s.data.recent.items.findIndex(i=>i.replayable && i.history_id===s.data.recent.last_radio_id);
      if(last>=0) {
        const i=window.BasswiesnI18n, lang=document.documentElement.lang;
        const safety=i.stationSafety(lang);
        const selection=i.radioCopy(lang,"Letzte Auswahl: ","Last selection: ");
        panel.innerHTML+='<div id="workbench-return">'
          +button("return",selection+s.data.recent.items[last].name,'disabled aria-describedby="workbench-return-limit"')
          +'<p id="workbench-return-limit">'+esc(safety.standby+" "+safety.alternative)+'</p></div>';
      }
      panel.innerHTML+='<label class="toggle-line"><input type="checkbox" id="workbench-auto" '+(s.auto?"checked":"")+'>'+w.auto+'</label>'
        +'<div class="workbench-grid"><section><h4>'+w.diagnosis+'</h4><strong>'+w.cause+'</strong>'+paragraph(w.caution)
        +paragraph(window.BasswiesnI18n.word302("first_event"))
        +(s.data.diagnosis.observations.map(o=>'<details data-detail="'+esc(["diagnosis",o.code,o.observed_at].join(":"))+'"><summary>'
          +esc(label(o.code))+' <small>'+esc(label(o.freshness)+" · "+date(o.observed_at))+'</small></summary>'
          +'<h5>'+esc(window.BasswiesnI18n.word302("meaning"))+'</h5>'+paragraph(window.BasswiesnI18n.word302(o.meaning==="stopped"?"stopped_meaning":o.meaning))
          +'<h5>'+esc(window.BasswiesnI18n.word302("next_step"))+'</h5>'+paragraph(window.BasswiesnI18n.word302(o.next_step))
          +'<h5>'+esc(window.BasswiesnI18n.word302("not_proven"))+'</h5>'+paragraph(window.BasswiesnI18n.word302(o.not_proven))+'</details>').join("") || paragraph(w.noClues))
        +'</section><section><h4>'+w.metadata+'</h4>'+paragraph(w.metadataNote)+'<p>'+esc(label(meta.state))+'</p><dl>'
        +Object.entries(meta.fields).map(([k,v])=>'<dt>'+esc(label(k))+'</dt><dd>'+esc(v||"—")+'</dd>').join("")
        +'<dt>'+w.provenance+'</dt><dd>'+esc(meta.provenance)+'</dd><dt>'+w.age+'</dt><dd>'+esc(meta.age_seconds??w.unknown)+'</dd>'
        +'<dt>'+w.artwork+'</dt><dd>'+(meta.artwork_present?w.yes:w.no)+'</dd></dl>'
        +displayPanel(s.data.display,w)+'</section></div>'
        +connectionPanel(s.data.diagnosis.connectivity,w)+transferPanel(w,disabled)
        +'<details id="workbench-timeline"><summary>'+w.timeline+'</summary><label>'+w.hours+'<select id="workbench-hours" '+disabled+'>'
        +[1,6,24,168].map(n=>'<option '+(s.hours===n?"selected":"")+' value="'+n+'">'+n+' '+(n===1?w.hour:w.hoursPlural)+'</option>').join("")+'</select></label>'
        +(s.data.timeline.truncated?paragraph(w.truncated):"")+noticeList(s.data.timeline.notices,w)
        +(s.data.timeline.items.map(e=>'<p><time>'+esc(date(e.at))+'</time> · <code>'+esc(e.domain+" / "+e.code)+'</code> · '+esc(e.severity)+'</p>').join("")||paragraph(w.noEvents))+"</details>"
        +'<h4>'+w.recent+'</h4><div id="workbench-recents">'
        +(s.data.recent.items.some(item=>item.replayable)?paragraph(w.replayHint):"")
        +(s.data.recent.items.map((item,index)=>'<div class="event-row"><div><strong>'+esc(item.name)+'</strong><small>'+esc(date(item.last_played_at))+'</small></div>'
          +(item.replayable?button("play",w.replay,'data-index="'+index+'"'):esc(w.replayUnavailable))+"</div>").join("")||paragraph(w.noRecent))+"</div>"
        +(s.data.recent.truncated?paragraph(w.truncated):"")
        +(s.replay?'<details id="workbench-readback"><summary>'+w.details+'</summary><pre>'+esc(JSON.stringify(s.replay,null,2))+'</pre></details>':"")
        +'<details id="workbench-shortcut"><summary>'+w.shortcut+'</summary>'+paragraph(w.qrNote)+button("qr",w.qr)
        +(s.qr?'<p><img class="workbench-qr" alt="'+w.qrAlt+'" src="data:image/svg+xml;charset=utf-8,'+encodeURIComponent(s.qr.svg)+'"></p>'
          +'<a href="'+esc(s.qr.url)+'" target="_blank" rel="noopener noreferrer">'+w.openRemote+'</a><p class="workbench-link">'+esc(s.qr.url)+'</p>'+button("copy",w.copyLink):"")+"</details>"
        +'<details id="workbench-snapshots"><summary>'+w.snapshots+'</summary>'+paragraph(w.snapshotNote)
        +'<label>'+w.label+'<input id="workbench-label" maxlength="60" value="'+esc(s.label)+'" '+disabled+'></label>'+button("capture",w.capture)
        +(s.snapshots.map(item=>'<div class="event-row"><div><strong>'+esc(item.label||date(item.captured_at))+'</strong><small>'+esc(date(item.captured_at))+'</small></div><div class="inline-actions">'
          +button("compare",w.compare,'data-snapshot="'+item.id+'"')+button("download",w.download,'data-snapshot="'+item.id+'"')
          +button("remove",w.remove,'data-snapshot="'+item.id+'"')+'</div></div>').join("")||paragraph(w.noSnapshots))
        +(s.diff?'<p>'+esc(date(s.diff.before_at)+" → "+date(s.diff.after_at))+'</p>'+(s.diff.changes.length?
          '<div class="workbench-table"><table><thead><tr><th>'+w.field+'</th><th>'+w.before+'</th><th>'+w.after+'</th></tr></thead><tbody>'
          +s.diff.changes.map(d=>'<tr><td>'+esc(d.field)+'</td><td>'+esc(JSON.stringify(d.before))+'</td><td>'+esc(JSON.stringify(d.after))+'</td></tr>').join("")+'</tbody></table></div>':paragraph(w.noDiff)):"")+"</details>"
        +'<details id="workbench-export"><summary>'+w.export+'</summary>'+paragraph(w.csvNote)+'<label>'+w.days+'<select id="workbench-days">'
        +[1,7,30,365].map(n=>'<option '+(s.days===n?"selected":"")+'>'+n+'</option>').join("")+'</select></label>'+button("csv",w.csv)+"</details>";
    }
    if(s.formats) panel.innerHTML+='<details id="workbench-formats"><summary>'+w.formats+'</summary>'+paragraph(w.formatNote)
      +'<div class="workbench-table"><table><thead><tr><th>'+w.station_name+'</th><th>'+w.format+'</th><th>'+w.assessment+'</th></tr></thead><tbody>'
      +s.formats.items.map(row=>'<tr><td>'+esc(row.name)+'</td><td>'+esc(row.format)+'</td><td>'+esc(label(row.assessment))+'</td></tr>').join("")
      +'</tbody></table></div>'+(s.formats.items.length?"":paragraph(w.noFormats))+(s.formats.truncated?paragraph(w.truncated):"")+"</details>";
  }
  function redraw() {
    // Translated summaries and formatted dates change when the locale changes.
    const key=el=>el.id || el.dataset.detail;
    const open=new Set([...panel.querySelectorAll("details[open]")].map(key).filter(Boolean));
    render();
    panel.querySelectorAll("details").forEach(el=>{if(open.has(key(el))) el.open=true;});
  }
  async function run(fn) {
    if(s.busy) return;
    cancelRefresh();
    if(!active()) {s.message=t().lab;redraw();return;}
    s.busy=true;
    s.message="";redraw();
    try {await fn();}
    catch(error) {
      s.auto=false;
      s.message=t()[error.payload?.detail?.code] || t().failed;
    } finally {s.busy=false;redraw();}
  }
  function selectDevice(id) {
    // Nothing scoped to the old room, including a draft snapshot label, follows a new selection.
    Object.assign(s,{device:id,data:null,qr:null,diff:null,replay:null,snapshots:[],auto:false,target:"",transfer:null,label:""});
  }
  function completeCache(overview, snapshots, hours) {
    const rows = items => Array.isArray(items) && items.every(item => item && typeof item === "object");
    const timeline = overview?.timeline;
    return timeline?.hours === hours && rows(timeline.items)
      && (!timeline.notices || (rows(timeline.notices.series) && rows(timeline.notices.recurrences || [])))
      && rows(overview.recent?.items) && rows(overview.diagnosis?.observations)
      && (overview.display?.fields == null || Array.isArray(overview.display.fields))
      && overview.snapshot?.metadata && rows(snapshots?.items);
  }
  async function data(hours=s.hours, signal) {
    if(!signal) s.transfer=null;
    if(!s.device) return;
    const id=s.device;
    const [overview,snapshots]=await Promise.all([
      api.getJson(route()+"/overview?hours="+hours, {signal}),
      api.getJson(route()+"/snapshots", {signal}),
    ]);
    // Never relabel a previous result or export after a failed range change.
    if (signal?.aborted || id !== s.device || !active()) return;
    if (!completeCache(overview, snapshots, hours)) throw new Error("Incomplete cache");
    Object.assign(s, {data: overview, hours, snapshots: snapshots.items, diff: null, transfer: null});
  }
  async function download(url, name) {
    const response=await fetch(url);
    if(!response.ok) throw new Error("Download failed");
    saveBlob(await response.blob(),name);
  }
  function saveBlob(blob, name) {
    const href=URL.createObjectURL(blob), link=document.createElement("a");
    link.href=href;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(href),1000);
  }
  function exportNotices({hours,truncated,notices}) {
    // No station, ID, free text, absolute time of day or unrelated events.
    const report={hours, truncated, intervals_truncated:notices.intervals_truncated,
      max_gap_seconds:notices.max_gap_seconds, event_count:notices.event_count,
      series:notices.series.map(({domain,code,count,offset_seconds,first_at,last_at})=>
        ({domain,code,count,offset_seconds,span_seconds:Math.floor((Date.parse(last_at)-Date.parse(first_at))/1000)}))};
    saveBlob(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}),"basswiesn-notices.json");
  }
  async function replay(item) {
    const id=s.device, room=s.devices.find(device=>device.id===id);
    const current=()=>active() && id===s.device && panel.querySelector("#workbench-device")?.value===id
      && s.data?.recent.items.includes(item);
    if(!room || !item?.replayable || !Number.isSafeInteger(item.history_id) || !Number.isSafeInteger(item.station_id)
        || !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(id)) throw new Error("invalid_replay");
    // Same module instance as the remote, including browser-local choices
    // when storage is unavailable. Never inherit a different room's slider.
    const {startVolume,checkedCommand}=await import("./control-state.mjs");
    const maximum=()=>{
      const request=startVolume(id,1,true);
      return request===1 ? 1 : request.ceiling;
    };
    if(!current()) return;
    const ceiling=maximum(), w=t();
    const confirmation=[w.device+": "+(room.name||room.model||id),w.station_name+": "+item.name,
      w.replayMax+": "+ceiling,w.replayAsk].join("\n");
    if(!window.confirm(confirmation) || !current()) return;
    // A second tab could have tightened the limit while the prompt was open.
    if(maximum()!==ceiling) throw new Error("invalid_evening_limit");
    s.auto=false;
    s.replay=null;
    const receipt=await api.postJson(route()+"/recent/"+item.history_id+"/play",
      {approve:true,revision:item.revision,safe_volume:{ceiling}});
    if(!current()) return;
    try {
      checkedCommand(id,receipt,{station:String(item.station_id),ceiling});
      if(receipt.readback.device_id!==id || receipt.readback.confirmed_playing!==true) throw new Error("unconfirmed_replay");
    } catch {
      s.message=t().replayUnconfirmed;
      return;
    }
    s.replay=receipt;
    try {await data();s.message=t().replaySent;}
    catch {s.message=t().replayRefreshFailed;}
  }
  panel.addEventListener("click",event=>{
    const b=event.target.closest("[data-workbench]");
    if(!b || b.disabled || s.busy) return;
    const action=b.dataset.workbench, item=s.data?.recent.items[Number(b.dataset.index)];
    if(action==="return") return;
    if(action==="play") {
      if(panel.querySelector("#workbench-device")?.value!==s.device) return;
      return run(async()=>{
        try {await replay(item);}
        catch(error) {
          const warning=window.BasswiesnI18n.stationStartError(document.documentElement.lang,error);
          if(warning) s.message=warning;
          else if(error.message==="invalid_evening_limit") s.message=t().replayLimit;
          else if(error.payload?.detail?.code) throw error;
          else s.message=t().replayUnconfirmed;
        }
      });
    }
    if(action==="remove" && !window.confirm(t().removeAsk)) return;
    run(async()=>{
      if(action==="load") {
        s.transfer=null;
        const [devices,formats]=await Promise.all([api.getJson(base+"/devices"),api.getJson(base+"/formats")]);
        s.devices=devices.devices;s.formats=formats;s.opened=true;
        if(!s.devices.some(d=>d.id===s.device)) selectDevice(s.devices[0]?.id||"");
        if(!s.devices.some(d=>d.id===s.target && d.id!==s.device)) s.target="";
        await data();s.message=t().ready;
      }
      if(action==="transfer") {
        s.transfer=null;
        const source=s.device,target=s.target;
        if(!source || !target || source===target) return;
        const result=await api.postJson(base+"/room-transfer-preview",{source_device_id:source,target_device_id:target});
        if(!active() || s.device!==source || s.target!==target) return;
        if(result?.executable!==false || result.radio_contacted!==false || result.volume_policy!=="KEEP_TARGET"
          || result.live_check_required!==true || !["LIVE_CHECK_REQUIRED","BLOCKED","INCOMPLETE"].includes(result.status)) {
          s.message=t().failed;
          return;
        }
        s.transfer=result;
      }
      if(action==="qr") s.qr=await api.postJson(route()+"/qr",{origin:location.origin});
      if(action==="copy") {
        try {await navigator.clipboard.writeText(s.qr.url);s.message=t().copied;}
        catch {s.message=t().clipboardFailed;}
      }
      if(action==="capture") {await api.postJson(route()+"/snapshots",{label:s.label});s.label="";await data();s.message=t().snapshotSaved;}
      if(action==="compare") s.diff=await api.getJson(route()+"/snapshots/"+b.dataset.snapshot+"/compare");
      if(action==="download") await download(route()+"/snapshots/"+b.dataset.snapshot+"/download","basswiesn-cached-state.json");
      if(action==="notice-export") exportNotices(s.data.timeline);
      if(action==="remove") {await api.deleteJson(route()+"/snapshots/"+b.dataset.snapshot);s.diff=null;await data();}
      if(action==="csv") await download(route()+"/listening.csv?days="+s.days,"basswiesn-listening.csv");
    });
  });
  panel.addEventListener("focusin",cancelRefresh);
  panel.addEventListener("input",event=>{
    cancelRefresh();
    if(event.target.id==="workbench-label") s.label=event.target.value;
  });
  panel.addEventListener("change",event=>{
    cancelRefresh();
    if(event.target.id==="workbench-days") s.days=Number(event.target.value);
    if(event.target.id==="workbench-auto") s.auto=event.target.checked;
    if(event.target.id==="workbench-hours") {
      const hours = Number(event.target.value);
      if(s.busy) {event.target.value=String(s.hours);return;}
      run(()=>data(hours));
    }
    if(event.target.id==="workbench-target") {
      if(s.busy) {event.target.value=s.target;return;}
      s.transfer=null;s.target=event.target.value;
      panel.querySelector("#workbench-transfer-result").replaceChildren();
      panel.querySelector('[data-workbench="transfer"]').disabled=!s.target;
    }
    if(event.target.id==="workbench-device") {
      if(s.busy) {event.target.value=s.device;return;}
      selectDevice(event.target.value);
      run(data);
    }
  });
  // Only an explicit operation owns the controls. A cache refresh must yield
  // to edits or navigation, even after its response has left the server.
  let timer = null, refresh = null;
  function cancelRefresh() {
    if (!refresh) return;
    clearTimeout(refresh.deadline);
    refresh.controller.abort();
    refresh = null;
  }
  function canRefresh() {
    if (!s.auto || s.busy || !active() || document.hidden || !panel.getClientRects().length) return false;
    const focus = document.activeElement;
    return !panel.contains(focus) || !focus.matches('input:not([type=checkbox]),select,textarea');
  }
  async function refreshCache() {
    if (refresh || !canRefresh()) return;
    const current = {controller: new AbortController()};
    refresh = current;
    // A stalled cache is no longer a current observation. Leave the last
    // usable display and require the user to opt in again after a failure.
    function failed() {
      if (refresh !== current) return;
      cancelRefresh();
      s.auto = false;
      s.message = t().failed;
      redraw();
    }
    current.deadline = setTimeout(failed, 15_000);
    try {
      await data(s.hours, current.controller.signal);
    } catch {
      failed();
      return;
    }
    if (refresh !== current) return;
    clearTimeout(current.deadline);
    refresh = null;
    redraw();
  }
  function startTimer() {
    if (timer !== null) return;
    timer = setInterval(refreshCache, 10_000);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) cancelRefresh();
  });
  const labView = panel.closest(".view");
  if (labView) new MutationObserver(() => {
    if (!labView.classList.contains("is-active")) cancelRefresh();
  }).observe(labView, {attributes: true, attributeFilter: ["class"]});
  window.addEventListener("pagehide",()=>{cancelRefresh();clearInterval(timer);timer=null;s.auto=false;});
  window.addEventListener("pageshow",()=>{startTimer();redraw();});
  startTimer();
  new MutationObserver(()=>redraw()).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
  new MutationObserver(()=>{
    if(!active() && (s.auto || s.qr || s.target)) {
      cancelRefresh();
      s.auto=false;s.qr=null;s.target="";s.transfer=null;redraw();
    }
  }).observe(document.body,{attributes:true,attributeFilter:["class"]});
  render();
})();
