"""A recent selection is not evidence that the radio played it."""

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import PlaybackState, PlayHistory, Preset, Station
from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
RECENTS = BASE + "/recents"
READS = ["client", "/info", "/recents", "/info"]


def _row(name: str, identity: str | None = ROOM, timestamp: int = 123) -> str:
    device = "" if identity is None else f' deviceID="{identity}"'
    return (
        f'<recent{device} utcTime="{timestamp}"><contentItem source="LOCAL_INTERNET_RADIO" '
        f'location="https://example.invalid/{PRIVATE}" sourceAccount="{PRIVATE}">'
        f"<itemName>{name}</itemName></contentItem></recent>"
    )


def _media_counts() -> tuple[int, ...]:
    with app_db.SessionLocal() as db:
        return tuple(db.query(model).count() for model in (PlayHistory, PlaybackState, Station, Preset))


def test_recents_display_only_no_history_import_or_playback_claim(web: TestClient, radio: Radio) -> None:
    radio.responses["/recents"] = f'<recents>{_row("Example")}</recents>'
    before = _media_counts()
    result = web.post(RECENTS, json=CONSENT)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert result.json() == {"status": "OBSERVED", "readings": [
        {"topic": "selection", "state": "READ_BACK",
         "values": {"name": "Example", "source": "LOCAL_INTERNET_RADIO"}},
    ]}
    assert PRIVATE not in result.text
    assert radio.calls == READS
    assert _media_counts() == before


def test_recents_preserve_reported_order_and_limit_output(web: TestClient, radio: Radio) -> None:
    order = [8, 2, 1, 11, 4, 3, 10, 7, 9, 6, 5, 0]
    rows = "".join(_row(f"Station {n}", timestamp=123 + n) for n in order)
    radio.responses["/recents"] = f"<recents>{rows}</recents>"
    result = web.post(RECENTS, json=CONSENT)
    assert result.json()["status"] == "OBSERVED"
    assert [r["values"]["name"] for r in result.json()["readings"]] == [f"Station {n}" for n in order[:10]]
    assert PRIVATE not in result.text
    assert radio.calls == READS


def test_recents_empty_is_not_playback_failure(web: TestClient, radio: Radio) -> None:
    radio.responses["/recents"] = "<recents/>"
    assert web.post(RECENTS, json=CONSENT).json() == {"status": "EMPTY", "readings": []}
    assert radio.calls == READS


@pytest.mark.parametrize("valid_prefix,other", [(0, None), (0, "OTHER"), (1, ""), (1, "OTHER"), (10, "OTHER")])
def test_recents_validate_every_owner_even_beyond_the_display_limit(
    web: TestClient, radio: Radio, valid_prefix: int, other: str | None
) -> None:
    prefix = "".join(_row(f"Example {n}") for n in range(valid_prefix))
    radio.responses["/recents"] = f"<recents>{prefix}{_row(PRIVATE, other)}</recents>"
    result = web.post(RECENTS, json=CONSENT)
    assert result.json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert PRIVATE not in result.text


def test_recents_recheck_identity_after_read(web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch) -> None:
    radio.responses["/recents"] = f'<recents>{_row("Example")}</recents>'
    get_xml = radio.get_xml

    async def replaced_radio(path: str) -> str:
        reply = await get_xml(path)
        if path == "/recents":
            radio.responses["/info"] = '<info deviceID="OTHER"/>'
        return reply

    monkeypatch.setattr(radio, "get_xml", replaced_radio)
    result = web.post(RECENTS, json=CONSENT)
    assert result.json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert radio.calls == READS
