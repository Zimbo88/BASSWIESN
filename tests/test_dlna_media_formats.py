"""Real, silent audio over local TCP; no hardware or real media library."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse
import httpx
import pytest

from basswiesn.app import db as database, main
from basswiesn.app.models import Station
from basswiesn.app.routers import dlna
from basswiesn.app.services import dlna_library as library
from test_dlna_library_300 import fixture as fixture, web as web
from test_dlna_loopback import listener

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Clip:
    format: str
    mime: str
    encoder: str
    bits: int | None = None
    rate: int = 44100

    @property
    def suffix(self) -> str:
        return "." + self.format

    @property
    def protocol(self) -> str:
        return f"http-get:*:{self.mime}:DLNA.ORG_OP=01"


TRACKS = {
    "mp3": Clip("mp3", "audio/mpeg", "libmp3lame"),
    "aac": Clip("aac", "audio/vnd.dlna.adts", "aac"),
    "flac": Clip("flac", "audio/flac", "flac", 16),
    "flac24": Clip("flac", "audio/flac", "flac", 24, 48000),
    "wav": Clip("wav", "audio/wav", "pcm_s16le", 16),
    "wav24": Clip("wav", "audio/wav", "pcm_s24le", 24, 48000),
    "m4a": Clip("m4a", "audio/mp4;codecs=mp4a.40.2", "aac"),
    "alac": Clip("m4a", "audio/mp4;codecs=alac", "alac", 16),
    "ogg": Clip("ogg", "audio/ogg;codecs=vorbis", "libvorbis"),
    "wma": Clip("wma", "audio/x-ms-wma;codecs=wmav2", "wmav2"),
}


def generate_clip(tmp_path: Path, clip: Clip) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("Generating synthetic DLNA samples requires ffmpeg")
    path = tmp_path / (clip.encoder + str(clip.bits or "") + clip.suffix)
    if path.exists():
        return path
    # Seekable outputs are important: pipes can produce unbounded WAV/ASF
    # lengths and fragmented MP4, unlike a normal music-library file.
    args = [ffmpeg, "-nostdin", "-v", "error", "-filter_threads", "1", "-f", "lavfi",
            "-i", f"anullsrc=r={clip.rate}:cl=stereo", "-t", "1", "-threads", "1", "-c:a", clip.encoder]
    if clip.format == "m4a":
        args += ["-movflags", "+faststart"]
    if clip.format == "flac":
        args += ["-sample_fmt", "s32" if clip.bits == 24 else "s16", "-bits_per_raw_sample", str(clip.bits)]
    if clip.encoder == "alac":
        args += ["-sample_fmt", "s16p"]
    if clip.bits is None:
        args += ["-b:a", "320k" if clip.format == "mp3" else "128k"]
    result = subprocess.run([*args, str(path)], timeout=15, capture_output=True, text=True)
    if result.returncode and "Unknown encoder" in result.stderr:
        pytest.skip(f"Optional FFmpeg encoder {clip.encoder} unavailable")
    assert result.returncode == 0, result.stderr
    return path


def decorate(didl: str, clip: Clip, url: str, size: int) -> str:
    tree = ET.fromstring(didl)
    resource = tree.find(f".//{{{library.DIDL}}}res")
    assert resource is not None
    resource.text = url
    resource.attrib.update(protocolInfo=clip.protocol, sampleFrequency=str(clip.rate),
                           nrAudioChannels="2", size=str(size), duration="0:00:01")
    if clip.bits:
        resource.set("bitsPerSample", str(clip.bits))
    return ET.tostring(tree, encoding="unicode")


@pytest.mark.parametrize("clip,substitute", [
    *(pytest.param(clip, None, id=name) for name, clip in TRACKS.items()),
    pytest.param(Clip("m4a", "audio/mp4", "aac"), TRACKS["alac"], id="substitute-alac-after-aac-import"),
])
def test_synthetic_file_reaches_listener_only_with_imported_codec(web, fixture, monkeypatch, tmp_path,
                                                                clip, substitute):
    source = generate_clip(tmp_path, clip)
    replacement = generate_clip(tmp_path, substitute) if substitute else None
    data = source.read_bytes()
    monkeypatch.setattr(library, "LAN", (ipaddress.ip_network("127.0.0.1/32"),))
    monkeypatch.setattr(dlna, "client_factory", library.ContentDirectory)
    settings = main.get_settings().model_copy(update={"data_dir": tmp_path})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    nas = FastAPI()

    @nas.get("/root.xml")
    async def description() -> Response:
        return Response(fixture.description(), media_type="text/xml")

    @nas.post("/ctl/ContentDir")
    async def browse() -> Response:
        return Response(fixture.soap(), media_type="text/xml")

    @nas.api_route("/track" + clip.suffix, methods=["GET", "HEAD"])
    async def audio() -> FileResponse:
        return FileResponse(source, media_type=clip.mime)

    async def simulate() -> None:
        nonlocal source
        async with listener(nas, "127.0.0.1") as base, listener(main.create_cloud_app(), "127.0.0.1") as cloud:
            track = base + "/track" + clip.suffix
            didl = decorate(fixture.didl(), clip, track, len(data))
            monkeypatch.setattr(fixture, "didl", lambda container=False: didl)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app),
                                         base_url="http://testserver") as admin:
                (await admin.post("/api/dlna/settings", json={"enabled": True})).raise_for_status()
                server = await admin.post("/api/dlna/servers", json={"description_url": base + "/root.xml",
                                                                     "approve": True})
                route = "/api/dlna/servers/" + server.raise_for_status().json()["id"]
                page = await admin.post(route + "/browse", json={"object_id": "music"})
                item = page.raise_for_status().json()["items"][0]
                assert item["importable"], item
                assert item["audio"]["channels"] == 2 and item["audio"]["sample_rate_hz"] == clip.rate
                assert item["audio"]["bits_per_sample"] == clip.bits
                saved = await admin.post(route + "/items", json={"approve": True, "object_id": item["id"],
                                                                "expected_revision": item["revision"]})
                assert saved.status_code == 200, saved.text
                imported = saved.json()
                assert imported["format"] == clip.format
                assert not any(imported[k] for k in ("radio_contacted", "presets_changed", "playback_verified"))
            with database.SessionLocal() as db:
                station = db.get(Station, imported["station_id"])
                assert station.stream_format == clip.format
                expected_codec = {"libvorbis": "vorbis", "alac": "alac", "aac": "aac"}.get(
                    clip.encoder, "pcm" if clip.format == "wav" else clip.format,
                )
                assert station.stream_codec == expected_codec
                path = httpx.URL(station.stream_url).path
                mime = station.stream_mime
                assert mime == ("audio/aac" if clip.format == "aac" else clip.mime.partition(";")[0])
            async with httpx.AsyncClient(base_url=cloud, trust_env=False, timeout=8) as player:
                head = await player.head(path)
                assert head.status_code == 200 and not head.content
                assert head.headers["content-length"] == str(len(data))
                part = await player.get(path, headers={"Range": "bytes=17-85"})
                assert part.status_code == 206 and part.content == data[17:86]
                assert part.headers["content-range"] == f"bytes 17-85/{len(data)}"
                full = await player.get(path)
                assert full.status_code == 200 and full.content == data
                assert all(r.headers["content-type"] == mime for r in (head, part, full))
                if replacement:
                    # The same NAS address and DIDL now serve another valid codec in
                    # the same container. Neither a HEAD nor a range may bypass revalidation.
                    source = replacement
                    for response in (await player.head(path), await player.get(path),
                                     await player.get(path, headers={"Range": "bytes=17-85"})):
                        assert response.status_code == 502

    asyncio.run(simulate())
