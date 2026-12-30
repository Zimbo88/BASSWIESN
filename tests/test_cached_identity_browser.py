"""Compare saved evidence without presenting a fresh radio verification."""

import pytest
from playwright.sync_api import expect

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, RuntimeState
from basswiesn.app.services.device_state import runtime_state_key
from browser_dashboard import open_dashboard
from test_ui_consistency_browser import session

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize(("language", "engine", "labels"), [
    ("de", "chromium", ["ID bestätigt", "ID nicht bestätigt", "ID weicht ab"]),
    ("en", "webkit", ["ID matches", "ID unconfirmed", "ID mismatch"]),
])
def test_missing_info_is_not_a_wrong_identity(language, engine, labels):
    with session(language, engine) as (page, url):
        response = {
            "devices": [{
                "device_id": f"LABEL{n}", "identity_status": state,
                "device_id_matches_radio": state == "MATCH", "name": f"Room {n}",
                "endpoint_counts": {"read_or_probe": 2, "write_or_control": 0},
                "captures": {"http_capture_count": 1, "cli17000_readonly": False},
            } for n, state in enumerate(("MATCH", "UNKNOWN", "MISMATCH"))],
        }
        page.route(url + "/api/devices/live-comparison", lambda route: route.fulfill(json=response))
        open_dashboard(page, url, mode="standard")
        page.locator("#mobile-pages").select_option("devices")
        comparison = page.locator("#device-live-comparison")
        for n, expected in enumerate(labels):
            room = comparison.locator(".event-row").filter(has_text=f"Room {n}")
            expect(room).to_contain_text(expected)
        expect(comparison.locator(".status-warning")).to_have_count(3)
        assert "live" not in comparison.locator("..").locator("h3").inner_text().lower()


@pytest.mark.parametrize(("language", "engine", "paused", "healthy"), [
    ("de", "chromium", "Automatik pausiert", "Geräteanfragen freigegeben"),
    ("en", "webkit", "Automation paused", "Device requests allowed"),
])
def test_list_keeps_both_rooms_if_only_one_snapshot_can_be_read(language, engine, paused, healthy):
    with session(language, engine) as (page, url):
        with app_db.SessionLocal() as db:
            db.add_all([
                Device(device_id="ROOM-A", name="Desk", ip_address="192.0.2.90"),
                Device(device_id="ROOM-B", name="Hall", ip_address="192.0.2.91"),
                RuntimeState(key=runtime_state_key("ROOM-A"), value="[]"),
            ])
            db.commit()
        open_dashboard(page, url, mode="standard")
        page.locator("#mobile-pages").select_option("devices")
        policies = page.locator("#devices-cards .policy-line")
        expect(policies).to_have_count(2)
        expect(policies.first).to_contain_text(paused)
        expect(policies.last).to_contain_text(healthy)


@pytest.mark.parametrize(("language", "engine", "hint"), [
    ("de", "chromium", "Gerätedaten unlesbar"),
    ("en", "webkit", "Device record unreadable"),
])
def test_unreadable_room_has_no_remote_or_delete_action(language, engine, hint):
    with session(language, engine) as (page, url):
        with app_db.SessionLocal() as db:
            db.add_all([
                Device(device_id="ROOM-A", name="Desk", ip_address="192.0.2.90"),
                Device(device_id="ROOM-B", name="Hall", ip_address="192.0.2.91"),
            ])
            db.flush()
            db.connection().exec_driver_sql("UPDATE devices SET last_seen='bad' WHERE device_id='ROOM-A'")
            db.commit()
        open_dashboard(page, url, mode="standard")
        page.locator("#mobile-pages").select_option("devices")
        cards = page.locator("#devices-cards .device-card")
        expect(cards).to_have_count(2)
        expect(cards.first).to_contain_text(hint)
        expect(cards.first.locator("a, button")).to_have_count(0)
        expect(cards.last.locator("a.remote-link")).to_have_attribute("href", "/remote/ROOM-B")
