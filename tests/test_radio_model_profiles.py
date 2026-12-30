"""Verify model evidence against the same seeded catalog used by setup."""

import json

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.db.migrations import ensure_schema_baseline
from basswiesn.app.models import Device, DeviceModelDefinition
from basswiesn.app.services.catalogs import STEREO_PAIRING_RESEARCH
from basswiesn.app.services.model_library import resolve_device_model, set_capability_override


@pytest.mark.parametrize(
    ("board", "model_key", "display"),
    [
        ("rhino", "soundtouch_10", False),
        ("spotty", "soundtouch_20", True),
        ("mojo", "soundtouch_30", True),
        ("taigan", "soundtouch_portable", True),
        ("ginger", "soundtouch_300", None),
    ],
)
def test_board_alias_identifies_one_model_and_its_display(
    board: str, model_key: str, display: bool | None
) -> None:
    device = Device(device_id="PROFILE", model=board)
    with app_db.SessionLocal() as db:
        rows = db.query(DeviceModelDefinition).all()
        assert [row.model_key for row in rows if board in json.loads(row.aliases_json)] == [model_key]
        result = resolve_device_model(device, db)
    assert result.model_key == model_key
    assert result.capabilities["display_supported"] is display


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Bose SoundTouch 30 Series III", "soundtouch_30"),
        ("Bose SoundTouch 300 Soundbar", "soundtouch_300"),
        ("ST30-III", "soundtouch_30"),
        ("ST300 (soundbar)", "soundtouch_300"),
        ("ST3000", "unknown_soundtouch"),
        ("SoundTouch 3000", "unknown_soundtouch"),
    ],
)
def test_numeric_aliases_match_complete_tokens_only(description: str, expected: str) -> None:
    # Exact model names score higher and would mask a prefix collision in metadata.
    device = Device(device_id="PROFILE", info_xml=f"<info><type>{description}</type></info>")
    with app_db.SessionLocal() as db:
        result = resolve_device_model(device, db)
    assert result.model_key == expected
    if expected == "unknown_soundtouch":
        assert result.capabilities["safe_auto_power"] is False


@pytest.mark.parametrize(("model", "info", "expected"), [
    ("SoundTouch 300", "<variant>ginger</variant>", "soundtouch_300"),
    ("SoundTouch 20", "<variant>mojo</variant>", "unknown_soundtouch"),
    ("Nonportable", "<name>SoundTouch 30</name>", "unknown_soundtouch"),
    ("", "<type>SoundTouch 10</type><variant>rhino</variant>", "soundtouch_10"),
])
def test_model_never_comes_from_a_nickname_or_conflicting_board(model: str, info: str, expected: str) -> None:
    device = Device(device_id="PROFILE", name="Portable", model=model, info_xml=f"<info>{info}</info>",
                    capabilities_xml="<capabilities><name>ST30</name></capabilities>")
    with app_db.SessionLocal() as db:
        assert resolve_device_model(device, db).model_key == expected
    assert resolve_device_model(device).device_class != "portable"


def test_startup_corrects_previous_aliases_without_losing_device_overrides() -> None:
    device = Device(device_id="PROFILE", model="rhino")
    with app_db.SessionLocal() as db:
        rows = {row.model_key: row for row in db.query(DeviceModelDefinition)}
        rows["soundtouch_10"].aliases_json = '["soundtouch 10", "st10", "ginger"]'
        rows["soundtouch_10"].capabilities_json = "{}"
        rows["soundtouch_20"].aliases_json = '["soundtouch 20", "st20", "rhino"]'
        rows["soundtouch_300"].aliases_json = '["soundtouch 300", "st300"]'
        set_capability_override(db, device.device_id, "safe_auto_power", "false")
        db.commit()

    ensure_schema_baseline(app_db.engine)
    with app_db.SessionLocal() as db:
        result = resolve_device_model(device, db)
        assert result.model_key == "soundtouch_10"
        assert result.capabilities["display_supported"] is False
        assert result.capabilities["safe_auto_power"] is False
        assert resolve_device_model(Device(model="ginger"), db).model_key == "soundtouch_300"
        assert resolve_device_model(Device(model="spotty"), db).model_key == "soundtouch_20"


def test_stereo_research_uses_the_same_board_names_as_model_resolution() -> None:
    entries = STEREO_PAIRING_RESEARCH["model_matrix"]
    assert isinstance(entries, dict)
    assert {"ST10/rhino", "ST20/spotty", "ST30/mojo", "Portable/taigan"} <= entries.keys()
    with app_db.SessionLocal() as db:
        for entry in entries:
            model, board = entry.split("/")
            by_board = resolve_device_model(Device(model=board), db)
            assert by_board.model_key == resolve_device_model(Device(model=model), db).model_key
