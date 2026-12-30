# DLNA media library

**6.0.0 · Optional, off by default.** Use **Standard or LAB → Media/NAS**
to enable the library, manage servers, browse folders and import tracks.
While enabled, **Stations** can play an imported track in **Easy**, Standard
or LAB. The local queue and radio-side NAS probes are separate LAB tools.
Changing modes does not stop a running relay. Each new audio request
requires the library to be enabled.

For existing installations, `BASSWIESN_EXPERIMENTAL_DLNA` keeps its name
and sets the initial default. A saved library setting takes precedence.
Enabling the library does not automatically search the network.

A saved station is not a copy of the audio. If the library is off, enable it
in Standard or LAB. If you removed its server or moved the listener, reconnect
and import the item again. Known local configuration failures stop before
waking a radio or changing its volume. This check cannot prove the NAS is
online or that the radio can decode a file.

The library reads an explicitly selected UPnP **ContentDirectory** server. It
browses folders, reads track/artist/album information, and adds a selected
audio version to BASSWIESN's Stations list. Starting that item uses the existing radio
selection, safe-volume, identity-check and readback workflow. Browsing and
importing alone never start a radio or change its presets.

## Connect and play

1. Open **Media/NAS** in Standard or LAB and enable the music library.
2. Enter your server's HTTP device-description URL, for example
   `http://192.0.2.42:8200/rootDesc.xml`. This is an example address, not a
   suggested address for your home network. The path is server-dependent; a
   NAS administration page or playlist URL is not a device description.
3. Alternatively press **Search for media servers** (IPv4 only), select an unverified result,
   and then separately **Connect this server**. Open a folder and choose a supported item.
4. If the server offers multiple versions, choose a format or keep Auto.
   Select **Add to stations**. Then select that item and a radio in **Stations**.
   Review the playback preview before starting it.

Enable UPnP media sharing on the server itself first. BASSWIESN does not mount
SMB/NFS shares, ask for NAS passwords, or search on page load. Technical native-radio
media probes and saved collection records remain in the collapsed LAB section;
they are separate from this browser.

The selected server's UDN identity is stored. Before each browse, import or
audio request, its description is read again and compared with that identity.
If the address now belongs to another server, the action stops. Reconnect only
after verifying the server address yourself.

The browser remembers the folder **and page** when opening a subfolder.
Going back re-reads that position. If the server's UpdateID changed, reopen
the folder instead of importing an entry from an outdated list. For servers
with the same display name, compare their description addresses.

## What the relay does

```text
Explicit server URL -> description + identity check -> Browse
                                      |
                             selected object identity
                                      |
Stations -> radio playback -> BASSWIESN audio relay -> selected server resource
```

Imports store the server and object identity, the catalogue title, artists
and album, their fingerprint and the chosen format. Stations keeps the
searchable “Artist – Title” label. On the radio, the source is **DLNA**;
title, artist and album are separate fields. A missing artist stays blank.
For older imports, import the same item again to refresh its credits.
Imports do not save temporary
media links. Each audio request resolves the object again. Only a
resource on the approved description's origin (same host and port) is used.
The relay streams bytes without decoding, transcoding or keeping an audio copy.
Auto prefers MP3, AAC, FLAC, WAV, M4A, Ogg, then WMA. The explicit choice
takes precedence. Only the first suitable resource per format is offered.
A later MP3 alternative cannot silently replace an existing AAC station.
The DLNA ADTS media type is presented as `audio/aac`; bytes stay unchanged.
A media-server conversion offered as a separate version is not a conversion
by BASSWIESN. Choose an original lossless version explicitly when desired.
Single byte-range requests are supported; multi-range and suffix-range requests
are not. Metadata displayed in the library comes from the server's DIDL-Lite
catalogue; this does not prove that every radio display will show those fields.

An HTTP HEAD probe does not start playback. If a NAS rejects HEAD or reports
a zero length, the relay requests only the first byte to recover the file
size from the range headers. If the server advertises byte seeking, a full
download asks for bytes from zero through the end. A partial response that
does not reach the advertised end is rejected. This avoids treating a short
first block as the complete recording. A downstream disconnect also releases
the upstream connection and the listener slot.

This is a single-item path, not an album queue, playlist scheduler or generic
UPnP AVTransport controller. Seeking and finite-track behavior remain subject
to the radio's existing playback implementation. Importing an item is not proof
that a particular radio can decode it.

## Boundaries and troubleshooting

| Symptom or requirement | Behavior |
|---|---|
| DNS name, HTTPS or authenticated NAS | Not supported by this path; literal LAN IPv4 or unique-local IPv6 HTTP endpoints only, without credentials. Documentation ranges are reserved for tests |
| Scoped/link-local, multicast, unspecified or public IPv6 | Not accepted for a manually selected media server; no scope guessing or tunneled-address exception |
| Connected peer differs from approved literal host/port | Rejected using socket peer information, not a response header |
| Multiple artist credits | Browsing and station import show distinct, nonempty `upnp:artist` names in catalogue order, separated by commas. The first 16 entries are considered; the 1,024-character display field stops before a name would be cut off |
| Cover metadata | The first usable same-origin `albumArtURI` among 16 alternatives sets the cover indicator. No automatic cover fetch or browser-to-NAS request. Full cover rendering is not implemented here |
| Different host/port for control or audio | Rejected rather than followed automatically |
| Registered radio or protected address | Blocked before transport; radios are not media-server targets |
| Missing/ambiguous ContentDirectory service | Connection rejected; no alternate-service scan |
| Catalogue changes between pages | UpdateID mismatch stops pagination; reopen the folder |
| Same object ID now points at different metadata | Playback stops before the audio fetch. Check the entry and explicitly import it again. Older entries without a fingerprint use the saved artist/title label; the original album cannot be checked until re-import |
| Missing BASSWIESN LAN IP | Set the server address before importing. An unreachable relative URL is not stored |
| BASSWIESN LAN IP changed | Explicitly re-import the same item. An unambiguous old BASSWIESN station can be updated in place. Ambiguous selections are refused. Existing physical presets are never rewritten by this action |
| Valid entries with an unknown total | Accepted; Next page requests another bounded page, even after a short page. No automatic catalogue scan |
| Unsupported profile or unsafe metadata | No import. If the server omits the codec, a header check can still reject the file during import |
| The imported format disappears or its checked codec or layout changes | Relay stops; review the new file before reimporting |
| Redirect, timeout, malformed or oversized XML | Bounded failure, no redirect to another target |
| Disable the library | Stops new requests and rejects pending catalogue results. It does not send STOP to radios or terminate an already established stream |
| Four simultaneous listeners | An additional request waits up to one second for capacity, then returns 429. Retry after a listener leaves |
| Forget the server | Removes its local mapping, not NAS files; imported station entries remain but must be removed or imported again after reconnecting |

Limits: 16 server records, 1,000 imported objects, 100 objects per page, 2 MiB XML,
four concurrent relay streams per application process, 512 MiB per resource,
eight-second transport inactivity timeout, and three-hour stream duration.
The library is intended for a trusted local installation, not an Internet-facing
anonymous media proxy. Server identity is a consistency check, not cryptographic
authentication.

The metadata fingerprint is not an audio checksum. It cannot detect a file
replaced with another recording having identical identifiers and tags.
If the server supplies several descriptions of an object, the browser may
use a creator credit when the artist tag is absent. Missing covers and
invalid alternative resource links do not make a valid audio entry disappear.

In ContentDirectory, `TotalMatches=0` with a nonzero `NumberReturned` means the
total is not available, not that the folder is empty. BASSWIESN exposes that as
`total: null`. It still verifies the DIDL object count, checks positive totals,
stops at an empty page and never offers a starting index above 1,000,000.
`BrowseMetadata` remains a one-object operation with a total of one.

## Technical specifications: audio

See **About → Technical specifications** or the same panel in **Media/NAS**.
These are relay policies, not a certificate for every SoundTouch model.

| Format | Direct relay | Limits |
|---|---|---|
| MP3 | Existing MPEG audio path | Firmware 27.0.6 MPEG-1 Layer III table: 32–320 kbit/s; MPEG-2/2.5: 8–160 kbit/s |
| AAC | ADTS, including HE-AAC declarations | No general bitrate ceiling established. Not a raw M4A stream |
| FLAC | STREAMINFO checked | Stereo only, 16 or 24 bit. See [24-bit playback restrictions](#verification) |
| WAV | RIFF PCM, including extensible PCM | 16- or 24-bit integer PCM, not floating point. See [24-bit playback restrictions](#verification) |
| M4A | Single-track MP4 with AAC-LC, HE-AAC v1/v2 or ALAC | No encrypted, fragmented, video or multi-track containers |
| Ogg | Vorbis identification packet | Not Opus |
| WMA | Standard WMA v1/v2 in ASF | No Pro, Lossless, Voice or encrypted audio |

Prefer 44.1 or 48 kHz. Profiles with more than two channels or reported rates
at or above 96 kHz are not offered. This is a conservative relay limit; a
decoder alone does not establish a working radio path. Catalogue bitrate
is declared in bytes/s by DIDL and shown in kbit/s, not measured throughput.

Browsing does not fetch files. Explicit import and subsequent playback of
FLAC, WAV, M4A, Ogg and WMA read up to 64 KiB of headers, and may request
up to another 256 KiB for a trailing MP4 index. A missing, conflicting or
unreadable header is rejected. This is not a full decode. Legacy MP3 and
ADTS retain the existing MIME-based path. The relay never invokes FFmpeg.
There is no automatic conversion or unapproved fallback.

For M4A with HE-AAC, the sample entry may describe the AAC core rather than
the output. For example, a 22.05 kHz core can produce 44.1 kHz stereo. The
importer reads spectral band replication (SBR) and parametric stereo (PS)
from the audio configuration before comparing the output rate and channel
count with the server catalogue. It does not infer either from the filename.

## Verification

On 2026-12-30 a SoundTouch 30 (27.0.6.46330.5043500) was tested with
88 variants of a single recording. Four negative controls (mono FLAC,
96 kHz FLAC, Ogg Opus and AIFF) were rejected before import. The radio
fetched all 84 eligible files. Short samples confirmed sound and track
data for 79, including MP3,
AAC/HE-AAC, M4A with AAC or ALAC, FLAC, WAV, Vorbis and WMA. The modified
display showed **DLNA**, title, artist and clock. The radio also returned
the album. These were start tests, not full-track, bit-perfect output or
other-model certification.

The radio stopped and reported INVALID_SOURCE on the five remaining files
despite HTTP 200: 24-bit stereo FLAC at 44.1, 48 and 88.2 kHz, and 24-bit
stereo PCM WAV at 44.1 and 48 kHz. On this model and build BASSWIESN
blocks those direct library starts with DLNA_AUDIO_PROFILE_UNAVAILABLE
before changing the source or volume. Choose a 16-bit version. This
restriction does not cover 24-bit ALAC or assume other builds react
identically. The precise decoder failure is unknown. A successful
HTTP response or a moving play indicator alone cannot confirm audible sound.

For an end-of-file check, the same radio fetched a separate five-second
silent MP3 once, reported FINISH and subsequently INVALID_SOURCE. The
observer saw no app prompt. INVALID_SOURCE alone therefore does not tell
us whether decoding failed. Imported files are not live streams:
BASSWIESN neither probes the file for ICY metadata nor uses live-radio
reconnection to restart it, even when recovery for live stations is on.

Offline tests exercise UDP discovery, description parsing, SOAP Browse,
escaped DIDL-Lite, pagination, identity changes, import, simultaneous
listeners, byte ranges, errors and resource cleanup. The loopback test uses
real TCP listeners and a test-only loopback address policy; the deployed
library still rejects localhost. Chromium and WebKit exercise the German
and English interface. A virtual SoundTouch follows the station URL through
Orion to the relay. The test distinguishes a matching read-back, pending
buffering, a lost response and a different track.

An isolated local Rygel 45.0 MediaExport service served five seconds of
generated silence in MP3 and AAC/ADTS with transcoding disabled. Four parallel
listeners per batch received 48 byte-exact downloads of each format. The same
run checked the size probe, a 70-byte seek and removal of the server. FLAC
was listed but not selectable in that earlier build. The extended relay was
subsequently tested with generated MP3, ADTS AAC, stereo FLAC and PCM WAV
(16/44.1 and 24/48), M4A/AAC and M4A/ALAC, Ogg Vorbis and WMA. Local HTTP
tests verify HEAD, byte ranges, complete files and rejection of changed
audio profiles. No hardware was involved.

A separate disposable Pi container has also served synthetic silence over real
HTTP to the ContentDirectory client and relay. Byte-for-byte and range checks
passed; its server/container/network were removed, with the production container
unchanged. This is **protocol/transport evidence**, not audible-radio or broad
NAS-vendor compatibility certification. No household media was used.

An independent ReadyMedia 1.3.3 server (Debian package `1.3.3+dfsg-1.1+b1`)
passed the same isolated Pi checks: description, real SOAP folder browsing,
artist/album, import, byte-exact MP3 relay, byte ranges and forgetting the server.
This test exposed and verified the correction for a non-empty page with an
unknown total. It used only generated digital silence; neither radios nor
household media were involved. Temporary server and network resources were
removed after the test.

```sh
python -m pytest -q -m "not hardware" tests/test_dlna*.py
```

Protocol references: [UPnP Device Architecture](https://upnp.org/specs/arch/UPnP-arch-DeviceArchitecture-v1.0.pdf)
and [ContentDirectory service](https://upnp.org/specs/av/UPnP-av-ContentDirectory-v1-Service.pdf).
This is a deliberately restricted implementation, not a UPnP/DLNA certification claim.

## Explicit discovery boundary

Each manual search sends one IPv4 SSDP MediaServer query with multicast TTL 1 and
listens for at most three seconds, 256 packets and 32 candidates. It does not
retrieve descriptions, issue SOAP requests or save servers automatically. Results
remain UNVERIFIED until a separate connection verifies ContentDirectory and
records its UDN. LOCATION must match the UDP sender's literal host; duplicate
headers, malformed responses, protected targets and registered radios are rejected.
A process-local 30-second cooldown limits repeated clicks, not global abuse across
multiple workers. IPv6 multicast discovery is not implemented; IPv6 servers can
be supplied by a permitted literal unique-local address.

The media-library search uses `POST /api/dlna/library/discover` with explicit
`approve: true`. The older `/api/dlna/discover` renderer-diagnostic route remains
separate and unchanged. Neither an unverified search candidate nor a successful
catalog connection is permission to change a radio or evidence of audible output.

Manual connection, SOAP and relay requests retain the same-origin restriction,
recheck protection and inventory, and validate the actual connected peer before
consuming response data. Only explicitly injected offline MockTransport fixtures
can omit socket peer metadata. A UUID/UDN is not cryptographic authentication.

New discovery, IPv6 and peer-validation paths are software tested only. Previous
ReadyMedia observations do not certify these additions or audible playback.

```sh
python -m pytest -q tests/test_dlna_discovery_safety.py tests/test_dlna_library_300.py tests/test_dlna_browser_300.py
```

For a step-by-step installation and troubleshooting guide, see [Using DLNA](DLNA_GUIDE.md).
