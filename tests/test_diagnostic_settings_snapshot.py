"""A status card must use the radio's measured value, not its requested target."""
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device
from basswiesn.app.services import device_state
from test_high_impact_architecture import FakeRadioClient

pytestmark = pytest.mark.integration


@pytest.fixture
def snapshot(monkeypatch):
    replies = {}

    class Receiver(FakeRadioClient):
        async def get_xml(self, path: str) -> str:
            return replies[path] if path in replies else await super().get_xml(path)

    monkeypatch.setattr(device_state, "SoundTouchClient", Receiver)
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="TEST", ip_address="192.0.2.72", name="Room"))
        db.commit()

    with TestClient(create_web_app(background_tasks=False)) as web:
        def read(**changes):
            replies.update({"/" + name: xml for name, xml in changes.items()})
            return web.get("/api/devices/TEST/state").raise_for_status().json()["settings_state"]
        yield read


@pytest.mark.parametrize("measured", [0, -6])
def test_pending_target_is_not_the_actual_bass(snapshot, measured):
    state = snapshot(bass=f"<bass><actualbass>{measured}</actualbass><targetbass>-2</targetbass></bass>")
    assert state["bass"] == measured
    assert state["language"] == "2" and state["systemtimeout"] == "20"
    assert state["clockDisplay"]["userEnable"] == "true" and state["errors"] == {}


@pytest.mark.parametrize(("setting", "xml"), [
    ("bass", "<bass/>"),
    ("bass", "<bass><targetbass>-3</targetbass></bass>"),
    ("bass", "<bass><actualbass>-3</actualbass><actualbass>0</actualbass></bass>"),
    ("bass", "<bass deviceID='OTHER'><actualbass>-3</actualbass></bass>"),
    ("language", "<sysLanguage deviceID='OTHER'>3</sysLanguage>"),
    ("language", "<languageError>2</languageError>"),
    ("language", "<sysLanguage>2<language>3</language></sysLanguage>"),
    ("clockDisplay", "<clockDisplay><clockConfig deviceID='OTHER' userEnable='true'/></clockDisplay>"),
    ("clockDisplay", "<clockDisplay><clockConfig userEnable='false'/><clockConfig userEnable='true'/></clockDisplay>"),
    ("systemtimeout", "<systemtimeout deviceID='OTHER'>20</systemtimeout>"),
    ("systemtimeout", "<systemtimeout>20<powersaving_enabled>false</powersaving_enabled></systemtimeout>"),
])
def test_missing_foreign_or_ambiguous_value_does_not_spoil_other_fields(snapshot, setting, xml):
    state = snapshot(**{setting: xml})
    assert state[setting] is None
    assert set(state["errors"]) == {setting}
    assert all(v is not None for k, v in state.items() if k != setting)
