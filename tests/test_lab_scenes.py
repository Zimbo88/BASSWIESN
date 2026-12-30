"""Use the real LAB and zone contracts with an isolated catalogue and fake radios."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, MultiroomScenario, Setting
from basswiesn.app.routers import lab_dependencies, multiroom, room_favorites as favorites_router

if TYPE_CHECKING:
    from tests.test_settings_write_safety import BUILD, info
    from tests.test_zone_creation_safety import ADDRESSES, MASTER, MEMBER, Rig
else:
    from test_settings_write_safety import BUILD, info
    from test_zone_creation_safety import ADDRESSES, MASTER, MEMBER, Rig

pytestmark = pytest.mark.integration
BASE = "/api/lab/room-favorites/groups"
EDIT = "/api/lab/scenes/edit"
REMOVE = "/api/lab/scenes/remove"
ROOMS = {"name": "Office", "master_device_id": MASTER, "member_device_ids": [MEMBER]}


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Rig:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    sample_info: Callable[..., str] = info
    fake_zone: Callable[[], Rig] = Rig
    with app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        for key, address in ADDRESSES.items():
            db.add(Device(device_id=key, name=key, model="SoundTouch 30", firmware=BUILD,
                          ip_address=address, info_xml=sample_info(device_id=key)))
        db.commit()
    radios = fake_zone()
    radios.volumes.update({MASTER: 12, MEMBER: 24})
    # Status, activation and subsequent observation use separate adapters
    # but must see the same simulated radios throughout a scene change.
    monkeypatch.setattr(favorites_router, "SoundTouchClient", radios.factory)
    monkeypatch.setattr(multiroom, "SoundTouchClient", radios.factory)
    monkeypatch.setattr(lab_dependencies, "SoundTouchClient", radios.factory)
    return radios


@pytest.fixture
def web(rig: Rig) -> Iterator[TestClient]:
    with TestClient(create_web_app(background_tasks=False)) as client:
        yield client


def _ref(item: dict[str, Any]) -> dict[str, Any]:
    return {"id": item["id"], "revision": item["revision"]}


def test_update_and_delete_share_revision_with_existing_room_groups(web: TestClient, rig: Rig) -> None:
    old = web.post(BASE, json=ROOMS).json()
    assert web.post(EDIT, json={**old, "volume": 5}).status_code == 422
    assert web.post(EDIT, json={**old, "member_device_ids": [MASTER]}).status_code == 422
    replacement = {"name": "Evening", "master_device_id": MEMBER, "member_device_ids": [MASTER]}
    response = web.post(EDIT, json={**old, **replacement})
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved == {**replacement, **_ref(saved)} and saved["id"] == old["id"]
    assert saved["revision"] != old["revision"]
    assert web.get(BASE).json() == [saved]
    assert web.post(EDIT, json=old).status_code == 409
    assert web.post(REMOVE, json=_ref(old)).status_code == 409
    assert web.post(BASE + "/status", json=_ref(old)).status_code == 409
    assert web.post(REMOVE, json=_ref(saved)).json() == _ref(saved)
    assert web.post(REMOVE, json=_ref(saved)).status_code == 409
    assert web.get(BASE).json() == [] and not rig.constructors


def test_no_overwrite_of_advanced_scenes_or_name_conflicts(web: TestClient, rig: Rig) -> None:
    old = web.post(BASE, json=ROOMS).json()
    occupied = web.post(BASE, json={**ROOMS, "name": "Night"}).json()
    assert web.post(EDIT, json={**old, "name": occupied["name"]}).status_code == 409
    with app_db.SessionLocal() as db:
        row = db.query(MultiroomScenario).filter_by(id=old["id"]).one()
        row.trigger_button = 3
        db.commit()
    assert web.post(EDIT, json=old).status_code == 409
    assert web.post(REMOVE, json=_ref(old)).status_code == 409
    assert web.get(BASE).json() == [occupied]
    with app_db.SessionLocal() as db:
        assert db.query(MultiroomScenario).filter_by(id=old["id"]).one().trigger_button == 3
    assert not rig.constructors


@pytest.mark.parametrize("setting,value,code", [
    ("ui_mode", "standard", 409), ("ui_mode", "easy", 409),
    ("protected_device_ids", MEMBER.lower(), 403), ("protected_device_ips", ADDRESSES[MASTER], 403),
])
def test_local_edits_respect_lab_and_current_protection(
    web: TestClient, rig: Rig, setting: str, value: str, code: int,
) -> None:
    old = web.post(BASE, json=ROOMS).json()
    with app_db.SessionLocal() as db:
        item = db.query(Setting).filter_by(key=setting).one_or_none() or Setting(key=setting)
        item.value = value
        db.add(item)
        db.commit()
    assert web.post(EDIT, json={**old, "name": "Different"}).status_code == code
    assert web.post(REMOVE, json=_ref(old)).status_code == code
    assert not rig.constructors


@pytest.mark.parametrize("operation", ["edit", "remove"])
def test_foreign_scene_edit_between_validation_and_sql_is_not_lost(
    web: TestClient, rig: Rig, operation: str,
) -> None:
    from basswiesn.app.core.rejections import StateConflict
    from sqlalchemy import event

    from basswiesn.app.services import lab_scenes, room_favorites

    old = web.post(BASE, json=ROOMS).json()
    with app_db.SessionLocal() as db:
        @event.listens_for(db.connection(), "before_cursor_execute")
        def intervene(_conn: Any, _cursor: Any, sql: str, _args: Any, _context: Any, _many: bool) -> None:
            if not sql.startswith(("UPDATE multiroom_scenarios", "DELETE FROM multiroom_scenarios")):
                return
            with app_db.SessionLocal() as other:
                # An older editor need not bump the timestamp. Its button still matters.
                other.query(MultiroomScenario).filter_by(id=old["id"]).update({"trigger_button": 3})
                other.commit()

        with pytest.raises(StateConflict) as changed:
            if operation == "edit":
                lab_scenes.edit(db, lab_scenes.SceneEdit.model_validate({**old, "name": "Office two"}))
            else:
                lab_scenes.remove(db, room_favorites.GroupRef.model_validate(_ref(old)))
        assert changed.value.detail["code"] == "FAVORITE_CHANGED"
    with app_db.SessionLocal() as db:
        current = db.query(MultiroomScenario).filter_by(id=old["id"]).one()
        assert current.trigger_button == 3 and current.name == old["name"]
    assert not rig.constructors


@pytest.mark.browser
@pytest.mark.parametrize("language,width", [("en", 390), ("de", 1440)])
def test_scene_browser_flow(web: TestClient, rig: Rig, language: str, width: int) -> None:
    """Chromium requests are fulfilled from TestClient, never a network listener."""
    from playwright.sync_api import Route, expect, sync_playwright

    calls: list[str] = []
    errors: list[str] = []
    incomplete = False

    def serve(route: Route) -> None:
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "fixture.invalid":
            errors.append("Unexpected destination")
            route.abort()
            return
        if url.path == "/":
            route.fulfill(content_type="text/html", body="""<!doctype html><meta charset="utf-8">
                <link rel="stylesheet" href="/static/js/lab-tools/tools.css">
                <body class="lab-mode"><section id="lab-tools"></section><script src="/static/js/api.js"></script>""")
            return
        if url.path.startswith("/api"):
            calls.append(url.path)
        response = web.request(request.method, url.path, content=request.post_data_buffer,
                               headers={"content-type": "application/json"})
        if incomplete and url.path == "/api/multiroom/set":
            body = response.json()
            body["verification"] = body["verification"][:1]
            route.fulfill(json=body)
        else:
            route.fulfill(body=response.content, status=response.status_code,
                          content_type=response.headers["content-type"])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 900}, offline=True)
        page.set_default_timeout(5000)
        page.route("**/*", serve)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto("https://fixture.invalid/")
        page.evaluate("""async ([language, master, member]) => {
            const {render} = await import('/static/js/lab-tools/scenes.mjs');
            window.owner = new AbortController();
            await render({root:document.querySelector('#lab-tools'), id:master,
                rooms:[{device_id:master,name:'Kitchen'}, {device_id:member,name:'Bedroom'}],
                esc:String, t:(de,en)=>language==='de'?de:en, api:window.BasswiesnApi, signal:owner.signal});
        }""", [language, MASTER, MEMBER])
        assert not calls and not rig.constructors
        name = page.locator("[data-name]")
        status = page.locator("[role=status]")
        check = page.locator("[data-check]")
        start = page.locator("[data-start]")
        name.fill("Office")
        page.locator(f'input[value="{MEMBER}"]').check()
        page.locator("[data-save]").click()
        expect(check).to_be_enabled()
        name.fill("Evening")
        expect(check).to_be_disabled()
        page.locator("[data-save]").click()
        expect(check).to_be_enabled()
        page.locator("[data-load]").click()
        page.locator("[data-scenes]").select_option(label="Evening")
        expect(name).to_have_value("Evening")
        assert calls == [BASE, EDIT, BASE] and not rig.constructors
        check.click()
        expect(start).to_be_visible()
        expect(page.locator("[data-preview]")).to_contain_text("24%")
        assert calls[-2:] == [BASE + "/status", "/api/multiroom/preview"]
        assert set(rig.constructors) == set(ADDRESSES)
        assert not rig.posts
        page.evaluate("""id => window.dispatchEvent(new CustomEvent("basswiesn:radio-change",
            {detail:{deviceId:id,topics:["zone"]}}))""", MEMBER)
        expect(start).to_be_hidden()
        check.click()
        expect(start).to_be_visible()
        start.click()
        expect(start).to_be_hidden()
        expect(status).to_contain_text("von allen Radios bestätigt" if language == "de" else "confirmed by every radio")
        assert calls.count("/api/multiroom/set") == 1
        assert rig.volumes == {MASTER: 12, MEMBER: 24}
        assert [path for _, path, _ in rig.posts].count("/setZone") == 1
        assert all(path != "/volume" for _, path, _ in rig.posts)
        assert all(rig.backups_at_write) and rig.backups_at_write
        check.click()
        expect(status).to_contain_text("bereits vollständig" if language == "de" else "already complete")
        expect(start).to_be_hidden()
        rig.raw["/now_playing"] = "<unexpected/>"
        page.locator("[data-observe]").click()
        expect(page.locator("[data-history]")).to_contain_text("Wiedergabe unklar" if language == "de" else "Playback unknown")
        assert calls[-1] == "/api/lab/firmware/zone/observe"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # A partial receipt must not be reported as a successful activation.
        rig.zones = dict.fromkeys(ADDRESSES, "<zone />")
        incomplete = True
        check.click()
        expect(start).to_be_visible()
        start.click()
        expect(status).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
        expect(start).to_be_hidden()
        assert calls.count("/api/multiroom/set") == 2
        before = list(rig.posts)
        page.locator("[data-delete]").click()
        expect(name).to_have_value("")
        assert calls[-1] == REMOVE and rig.posts == before and not errors
        browser.close()
