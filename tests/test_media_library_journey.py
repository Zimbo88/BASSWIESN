"""Local library and playlist HTTP journeys. Only inert files in pytest's sandbox."""

from collections.abc import Iterator
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import MediaItem
from basswiesn.app.services import local_media

pytestmark = pytest.mark.integration
LIBRARY = "/api/media/library"
PLAYLISTS = "/api/media-playlists"


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    root = tmp_path / "Musik & Hörbücher"
    root.mkdir()
    monkeypatch.setenv("BASSWIESN_MEDIA_ENABLED", "true")
    monkeypatch.setenv("BASSWIESN_MEDIA_ROOTS", "")
    monkeypatch.setenv("BASSWIESN_MEDIA_MAX_FILE_SIZE_MB", "1")
    get_settings.cache_clear()
    with TestClient(create_web_app(background_tasks=False)) as client:
        yield client, root


def test_new_root_can_be_scanned_using_the_returned_id(library):
    client, root = library
    status = client.get(LIBRARY + "/status").json()
    assert status["enabled"] is True and status["roots"] == []
    checked = client.get(LIBRARY + "/validate-root", params={"path": str(root)}).json()
    assert checked["ok"] and checked["root"] == str(root)
    assert client.get(LIBRARY + "/status").json()["roots"] == []
    response = client.post(LIBRARY + "/roots", json={"path": str(root)})
    assert response.status_code == 200
    created = response.json()
    persisted, = client.get(LIBRARY + "/status").json()["roots"]
    assert created["id"] == persisted["id"]
    assert created["label"] == root.name and created["enabled"] is True
    edited = client.post(LIBRARY + "/roots", json={"path": str(root), "label": "Meine Auswahl"})
    assert edited.json() == {**created, "label": "Meine Auswahl"}
    assert client.post(f"{LIBRARY}/roots/{created['id']}/scan").json()["scanned"] == 0
    rescanned, = client.get(LIBRARY + "/status").json()["roots"]
    assert rescanned["last_scan_at"] and not rescanned["last_error"]


def test_first_scan_returns_usable_item_ids(library):
    client, root = library
    (root / "Example.mp3").write_bytes(b"synthetic catalogue fixture")
    assert client.post(LIBRARY + "/roots", json={"path": str(root)}).status_code == 200
    saved, = client.get(LIBRARY + "/status").json()["roots"]
    scanned, = client.post(f"{LIBRARY}/roots/{saved['id']}/scan").json()["items"]
    indexed, = client.get(LIBRARY + "/search").json()["items"]
    assert scanned["id"] == indexed["id"]
    for key in ("artist", "album", "favorite", "duration_seconds", "bitrate", "samplerate"):
        assert scanned[key] == indexed[key]


def test_disabling_a_root_removes_its_entries_from_search(library):
    client, root = library
    (root / "Example.mp3").write_bytes(b"synthetic catalogue fixture")
    body = {"path": str(root)}
    assert client.post(LIBRARY + "/roots", json=body).status_code == 200
    saved, = client.get(LIBRARY + "/status").json()["roots"]
    scan = f"{LIBRARY}/roots/{saved['id']}/scan"
    assert client.post(scan).json()["scanned"] == 1
    assert client.post(LIBRARY + "/roots", json={**body, "enabled": False}).status_code == 200
    assert client.post(scan).status_code == 400
    assert client.get(LIBRARY + "/search").json()["items"] == []
    disabled, = client.get(LIBRARY + "/status").json()["roots"]
    assert disabled["enabled"] is False
    assert client.post(LIBRARY + "/roots", json=body).json()["id"] == saved["id"]
    restored, = client.get(LIBRARY + "/search").json()["items"]
    assert restored["title"] == "Example" and restored["root_id"] == saved["id"]


def test_missing_directory_and_individual_file_never_become_roots(library):
    client, root = library
    track = root / "Not a folder.wav"
    track.write_bytes(b"synthetic index entry")
    for candidate in (root / "Missing", track):
        body = {"path": str(candidate)}
        validation = client.get(LIBRARY + "/validate-root", params=body).json()
        assert not validation["ok"] and validation["reason"]
        rejected = client.post(LIBRARY + "/roots", json=body)
        assert rejected.status_code == 400 and rejected.json()["detail"] == validation["reason"]
    assert client.post(LIBRARY + "/roots/999/scan").status_code == 400
    assert client.get(LIBRARY + "/status").json()["roots"] == []


def test_nested_scan_filters_by_format_size_and_query_then_updates_in_place(library):
    client, root = library
    album = root / "Album A"
    album.mkdir()
    track = album / "Evening Scene.MP3"
    track.write_bytes(b"v1")
    (root / "Day Scene.m4a").write_bytes(b"other")
    (root / "Notes.txt").write_bytes(b"not media")
    (root / "Too large.flac").write_bytes(b"x" * (1024 * 1024 + 1))
    added = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    scan = f"{LIBRARY}/roots/{added['id']}/scan"
    first = client.post(scan).json()
    assert first["scanned"] == 2 and first["root_id"] == added["id"]
    assert first["skipped"] == [{"path": "Too large.flac", "reason": "file too large"}]
    search = LIBRARY + "/search"
    hits = client.get(search, params={"q": "scene"}).json()["items"]
    assert [row["title"] for row in hits] == ["Day Scene", "Evening Scene"]
    day, evening = hits
    assert (day["format"], day["mime_type"]) == ("aac", "audio/mp4")
    assert (evening["format"], evening["mime_type"]) == ("mp3", "audio/mpeg")
    assert evening["relative_path"] == str(track.relative_to(root))
    assert client.get(search, params={"q": "Evening", "limit": 1}).json()["items"] == [evening]
    assert client.get(search, params={"limit": 1}).json()["items"] == [day]
    for limit in (0, 501):
        assert client.get(search, params={"limit": limit}).status_code == 422
    track.write_bytes(b"new entry")
    assert client.post(scan).json()["scanned"] == 2
    again = client.get(search).json()["items"]
    assert [row["id"] for row in again] == [day["id"], evening["id"]]
    assert again[1]["size_bytes"] == len(b"new entry")


def test_missing_library_is_not_a_successful_empty_scan(library):
    client, root = library
    (root / "Example.flac").write_bytes(b"fixture")
    saved = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    scan = f"{LIBRARY}/roots/{saved['id']}/scan"
    assert client.post(scan).json()["scanned"] == 1
    original, = client.get(LIBRARY + "/search").json()["items"]
    before, = client.get(LIBRARY + "/status").json()["roots"]
    absent = root.rename(root.with_name("disconnected"))
    assert client.post(scan).status_code == 400
    after, = client.get(LIBRARY + "/status").json()["roots"]
    assert after["last_scan_at"] == before["last_scan_at"]
    assert client.get(LIBRARY + "/search").json()["items"] == [original]
    absent.rename(root)
    assert client.post(scan).json()["items"][0]["id"] == original["id"]


def test_interrupted_reads_leave_only_complete_catalogue_rows(library, monkeypatch):
    client, root = library
    previous = root / "Previous.mp3"
    previous.write_bytes(b"old")
    saved = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    scan = f"{LIBRARY}/roots/{saved['id']}/scan"
    assert client.post(scan).json()["scanned"] == 1
    original, = client.get(LIBRARY + "/search").json()["items"]
    previous.write_bytes(b"new contents")
    (root / "Partial.mp3").write_bytes(b"incomplete")
    (root / "Readable.aac").write_bytes(b"finished")
    read = local_media._sha256_head

    def interrupted(path: Path) -> str:
        if path.suffix == ".mp3":
            raise OSError("device no longer ready")
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(local_media, "_sha256_head", interrupted)
        report = client.post(scan).json()
    assert report["scanned"] == 1 and len(report["skipped"]) == 2
    rows = {r["title"]: r for r in client.get(LIBRARY + "/search").json()["items"]}
    assert set(rows) == {"Previous", "Readable"}
    assert rows["Previous"] == original
    assert client.post(scan).json()["scanned"] == 3


def test_local_alias_and_original_share_a_stable_catalogue_entry(library):
    client, root = library
    track = root / "Track.mp3"
    track.write_bytes(b"fixture")
    (root / "Alias.mp3").symlink_to(track)
    saved = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    scan = f"{LIBRARY}/roots/{saved['id']}/scan"
    first = client.post(scan).json()
    assert first["scanned"] == 1
    row, = first["items"]
    assert row["relative_path"] == track.name and row["title"] == "Track"
    again, = client.post(scan).json()["items"]
    assert again["id"] == row["id"]


def test_directory_replaced_mid_scan_cannot_publish_new_rows(library, monkeypatch):
    client, root = library
    (root / "Example.flac").write_bytes(b"fixture")
    saved = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    scan = f"{LIBRARY}/roots/{saved['id']}/scan"
    read = local_media._sha256_head

    def replace_directory(path: Path) -> str:
        digest = read(path)
        root.rename(root.with_name("disconnected"))
        root.mkdir()
        return digest

    monkeypatch.setattr(local_media, "_sha256_head", replace_directory)
    assert client.post(scan).status_code == 400
    assert client.get(LIBRARY + "/search").json()["items"] == []
    assert not client.get(LIBRARY + "/status").json()["roots"][0]["last_scan_at"]


def test_legacy_duplicates_are_not_merged_or_reassigned(library):
    client, root = library
    (root / "Both.mp3").write_bytes(b"fixture")
    (root / "Other.mp3").write_bytes(b"another fixture")
    root_id = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()["id"]
    with app_db.SessionLocal() as db:
        db.add_all([MediaItem(root_id=root_id, relative_path="Both.mp3", title=title) for title in ("Old", "Alias")])
        db.commit()
    before = client.get(LIBRARY + "/search").json()["items"]
    result = client.post(f"{LIBRARY}/roots/{root_id}/scan").json()
    assert result["skipped"] == [{"path": "Both.mp3", "reason": "duplicate catalogue entries"}]
    assert [row["title"] for row in result["items"]] == ["Other"]
    after = client.get(LIBRARY + "/search").json()["items"]
    assert len(before) == 2 and len(after) == 3 and all(row in after for row in before)


def test_track_still_being_copied_waits_for_a_stable_scan(library, monkeypatch):
    client, root = library
    (root / "Copy.mp3").write_bytes(b"start")
    root_id = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()["id"]
    scan = f"{LIBRARY}/roots/{root_id}/scan"
    read = local_media._sha256_head

    def finish_copy(path: Path) -> str:
        digest = read(path)
        path.write_bytes(b"all bytes present")
        return digest

    with monkeypatch.context() as patch:
        patch.setattr(local_media, "_sha256_head", finish_copy)
        result = client.post(scan).json()
    assert result["skipped"] == [{"path": "Copy.mp3", "reason": "file changed during scan"}]
    assert client.get(LIBRARY + "/search").json()["items"] == []
    assert client.post(scan).json()["scanned"] == 1


def test_scan_switch_stops_new_reads_but_retains_the_saved_index(library, monkeypatch):
    client, root = library
    (root / "Indexed.wav").write_bytes(b"fixture")
    saved = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    scan = f"{LIBRARY}/roots/{saved['id']}/scan"
    assert client.post(scan).json()["scanned"] == 1
    previous = client.get(LIBRARY + "/search").json()["items"]
    (root / "Later.aac").write_bytes(b"fixture")
    monkeypatch.setenv("BASSWIESN_MEDIA_ENABLED", "false")
    get_settings.cache_clear()
    status = client.get(LIBRARY + "/status").json()
    assert not status["enabled"] and status["roots"][0]["enabled"]
    skipped = client.post(scan).json()
    assert not skipped["enabled"] and not skipped["scanned"] and not skipped["items"]
    assert client.get(LIBRARY + "/search").json()["items"] == previous


def test_edit_then_clear_saved_playlists_leaves_library_and_files_intact(library):
    client, root = library
    track = root / "Morning.flac"
    track.write_bytes(b"index only")
    saved = client.post(LIBRARY + "/roots", json={"path": str(root)}).json()
    assert client.post(f"{LIBRARY}/roots/{saved['id']}/scan").json()["scanned"] == 1
    index = client.get(LIBRARY + "/search").json()["items"]
    assert client.get(PLAYLISTS).json() == []
    assert client.post(PLAYLISTS, json={"name": "  "}).status_code == 400
    body = {"name": "  Morning  ", "source_type": "LOCAL", "items": [index[0]["id"]]}
    created = client.post(PLAYLISTS, json=body).json()
    assert created["name"] == "Morning"
    assert client.post(PLAYLISTS, json={**body, "notes": "Küche"}).json() == created
    assert client.post(PLAYLISTS, json={"name": "Backup"}).status_code == 200
    playlists = client.get(PLAYLISTS).json()
    assert [row["name"] for row in playlists] == ["Backup", "Morning"]
    assert playlists[1]["items"] == body["items"] and playlists[1]["notes"] == "Küche"
    assert client.delete(PLAYLISTS).json() == {"deleted": 2}
    assert client.get(PLAYLISTS).json() == []
    assert client.delete(PLAYLISTS).json() == {"deleted": 0}
    assert client.get(LIBRARY + "/search").json()["items"] == index
    assert track.read_bytes() == b"index only"
