"""Pilot source/restore uses actual safety services with a simulated radio."""
import asyncio

import pytest

from basswiesn.app.models import ConfigBackup, Setting
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.airplay_bridge.pilot_source import pilot_source_scope
from basswiesn.app.services.zone_changes import ZoneChangeError, ZonePorts
from test_station_playback_safety import rig, LOCATION
from test_maintenance_reboot_safety import ID, now, volume

pytestmark = pytest.mark.integration
XML = f'<ContentItem source="LOCAL_INTERNET_RADIO" type="stationurl" location="{LOCATION}"><itemName>AP2 Test</itemName></ContentItem>'


def scope(rig, **kwargs):
    rig.station.internal, rig.station.lab_only, rig.station.purpose = True, True, 'airplay_bridge'
    rig.db.commit()
    return pilot_source_scope(rig.db, [rig.device], master=ID, station=rig.station, xml=XML,
        ports=ZonePorts(client=rig.factory, guard=enforce_ip_write_guard), guard_audio=lambda: None, **kwargs)


def test_one_select_then_verified_standby_before_restoring_comfortable_volume(rig):
    before = dict(rig.raw)
    async def run():
        async with scope(rig) as owner:
            assert owner.before[ID].selection.source == 'STANDBY'
            assert owner.before[ID].volume == (15, False)
            assert (await owner.read(rig.device)).volume == (1, False)
            assert (await owner.read(rig.device)).selection.same_content(owner.selection)
            assert rig.db.query(ConfigBackup).filter_by(path=owner.job+'/before.json').count() == 1
        assert owner.restore_result == 'CAPTURED_STATE_RESTORED'
    asyncio.run(run())
    assert len([path for path, _ in rig.posts if path == '/select']) == 1
    assert rig.posts.index(('/standby','')) < rig.posts.index(('/volume','<volume>15</volume>'))
    assert rig.raw['/volume'] == before['/volume'] and rig.raw['/presets'] == before['/presets']


@pytest.mark.parametrize('failure', ['playing', 'muted', 'foreign_zone', 'protected', 'profile'])
def test_untrusted_pilot_start_never_writes(rig, failure):
    if failure == 'playing': rig.raw['/now_playing'] = now('AUX','PLAY_STATE')
    if failure == 'muted': rig.raw['/volume'] = volume(15,'true')
    if failure == 'foreign_zone': rig.raw['/getZone'] = '<zone master="OTHER" />'
    if failure == 'profile': rig.device.firmware = 'UNVERIFIED'
    if failure == 'protected':
        rig.db.add(Setting(key='protected_device_ids', value=ID))
    async def run():
        with pytest.raises(Exception):
            async with scope(rig):
                pytest.fail('untrusted pilot accepted')
    asyncio.run(run())
    assert not rig.posts


@pytest.mark.parametrize('change', ['source', 'volume', 'preset', 'zone', 'own_address', 'backup'])
def test_cleanup_preserves_newer_user_state_and_reports_reconciliation(rig, change):
    async def run():
        owner = None
        with pytest.raises((ValueError, ZoneChangeError)):
            async with scope(rig) as owner:
                if change == 'source': rig.raw['/now_playing'] = now('AUX','PLAY_STATE')
                if change == 'volume': rig.raw['/volume'] = volume(22)
                if change == 'preset': rig.raw['/presets'] = '<presets><preset id="1" /></presets>'
                if change == 'zone': rig.raw['/getZone'] = '<zone master="OTHER" />'
                if change == 'own_address':
                    rig.raw['/getZone'] = f'<zone master="{ID}"><member ipaddress="192.0.2.99">{ID}</member></zone>'
                if change == 'backup':
                    rig.db.get(ConfigBackup, owner.backup_id).content = '{}'
                    rig.db.commit()
                posts = list(rig.posts)
        assert owner.restore_result == 'MANUAL_REQUIRED' and rig.posts == posts
    asyncio.run(run())


def test_lost_select_response_keeps_existing_fail_closed_policy_and_never_replays(rig):
    import httpx
    original = rig.post_xml
    async def post(path, body):
        reply = await original(path, body)
        if path == '/select':
            raise httpx.ReadTimeout('simulated response loss after applied select')
        return reply
    rig.post_xml = post
    async def run():
        with pytest.raises(ValueError, match='RECONCILIATION'):
            async with scope(rig):
                pytest.fail('uncertain station transaction must not be promoted to success')
    asyncio.run(run())
    assert sum(path == '/select' for path, _ in rig.posts) == 1
    assert '/now_playing' in rig.reads
    assert ('/volume', '<volume>15</volume>') not in rig.posts


def test_verified_startup_cap_is_restored_even_if_hearing_volume_was_never_applied(rig, monkeypatch):
    from basswiesn.app.services.airplay_bridge import pilot_source

    async def blocked(*args, **kwargs):
        return {'verified': False}

    monkeypatch.setattr(pilot_source, 'play_station', blocked)
    async def run():
        with pytest.raises(ValueError, match='AIRPLAY_PILOT_SELECTION_UNVERIFIED'):
            async with scope(rig, test_volume=10):
                pytest.fail('unverified source selection was accepted')
    asyncio.run(run())
    assert rig.posts == [('/volume', '<volume>5</volume>'), ('/volume', '<volume>15</volume>')]
    assert rig.raw['/volume'] == volume(15)


@pytest.mark.parametrize('fault', [None, 'volume', 'presets'])
def test_buffering_poll_checks_volume_but_requires_full_snapshot_to_accept_play(rig, monkeypatch, fault):
    from basswiesn.app.services.airplay_bridge import pilot_source

    play = pilot_source.play_station
    rig.respond_with = now('LOCAL_INTERNET_RADIO', 'BUFFERING_STATE', LOCATION)
    observed = []
    phase = 'selecting'
    probes = 0

    async def select(*args, **kwargs):
        nonlocal phase
        result = await play(*args, **kwargs)
        assert result['status'] == 'PENDING_READBACK' and result['selection_verified']
        phase = 'buffering'
        return result

    def read(path):
        nonlocal probes
        if phase != 'buffering':
            return
        observed.append(path)
        if path != '/now_playing':
            return
        probes += 1
        if fault == 'volume' and probes == 2:
            rig.raw['/volume'] = volume(41)
        if probes == 4:
            rig.raw[path] = now('LOCAL_INTERNET_RADIO', 'PLAY_STATE', LOCATION)
        if fault == 'presets' and probes == 5:
            rig.raw['/presets'] = '<presets><preset id="1"/></presets>'

    monkeypatch.setattr(pilot_source, 'play_station', select)
    rig.after_read = read

    async def run():
        nonlocal phase
        if fault:
            with pytest.raises(ValueError, match='RECONCILIATION') as error:
                async with scope(rig, test_volume=5):
                    pytest.fail('must not release after a changed volume or preset')
            assert str(error.value.__context__) == 'AIRPLAY_PILOT_STARTUP_DIVERGED'
        else:
            async with scope(rig, test_volume=5):
                phase = 'validated'
                assert observed.count('/now_playing') == 5
                assert observed.count('/volume') == 5
                for endpoint in ('/info', '/presets', '/getZone'):
                    assert observed.count(endpoint) == 2  # initial and final full safety snapshots

    asyncio.run(run())
    assert sum(path == '/select' for path, _ in rig.posts) == 1
    if fault:
        assert ('/volume', '<volume>15</volume>') not in rig.posts


def test_pilot_refuses_unacknowledged_audio_gate_before_first_write(rig):
    def no_hold():
        raise ValueError('audio hold has not been acknowledged')
    async def run():
        manager = scope(rig)
        # The public context factory passes the bound callback into its owner;
        # use the same constructor here to exercise preparation under locks.
        from basswiesn.app.services.airplay_bridge.pilot_source import PilotSource
        from basswiesn.app.services.device_transactions import device_transaction
        owner = PilotSource(rig.db, [rig.device], ID, rig.station, XML,
            ZonePorts(client=rig.factory, guard=enforce_ip_write_guard), no_hold, 1)
        async with device_transaction([ID]):
            with pytest.raises(ValueError, match='acknowledged'):
                await owner.prepare()
        del manager
    asyncio.run(run())
    assert not rig.posts
