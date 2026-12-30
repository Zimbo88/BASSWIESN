# Play local music from a NAS or Raspberry Pi

Open **Standard or LAB → Media/NAS → Set up and test DLNA** for the short
guide in your interface language. Start with one track on one radio. You
can browse and add tracks without waking a radio or changing its preset buttons.

## 1. Share a small music folder

You need a working SoundTouch radio configured for BASSWIESN, an always-on
BASSWIESN host and a **DLNA / UPnP AV media server** on your trusted home
network. A shared drive (SMB/NFS), a password-protected web file manager or
a DLNA player alone does not publish the music catalogue BASSWIESN needs.

- **NAS:** In its application or service manager, enable the media server
  and music indexing. Include just the music folder, make it readable to
  the server and wait for the first scan. Do not share private backup folders.
- **Raspberry Pi:** Run a separate media server such as ReadyMedia
  (MiniDLNA) or Rygel with a local music collection. It can share the
  BASSWIESN host. Give the service read access to a folder containing a
  stereo MP3. Select the home network interface, not just localhost, and
  choose an unused HTTP port. Wait for indexing. BASSWIESN does not install
  this service, mount the drive or need your NAS password.

The server needs to publish one UPnP **ContentDirectory** service. Its
description, catalogue control URL and audio files must be available over
HTTP on the **same IP address and port**, without sign-in or redirects.
Do not turn off security on your NAS administration interface. Media sharing
is a separate service.

## 2. Check local access

| Connection | What to allow on the home network |
|---|---|
| BASSWIESN → media server | The media server's HTTP port (TCP) for the catalogue and files. |
| Radio → BASSWIESN | The configured BASSWIESN LAN address and audio relay port (cloud port, normally TCP 1516). The radio fetches the audio here, not from your browser. |
| Optional discovery started by you | IPv4 SSDP multicast to 239.255.255.250, UDP 1900, and the replies to BASSWIESN. Use manual entry if multicast is unavailable. |

Keep devices off isolated guest Wi-Fi. Do not expose ports to the Internet
or turn on router port mapping. Normal BASSWIESN control of the chosen radio
should already work. If the media server and BASSWIESN share a Pi, use the
Pi's LAN address for both, with the appropriate port for each service.

## 3. Find the server and try one track

1. Open **Media/NAS** and enable the music library. Enabling it does not
   search your network.
2. Select **Search for media servers**. Check the returned address against
   your server before choosing **Use this address**. A result is not yet a
   verified connection. Search lasts up to three seconds; wait 30 seconds
   before repeating it.
3. **Alternatively**, enter the server's HTTP device description URL.
   Example only: `http://192.0.2.42:8200/rootDesc.xml`. Replace the IP,
   port and path with the ones advertised by your media server. Use a
   numeric local IPv4 or unique-local IPv6 address, not a DNS name, the NAS
   login page, an audio URL or a playlist. Discovery itself is IPv4 only.
4. Choose **Connect this server**, open the library, then open a folder.
   Choose **Auto** or the MP3 version and **Add to stations**. This saves
   a reference to the track, not an audio copy. Keep both servers awake.
5. In **Stations** (also available in Easy), select the track and the
   intended radio. Check its volume, review the preview and start playback.
   Listen for clear sound at normal speed and check the title and artist
   if provided. A connected server or playing indicator alone is not a
   sound check. The modified display uses **DLNA** as the source name.

## Which files should I use?

Start with a stereo **MP3 at 44.1 or 48 kHz**. For lossless playback try
**16-bit stereo FLAC or PCM WAV**. Other candidates include ADTS AAC,
M4A with AAC or ALAC, Ogg Vorbis and standard WMA v1/v2. The relay does
not transcode, remove DRM or automatically substitute a different version.
If a server offers several formats, choose the one you want before import.

The tested SoundTouch 30 build could fetch but not play the tested
24-bit FLAC and WAV files. Choose 16 bit for that combination. Do not
extrapolate that result to ALAC or every model. See **Technical specifications**
in Media/NAS or About for more, including the
[format limits](dlna-library.md#technical-specifications-audio) and
[hardware observations](dlna-library.md#verification).

## If something goes wrong

| Symptom | Next step |
|---|---|
| No server found | Check the service is running and bound to the LAN. If multicast cannot reach the server, try its device description URL directly. |
| Server found, cannot connect | Verify the IP and port, the device description rather than the web UI, and the ContentDirectory service. Radio and protected addresses are not server targets. |
| Empty or outdated folder | Verify indexing and read permissions. After the server updates its catalogue, reopen the folder before importing. |
| Missing track or unsupported format | Try an unprotected stereo MP3. An extension alone does not prove that the codec, sample rate or container is supported. |
| Browsing works, radio silent | Check the selected radio, mute and volume. Verify the radio can reach the BASSWIESN LAN address, the library is enabled and the NAS is awake. If four streams are busy, wait for a listener to finish. |
| Server replaced, address or file changed | Verify the new server identity first. Reconnect if necessary and explicitly import the reviewed track again. Do not accept an unfamiliar device just because the address matches. |
| Want to stop sharing | Stop playback on the radio first. Disabling the library blocks new requests, not a stream already in progress. Forgetting a server leaves the NAS files and previously added station entries intact. |

This workflow plays individual tracks. The separate LAB queue and radio-side
NAS diagnostics are not required. See the [technical reference](dlna-library.md)
for resource limits and relay behaviour.
