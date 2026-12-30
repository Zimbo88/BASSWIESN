"""Format choices describe the selected resource, never an inferred hardware result."""
from __future__ import annotations

import httpx
import pytest
from test_dlna_library_300 import connect
from test_dlna_library_300 import fixture as fixture
from test_dlna_library_300 import web as web

from basswiesn.app import db as database
from basswiesn.app.models import Station
from basswiesn.app.services.dlna_formats import catalogue_format
from basswiesn.app.services.dlna_headers import InvalidAudio, _aac_config, identify, movie_offset
from basswiesn.app.services.dlna_library import DlnaError
from basswiesn.app.services.dlna_relay import MediaReply

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("mime", "attributes", "reason"), [
    ("audio/flac", 'nrAudioChannels="1"', "CHANNELS"),
    ("audio/wav", 'nrAudioChannels="6"', "CHANNELS"),
    ("audio/x-flac", 'sampleFrequency="96000"', "SAMPLE_RATE"),
    ("audio/aac", 'sampleFrequency="192000"', "SAMPLE_RATE"),
    ("audio/wav", 'bitsPerSample="32"', "BIT_DEPTH"),
    ("audio/mp4;codecs=ac-3", "", "CODEC"),
    ("audio/ogg;codecs=opus", "", "CODEC"),
    ("audio/x-ms-wma;codecs=wmalossless", "", "CODEC"),
    ("audio/mpeg", 'protection="DRM"', "PROTECTED"),
    ("audio/ogg", 'sampleFrequency="not-a-rate"', "SAMPLE_RATE"),
    ("audio/x-aiff", "", "UNSUPPORTED_FORMAT"),
])
def test_bad_profiles_never_request_media(web, fixture, monkeypatch, mime, attributes, reason):
    base = f"/api/dlna/servers/{connect(web)}"
    fixture.mime = mime
    previous = fixture.didl
    monkeypatch.setattr(fixture, "didl", lambda *args: previous(*args).replace("<res ", f"<res {attributes} "))
    item = web.post(base + "/browse", json={"object_id": "music"}).json()["items"][0]
    assert not item["importable"] and item["reason"] == reason
    assert web.post(base + "/items", json={"approve": True, "object_id": item["id"]}).status_code == 400
    assert not any(path == "/audio.mp3" for _, path in fixture.calls)


def _flac(rate=44100, channels=2, bits=16):
    packed = (rate << 44) | ((channels-1) << 41) | ((bits-1) << 36)
    return b"fLaC\x80\x00\x00\x22" + bytes(10) + packed.to_bytes(8, "big") + bytes(16)


def test_select_version_and_bind_file_profile(web, fixture, monkeypatch):
    base = f"/api/dlna/servers/{connect(web)}"
    original = fixture.didl
    alt = ('<res protocolInfo="http-get:*:audio/x-flac:*" nrAudioChannels="2" '
           'sampleFrequency="44100" bitsPerSample="16" bitrate="100000">/original.flac</res>')
    monkeypatch.setattr(fixture, "didl", lambda *a: original(*a).replace("</item>", alt + "</item>"))
    handler = fixture.handle
    calls = []
    data = _flac()

    def serve(request):
        if request.url.path != "/original.flac":
            return handler(request)
        calls.append(request.headers.get("Range"))
        return httpx.Response(200, content=data, headers={"Content-Type": "audio/flac"})

    monkeypatch.setattr(fixture, "handle", serve)
    track = web.post(base + "/browse", json={"object_id": "music"}).json()["items"][0]
    assert track["available_formats"] == ["mp3", "flac"] and track["audio"]["format"] == "mp3"
    assert track["audio_by_format"]["flac"] == {
        "format": "flac", "codec": "flac", "sample_rate_hz": 44100, "channels": 2,
        "bits_per_sample": 16, "bitrate_bps": 800000,
    }
    assert not calls and "original.flac" not in str(track)
    choice = {"object_id": track["id"], "expected_revision": track["revision"], "approve": True}
    assert web.post(base + "/items", json={**choice, "format": "wav"}).status_code == 400
    assert not calls
    original_mp3 = web.post(base + "/items", json=choice).json()
    assert original_mp3["format"] == "mp3" and not calls
    selected = web.post(base + "/items", json={**choice, "format": "flac"}).json()
    assert selected["station_id"] == original_mp3["station_id"]
    assert selected["format"] == "flac" and not selected["playback_verified"]
    assert calls == ["bytes=0-65535"]
    with database.SessionLocal() as db:
        row = db.query(Station).one()
        path = httpx.URL(row.stream_url).path
        assert row.stream_mime == "audio/flac"
    assert web.get(path).content == data
    # Valid 24-bit file and updated catalogue, but not the selected version.
    data = _flac(bits=24)
    alt = alt.replace('bitsPerSample="16"', 'bitsPerSample="24"')
    assert web.get(path).status_code == 502
    assert web.post(base + "/items", json={**choice, "format": "flac"}).status_code == 409
    alt = ""
    assert web.get(path).status_code == 502
    assert ("GET", "/audio.mp3") not in fixture.calls


@pytest.mark.parametrize("data", [_flac(channels=1), _flac(rate=96000), _flac(bits=32), b"ID3not-flac"])
def test_failed_inspection_cannot_commit_a_station(web, fixture, monkeypatch, data):
    base = f"/api/dlna/servers/{connect(web)}"
    fixture.mime = "audio/flac"
    handler = fixture.handle
    monkeypatch.setattr(fixture, "handle", lambda r: httpx.Response(
        200, content=data, headers={"Content-Type": "audio/flac"}
    ) if r.url.path == "/audio.mp3" else handler(r))
    response = web.post(base + "/items", json={"object_id": "song&1", "approve": True})
    assert response.status_code == 400 and response.json()["detail"]["code"] == "UNSUPPORTED_FORMAT"
    with database.SessionLocal() as db:
        assert not db.query(Station).count()


@pytest.mark.parametrize("fmt", ["wav", "flac", "m4a", "ogg", "wma"])
def test_short_and_invalid_headers_do_not_crash(fmt):
    for raw in (b"", b"OggS", b"RIFF"+bytes(4)+b"WAVE", bytes(64), b"\xff"*128,
                b"\x00\x00\x00\x08ftyp\x00\x00\x00\x00moov"):
        with pytest.raises(InvalidAudio):
            identify(fmt, raw)


def test_large_m4a_payload_is_skipped_not_read():
    ftyp = b"\x00\x00\x00\x0cftypM4A "
    assert movie_offset(ftyp + (1200000).to_bytes(4, "big") + b"mdat" + bytes(500)) == len(ftyp)+1200000
    with pytest.raises(InvalidAudio):
        movie_offset(b"\x00\x00\x00\x00ftyp" + bytes(100))


@pytest.mark.parametrize(("config", "entry_rate", "codec"), [
    ("1210", 44100, "aac"),
    ("121056e500", 44100, "aac"),  # extension present, SBR disabled
    ("139056e5a0", 22050, "he-aac"),  # implicit SBR
    ("138856e5a54880", 22050, "he-aac"),  # mono core with parametric stereo
    ("2b920800", 44100, "he-aac"),  # explicit SBR
    ("eb8a0800", 22050, "he-aac"),  # explicit SBR + PS
])
def test_m4a_aac_output_properties_not_legacy_core(config, entry_rate, codec):
    props = _aac_config(bytes.fromhex(config), entry_rate, 2)
    assert (props.codec, props.sample_rate_hz, props.channels) == (codec, 44100, 2)


@pytest.mark.parametrize(("config", "rate"), [
    ("139056e5", 22050), ("138856e5a548", 22050),  # truncated extension
    ("139056e5a0", 48000), ("139056e580", 22050),  # conflicting or invalid output rate
    ("139056e5a54880", 22050),  # parametric stereo requires a mono core
    ("1290", 44100), ("1690", 44100), ("1230", 44100),  # rate mismatch, reserved, multichannel
])
def test_inconsistent_m4a_aac_configs_are_rejected(config, rate):
    with pytest.raises(InvalidAudio):
        _aac_config(bytes.fromhex(config), rate, 2)


def test_http_codec_conflicts_and_he_aac_declaration():
    assert catalogue_format("audio/aacp", "*", {})["codec"] == "he-aac"
    for typ, fmt in (("audio/mp4;codecs=alac", "m4a"), ("audio/ogg;codecs=opus", "ogg")):
        with pytest.raises(DlnaError, match="MEDIA_RESPONSE_REJECTED"):
            MediaReply.validate(httpx.Response(200, headers={"Content-Type": typ}), fmt, None,
                                expected_codec="aac" if fmt == "m4a" else "vorbis")
