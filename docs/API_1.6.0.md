# BASSWIESN API 1.6.0 – Research Contracts

Dieses Dokument ergänzt die historischen API-Dokumente um die 1.6.0-
Forschungsverträge. Es beschreibt den lokalen Entwicklungsstand, nicht eine
veröffentlichte Release-API.

## Gemeinsamer Antwortvertrag

Die gerätebezogenen Statusendpunkte lesen persistierte Snapshots. Sie starten
keine Radioabfrage und führen keinen Recovery-Schritt aus. Ein bekanntes Gerät
ohne Snapshot erhält einen ehrlichen `UNKNOWN`-/`ABSENT`-Zustand statt eines
erfundenen Erfolgs.

Gemeinsame Felder sind, soweit fachlich passend:

```json
{
  "device_id": "DEVICE-ID",
  "state": "UNKNOWN",
  "observed_at": null,
  "confidence": 0,
  "evidence": []
}
```

Evidence wird strukturiert und redigiert. URLs enthalten keine Credentials,
Query oder Fragment. Secrets und freie Rohantworten gehören nicht in den
Managementvertrag.

## Playback Health

`GET /api/devices/{device_id}/playback-health`

Zusätzliche Felder:

- `source_valid`, `stream_alive`, `position_advancing`: nullable Signale,
- `provider_health`: sekundärer Providerzustand,
- `reason`, `since`, `recovery_stage`,
- `state`: `STOPPED`, `STARTING`, `BUFFERING`, `PLAYING`, `PAUSED`,
  `STALLED`, `RECOVERING`, `FAILED` oder ohne Snapshot `UNKNOWN`.

Der Radio-Readback ist autoritativ. Stream-/Provider-Erreichbarkeit allein
setzt den Zustand nicht auf `PLAYING`.

## Provider Health

`GET /api/devices/{device_id}/provider-health`

Optionaler Queryparameter: `provider=<provider_id>`.

Die Antwort enthält einen aggregierten `state` und `providers[]`. Jeder
Provider liefert Source, Availability, Association, Cause, `last_success`,
`since`, Recoveryaktion, menschlichen Grund, Confidence und Evidence.

Zustände:

`HEALTHY`, `DEGRADED`, `REPORTING_DEGRADED`, `METADATA_STALE`,
`AUTH_REFRESH_REQUIRED`, `SERVICE_UNAVAILABLE`, `SOURCE_INVALID`,
`RECOVERING`, `FAILED`.

Ein unbekannter explizit gefilterter Provider wird als eigener `UNKNOWN`-
Eintrag zurückgegeben.

## Metadata

`GET /api/devices/{device_id}/metadata`

Felder:

- `station_name`, `station_id`,
- `track`, `artist`, `album`, `image_url`,
- `artwork_provenance`, `provider`, `source`,
- `provenance`: `RADIO`, `PROVIDER`, `STREAM`, `PRESET`, `BASSWIESN` oder
  `UNKNOWN`,
- `stale`, `display_projection`.

`image_url` ist in der Diagnoseantwort redigiert. Die Auswahlidentität bleibt
von den vier zur Laufzeit änderbaren Feldern `track`, `artist`, `album` und
`imageUrl` getrennt.

### Artwork für die WebUI

- `GET /api/devices/{device_id}/artwork`
- `GET /api/devices/{device_id}/artwork/image`
- `GET /api/stations/{station_id}/artwork`
- `GET /api/stations/{station_id}/artwork/image`
- `GET /api/artwork-cache/{cache_key}`

Die JSON-Antwort gibt ausschließlich einen same-origin `public_url` oder das
lokale Fallback-Icon zurück, niemals die entfernte Quell-URL. Der Image-
Endpunkt leitet nur auf diesen lokalen Pfad um. Cache-Schlüssel sind SHA-256-
Werte; die Auslieferung prüft DB-Zuordnung, Ablauf, Raster-MIME, Dateiname,
Symlinks und die Begrenzung auf das Artwork-Cache-Verzeichnis. Dieser Vertrag
gilt für die BASSWIESN-WebUI und behauptet keine OLED-Fähigkeit des Radios.

### Experimentelle Uhrprojektion

- `GET /api/devices/{device_id}/metadata/clock`
- `PUT /api/devices/{device_id}/metadata/clock`

PUT-Body:

```json
{
  "enabled": false,
  "mode": "MISSING_TITLE",
  "interval_seconds": 60
}
```

Erlaubte Modi: `OFF`, `MISSING_TITLE`, `APPEND`. Das Intervall muss mindestens
60 Sekunden betragen. Default ist `enabled=false`. Dieser DB-Write sendet
keinen Befehl an das Radio; die Hardwarevalidierung bleibt `OPEN`.

## Restrictions

`GET /api/devices/{device_id}/restrictions`

`restrictions[]` enthält:

- `source_key`,
- `inactivity_timeout` und `unit="seconds"`,
- `timer_enabled`,
- `received_at`, `source`, `effective_until`,
- `confidence` und Evidence.

Keine Zeile bedeutet `state="ABSENT"`. Fehlendes Feld und explizite `0`
deaktivieren den Timer, bleiben in der gespeicherten Ursprungsevidence aber
unterscheidbar. Die API erfindet niemals `21600`.

## Reporting

`GET /api/devices/{device_id}/reporting`

`providers[]` enthält Provider-ID, Schedulerstatus, redigierten Reportlink,
Queue-Tiefe, Retryzahl, `next_due_at`, letzten HTTP-Status, letzten Erfolg,
redigierten Fehler und Generation.

Schedulerzustände:

`IDLE`, `QUEUED`, `SENDING`, `SUCCESS`, `RETRY_WAIT`, `DEGRADED`, `FAILED`,
`RECOVERED`.

Reporting ist ein eigener Healthvertrag. Diese API bietet keine Playbackaktion
und kein „Retry durch Sourcewechsel“.

## AirPlay Readiness

`GET /api/devices/{device_id}/airplay-readiness`

Felder:

- Firmwareversion/-build, Product ID, Variant und Platform,
- `product_allowed`,
- `auth_hardware_expected`, `auth_hardware_detected`,
- `sts_registered`, `source_visible`, `mdns_visible`,
- `pairing_ready`, `ptp_ready`, `audio_ready`,
- `blocking_stage`, Confidence und Evidence,
- `label`: „Bereit“, „Teilweise bereit“, „Nicht unterstützt“,
  „Blockiert bei: …“ oder „Unbekannt“.

Nullable Werte bedeuten nicht beobachtet. Der Endpunkt verändert keine
AirPlay-Konfiguration und bietet keinen MFi-/Auth-/Firmware-Bypass.

## Diagnostics Timeline

`GET /api/devices/{device_id}/diagnostics/timeline`

Optionale Queryparameter:

| Parameter | Bedeutung |
| --- | --- |
| `from` | frühester ISO-8601-Zeitpunkt |
| `to` | spätester ISO-8601-Zeitpunkt |
| `domain` | exakte Domain, serverseitig normalisiert |
| `severity` | exakte Severity, serverseitig normalisiert |
| `cursor` | opaker Keyset-Cursor aus `next_cursor`; nicht selbst konstruieren |
| `limit` | 1 bis 200, Standard 100 |

`from > to` liefert HTTP 400. Die Antwort enthält `items[]` in absteigender
Zeit-/ID-Reihenfolge und bei weiteren Ergebnissen `next_cursor`. Der Cursor
kodiert Zeitpunkt und ID gemeinsam, damit auch bei nachträglich eingefügten
oder zeitgleichen Ereignissen keine Zeilen übersprungen werden. Ein ungültiger
Cursor liefert HTTP 400.

Ein Eintrag enthält ID, Event-ID, Zeitpunkt, Domain, Severity, Code,
redigierte Message, Correlation-ID, Confidence, Evidence und
`redacted=true`.

## Lokaler BMX-Orion-Vertrag

### Station

`GET /core02/svc-bmx-adapter-orion/prod/orion/station?data=...`

Die Antwort enthält Streamliste, dynamische Links auf
`bmx_nowplaying`/`bmx_reporting` und für den lokalen BASSWIESN-Provider
explizit:

```json
{
  "restrictions": {
    "inactivityTimeout": 0
  }
}
```

Die `0` ist eine lokale Providerentscheidung und kein Bose-Firmware-Default.
Kann das anfragende Gerät eindeutig lokal zugeordnet werden, persistiert
BASSWIESN den normalisierten Vertrag. Fehler der Diagnosepersistenz dürfen die
Providerantwort nicht blockieren.

### Now Playing

- `GET /bmx/orion/now-playing`
- `GET /bmx/orion/now-playing/station/{station_id}`

Antwortfelder sind `track`, `artist`, `album`, `imageUrl`, `askAgainAfter` und
`_links`. `askAgainAfter` wird nicht unter fünf Sekunden konfiguriert. Das
Abrufen oder Aktualisieren dieser Daten wählt keine Source neu.

### Reporting Receiver

- `POST /bmx/orion/reporting`
- `POST /bmx/orion/reporting/station/{station_id}`
- `POST /bmx/tunein/v1/reporting/station/{station_id}`
- `POST /bmx/radiobrowser/v1/reporting/station/{station_id}`

Der Body ist ein JSON-Objekt mit den bestätigten optionalen Feldern
`timeStamp`, `eventType`, `reason`, `timeIntoTrack`, `playbackDelay`,
`absolutePlayPoint`, `reasonSubCode`; maximal 64 KiB. HTTP 200 liefert:

```json
{
  "nextReportIn": 300,
  "_links": {
    "bmx_reporting": {
      "href": "dynamischer Link dieser Session"
    }
  },
  "_embedded": {}
}
```

Der Intervallwert ist Providerkonfiguration, nicht festgeschriebener
Firmwaredefault. Die weiterhin im lokalen Registry sichtbaren TuneIn- und
RadioBrowser-Kompatibilitätsadapter verwenden denselben separaten
ReportResponse-Vertrag; sie liefern auf Reporting-POST keinen vermischten
Playback-Payload mehr.

## Setup API

Der menschliche Setupvertrag liegt unter `/api/setup/rebuild/*` und ist in
`docs/setup-rebuild/SETUP_API.md` vollständig beschrieben. Der normale Pfad
verlangt keine SSH-Credentials. Port 17000 ist keine Shell; unbekannte Profile
bleiben gesperrt.

## Stillgelegte destruktive Recovery

`POST /api/devices/{device_id}/recovery/{action}` antwortet für
`factory_default`, `factory_reset_fix_plan` und `nuclear_reset_plan` mit HTTP
410 (`FACTORY_RESET_RETIRED`). Es wird kein Factory-Reset-/Löschbefehl
erzeugt.

Ein Radio-Reboot ist nur manuell im aktivierten LAB mit exakter Bestätigung
zulässig; automatische Radio-Reboots sind deaktiviert.

## Netzwerk- und Hardwaregrenze

Das reine Lesen dieser Management-Snapshots ist hardwarefrei. Explizite
Transportendpunkte unter älteren Geräte-/LAB-Routen behalten ihre eigenen
Guards und dürfen nicht aus einer grünen Managementantwort als erfolgreich
abgeleitet werden.

In diesem Lauf war der Host nur über einen Hotspot verbunden und hatte keine
Route zum Heimnetz. Es wurden daher keine Radio- oder AirPlay-API-Ergebnisse
als hardwarebestätigt dokumentiert.
