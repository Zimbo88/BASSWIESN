"""Wire fixtures from the two legacy preset endpoints. No devices or streams."""

import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from basswiesn.app import config, db as app_db
from basswiesn.app.main import create_cloud_app
from basswiesn.app.models import Device, Preset, PresetMutation, Setting, Station
from basswiesn.app.routers import cloud
from basswiesn.app.services.orion import decode_orion_data

pytestmark = pytest.mark.integration
HOME = "<info><margeAccountUUID>HOME</margeAccountUUID></info>"
STREAMING = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><presets><preset buttonNumber="3">'
    '<containerArt>old</containerArt><contentItemType>radio</contentItemType>'
    '<createdOn>2026-06-20T00:00:00.000+00:00</createdOn>'
    '<location>https://radio.invalid/a?x=1&amp;y=2</location><name>Fünf &amp; Vier</name>'
    '<source id="10004" type="Audio" displayName=""><createdOn>2026-06-20T00:00:00.000+00:00</createdOn>'
    '<credential type="token"></credential><name>TUNEIN</name><sourceproviderid>25</sourceproviderid>'
    '<sourcename>Tunein</sourcename><sourceSettings></sourceSettings>'
    '<updatedOn>2026-06-20T00:00:00.000+00:00</updatedOn><username></username></source>'
    '<updatedOn>2026-06-20T00:00:00.000+00:00</updatedOn><username>Fünf &amp; Vier</username></preset></presets>'
)
CONTENT = (
    '<?xml version="1.0" encoding="UTF-8"?><presets><preset id="3" createdOn="" updatedOn="">'
    '<ContentItem type="radio" extra="keep" source="TUNEIN" location="https://radio.invalid/a?x=1&amp;y=2" '
    'sourceAccount="room" isPresetable="true"><itemName>Fünf &amp; Vier</itemName><other />'
    '</ContentItem></preset></presets>'
)


def test_missing_station_keeps_both_wire_formats_and_account_etag() -> None:
    # Streaming falls back to saved art; ContentItem drops it. Embedded
    # streaming rows use short empty tags unlike the standalone response.
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="ROOM", ip_address="192.0.2.41", name="R&D", model="SoundTouch 20",
                   firmware="27.0", info_xml=HOME),
            Setting(key="station_art_mode:ROOM", value="station_logo"),
            Preset(device_id="ROOM", button=3, station_id=999, source="10004", source_account="room",
                   location="https://radio.invalid/a?x=1&y=2", content_item_xml=(
                       '<ContentItem type="radio" extra="keep"><itemName>Fünf &amp; Vier</itemName>'
                       '<containerArt>old</containerArt><other /></ContentItem>')),
        ])
        db.commit()
    with TestClient(create_cloud_app()) as client:
        stream = client.get("/streaming/account/HOME/device/ROOM/presets")
        content = client.get("/v1/systems/devices/ROOM/presets")
        account = client.get("/streaming/account/HOME/full")
    assert stream.content == STREAMING.encode()
    assert stream.headers["etag"] == '"47b84b0f5370dc7b"'
    assert content.content == CONTENT.encode()
    assert account.headers["etag"] == '"d43a92d6315451f9"'
    assert "<sourceSettings />" in account.text


@pytest.mark.parametrize("mode,expected_art", [
    ("station_logo", "https://radio.invalid/logo"), ("no_station_logo", ""),
    ("radio_symbol", None), ("unknown", None), (None, None),
])
def test_missing_empty_and_replaced_art_are_distinct(
    monkeypatch: pytest.MonkeyPatch, mode: str | None, expected_art: str | None,
) -> None:
    monkeypatch.setenv("BASSWIESN_LAN_HOST", "192.168.50.77")
    with app_db.SessionLocal() as db:
        if mode is not None:
            db.add(Setting(key="station_art_mode:ROOM", value=mode))
        db.add(Station(id=1, name="Valid", stream_url="http://radio.invalid/live",
                       image_url="https://radio.invalid/logo"))
        db.add(Preset(device_id="ROOM", button=1, station_id=1, content_item_xml=(
            '<ContentItem xmlns:x="urn:old"><containerArt>first</containerArt>'
            '<x:containerArt>second</x:containerArt><x:extra>keep</x:extra></ContentItem>')))
        db.commit()
        item = ET.fromstring(cloud._content_presets_xml(db, "ROOM")).find("preset/ContentItem")
        assert item is not None
        assert item.findtext("{urn:old}extra") == "keep"
        assert item.findtext("containerArt") == expected_art
        assert len(item.findall("{*}containerArt")) == int(expected_art is not None)
        data = parse_qs(urlsplit(item.attrib["location"]).query)["data"][0]
        assert decode_orion_data(data)["imageUrl"] == (expected_art or "")


def test_staged_deletes_only_mask_active_content_slots() -> None:
    with app_db.SessionLocal() as db:
        for button, (device, action, state) in enumerate((
            ("ROOM", "DELETE", "RADIO_WRITE"), ("ROOM", "DELETE", "RADIO_READBACK"),
            ("ROOM", "DELETE", "PREPARED"), ("ROOM", "DELETE", "RECONCILE"),
            ("OTHER", "DELETE", "RADIO_WRITE"), ("ROOM", "SET", "RADIO_WRITE"),
        ), 1):
            db.add(Preset(device_id="ROOM", button=button, location=f"http://radio.invalid/{button}"))
            db.add(PresetMutation(mutation_id=f"fixture-{button}", device_id=device,
                                  button=button, operation=action, state=state))
        db.commit()
        content = ET.fromstring(cloud._content_presets_xml(db, "ROOM"))
        streaming = ET.fromstring(cloud.marge_presets_xml(db, "ROOM"))
        assert [p.get("id") for p in content] == list("3456")
        assert [p.get("buttonNumber") for p in streaming] == list("123456")


def test_unsafe_orion_host_keeps_exact_fallback_and_empty_slot_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BASSWIESN_LAN_HOST", raising=False)
    monkeypatch.delenv("BASSWIESN_LOCAL_BASE_URL", raising=False)
    monkeypatch.setattr(config, "_default_lan_host", lambda: "")
    with app_db.SessionLocal() as db:
        db.add_all([
            Setting(key="lan_host", value="127.0.0.1"),
            Station(id=1, name="Valid", stream_url="http://radio.invalid/live"),
            Preset(device_id="ROOM", button=1, station_id=1, location="cached", content_item_xml="<broken"),
            Preset(device_id="ROOM", button=2, station_id=1, content_item_xml='<ContentItem location="xml"/>'),
        ])
        db.commit()
        content = ET.fromstring(cloud._content_presets_xml(db, "ROOM"))
        streaming = ET.fromstring(cloud.marge_presets_xml(db, "ROOM"))
        assert [p.get("location") for p in content.findall("preset/ContentItem")] == ["cached", "xml"]
        assert [p.findtext("location") for p in streaming] == ["cached"]


def _seed_account(db: Session) -> None:
    for slot in range(6, 0, -1):
        db.add(Station(id=slot, name=f"Live {slot}", stream_url=f"http://radio.invalid/{slot}",
                       image_url=f"https://radio.invalid/art{slot}", stream_codec="ignored"))
    for index, mode in enumerate(("station_logo", "no_station_logo", "other", None, None)):
        device_id = f"ROOM-{index}"
        db.add(Device(device_id=device_id, ip_address=f"192.0.2.{index + 1}", name=device_id, info_xml=HOME))
        if mode:
            db.add(Setting(key=f"station_art_mode:{device_id}", value=mode))
        for slot in range(6, 0, -1):
            db.add(Preset(device_id=device_id, button=slot, station_id=slot, location="old"))
    db.commit()


@pytest.mark.parametrize("view,etag,budget", [
    ("streaming", '"af01f4948c6dbacc"', 3),
    ("content", '"ffd95090689e9165"', 4),
    ("account", '"d97b0d3dcdd40e4f"', 4),
])
def test_slot_count_does_not_drive_query_count(
    monkeypatch: pytest.MonkeyPatch, view: str, etag: str, budget: int,
) -> None:
    monkeypatch.setenv("BASSWIESN_LAN_HOST", "192.168.50.77")
    with app_db.SessionLocal() as db:
        _seed_account(db)
    with app_db.SessionLocal() as db:
        queries = []

        @event.listens_for(db.connection(), "before_cursor_execute")
        def capture(conn: Any, cursor: Any, sql: str, *args: Any) -> None:
            queries.append(sql)

        if view == "account":
            body = cloud.account_full_xml("HOME", db)
        elif view == "streaming":
            body = cloud.marge_presets_xml(db, "ROOM-0")
        else:
            body = cloud._content_presets_xml(db, "ROOM-0")
        assert cloud._preset_etag(body) == etag
        assert len(queries) <= budget
