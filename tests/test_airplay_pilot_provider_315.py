"""Real restricted BMX contracts against an isolated DB, never a LAN peer."""
import asyncio
from contextlib import closing
import sqlite3
import threading
from urllib.parse import urlsplit

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Station
from basswiesn.app.services.airplay_bridge.display_session import DisplayPublisher
from basswiesn.app.services.airplay_bridge.pilot_provider import PilotProvider
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.clock_metadata import save_clock_metadata_preference
from basswiesn.app.services.playback_safety_gate import (
    arm_playback_safety_gate, verify_playback_safety_gate,
)

pytestmark = pytest.mark.integration
ID, IP, BASE = 'AP2-EXAMPLE', '192.0.2.42', 'http://192.0.2.80:1517'


@pytest.fixture
def provider():
    with app_db.SessionLocal() as db:
        station = Station(name='AP2 Test', stream_url='http://192.0.2.88:8098/relay/'+'a'*64+'.mp3',
            stream_format='mp3', stream_mime='audio/mpeg', internal=True, lab_only=True, purpose='airplay_bridge')
        db.add_all([station, Device(device_id=ID, ip_address=IP, name='Example')])
        db.commit()
        save_clock_metadata_preference(db, ID, enabled=False, mode='APPEND')
        return PilotProvider(app_db.SessionLocal, station=station, peers={IP:ID}, base_url=BASE, guard=lambda:None)


def client(provider, peer=IP):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=provider, client=(peer, 5678)), base_url=BASE)


def test_only_owned_contract_no_relay_probe_and_live_bmx_metadata(provider, monkeypatch):
    from basswiesn.app.services import station_metadata
    async def no_probe(*args, **kwargs):
        pytest.fail('one-use relay must never be probed')
    monkeypatch.setattr(station_metadata, 'probe_station_metadata', no_probe)
    async def run():
        async with device_transaction([ID]):
            with app_db.SessionLocal() as db:
                publisher = DisplayPublisher.begin(db, ID, provider.station_id, device_lock(ID))
                publisher.publish(db, {'track':'Example song', 'artist':'Example artist'})
            async with client(provider) as http:
                station = await http.get(provider.location)
                assert station.status_code == 200
                assert station.json()['audio']['streams'][0]['streamUrl'].endswith('a'*64+'.mp3')
                assert station.json()['_links']['bmx_reporting']['href'] == BASE+provider.report_path
                playing = await http.get(provider.now_path)
                report = await http.post(provider.report_path, json={'eventType':'TIMED'})
                assert playing.status_code == report.status_code == 200
                body = report.json()['_embedded']['bmx_nowplaying']
                assert body['track'] == 'Example song' and body['artist'] == 'Example artist'
                assert playing.json() == body
            with app_db.SessionLocal() as db:
                publisher.end(db)
    asyncio.run(run())


@pytest.mark.parametrize('case', ['peer', 'host', 'identity', 'admin', 'station', 'descriptor', 'duplicate', 'owner', 'changed'])
def test_peer_identity_exact_station_and_owner_cannot_be_bypassed(provider, case):
    async def run():
        path, headers = provider.location, {}
        if case == 'host': headers['host'] = 'example.invalid'
        if case == 'identity': headers['x-device-id'] = 'ANOTHER-RADIO'
        if case == 'admin': path = '/api/devices'
        if case == 'station': path = '/bmx/orion/now-playing/station/999'
        if case == 'descriptor': path = urlsplit(path).path+'?data=e30='
        if case == 'duplicate': path += '&data=e30='
        if case == 'owner':
            def expired(): raise ValueError('expired')
            provider.guard = expired
        if case == 'changed':
            with app_db.SessionLocal() as db:
                db.get(Station, provider.station_id).name = 'Changed'
                db.commit()
        async with client(provider, '192.0.2.99' if case == 'peer' else IP) as http:
            reply = await http.get(path, headers=headers)
            assert reply.status_code in {403,503}
            assert 'streamUrl' not in reply.text
    asyncio.run(run())


def test_reporting_body_budget_and_invalid_json(provider):
    async def run():
        async with client(provider) as http:
            assert (await http.post(provider.report_path, content=b'x'*(1024*1024+1))).status_code == 413
            assert (await http.post(provider.report_path, content=b'not json')).status_code == 400
    asyncio.run(run())


def test_private_report_keeps_the_orion_body_and_signed_field_limits(provider):
    async def run():
        async with client(provider) as http:
            # The Orion body cap is narrower than the general ingress budget.
            boundary = b'{"timeIntoTrack":2147483647,"playbackDelay":-2147483648}'.ljust(64 * 1024)
            assert (await http.post(provider.report_path, content=boundary)).status_code == 200
            assert (await http.post(provider.report_path, content=boundary + b' ')).status_code == 413
            for body in ({'timeIntoTrack': 2**31}, {'playbackDelay': -2**31 - 1},
                         {'timeIntoTrack': True}, {'eventType': 42}):
                reply = await http.post(provider.report_path, json=body)
                assert reply.status_code == 400
                assert '_embedded' not in reply.json()

    asyncio.run(run())


def test_admitted_pilot_contract_does_not_wait_for_sqlite_writer(provider, monkeypatch):
    from basswiesn.app.routers import cloud

    def forbid_production_router(*args, **kwargs):
        pytest.fail('A private pilot response must not use the production router')

    for helper in ('_persist_orion_station_contract', '_persist_reporting_response', '_log_callback',
                   'remember_clock_projection', '_orion_now_playing_payload', '_provider_interval',
                   '_parse_bmx_report'):
        monkeypatch.setattr(cloud, helper, forbid_production_router)
    with app_db.SessionLocal() as db:
        arm_playback_safety_gate(db, ID, safe_volume=5, station_id=provider.station_id)
        verify_playback_safety_gate(db, ID, volume=5, muted=True)
        # Exercise the actual clock projection, without its optional writes.
        save_clock_metadata_preference(db, ID, enabled=True, mode='APPEND')
        filename = db.get_bind().url.database

    app = provider.app

    async def hold_writer_during_handler(scope, receive, send):
        # Admission still uses the shared DB rate budget in a worker thread.
        # Reproduce the observed contention AFTER that work, before the
        # response handler could attempt the former diagnostic writes.
        with closing(sqlite3.connect(filename)) as writer, writer:
            writer.execute('BEGIN IMMEDIATE')
            await app(scope, receive, send)

    monkeypatch.setattr(provider, 'app', hold_writer_during_handler)

    async def run():
        async with client(provider) as http, asyncio.timeout(2):
            station = await http.get(provider.location)
            playing = await http.get(provider.now_path)
            report = await http.post(provider.report_path, json={'eventType': 'TIMED'})
            assert station.status_code == playing.status_code == report.status_code == 200
            assert station.json()['audio']['streams'][0]['streamUrl'].endswith('.mp3')
            assert playing.json() == report.json()['_embedded']['bmx_nowplaying']
            assert report.headers['X-BASSWIESN-Reporting-Storage'] == 'lab-read-only'

    asyncio.run(run())


def test_blocked_gate_read_does_not_block_owner_and_needs_actual_verification(provider, monkeypatch):
    from basswiesn.app.services.airplay_bridge import pilot_provider

    entered, finish_read = threading.Event(), threading.Event()
    read_gate = pilot_provider.load_playback_safety_gate

    def paused_read(db, identity):
        if not entered.is_set():
            entered.set()
            assert finish_read.wait(2), 'Gate read ran on the controller event loop'
        return read_gate(db, identity)

    monkeypatch.setattr(pilot_provider, 'load_playback_safety_gate', paused_read)
    with app_db.SessionLocal() as db:
        arm_playback_safety_gate(db, ID, safe_volume=5, station_id=provider.station_id)

    async def run():
        async with client(provider) as http, asyncio.timeout(3):
            call = asyncio.create_task(http.get(provider.location))
            try:
                while not entered.is_set() and not call.done():
                    await asyncio.sleep(.01)
                assert entered.is_set() and not call.done()
                finish_read.set()  # An owner heartbeat task can run here too.
                await asyncio.sleep(.12)
                assert not call.done(), 'ARMED without matching mute/volume cannot release a URL'
                with app_db.SessionLocal() as db:
                    verify_playback_safety_gate(db, ID, volume=5, muted=True)
                response = await call
                assert response.status_code == 200
            finally:
                finish_read.set()
                if not call.done():
                    call.cancel()
                    await asyncio.gather(call, return_exceptions=True)

    asyncio.run(run())


def test_verified_gate_for_a_different_station_does_not_leak_relay(provider):
    with app_db.SessionLocal() as db:
        arm_playback_safety_gate(db, ID, safe_volume=5, station_id=provider.station_id + 1)
        verify_playback_safety_gate(db, ID, volume=5, muted=True)

    async def run():
        async with client(provider) as http:
            response = await http.get(provider.location)
            assert response.status_code == 503 and 'streamUrl' not in response.text

    asyncio.run(run())
