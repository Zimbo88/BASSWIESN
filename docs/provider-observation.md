# Music service evidence in LAB

Open **LAB → Diagnostics → Provider status**. The room-specific **Load status**
button reads that radio. The separate **Spotify Connect → Compare saved reports**
button reads the BASSWIESN database only. It never initiates discovery, signs in,
plays audio or refreshes a speaker. You can compare reports without waking a
room. A freshly installed system may have no useful observations yet.

## Interpreting a Spotify report

| Signal | Evidence | What it does not prove |
| --- | --- | --- |
| Source ready | Explicit Spotify status in `/sources` | That an account or receiver is reachable |
| Service available | `/serviceAvailability` explicitly reports Spotify | That the source is ready to play |
| Spotify selected | The last consistent player poll identifies `SPOTIFY` | That the Spotify app can discover the speaker |
| Spotify playback reported | A matching `/now_playing` poll with `PLAY_STATE` and an active heartbeat | Audible output or the subscription tier |

For example, the service can be available while the source rows say
`UNAVAILABLE`. Report both observations. This is not a reason to clear an
account or to automatically retry a command. An AirPlay stream carrying music
from Spotify still has source AirPlay; it is not native Spotify Connect.

`GET /api/lab/provider-observation` returns the observation time plus each
room's independent timestamped signals. It considers the first 200 saved
entries ordered by room name and ID; protected devices are omitted. Account
data, track names, station URLs, addresses and device IDs are not report
fields. A room name is a local label, not a unique identifier or a write
target. Do not share household labels outside your network.

A manual radio report contributes only the specific fields persisted by the
provider-status reader, not its overall health verdict. A keepalive may
supply player evidence. A failed poll, source mismatch, future timestamp,
missing field or conflicting reading cannot generate a positive result.
Separate source and service timestamps prevent one fresh signal from
refreshing the other. Evidence before the current playback binding or
outside the configured playback-state freshness window is marked stale,
with no yes/no verdict. The page shows a snapshot **as of** the time
displayed. Reopen or compare again for a new snapshot.

In the legacy cloud compatibility API an HTTP 200 on
`/setMusicServiceAccount` or `/setMusicServiceOAuthAccount` acknowledges the
callback only. The response is `unsupported`, with no new account,
no authentication verification, and unknown login state. No name or token
is reflected. `/serviceSettings` and `/getServiceSettings` report unknown
quality, premium and region; the account's `provider_settings` collection
is empty. An unknown value is not a negative account diagnosis. No login,
trial, region or quality value is manufactured.

## Offered, reported and measured quality

**Inspect streaming quality** has two deliberately independent inputs.

1. Choose one XML file of at most 64 KiB. This input stays in the browser.
   A single DIDL-Lite item with one resource offers a raw `res@bitrate`
   value. Service settings, their update envelope, a streaming quality
   response or a Spotify introspection report may provide a numeric
   `streamingQuality` code. A code is not a bitrate or a subscription.
   Firmware field names do not prove that a given product exposes a public
   HTTP route. The reader accepts a narrow XML subset, ignores private
   fields and never follows a resource URL.
2. Select your own raw MP3 excerpt of up to 1 MiB. Only pressing **Send file
   to BASSWIESN and measure** sends the bytes to the local web service
   (`POST /api/lab/provider-observation/sample`, `audio/mpeg`,
   `X-BASSWIESN-Sample: confirm`, with normal web authentication and CSRF
   rules). The server processes it in memory, without persisting the sample.
   Use only material you are allowed to process. No stream URL or remote
   download is accepted.

The parser requires at least ten complete MPEG-1 Layer III frames starting
at a valid independent boundary. ID3, Xing/Info/VBRI headers, a truncated
tail, sample-rate changes and unsupported framing cause rejection of the
**whole** measurement. The mean is eight times the actual bytes divided by
the duration in seconds and by 1000. Duration is 1152 samples per frame
divided by the sample rate. The API also returns the minimum and maximum
header bitrates. This is encoded bitrate for that file only, not a decoder,
a live measurement, proof of stream selection or an assessment of fidelity.

## Audio and power profiles

**Compare models** shows static 27.0.6 firmware observations, not active
settings. The model labels come from matching product and module records;
the timing and level parameters are from the corresponding audio profile.

| Model | Variant and module | Delay compensation | Volume default | Low-power timer |
| --- | --- | ---: | ---: | ---: |
| SoundTouch 20 | spotty, SCM and SM2 | 0 | 30 | not specified |
| SoundTouch 30 | mojo, SCM and SM2 | 5500 | 30 | not specified |
| SoundTouch Portable | taigan, SCM | 0 | 50 | 1080 |

The inspected profiles have Wi-Fi/AUX attenuation values of about 0.398
and 1, and buffer targets of 1802 and 901 respectively. They are not user
volume percentages or measured delays. No conversion to milliseconds, dB
or an automatic gain adjustment is justified by those fields alone. The
SCM application profiles also declare an AirPlay offset of −5900; the
examined SM2 counterparts do not specify it. This is not a measured
AirPlay start time. The Portable low-power timer has no verified unit here.
The common `disablePowerSaving` flag is a profile value, not evidence of
current power consumption or the user's effective standby setting.

To inspect an actual **saved** observation, select an XML response from
`/volume`, `/rebroadcastlatencymode` or `/systemtimeout`. Only actual volume
counts, never target volume alone. A synchronization mode is not measured
skew. A numeric standby interval and a structured power-saving flag answer
different questions. The browser does not verify the file's age or room
identity and never uses an imported value to configure a radio.

## Verification and limits

Software tests use isolated SQLite, synthetic frame data, local XML files
and browser simulations. No hardware verification is implied. For a live
acceptance test, explicitly read status in one authorized room, compare
the saved service/source evidence, then separately verify app visibility,
native source selection and audible playback. Record the model and exact
firmware. Do not infer native Connect support from Bluetooth or AirPlay.
