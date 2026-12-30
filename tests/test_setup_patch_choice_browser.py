"""Use real setup controls and dialogs, but never send a setup request to a server."""

from collections.abc import Iterator
from copy import deepcopy
from typing import Any

import pytest
from playwright.sync_api import Dialog, Locator, Page, Route, expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]

RADIOS = [
    {"device_id": "ROOM-A", "name": "Settings", "model": "SoundTouch 20", "presentation_supported": True},
    {"device_id": "ROOM-B", "name": "Music", "model": "SoundTouch Portable", "presentation_supported": True},
    {"device_id": "ROOM-C", "name": "Books", "model": "SoundTouch 10", "presentation_supported": False},
]
IDS = ["ROOM-A", "ROOM-B", "ROOM-C"]
TARGET = {"host": "192.0.2.42", "ports": {"web": 1328, "cloud": 1516, "debug": 1860}}
PARTS = {"ROOM-A": ["display"], "ROOM-B": ["bootlogo"], "ROOM-C": []}
REQUEST = {
    "device_ids": IDS, "server_host": TARGET["host"], "playback_test": True,
    "presentation_mode": "patched", "presentation_by_device": PARTS,
}


def plan() -> dict[str, Any]:
    # Independent of the request body: never echo a wrong browser choice as success.
    return {
        "device_ids": IDS, "target_server": TARGET,
        "options": {
            "presentation_mode": "patched", "presentation_by_device": deepcopy(PARTS),
            "playback_test": True, "pair_account": True, "ssh_required": False, "simulation": False,
        },
    }


class SetupReplies:
    def __init__(self) -> None:
        self.devices = [radio | {"eligible": True} for radio in RADIOS]
        self.previews: list[dict[str, Any]] = []
        self.starts: list[dict[str, Any]] = []
        self.unexpected: list[str] = []
        self.dialogs: list[str] = []
        self.accept = False
        self.hold = False
        self.pending: Route | None = None
        self.mismatch = ""

    def confirm(self, dialog: Dialog) -> None:
        self.dialogs.append(dialog.message)
        if self.accept:
            dialog.accept()
        else:
            dialog.dismiss()

    def preview(self, route: Route) -> None:
        result = plan()
        if self.mismatch == "preview":
            result["options"]["presentation_by_device"]["ROOM-A"] = ["bootlogo"]
        route.fulfill(json=result | {"ready_for_start": True, "devices": [
            radio | {"presentation_required": PARTS[radio["device_id"]], "saved_marge_target": "SAME"}
            for radio in reversed(RADIOS)
        ]})

    def reply(self, route: Route) -> None:
        path = route.request.url.split("/api/setup/rebuild/")[-1]
        action = (route.request.method, path)
        if action == ("GET", "devices"):
            route.fulfill(json=self.devices)
        elif action == ("GET", "server-targets"):
            route.fulfill(json={"candidates": [
                {"host": "192.0.2.11", "interface": "primary"},
                {"host": TARGET["host"], "interface": "secondary"},
            ]})
        elif action == ("GET", "jobs/latest") and not self.starts:
            route.fulfill(json={"status": "none"})
        elif action == ("POST", "preview"):
            self.previews.append(route.request.post_data_json)
            if self.hold:
                self.pending = route
            else:
                self.preview(route)
        elif action in {("POST", "start"), ("GET", "jobs/latest"), ("GET", "jobs/mixed")}:
            if path == "start":
                self.starts.append(route.request.post_data_json)
                if not self.accept or not self.dialogs:
                    self.unexpected.append("unconfirmed start")
            job_plan = plan() | {"dry_run": False}
            if self.mismatch == path:
                job_plan["options"]["presentation_by_device"]["ROOM-B"] = ["display", "bootlogo"]
            route.fulfill(json={
                "status": "running", "job_id": "mixed", "plan": job_plan,
                "target_server": TARGET, "selected_device_ids": IDS, "summary": {"total": len(IDS)},
                "devices": [{"device_id": device_id, "state": "PENDING"} for device_id in IDS],
            })
        else:
            self.unexpected.append(path)
            route.abort()


@pytest.fixture(params=[("chromium", "de"), ("webkit", "en")], ids=["chromium-de", "webkit-en"])
def setup_ui(request: pytest.FixtureRequest) -> Iterator[tuple[Page, SetupReplies]]:
    engine, language = request.param
    with session(language, engine) as (page, url):
        replies = SetupReplies()

        def prevent_other_writes(route: Route) -> None:
            path = route.request.url.removeprefix(url)
            # Only the normal status reporter and the explicit language save
            # may write to the disposable test web app. All setup calls are mocked.
            if route.request.method not in {"GET", "HEAD"} and path not in {
                "/api/setup/wizard/service-status", "/api/system/settings",
            }:
                replies.unexpected.append(path)
                route.abort()
            else:
                route.fallback()

        page.route(url + "/api/**", prevent_other_writes)
        page.route(url + "/api/setup/rebuild/**", replies.reply)
        page.on("dialog", replies.confirm)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("setup")
        yield page, replies
        assert not replies.unexpected


def patch(page: Page, device: str, part: str) -> Locator:
    return page.locator(f'#setup-patch-list input[data-radio="{device}"][data-patch="{part}"]')


def select_mixed(page: Page) -> None:
    for device_id in reversed(IDS):
        page.locator(f'[data-setup-rebuild-device="{device_id}"]').check()
    expect(page.locator("#setup-patch-list input:checked")).to_have_count(4)
    patch(page, "ROOM-A", "bootlogo").uncheck()
    patch(page, "ROOM-B", "display").uncheck()
    page.locator("#setup-rebuild-host").select_option(TARGET["host"])
    page.locator("#setup-rebuild-playback").check()


def verify_selection(page: Page, *, running: bool) -> None:
    expect(page.locator("#setup-rebuild-presentation")).to_have_value("patched")
    expect(page.locator("#setup-rebuild-host")).to_have_value(TARGET["host"])
    expect(page.locator("#setup-rebuild-playback")).to_be_checked()
    expect(page.locator("#setup-patch-list input")).to_have_count(4)
    for radio in ("ROOM-A", "ROOM-B"):
        for component in ("display", "bootlogo"):
            option = patch(page, radio, component)
            expect(option).to_be_checked(checked=component in PARTS[radio])
            expect(option).to_be_enabled(enabled=not running)
    for control in ("presentation", "playback", "host", "start"):
        expect(page.locator("#setup-rebuild-" + control)).to_be_enabled(enabled=not running)


@pytest.mark.parametrize("loss", ["offline", "missing", "model", "capability"])
def test_refresh_never_silently_drops_the_portable_from_a_reviewed_setup(
    setup_ui: tuple[Page, SetupReplies], loss: str,
) -> None:
    page, replies = setup_ui
    portable = page.locator('[data-setup-rebuild-device="ROOM-B"]')
    speaker = page.locator('[data-setup-rebuild-device="ROOM-C"]')
    portable.check()
    speaker.check()
    patch(page, "ROOM-B", "display").uncheck()
    preview = page.locator("#setup-rebuild-preview")
    current = {
        "device_ids": ["ROOM-B", "ROOM-C"], "presentation_mode": "patched",
        "presentation_by_device": {"ROOM-B": ["bootlogo"], "ROOM-C": []},
        "playback_test": False, "server_host": TARGET["host"],
    }

    def show_preview(route: Route) -> None:
        replies.previews.append(route.request.post_data_json)
        route.fulfill(json={
            "device_ids": current["device_ids"], "options": current, "ready_for_start": True,
            "target_server": TARGET, "devices": [
                radio | {"presentation_required": PARTS[radio["device_id"]]} for radio in RADIOS[1:]
            ],
        })

    page.route("**/api/setup/rebuild/preview", show_preview)
    page.locator("#setup-rebuild-host").select_option(TARGET["host"])
    preview.click()
    expect(page.locator("#setup-server-check")).to_be_visible()
    assert replies.previews == [current]
    if loss == "missing":
        replies.devices.pop(1)
    elif loss == "offline":
        replies.devices[1]["eligible"] = False
    elif loss == "model":
        replies.devices[1]["model"] = "SoundTouch 30"
    else:
        replies.devices[1]["presentation_supported"] = False
    refresh = page.locator("#setup-rebuild-refresh")
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(page.locator("#setup-server-check")).to_be_hidden()
    expect(page.locator("[data-setup-rebuild-device]:checked")).to_have_count(0, timeout=1500)
    expect(page.locator("#setup-mode-hint")).to_contain_text(
        "neu auswählen" if page.locator("html").get_attribute("lang") == "de" else "select again")
    expect(page.locator("#setup-rebuild-start")).to_be_disabled()
    expect(preview).to_be_disabled()
    speaker.check()
    expect(preview).to_be_enabled()
    expect(page.locator("#setup-rebuild-presentation")).to_have_value("normal")
    assert replies.previews == [current] and not replies.starts and not replies.dialogs


def test_displayless_model_overrides_a_conflicting_capability_flag(setup_ui: tuple[Page, SetupReplies]) -> None:
    page, replies = setup_ui
    replies.devices[2]["presentation_supported"] = True
    refresh = page.locator("#setup-rebuild-refresh")
    refresh.click()
    expect(refresh).to_be_enabled()
    page.locator('[data-setup-rebuild-device="ROOM-C"]').check()
    mode = page.locator("#setup-rebuild-presentation")
    expect(mode).to_have_value("normal", timeout=1500)
    for kind in ("patched", "original"):
        expect(mode.locator(f'option[value="{kind}"]')).to_have_js_property("disabled", True)
    expect(page.locator("#setup-mode-hint")).to_contain_text(page.evaluate("BasswiesnI18n.setupPresentation().noDisplay"))
    page.locator('[data-setup-rebuild-device="ROOM-B"]').check()
    expect(page.locator("#setup-patch-list input:checked")).to_have_count(2)
    expect(page.locator('#setup-patch-list input[data-radio="ROOM-C"]')).to_have_count(0)
    assert not replies.previews and not replies.starts and not replies.dialogs


def test_refresh_preserves_room_choices_but_discards_stale_preview_after_profile_loss(
    setup_ui: tuple[Page, SetupReplies],
) -> None:
    page, replies = setup_ui
    select_mixed(page)
    refresh = page.locator("#setup-rebuild-refresh")
    preview = page.locator("#setup-rebuild-preview")
    replies.devices[1]["name"] = "Radio B"
    replies.devices.reverse()
    refresh.click()
    expect(refresh).to_be_enabled()
    verify_selection(page, running=False)
    expect(page.locator("#setup-patch-list")).to_contain_text("Radio B")
    # Hold a valid preview while the same Portable loses its verified profile.
    replies.devices.reverse()
    refresh.click()
    expect(refresh).to_be_enabled()
    replies.hold = True
    with page.expect_request("**/api/setup/rebuild/preview"):
        preview.click()
    assert replies.pending is not None
    replies.devices[1]["identity_verified"] = False
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(preview).to_be_disabled()
    expect(page.locator('[data-setup-rebuild-device="ROOM-B"]')).to_be_disabled(timeout=1500)
    with page.expect_response("**/api/setup/rebuild/preview"):
        replies.preview(replies.pending)
    expect(page.locator("[data-setup-rebuild-device]:checked")).to_have_count(0)
    expect(page.locator("#setup-rebuild-playback")).not_to_be_checked()
    expect(page.locator("#setup-server-check")).to_be_hidden()
    replies.devices[1]["identity_verified"] = True
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(preview).to_be_disabled()
    page.locator('[data-setup-rebuild-device="ROOM-B"]').check()
    expect(preview).to_be_enabled()
    expect(patch(page, "ROOM-B", "display")).not_to_be_checked()
    expect(patch(page, "ROOM-B", "bootlogo")).to_be_checked()
    assert replies.previews == [REQUEST] and not replies.starts and not replies.dialogs


def test_preview_rejects_different_model_even_if_both_support_display(
    setup_ui: tuple[Page, SetupReplies],
) -> None:
    page, replies = setup_ui
    replies.devices[1]["model"] = "SoundTouch 30"
    refresh = page.locator("#setup-rebuild-refresh")
    refresh.click()
    expect(refresh).to_be_enabled()
    select_mixed(page)
    # The server still returns the Portable's otherwise matching plan.
    page.locator("#setup-rebuild-preview").click()
    expect(page.locator("#app-toast.error")).to_be_visible(timeout=2000)
    expect(page.locator("#setup-server-check")).to_be_hidden()
    expect(page.locator("#setup-rebuild-output")).not_to_contain_text('"ready_for_start": true')
    assert replies.previews == [REQUEST] and not replies.starts and not replies.dialogs


def test_restore_instructions_and_steps_follow_the_mode(setup_ui: tuple[Page, SetupReplies]) -> None:
    page, replies = setup_ui
    labels = page.evaluate("BasswiesnI18n.setupPresentation()")
    mode = page.locator("#setup-rebuild-presentation")
    audio = page.locator("#setup-rebuild-playback")
    policy = page.locator(".setup-rebuild-policy span:visible")
    step = page.locator('[data-setup-rebuild-step="route"]')
    page.locator('[data-setup-rebuild-device="ROOM-A"]').check()
    normal_policy = policy.inner_text()
    audio.check()
    mode.select_option("original")
    expect(policy).to_have_text(labels["restoreHelp"])
    expect(step).to_have_text("3 " + labels["modeOriginal"])
    expect(audio).to_be_disabled()
    expect(audio).not_to_be_checked()
    mode.select_option("normal")
    expect(policy).to_have_text(normal_policy)
    expect(step).to_have_text("3 " + labels["target"])
    expect(audio).to_be_enabled()
    expect(audio).not_to_be_checked()
    assert not replies.previews and not replies.starts


def test_last_restore_does_not_verify_the_next_routing_draft(setup_ui: tuple[Page, SetupReplies]) -> None:
    page, replies = setup_ui
    job = {
        "job_id": "restored", "status": "completed", "summary": {"total": 1},
        "selected_device_ids": ["ROOM-A"], "target_server": TARGET,
        "plan": {"dry_run": False, "options": {"presentation_mode": "original"}},
        "devices": [{"device_id": "ROOM-A", "state": "VERIFIED", "evidence": {
            "device_id": "ROOM-A", "verified": True, "original_verified": True,
            "presentation_cleanup": {"cleanup_verified": True},
        }}],
    }
    page.route("**/api/setup/rebuild/jobs/latest", lambda route: route.fulfill(json=job))
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
    page.locator("#mobile-pages").select_option("setup")
    labels = page.evaluate("BasswiesnI18n.setupPresentation()")
    step = page.locator('[data-setup-rebuild-step="route"]')
    expect(step).to_have_text("3 " + labels["modeOriginal"])
    expect(page.locator('[data-setup-rebuild-step="done"].is-done')).to_have_count(1)
    page.locator('[data-setup-rebuild-device="ROOM-A"]').check()
    expect(step).to_have_text("3 " + labels["target"])
    expect(page.locator("[data-setup-rebuild-step].is-done")).to_have_count(0)
    assert not replies.previews and not replies.starts


def test_mixed_draft_and_confirmed_job_survive_refresh(setup_ui: tuple[Page, SetupReplies]) -> None:
    page, replies = setup_ui
    page.locator('[data-setup-rebuild-device="ROOM-A"]').check()
    patch(page, "ROOM-A", "bootlogo").uncheck()
    expect(page.locator("#setup-mode-hint")).to_have_text(page.evaluate("BasswiesnI18n.setupPresentation().display"))
    patch(page, "ROOM-A", "bootlogo").check()
    select_mixed(page)
    mode = page.locator("#setup-rebuild-presentation")
    assert mode.evaluate("el => el.getBoundingClientRect().top > document.querySelector('#setup-rebuild-devices').getBoundingClientRect().bottom")
    # When entering the panel from the long device list, the sticky navigation
    # must not intercept a tap on the focused mode selector.
    page.locator("#setup-presentation-choice").evaluate("el => el.scrollIntoView({block:'start'})")
    mode.focus()
    assert mode.evaluate("""el => {
        const box = el.getBoundingClientRect();
        return document.elementFromPoint(box.x + box.width/2, box.y + box.height/2) === el;
    }""")
    expect(page.locator("[data-setup-ssh]:visible")).to_have_count(2)
    labels = page.evaluate("BasswiesnI18n.setupPresentation()")
    for component in ("display", "bootlogo"):
        expect(page.locator("#setup-mode-hint")).to_contain_text(labels[component] + ": 1/2")
    expect(page.locator('[data-setup-ssh="ROOM-C"]')).to_be_hidden()
    expect(mode.locator('[value="original"]')).to_have_js_property("disabled", True)
    expect(page.locator("#setup-mode-hint")).to_contain_text("Books")
    mode.select_option("normal")
    expect(page.locator("[data-setup-ssh]:visible")).to_have_count(0)
    expect(page.locator("#setup-patch-list")).to_be_hidden()
    mode.select_option("patched")
    refresh = page.locator("#setup-rebuild-refresh")
    refresh.click()
    expect(refresh).to_be_enabled()
    verify_selection(page, running=False)
    assert not replies.previews and not replies.starts

    page.locator("#setup-rebuild-preview").click()
    summary = page.locator("#setup-server-check")
    labels = page.evaluate("BasswiesnI18n.setupPresentation()")
    lines = [f"ROOM-A: {labels['display']}", f"ROOM-B: {labels['bootlogo']}", f"ROOM-C: {labels['unchanged']}"]
    for line in lines:
        expect(summary).to_contain_text(line)
    assert replies.previews == [REQUEST]
    assert not replies.starts
    start = page.locator("#setup-rebuild-start")
    start.click()
    expect(start).to_be_enabled()
    assert len(replies.dialogs) == 1 and all(line in replies.dialogs[0] for line in lines)
    assert not replies.starts

    replies.accept = True
    start.click()
    expect(mode).to_be_disabled()
    assert len(replies.dialogs) == 2 and replies.previews == [REQUEST] * 3
    assert replies.starts == [REQUEST | {
        "presentation_acknowledged": True, "restore_acknowledged": False, "dry_run": False,
    }]
    verify_selection(page, running=True)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
    page.locator("#mobile-pages").select_option("setup")
    verify_selection(page, running=True)
    replies.mismatch = "jobs/mixed"
    expect(page.locator("#setup-rebuild-status [role=alert]")).to_be_visible()
    expect(start).to_be_disabled()
    assert len(replies.starts) == 1


def test_leaving_setup_invalidates_pending_confirmation_but_not_the_draft(
    setup_ui: tuple[Page, SetupReplies],
) -> None:
    page, replies = setup_ui
    select_mixed(page)
    pages = page.locator("#mobile-pages")
    start = page.locator("#setup-rebuild-start")
    replies.hold = True
    with page.expect_request("**/api/setup/rebuild/preview"):
        start.click()
    pages.select_option("system-settings")
    assert replies.pending is not None
    replies.preview(replies.pending)
    expect(start).to_be_enabled()
    assert replies.previews == [REQUEST]
    assert not replies.dialogs and not replies.starts

    page.locator("#web-language-select").select_option("fr")
    page.locator('#system-settings-form button[type="submit"]').click()
    expect(page.locator("html")).to_have_attribute("lang", "fr")
    pages.select_option("setup")
    expect(page.locator("#setup-server-check")).to_be_hidden()
    verify_selection(page, running=False)
    labels = page.evaluate("BasswiesnI18n.setupPresentation('fr')")
    expect(page.locator("#setup-patch-list")).to_contain_text(labels["guidance"])
    expect(page.locator("#setup-patch-list legend").first).to_contain_text("Settings")
    expect(page.locator("#setup-mode-hint")).to_contain_text(labels["noDisplay"])
    assert not replies.dialogs and not replies.starts


def test_confirmation_is_bound_to_the_previewed_draft(setup_ui: tuple[Page, SetupReplies]) -> None:
    page, replies = setup_ui
    select_mixed(page)
    # Simulate a change at the confirmation boundary, not during the HTTP preview.
    page.evaluate("""() => {
        window.confirm = () => {
            document.querySelector('#setup-rebuild-playback').checked = false;
            return true;
        };
    }""")
    start = page.locator("#setup-rebuild-start")
    start.click()
    expect(page.locator("#setup-rebuild-playback")).not_to_be_checked()
    expect(start).to_be_enabled()
    assert replies.previews == [REQUEST]
    assert not replies.starts


def test_mismatched_selection_never_authorizes_a_start_or_retry(setup_ui: tuple[Page, SetupReplies]) -> None:
    page, replies = setup_ui
    select_mixed(page)
    start = page.locator("#setup-rebuild-start")
    # An empty set must not silently request the legacy "install both" default.
    patch(page, "ROOM-A", "display").uncheck()
    expect(page.locator('[data-setup-ssh="ROOM-A"]')).to_be_hidden()
    expect(page.locator('[data-setup-ssh="ROOM-B"]')).to_be_visible()
    patch(page, "ROOM-B", "bootlogo").uncheck()
    expect(page.locator("#setup-mode-hint")).to_contain_text(page.evaluate("BasswiesnI18n.setupPresentation().empty"))
    start.click()
    expect(page.locator("#app-toast")).to_contain_text(page.evaluate("BasswiesnI18n.setupPresentation().empty"))
    assert not replies.previews and not replies.dialogs and not replies.starts

    patch(page, "ROOM-A", "display").check()
    patch(page, "ROOM-B", "bootlogo").check()
    replies.mismatch = "preview"
    start.click()
    expect(start).to_be_enabled()
    assert replies.previews == [REQUEST]
    assert not replies.dialogs and not replies.starts

    replies.mismatch = "start"
    replies.accept = True
    start.click()
    expect(page.locator("#setup-rebuild-status [role=alert]")).to_be_visible()
    expect(start).to_be_disabled()
    assert len(replies.dialogs) == len(replies.starts) == 1
    assert replies.starts[0]["presentation_by_device"] == PARTS
