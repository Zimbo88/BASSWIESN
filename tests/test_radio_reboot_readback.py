"""Exercise the actual post-boot adapter with a virtual SoundTouch, no radio transport."""
from __future__ import annotations

import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest

from basswiesn.app.services import radio_reboots as rb

LOCAL = '<sourceItem source="LOCAL_INTERNET_RADIO"/>'
ACCOUNT = '<sourceItem source="ALEXA" sourceAccount="private-test-account"/>'
ALL = LOCAL + ACCOUNT
INFO = ('<info deviceID="REBOOT-A"><type>SoundTouch 30</type>'
        '<components><component><softwareVersion>27.0.6.46330.5043500</softwareVersion></component></components>'
        '<variant>mojo</variant><moduleType>SCM</moduleType></info>')


def volume(level):
    return (f'<volume><actualvolume>{level}</actualvolume><targetvolume>{level}</targetvolume>'
            '<muteenabled>false</muteenabled></volume>')


@pytest.fixture
def check_boot(tmp_path, monkeypatch):
    sleeps = []
    calls = []

    async def delay(value):
        sleeps.append(value)

    async def config(ip, identifier):
        assert identifier == 'REBOOT-A'
        keys = ("bmxRegistryUrl", "margeServerUrl", "swUpdateUrl", "statsServerUrl")
        return SimpleNamespace(output="".join(f'<{k}>http://example.invalid/{k}</{k}>' for k in keys))

    monkeypatch.setattr(rb.asyncio, "sleep", delay)
    monkeypatch.setattr(rb, "read_current_config", config)
    monkeypatch.setattr(rb, "reboot", lambda *_: pytest.fail("No new command during verification"))

    def run(*registries, changed=None, switch_on=1, stale_identity=False, initial=ALL, info=INFO):
        responses = iter((initial, *registries))
        offline = False

        class Client:
            async def get_xml(self, path):
                nonlocal offline
                calls.append(path)
                num = calls.count("/sources") - 1
                if path == "/info":
                    if offline:
                        offline = False
                        raise ConnectionRefusedError()
                    if stale_identity and num >= 1 and (tmp_path / 'END' / 'SHA256SUMS').exists():
                        return info.replace('REBOOT-A', 'REBOOT-B')
                    return info
                if path == "/sources":
                    registry = next(responses)
                    if isinstance(registry, Exception):
                        raise registry
                    return '<sources>' + registry + '</sources>'
                if num >= switch_on and changed and path in changed:
                    return changed[path]
                if path == "/now_playing":
                    return '<nowPlaying source="STANDBY"><ContentItem source="STANDBY"/></nowPlaying>'
                if path == "/volume":
                    return volume(10)
                return f'<{rb.SNAPSHOT_ROOTS[path]}/>'

        async def verify():
            nonlocal offline
            radio = rb.RebootRadio(rb.Target('REBOOT-A', '192.0.2.42', 'Fixture'))
            radio.client = Client()
            start = await radio.snapshot(tmp_path / "START")
            offline = True
            return await radio.verify(start)

        result = asyncio.run(verify())
        assert result["volume_commands"] == 0 and not result["playback_resumed"]
        assert result == json.loads((tmp_path / "DIFF.json").read_bytes())
        assert "private-test-account" not in json.dumps(result)
        return result

    return SimpleNamespace(run=run, root=tmp_path, sleeps=sleeps, calls=calls)


def test_same_sources_in_another_order_need_no_extra_poll(check_boot):
    result = check_boot.run(ACCOUNT + LOCAL)
    assert result["verified"] and check_boot.sleeps == [2, 5]
    assert check_boot.calls.count("/sources") == 2


def test_portable_volume_difference_is_never_reclassified_as_success(check_boot):
    info = INFO.replace("SoundTouch 30", "SoundTouch Portable").replace("mojo", "taigan")
    result = check_boot.run(LOCAL, changed={"/volume": volume(48)}, info=info)
    assert result["status"] == "STATE_DIFFERENCE" and not result["verified"]
    assert result["volume_before"]["actual"] == "10"
    assert result["volume_after"]["actual"] == "48"
    assert not result["preserved"]["/volume"] and not result["preserved"]["source_accounts"]
    assert check_boot.calls.count("/sources") == 2


def test_late_source_needs_second_stable_observation_and_keeps_original_evidence(check_boot):
    result = check_boot.run(LOCAL, LOCAL, ALL, ACCOUNT + LOCAL)
    assert result["status"] == "VERIFIED" and result["verified"]
    assert result["preserved"]["source_accounts"] and not result["source_registry_changed"]
    assert result["source_recheck"]["status"] == "RECOVERED"
    assert result["source_recheck"]["attempts"] == 2
    assert check_boot.calls.count("/sources") == 5
    assert ACCOUNT not in (check_boot.root / 'END' / 'sources.xml').read_text()
    assert ACCOUNT in (check_boot.root / 'RECHECK' / 'sources.xml').read_text()
    for folder, field in (("END", "end_sha256"), ("RECHECK", "recheck_sha256")):
        manifest = (check_boot.root / folder / 'SHA256SUMS').read_bytes()
        assert hashlib.sha256(manifest).hexdigest() == result[field]


@pytest.mark.parametrize("later", [
    ALL + ACCOUNT,
    LOCAL + ACCOUNT.replace("private-test-account", "another"),
    LOCAL.replace("LOCAL_INTERNET_RADIO", "SPOTIFY"),
])
def test_added_account_or_changed_service_is_not_a_warmup(check_boot, later):
    result = check_boot.run(later)
    assert not result["verified"] and result["source_registry_changed"]
    assert result["source_recheck"] == {"attempts": 0, "status": "UNCONFIRMED"}
    assert check_boot.calls.count("/sources") == 2


def test_source_recheck_stops_after_a_bounded_wait(check_boot):
    result = check_boot.run(*[LOCAL] * 6)
    assert result["source_recheck"] == {"attempts": 5, "status": "UNCONFIRMED"}
    assert sum(check_boot.sleeps[2:]) == 30
    assert not result["verified"] and "recheck_sha256" not in result


def test_duplicate_registry_counts_matter(check_boot):
    result = check_boot.run(*[ALL] * 6, initial=ALL + ACCOUNT)
    assert result["source_registry_changed"] and not result["verified"]


def test_one_matching_source_response_is_not_a_confirmation(check_boot):
    result = check_boot.run(LOCAL, ALL, LOCAL)
    assert not result["verified"] and "recheck_sha256" in result
    assert result["source_recheck"] == {"attempts": 1, "status": "UNCONFIRMED"}


@pytest.mark.parametrize(("path", "changed", "failed"), [
    ("/volume", volume(48), "/volume"),
    ("/volume", volume(10).replace("false", "true"), "/volume"),
    ("/presets", '<presets><preset id="3"/></presets>', "/presets"),
    ("/now_playing", '<nowPlaying source="LOCAL_INTERNET_RADIO"/>', "standby"),
    ("/getZone", '<zone master="A"/>', "zone_clear"),
    ("/getZone", '<zone><member/></zone>', "zone_clear"),
])
@pytest.mark.parametrize("late", [True, False])
def test_no_other_difference_is_cleared_by_source_recovery(check_boot, path, changed, failed, late):
    result = check_boot.run(LOCAL, ALL, ALL, changed={path: changed}, switch_on=3 if late else 1)
    assert not result["verified"] and not result["preserved"][failed]
    expected = "RECOVERED" if late else "SKIPPED_OTHER_DIFFERENCE"
    assert result["source_recheck"]["status"] == expected
    assert result["source_registry_changed"] is not late
    assert check_boot.calls.count("/sources") == (4 if late else 2)


def test_lost_reply_never_counts_as_source_confirmation(check_boot):
    result = check_boot.run(LOCAL, TimeoutError())
    assert result["source_recheck"] == {"attempts": 1, "status": "UNCONFIRMED"}
    assert not result["verified"]


def test_missing_playback_source_cannot_authorize_an_interrupt():
    with pytest.raises(ValueError, match="Missing playback source"):
        rb.active_state({"http": {"/now_playing": "<nowPlaying/>", "/getZone": "<zone/>"}})


@pytest.mark.parametrize("bad_registry", ["", '<sourceItem source=" "/>', LOCAL + '<sourceItem/>'])
def test_incomplete_registry_is_not_a_valid_start_backup(check_boot, bad_registry):
    with pytest.raises(ValueError, match="Incomplete source registry"):
        check_boot.run(ALL, initial=bad_registry)
    assert check_boot.calls.count("/sources") == 1
    assert not (check_boot.root / 'START' / 'SHA256SUMS').exists()


def test_account_substitution_during_warmup_ends_retry_immediately(check_boot):
    other = ALL.replace("private-test-account", "different-account")
    result = check_boot.run(LOCAL, other, ALL)
    assert not result["verified"] and result["source_registry_changed"]
    assert result["source_recheck"] == {"attempts": 1, "status": "UNCONFIRMED"}
    assert check_boot.calls.count("/sources") == 3
    assert not (check_boot.root / 'RECHECK').exists()


def test_recheck_aborts_before_reading_sources_on_a_reused_ip(check_boot):
    with pytest.raises(PermissionError, match="Identity mismatch"):
        check_boot.run(LOCAL, stale_identity=True)
    assert check_boot.calls.count("/sources") == 2
    assert not (check_boot.root / 'DIFF.json').exists()


@pytest.mark.parametrize("at_start", [False, True])
@pytest.mark.parametrize("path", ["/getZone", "/now_playing", "/volume", "/sources", "/presets"])
def test_wrong_endpoint_identity_latches_without_further_reads(path, at_start):
    radio = rb.RebootRadio(rb.Target('REBOOT-A', '192.0.2.42', 'Fixture'))
    calls = []

    class Client:
        async def get_xml(self, endpoint):
            calls.append(endpoint)
            bad = endpoint == ('/info' if at_start else path)
            ident = 'OTHER' if bad else 'REBOOT-A'
            return f'<{rb.SNAPSHOT_ROOTS[endpoint]} deviceID="{ident}"/>'

    radio.client = Client()
    with pytest.raises(PermissionError):
        asyncio.run(radio.read(path))
    with pytest.raises(PermissionError):
        asyncio.run(radio.send())
    assert calls == (['/info'] if at_start else ['/info', path])


@pytest.mark.parametrize("claim", [
    '<playStatus>PLAY_STATE</playStatus>',
    '<ContentItem source="AUX"/>',
    '<playStatus>STOP_STATE</playStatus><playStatus>PLAY_STATE</playStatus>',
])
def test_conflicting_standby_never_permits_dispatch_or_confirmation(check_boot, claim):
    xml = f'<nowPlaying source="STANDBY">{claim}</nowPlaying>'
    with pytest.raises(ValueError):
        rb.active_state({"http": {"/now_playing": xml, "/getZone": "<zone/>"}}, "REBOOT-A")
    with pytest.raises(ValueError):
        check_boot.run(ALL, changed={"/now_playing": xml})
    assert not (check_boot.root / "DIFF.json").exists()
