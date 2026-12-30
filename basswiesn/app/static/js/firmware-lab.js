/* Every radio observation needs a new gesture. No polling, discovery or writes. */
(() => {
  "use strict";
  const panel = document.getElementById("firmware-lab"), api = window.BasswiesnApi;
  if (!panel || !api) return;
  panel.dataset.authoredCopy = "true";
  const text = (de,en) => /^de\b/i.test(document.documentElement.lang) ? de : en;
  const active = () => document.body.classList.contains("lab-mode");
  const wifiLabels = () => ({
    wifi:text("WLAN prüfen","Inspect Wi-Fi"),
    wifiInterface:text("WLAN-Schnittstelle","Wi-Fi interface"),
    ethernetInterface:text("Schnittstelle laut Firmware: Ethernet","Firmware interface label: Ethernet"),
    networkInterfaces:text("Netzwerkschnittstellen","Network interfaces"),
    wifiStats:text("WLAN-Statistik","Wi-Fi statistics"),
    wifiRunning:text("Funkschnittstelle aktiv","Wireless interface running"),
    wifiChannel:text("Kanalhinweis","Channel hint"),
    wifiSignal:text("Signal","Signal"), linkMode:text("Betriebsart","Mode"), linkState:"Status",
    STATION:text("WLAN-Client","Wi-Fi client"), ACCESS_POINT:"Access Point",
    NETWORK_UNKNOWN:text("Unbekannt","Unknown"),
    NETWORK_WIFI_CONNECTED:text("Verbunden","Connected"),
    NETWORK_WIFI_CONNECTING:text("Verbindungsaufbau","Connecting"),
    NETWORK_WIFI_DISCONNECTED:text("Getrennt","Disconnected"),
    NETWORK_WIFI_RADIO_OFF:text("WLAN ausgeschaltet","Wi-Fi off"),
    NETWORK_ENTERED_AP_MODE:text("Access Point aktiv","Access point active"),
    NETWORK_EXITED_AP_MODE:text("Access Point verlassen","Access point exited"),
    NETWORK_ETHERNET_CONNECTED:text("Aktiv · kein Kabelnachweis","Active · cable not verified"),
    NETWORK_ETHERNET_DISCONNECTED:text("Getrennt","Disconnected"),
    INVALID_SIGNAL:text("Nicht auswertbar","Invalid"),
    POOR_SIGNAL:text("Schlecht","Poor"), MARGINAL_SIGNAL:text("Grenzwertig","Marginal"),
    GOOD_SIGNAL:text("Gut","Good"), EXCELLENT_SIGNAL:text("Sehr gut","Excellent"),
    wifiDifferent:text("Die beiden Abfragen liefern unterschiedliche Werte. In Ruhe erneut prüfen.",
      "The two readings differ. Check again when the connection settles."),
    wifiUnclear:text("Der WLAN-Zustand bleibt offen. Gespeicherte Meldungen in den Radio-Werkzeugen prüfen.",
      "Wi-Fi state unclear. Check saved events in Radio tools."),
    wifiAmbiguous:text("Mehrere WLAN-Schnittstellen ohne eindeutige Zuordnung.",
      "More than one Wi-Fi interface and no clear selection."),
    wifiSetupMode:text("Das Radio meldet einen eigenen Access Point. Einrichtung prüfen.",
      "The radio reports its own access point. Check setup."),
    wifiConnecting:text("Das Radio baut die Verbindung auf. Kurz warten und erneut prüfen.",
      "The radio is connecting. Wait a moment and check again."),
    wifiInactive:text("WLAN getrennt oder inaktiv. Eine LAN-Verbindung ist weiterhin möglich.",
      "Wi-Fi disconnected or inactive. Ethernet may still be available."),
    wifiWeak:text("Schwaches Signal gemeldet. Standort und weitere Messungen vergleichen.",
      "Weak signal reported. Compare placement and further readings."),
    wifiSharedInterface:text("WLAN aktiv. Die Firmware nennt dieselbe Schnittstelle auch Ethernet. Das bedeutet nicht, dass ein Kabel steckt.",
      "Wi-Fi is active. The firmware also calls this interface Ethernet. This does not mean a cable is connected."),
    wifiAlongsideLan:text("Die Schnittstellenliste zeigt LAN, die Statistik aktives WLAN. Der genutzte Weg bleibt offen.",
      "The interface list shows Ethernet, statistics show active Wi-Fi. The route in use is unknown."),
    wifiConnected:text("WLAN verbunden. Das bestätigt weder Internetzugang noch störungsfreie Wiedergabe.",
      "Wi-Fi connected. Internet access and uninterrupted playback are not verified."),
    wifiRunningOnly:text("WLAN-Schnittstelle aktiv. Verbindung zum Router nicht bestätigt.",
      "Wireless interface running. Connection to the router not confirmed."),
    wifiRecoveryBench:text("SoundTouch 30 (SCM): Wiederverbindung nur im Emulator geprüft. Kein automatischer Eingriff.",
      "SoundTouch 30 (SCM): reconnection tested in emulation only. No automatic action."),
    wifiRecoveryPortable:text("Portable (SCM): Nur Diagnose. Eine Wiederverbindung muss im Akku- und Netzbetrieb getrennt geprüft werden.",
      "Portable (SCM): diagnostics only. Reconnection needs separate checks on battery and mains power."),
    wifiRecoverySm2:text("SoundTouch 20 (SM2): Nur Diagnose. Der WLAN-Test für SCM ist nicht übertragbar.",
      "SoundTouch 20 (SM2): diagnostics only. The SCM Wi-Fi trial does not apply to SM2."),
    wifiRecoveryUnknown:text("Kein eindeutig passendes WLAN-Profil. Nur Diagnose, keine automatische Wiederverbindung.",
      "No matching Wi-Fi recovery profile confirmed. Diagnostics only, no automatic reconnection."),
    wifiRecoveryChanged:text("Geräteprofil während der Messung geändert. Messwerte verworfen. Bitte erneut prüfen.",
      "Device profile changed during inspection. Readings discarded. Please check again."),
  });
  const outputLabels = () => ({
    silence:text("Musik läuft, aber kein Ton?","Playing but no sound?"),
    outputChanged:text("Quelle oder Wiedergabestatus hat sich geändert. Bitte nach dem Wechsel erneut prüfen.",
      "The source or playback state changed. Check again after the change."),
    outputUnknown:text("Wiedergabestatus unklar. Prüfe zuerst die ausgewählte Quelle.",
      "Playback state unclear. Check the selected source first."),
    outputBuffering:text("Das Radio puffert noch. Bei längerem Stillstand den Dienst prüfen.",
      "The radio is buffering. Check service availability if this persists."),
    outputIdle:text("Die Wiedergabe ist pausiert oder gestoppt. Quelle prüfen.",
      "Playback is paused or stopped. Check the source."),
    outputLevelMissing:text("Wiedergabe gemeldet, aber Lautstärke oder Stummschaltung nicht bestätigt.",
      "Playback reported, but volume or mute could not be confirmed."),
    outputTransition:text("Der Pegel ändert sich gerade. Bitte kurz warten und erneut prüfen.",
      "The volume is changing. Wait a moment and check again."),
    outputMuted:text("Wiedergabe gemeldet, Radio stumm. Vor dem Aufheben zuerst den Pegel prüfen.",
      "Playback reported, radio muted. Check the level before unmuting."),
    outputZero:text("Wiedergabe gemeldet, Lautstärke null. Prüfe, ob das beabsichtigt ist.",
      "Playback reported, volume is zero. Check whether this was intentional."),
    outputUnexplained:text("Wiedergabe gemeldet. Lautstärke und Stummschaltung erklären die Stille nicht. Quelle und Gruppe prüfen.",
      "Playback reported. Volume and mute do not explain the silence. Check the source and group."),
    setupAudioLock:text("Die Audiosperre blockiert neue Starts. In der Einrichtung die Audio-Sicherheitsprüfung öffnen.",
      "The audio lock blocks new starts. Open the audio safety check in Setup."),
    providerWaiting:text("BASSWIESN wartet beim lokalen Senderstart auf die Pegelprüfung. Nicht erneut starten.",
      "BASSWIESN is waiting for the local station’s volume check. Do not start it again."),
    providerHold:text("Lokaler Senderstart nicht freigegeben. Audio-Sicherheitsprüfung im Setup prüfen.",
      "Local station start not cleared. Review the audio safety check in Setup."),
    internalMuteUnknown:text("Interne Stummschaltung und Verstärker lassen sich hier nicht auslesen. Gespeicherte Meldungen unter „Radio-Werkzeuge“ prüfen.",
      "Internal mute and amplifier state cannot be read here. Check saved messages under Radio tools."),
    PLAY_STATE:text("Wiedergabe","Playing"), PAUSE_STATE:text("Pausiert","Paused"),
    STOP_STATE:text("Gestoppt","Stopped"), BUFFERING_STATE:text("Puffert","Buffering"),
    BUFFERING:text("Puffert","Buffering"),
  });
  const element = (tag, content = "", id = "") => {
    const node = document.createElement(tag);
    if (id) node.id = id;
    node.textContent = content;
    return node;
  };
  // ErrorType numbers are not unique. The backend checks each name/value
  // pair before selecting one of these messages; never guess from a number.
  const reasonLabels = () => ({
    CLIENT_JSON_ERROR:text("Die Anfrage ist nicht lesbar. Datenformat prüfen.",
      "The request could not be read. Check the data format."),
    MARGE_UNAUTHORIZED_ERROR:text("Der Kontodienst hat den Zugriff abgelehnt. Anmeldung prüfen.",
      "The account service denied access. Check sign-in."),
    SERVER_JSON_ERROR:text("Die Serverantwort ist nicht lesbar. Datenformat prüfen.",
      "The server response could not be read. Check the data format."),
    MARGE_WRONG_PASSWORD_ERROR:text("Der Kontodienst meldet ein falsches Passwort. Anmeldung prüfen.",
      "The account service reports an incorrect password. Check sign-in."),
    UNKNOWN_SOURCE_ERROR:text("Unbekannte Quelle. Mit der Quellenliste des Radios vergleichen.",
      "Unknown source. Check the radio's source list."),
    PANDORA_GEO_RESTRICTION_ERROR:text("Pandora ist in dieser Region nicht verfügbar.",
      "Pandora is unavailable in this region."),
    DLNA_NOT_PLAYABLE_ERROR:text("DLNA-Wiedergabe nicht möglich. Datei und Format prüfen.",
      "DLNA playback unavailable. Check the file and format."),
    INVALID_SOURCE_TYPE:text("Ungültiger Quellentyp. Unterstützte Quellen am Radio prüfen.",
      "Invalid source type. Check which sources the radio supports."),
    WIFI_PROFILE_SETUP_FAILED:text("WLAN-Profil konnte nicht eingerichtet werden. Netzwerkauswahl prüfen.",
      "Wi-Fi setup failed. Check the selected network."),
    DEVICE_UNABLE_TO_RESPOND_NOT_READY:text("Radio noch nicht bereit. Warten und Status erneut lesen.",
      "Radio not ready. Wait and read the status again."),
    SOURCE_DISCONNECTED:text("Quelle getrennt. Zustand von Quelle und Verbindung prüfen.",
      "Source disconnected. Check source and connection."),
    ERROR_ACCESSING_VOLUME:text("Lautstärke nicht abrufbar. Pegel und Stummschaltung prüfen.",
      "Volume unavailable. Check the level and mute state."),
    STORED_MUSIC_RENDERER_BAD_FORMAT:text("Dateiformat nicht unterstützt. Codec und Container prüfen.",
      "Unsupported file format. Check the codec and container."),
    STORED_MUSIC_SERVER_NO_RESPONSE:text("Medienserver antwortet nicht. Server und Verbindung prüfen.",
      "Media server not responding. Check the server and connection."),
    STORED_MUSIC_SERVER_NOT_FOUND:text("Medienserver nicht gefunden. Prüfen, ob das Radio ihn im Netzwerk sieht.",
      "Media server not found. Check if the radio can see it on the network."),
    STORED_MUSIC_EMPTY_CONTAINER:text("In diesem Ordner wurden keine Inhalte gefunden.",
      "No items were found in this folder."),
    STORED_MUSIC_RENDERER_NOT_AVAILABLE:text("Wiedergabegerät nicht verfügbar. Geräteauswahl prüfen.",
      "Playback device unavailable. Check the selected device."),
    STORED_MUSIC_SOURCE_NOT_ACTIVATED:text("Musikbibliothek nicht aktiv. Quelle am Radio prüfen.",
      "Music library inactive. Check the source on the radio."),
    STORED_MUSIC_SERVER_IS_INDEXING:text("Der Medienserver liest die Bibliothek noch ein. Bitte warten.",
      "The media server is still indexing the library. Please wait."),
    STORED_MUSIC_MISSING_ACCOUNT:text("Zuordnung zur Musikbibliothek fehlt. Bibliotheksauswahl prüfen.",
      "Missing library account. Check the selected library."),
    STORED_MUSIC_UNKNOWN_ACCOUNT:text("Unbekannte Musikbibliothek. Aktuelle Quellenliste prüfen.",
      "Unknown library account. Check the current source list."),
    STORED_MUSIC_AP_DECODER:text("Musikdatei kann nicht dekodiert werden. Dateiformat prüfen.",
      "Cannot decode the music file. Check its format."),
    STORED_MUSIC_AP_UNDERRUN:text("Audiopuffer der Bibliothek leer. Datenübertragung prüfen.",
      "Library audio buffer ran dry. Check media delivery."),
    CONTENT_ITEM_SELECT_TO_MULTIROOM_MASTER_FAILED:text("Auswahl am Hauptradio fehlgeschlagen. Aktuellen Titel prüfen.",
      "Selection on the main radio failed. Check the current track."),
    OPERATION_NOT_COMPLETED_NOT_MASTER:text("Dieses Radio ist nicht das Hauptradio. Gruppenzuordnung prüfen.",
      "This is not the main radio. Check group membership."),
    OPERATION_NOT_COMPLETED_UNSUPPORTED_ACTION:text("Multiroom-Aktion nicht unterstützt. Quelle prüfen.",
      "Multiroom action unsupported. Check the selected source."),
    OPERATION_NOT_COMPLETED_NOT_IN_ZONE_MODE:text("Radio ist nicht im Zonenmodus. Multiroom-Gruppe prüfen.",
      "Radio is not in zone mode. Check the multiroom group."),
    AUDIO_ERROR_BAD_URL:text("Ungültige Audioadresse. Senderadresse prüfen.","Invalid audio URL. Check the station address."),
    AUDIO_ERROR_DECODER:text("Decoderfehler. Audioformat prüfen.","Decoder error. Check the audio format."),
    AUDIO_ERROR_TIMEOUT:text("Audio-Zeitüberschreitung. Stream und Verbindung prüfen.","Audio timeout. Check stream and connection."),
    AUDIO_ERROR_BAD_MEDIA_PLAYLIST:text("Ungültige Wiedergabeliste. Einträge prüfen.","Invalid playlist. Check the entries."),
    SIRIUSXM_PRESETS_REQUEST_ERROR:text("SiriusXM-Presets konnten nicht geladen werden.",
      "Could not load SiriusXM presets."),
    SIRIUSXM_FAVORITES_REQUEST_ERROR:text("SiriusXM-Favoriten konnten nicht geladen werden.",
      "Could not load SiriusXM favorites."),
    BMX_HTTP_ERROR:text("HTTP-Fehler beim Anbieter. Zeitlinie prüfen – Grund noch offen.",
      "Provider HTTP error. Check timeline; cause unknown."),
    BMX_JSON_PARSE_ERROR:text("Anbieterantwort nicht lesbar. Datenformat prüfen.",
      "Cannot read the provider response. Check the data format."),
    NETWORK_ANALYSIS_MARGE_IS_DOWN:text("Kontodienst nicht erreichbar. Wiedergabe getrennt prüfen.",
      "Account service unreachable. Check playback separately."),
    NETWORK_ANALYSIS_INTERMITTENT_DNS:text("DNS-Namensauflösung fällt zeitweise aus. DNS am Router prüfen.",
      "DNS resolution is intermittent. Check DNS on the router."),
    NETWORK_ANALYSIS_MISSING_UPLINK:text("Netzwerk ohne Verbindung nach außen. Routerverbindung prüfen.",
      "No upstream network connection. Check the router's connection."),
    NETWORK_ANALYSIS_WAITING_FOR_DHCP_SERVER:text("Radio wartet auf eine IP-Adresse. DHCP am Router prüfen.",
      "Radio waiting for an IP address. Check DHCP on the router."),
    NETWORK_ANALYSIS_NETWORK_BRIDGE_DOWN:text("Netzwerkbrücke nicht verfügbar. Netzwerkverbindung prüfen.",
      "Network bridge unavailable. Check network connectivity."),
    NETWORK_ANALYSIS_NETWORK_CONNECTION_LOST:text("Netzwerkverbindung verloren. Wiederverbindung prüfen.",
      "Network connection lost. Check whether the radio reconnected."),
    NETWORK_ANALYSIS_SETUP_NOT_DONE:text("Netzwerkeinrichtung unvollständig. Einrichtungsstatus prüfen.",
      "Network setup incomplete. Check setup status."),
    NETWORK_ANALYSIS_SSID_NOT_IN_RANGE:text("WLAN nicht in Reichweite. Empfang und Netzwerkname prüfen.",
      "Wi-Fi network out of range. Check reception and the network name."),
    GROUP_BUSY_WITH_PREVIOUS_REQUEST_ERROR:text("Vorheriger Gruppenauftrag läuft noch. Warten und Gruppe neu einlesen.",
      "Previous group operation still running. Wait and refresh the group."),
    GROUP_MEMBER_MISSING_ERROR:text("Gruppenmitglied fehlt. Teilnehmer auf den Radios vergleichen.",
      "Group member missing. Compare members reported by each radio.")
  });
  let generation = 0;
  function build() {
    generation++;
    panel.lang = text("de","en");
    const labels = {
      ...reasonLabels(),
      ...outputLabels(),
      ...wifiLabels(),
      ...window.BasswiesnAccessories.labels(text),
      intelligence:text("Dienste und Startpegel prüfen","Inspect services and wake volume"),
      wakeVolume:text("Lautstärkeschwellen beim Einschalten","Wake volume thresholds"),
      model:text("Modell","Model"), variant:text("Variante","Variant"), platform:text("Plattform","Platform"),
      low:text("Untere Schwelle","Lower threshold"), high:text("Obere Schwelle","Upper threshold"),
      activeSource:text("Ausgewählte Quelle","Selected source"),
      serviceState:text("Dienststatus","Service status"), service:text("Dienst","Service"),
      LOCAL_INTERNET_RADIO:text("Lokales Internetradio","Local internet radio"),
      LOCAL_MUSIC:text("Lokale Musik","Local music"), STORED_MUSIC:text("Musikbibliothek","Music library"),
      STORED_MUSIC_MEDIA_RENDERER:text("Bibliothek: Wiedergabegerät","Library: playback device"),
      MUSIC_LIBRARY:text("Musikbibliothek","Music library"), NOTIFICATION:text("Hinweistöne","Notifications"),
      available:text("Verfügbar","Available"), selected:text("Ausgewählt","Selected"),
      silentLevel:text("Lautstärke auf null oder Radio stummgeschaltet. Am Gerät prüfen.",
        "Volume is zero or the radio is muted. Check the radio."),
      volumeChanging:text("Zielpegel und aktueller Pegel unterscheiden sich. Nach kurzer Zeit neu prüfen.",
        "Target and current volume differ. Check again in a moment."),
      events:text("Nächste Änderung beobachten", "Observe next change"),
      recovery:text("Wiedergabestopp prüfen","Inspect playback stop"),
      connections:text("Bluetooth und Stereokanal","Bluetooth and stereo channel"),
      btStatus:text("Bluetooth bei aktiver Quelle","Bluetooth while selected"),
      channel:text("Gemeldeter Kanal dieses Radios","This radio's reported channel"),
      role:text("Kanal","Channel"),status:"Status",LEFT:text("Links","Left"),RIGHT:text("Rechts","Right"),
      NORMAL:text("Normal","Normal"), CONNECTED:text("Verbunden","Connected"),
      CONNECTING:text("Verbindungsaufbau","Connecting"), DISCOVERABLE:text("Sichtbar","Discoverable"),
      balance:"Balance",clockDisplay:text("Standby-Uhr","Standby clock"),
      NOT_AVAILABLE:text("Nicht verfügbar","Unavailable"),
      code:"Code",http:"HTTP",inactivity:text("Inaktivitätsereignis","Inactivity event"),
      recentGate:text("In den letzten 5 Minuten hat BASSWIESN hier Audio zurückgehalten. Startlautstärke und Stummschaltung prüfen. Ob es dieselbe Sitzung war, ist offen.",
        "BASSWIESN withheld audio for this radio within the last 5 minutes. Check start volume and mute. It may have been another session."),
      INVALID_SOURCE:text("Quelle abgelehnt","Source rejected"),STANDBY:"Standby",
      noStopSignal:text("Kein eindeutiger Hinweis auf Zeitlimit oder Kontosperre","No explicit timeout or account suspension marker"),
      RADIO_INACTIVITY_EXPIRED:text("Radio meldet abgelaufene Inaktivitätsfrist","Radio reported an inactivity timeout"),
      RADIO_ACCOUNT_SUSPENDED:text("Radio meldet eine Kontosperre","Radio reported a suspended account"),
      track:text("Titel","Track"), artist:text("Interpret","Artist"), album:"Album",
      stationName:text("Sender","Station"), extra:text("Zusatztext","Additional text"), text:"Text",
      metadata:text("Titelinformationen","Track information"),
      CHANGED:text("Auswahl hat gewechselt. Daten verworfen.","Selection changed. Readings discarded."),
      recents:text("Letzte Auswahlen lesen","Read recent selections"), source:text("Quelle","Source"), name:"Name",
      selection:text("Auswahl · Wiedergabe unbestätigt","Selection · playback unconfirmed"),
      EMPTY:text("Keine Einträge zurückgemeldet.","No entries returned."),
      stereo:text("Stereo-Eignung","Stereo capability"), supported:text("Unterstützt","Supported"),
      lrStereoCapable:text("Stereo-Eignung · kein Nachweis einer Kopplung","Stereo pairing capability · not pairing status"),
      bluetooth:text("Bluetooth prüfen","Inspect Bluetooth"), count:text("Anzahl","Count"),
      paired:text("Gespeicherte Bluetooth-Kopplungen","Stored Bluetooth pairings"),
      cause:text("Grund","Reason"),
      deferred:text("Erneute Abfrage vorübergehend ausgesetzt","Repeat query temporarily paused"),
      NOT_FOUND:text("Die Firmware hat den Abfragepfad nicht gefunden (HTTP 404).",
        "The firmware could not find this readout (HTTP 404)."),
      audio:text("Klang prüfen","Inspect audio"), NOT_ADVERTISED:text("Nicht angeboten","Not advertised"),
      audiodspcontrols:text("Klangmodi","Sound modes"), audiomode:text("Aktiv","Active"),
      audioproducttonecontrols:text("Klangregelung","Tone controls"), audioproductlevelcontrols:text("Kanalpegel","Speaker levels"),
      frontCenterSpeakerLevel:text("Mitte","Center"), rearSurroundSpeakersLevel:text("Hinten","Rear"),
      treble:text("Höhen","Treble"), supportedaudiomodes:text("Verfügbar","Available"),
      videosyncaudiodelay:text("Audioverzögerung","Audio delay"), value:text("Istwert","Current"),
      minValue:"Min", maxValue:"Max", step:text("Schritt","Step"),
      volume:text("Lautstärke", "Volume"), mute:text("Stumm","Muted"),
      playback:text("Wiedergabe","Playback"), playStatus:text("Status","State"),
      reportedPreset:text("Vom Radio gemeldetes Preset","Radio-reported preset"),
      slot:text("Speicherplatz","Slot"), isAdvertisement:text("Werbung","Advertisement"),
      radio_error:text("Radio meldet einen Fehler","Device error"),
      zone:"Multiroom", sources:text("Quellen","Sources"), info:"Info", bass:"Bass", presets:"Presets",
      group:text("Gruppe","Group"), catalog:text("Katalog","Catalog"), library:text("Medienserver","Media server"),
      critical:text("Systemmeldung","System alert"), services:text("Dienste","Services"),
      accounts:text("Quellenkonten","Source accounts"),
      connection:text("Verbindung","Connection"),
      language:text("Sprache","Language"), deviceName:text("Gerätename","Device name"),
      configuration:text("Einrichtungsstatus","Setup status"), softwareUpdate:text("Firmware-Update","Firmware update"),
      RADIO_BUSY:text("Für dieses Radio läuft bereits eine Abfrage.","A check is already running for this radio."),
      LAB_MODE_REQUIRED:text("Bitte zuerst LAB aktivieren.","Enable LAB first."),
      DEVICE_ACCESS_DENIED:text("Prüfung für dieses Radio nicht freigegeben.","Inspection not permitted for this radio."),
      choose:text("Bitte Radio auswählen","Choose a radio"),
      READ_BACK:text("Zurückgelesen","Read back"), HINT_ONLY:text("Hinweis, nicht verifiziert","Hint only"),
      TIMEOUT:text("Zeit abgelaufen. Kein Zustand bestätigt.","Timed out. No state confirmed."),
      NO_CHANGE_OBSERVED:text("Im Beobachtungsfenster kam keine Änderungsmeldung. Das ist im Standby möglich. Ob Ereignisse zuverlässig ankommen, bleibt offen.",
        "No change notification arrived during the observation window. This can happen in standby. Event delivery remains unverified."),
      UNKNOWN_EVENT:text("Unbekanntes Ereignis","Unknown event"),
      DISCONNECTED:text("Verbindung beendet","Disconnected"),
      INVALID_RESPONSE:text("Antwort nicht auswertbar","Unreadable response"),
      IDENTITY_MISMATCH:text("Falsches Gerät – abgebrochen","Device mismatch – stopped"),
      UNCONFIRMED:text("Nicht bestätigt","Unconfirmed"),
      UNAVAILABLE:text("Nicht verfügbar. Gerät und Verbindung prüfen.","Unavailable. Check radio and connection."),
      true:text("Ja","Yes"), false:text("Nein","No")
    };
    const open = element("button",text("Gespeicherte Radios laden","Load saved radios"),"fw-open");
    const result = element("div","","fw-result");
    result.setAttribute("role","status");
    const select = element("select","","fw-target");
    const label = element("label","Radio ");
    label.append(select);
    const row = element("div");
    row.className = "button-row";
    const prefs = window.BasswiesnLabels;
    const aliases = element("div");
    const input = element("select","","fw-input"), alias = element("input","","fw-label");
    const store = element("button",text("Namen speichern","Save label"),"fw-store");
    store.type = "button";
    store.className = "command";
    alias.maxLength = 40;
    for (const id of prefs.inputs) input.add(new Option(id,id));
    const inputTitle = element("label",text("Eingang ","Input "));
    const aliasTitle = element("label",text("Name auf der Fernbedienung ","Remote label "));
    inputTitle.append(input);
    aliasTitle.append(alias);
    aliases.append(inputTitle,aliasTitle,store,element("p",text(
      "Nur in diesem Browser und im LAB. Zum Löschen leer speichern. Das Radio bleibt unverändert.",
      "This browser in LAB only. Save an empty label to remove it. The radio stays unchanged.")));
    const sync = () => { alias.value = prefs.read(select.value,input.value); };
    input.addEventListener("change",()=>{ reset(); sync(); });
    store.addEventListener("click",()=>{
      if (!active()) return;
      const saved = prefs.save(select.value,input.value,alias.value);
      if (saved) { sync(); prefs.refresh(); }
      result.textContent = saved ? text("Lokal gespeichert.","Saved locally.") : text("Browserspeicher nicht verfügbar.","Browser storage unavailable.");
    });
    const hide = () => {
      label.hidden = !select.length;
      aliases.hidden = row.hidden = !select.value;
    };
    hide();
    const setBusy = busy => {
      for (const button of [open,store,...row.children]) button.disabled = busy;
    };
    function reset() {
      generation++;
      result.replaceChildren();
      setBusy(false);
    }
    function show(report, action) {
      result.replaceChildren();
      if (report.status !== "OBSERVED") result.append(element("p",labels[report.status] || labels.UNAVAILABLE));
      const other = element("details");
      const unselected = new Set();
      if (action === "intelligence" && report.readings.length) {
        result.append(element("p",text(
          "Momentaufnahme des Radios. Ein nicht verfügbarer Dienst ist nicht automatisch die Ursache einer Wiedergabestörung.",
          "Snapshot from the radio. An unavailable service does not necessarily explain a playback issue.")));
        for (const entry of report.readings) {
          if (entry.topic === "serviceState" && entry.values.selected === false && entry.values.service) {
            unselected.add(entry.values.service);
          }
        }
        other.append(element("summary",text("Nicht ausgewählte Dienste","Other services not selected")));
      }
      for (const entry of report.readings) {
        const line = element("p");
        const topic = entry.topic === "name" ? labels.deviceName : labels[entry.topic] || entry.topic;
        line.append(element("strong",topic), " · ", labels[entry.state] || entry.state);
        for (const [k,v] of Object.entries(entry.values)) {
          const known = ["role","status","source","service","playStatus","linkMode","linkState","wifiSignal","cause"].includes(k) || typeof v === "boolean";
          const value = known && Object.hasOwn(labels,v) ? labels[v] : String(v);
          line.append(element("br"),labels[k] || k, ": ", k === "cause" && v === "TIMEOUT"
            ? text("Zeit abgelaufen beim Lesen des Zählers.","Timed out reading the counter.") : value);
        }
        if (entry.topic === "paired" && entry.state !== "READ_BACK") {
          line.append(element("br"),text("Keine verlässliche Anzahl. Das bedeutet nicht, dass keine Geräte gekoppelt sind.",
            "No reliable count. This does not mean there are no paired devices."));
        }
        if (entry.topic === "wakeVolume" && entry.state === "HINT_ONLY") {
          line.append(element("br"),text(
            "Das Radio kann den Pegel beim Einschalten anpassen. Diese Schwellen sind keine dauerhaften Lautstärkegrenzen.",
            "The radio may adjust volume when it wakes. These thresholds are not permanent volume limits."));
        }
        if (entry.topic === "serviceState" && entry.values.selected === true && entry.values.available === false
            && !report.readings.some(item => item.values.service === entry.values.service && Number.isInteger(item.values.code))) {
          line.append(element("br"),text(
            "Der gewählte Dienst ist nicht verfügbar. Kein eindeutiger Fehlergrund. Vor einem neuen Start „Wiedergabestopp prüfen“ wählen. Das Preset vorerst nicht ändern.",
            "The selected service is unavailable. No specific cause was identified. Use “Inspect playback stop” before restarting. Leave the preset unchanged for now."));
        }
        // Keep a service and its reason together, even when the radio sent
        // unrelated faults before reporting the currently selected source.
        (unselected.has(entry.values.service) ? other : result).append(line);
        const {value,minValue,maxValue} = entry.values;
        // Balance is an integer; its firmware descriptor exposes no step.
        const step = entry.topic === "balance" ? 1 : entry.values.step;
        if (entry.state === "READ_BACK" && [value,minValue,maxValue,step].every(Number.isInteger) && step > 0) {
          const preview = element("label",text("Nur Vorschau · kein Schreiben: ","Preview only · no write: "));
          const slider = element("input"), sample = element("output",String(value));
          Object.assign(slider,{type:"range", min:minValue, max:maxValue, step, value});
          slider.setAttribute("aria-label",labels[entry.topic] || entry.topic);
          slider.addEventListener("input",()=>{ sample.value = slider.value; });
          preview.append(slider,sample);
          result.append(preview);
        }
      }
      if (unselected.size) result.append(other);
    }
    async function run(action) {
      if (!active()) return;
      const id = ++generation, target = select.value;
      const valid = () => id === generation && active() && select.value === target;
      setBusy(true);
      result.textContent = text("Warte auf Antwort…","Waiting for response…");
      try {
        if (action) {
          if (!target) return;
          const report = await api.postJson("/api/lab/firmware/"+encodeURIComponent(target)+"/"+action,{confirm:true});
          if (valid()) {
            show(report,action);
            if (action === "events" && report.status === "OBSERVED")
              window.dispatchEvent(new CustomEvent("basswiesn:radio-change",
                {detail:{deviceId: target, topics: report.readings.map(r => r.topic)}}));
          }
        } else {
          const saved = await api.getJson("/api/lab/workbench/devices");
          if (!valid()) return;
          const options = saved.devices.map(d => new Option(d.name || d.model || d.id,d.id));
          if (options.length) options.unshift(new Option(labels.choose,""));
          select.replaceChildren(...options);
          if (target && saved.devices.some(d=>d.id===target)) select.value = target;
          hide();
          sync();
          result.textContent = select.length ? "" : text("Keine freigegebenen Radios gespeichert.","No eligible saved radios.");
        }
      } catch (error) {
        if (valid()) result.textContent = labels[error.code] || labels.UNAVAILABLE;
      } finally {
        if (id === generation) setBusy(false);
      }
    }
    select.addEventListener("change",()=>{ reset(); hide(); sync(); });
    open.addEventListener("click",()=>run(null));
    for (const action of ["intelligence","silence","wifi","events","recovery","audio","balance","bluetooth","remote","stereo","connections","recents","track"]) {
      const button = element("button",labels[action],"fw-"+action);
      button.addEventListener("click",()=>run(action === "bluetooth" ? "bluetooth-check" : action));
      row.append(button);
    }
    for (const b of [open,...row.children]) { b.className = "command"; b.type = "button"; }
    panel.replaceChildren(element("h3",text("Radio-Inspektor · LAB","Radio inspector · LAB")),
      element("p",text("Nur lesen. „Dienste und Startpegel prüfen“ zeigt den aktuellen Stand. „Nächste Änderung beobachten“ wartet bis zu 8 Sekunden auf eine Meldung, mit Geräteprüfung und Rücklesen insgesamt bis zu 12 Sekunden.",
        "Read only. Inspect services and wake volume for a snapshot. Observe next change waits up to 8 seconds for a notification, up to 12 seconds overall including identity checks and read-back.")),open,label,row,result,aliases);
    window.BasswiesnAccessories.mount(panel,api,text,element);
  }
  // An unrelated settings refresh can reapply the same document language.
  // Rebuilding would detach the selected radio and discard a pending result.
  new MutationObserver(() => {
    if (panel.lang !== text("de","en")) build();
  }).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
  new MutationObserver(()=>{ if (!active()) build(); window.BasswiesnLabels.refresh(); }).observe(document.body,{attributes:true,attributeFilter:["class"]});
  window.addEventListener("pagehide",build);
  build();
})();
