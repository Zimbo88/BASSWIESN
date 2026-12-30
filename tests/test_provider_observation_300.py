"""Real sourceItem envelopes must not silently disappear from provider evidence."""
import asyncio
from datetime import timedelta

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Preset, Station, utc_now
from basswiesn.app.routers import stations_presets
from basswiesn.app.services.playback_keepalive import _service_availability
from basswiesn.app.services.device_state import (
    merge_provider_maps,
    parse_service_availability_xml,
    parse_sources_xml,
    save_runtime_state,
)

pytestmark = pytest.mark.integration


def test_firmware_service_list_is_interpreted_identically_by_health_and_recovery():
    xml = ('<serviceAvailability><services>'
           '<service type="LOCAL_INTERNET_RADIO" isAvailable="true"/>'
           '<service type="BMX" isAvailable="false"/>'
           '<service type="PANDORA" isAvailable="false" reason="PANDORA_GEO_RESTRICTION_ERROR"/>'
           '</services></serviceAvailability>')
    rows, providers = parse_service_availability_xml(xml)
    assert set(providers) == {'LOCAL_INTERNET_RADIO', 'BMX', 'PANDORA'}
    assert len(rows) == 3 and rows[2]['reason'] == 'PANDORA_GEO_RESTRICTION_ERROR'
    for service, status in [('LOCAL_INTERNET_RADIO', True), ('BMX', False), ('PANDORA', False)]:
        assert providers[service]['service_available'] is status
        assert _service_availability(xml, service) is status
    assert _service_availability(xml, 'OTHER') is None


@pytest.mark.parametrize('body', [
    '<service type="BMX"/>', '<service type="BMX" isAvailable="future"/>',
    '<service type="BMX" isAvailable="true" available="false"/>',
    '<service type="BMX" isAvailable="true"/><service type="BMX" isAvailable="false"/>',
    '<other><service type="BMX" isAvailable="true"/></other>',
    '<service type="BMX" service="SPOTIFY" isAvailable="true"/>',
])
def test_ambiguous_service_rows_never_authorize_recovery(body):
    xml = '<serviceAvailability><services>' + body + '</services></serviceAvailability>'
    assert parse_service_availability_xml(xml)[1].get('BMX', {}).get('service_available') is None
    assert _service_availability(xml, 'BMX') is None


@pytest.mark.parametrize('tag', ['sourceItem', 'source'])
def test_observed_source_envelopes(tag):
    rows, providers = parse_sources_xml(
        f'<sources><{tag} source="LOCAL_INTERNET_RADIO" sourceAccount="" status="READY" />'
        f'<{tag} source="AIRPLAY" status="UNAVAILABLE" /></sources>', '2026-01-01T00:00:00Z')
    assert len(rows) == 2
    assert providers['LOCAL_INTERNET_RADIO']['available'] is True
    assert providers['LOCAL_INTERNET_RADIO']['source_observed'] is True
    assert providers['AIRPLAY']['available'] is False
    assert providers['AIRPLAY']['source_observed'] is True


def test_missing_and_future_status_values_remain_unknown():
    rows, source_map = parse_sources_xml(
        '<sources><sourceItem source="LOCAL_INTERNET_RADIO" />'
        '<sourceItem source="SPOTIFY" sourceAccount="account-a" status="FUTURE_STATE" />'
        '<sourceItem source="SPOTIFY" sourceAccount="account-b" status="UNAVAILABLE" />'
        '</sources>'
    )
    _, service_map = parse_service_availability_xml(
        '<serviceAvailability><service service="LOCAL_INTERNET_RADIO" /></serviceAvailability>'
    )
    merged = merge_provider_maps(source_map, service_map)

    assert rows[0]['status'] == ''
    assert source_map['LOCAL_INTERNET_RADIO']['source_available'] is None
    assert source_map['LOCAL_INTERNET_RADIO']['ready'] is None
    assert source_map['SPOTIFY']['source_available'] is None
    assert [row['source_account'] for row in rows[1:]] == ['account-a', 'account-b']
    assert merged['LOCAL_INTERNET_RADIO']['service_available'] is None
    assert merged['LOCAL_INTERNET_RADIO']['available'] is None
    assert merged['LOCAL_INTERNET_RADIO']['ready'] is None


@pytest.mark.parametrize('observation,expected', [
    ('READY', 'VALID'), ('UNAVAILABLE', 'BROKEN'), ('missing_status', 'UNKNOWN'),
    ('read_failed', 'UNKNOWN'), ('firmware', 'VALID'), ('blocked', 'BROKEN'),
    ('wrong_room', 'UNKNOWN'), ('service_unknown', 'UNKNOWN'),
])
def test_explicit_checker_uses_current_evidence_not_stale_provider_cache(monkeypatch, observation, expected):
    location = 'https://example.invalid/station.mp3'
    item = f'<ContentItem source="LOCAL_INTERNET_RADIO" sourceAccount="" type="stationurl" location="{location}"><itemName>Example</itemName></ContentItem>'
    calls = []

    class Client:
        async def get_xml(self, path):
            calls.append(path)
            if path == '/presets':
                owner = '' if observation == 'wrong_room' else ' deviceID="PRESET-300"'
                return f'<presets{owner}><preset id="1">{item}</preset></presets>'
            if observation in {'blocked', 'wrong_room', 'service_unknown'}:
                identity = "OTHER" if observation == 'wrong_room' else "PRESET-300"
                if path == '/sources':
                    status = "UNAVAILABLE" if observation == "blocked" else "READY"
                    return f'<sources deviceID="{identity}"><sourceItem source="LOCAL_INTERNET_RADIO" status="{status}"/></sources>'
                value = "pending" if observation == "service_unknown" else "true"
                return f'<services deviceID="{identity}"><service type="LOCAL_INTERNET_RADIO" isAvailable="{value}"/></services>'
            if observation == 'firmware':
                if path == '/sources':
                    return '<sources/>'
                if path == '/serviceAvailability':
                    return '<serviceAvailability><services><service type="LOCAL_INTERNET_RADIO" isAvailable="true"/></services></serviceAvailability>'
            if path == '/sources' and observation != 'read_failed':
                if observation == 'missing_status':
                    return '<sources><sourceItem source="LOCAL_INTERNET_RADIO" /></sources>'
                return f'<sources><sourceItem source="LOCAL_INTERNET_RADIO" status="{observation}" /></sources>'
            raise RuntimeError('test-only route unavailable')

    async def stream_probe(_url):
        return {'status': 'VALID', 'reachable': True, 'reason': 'HTTP response accepted'}

    monkeypatch.setattr(stations_presets, '_soundtouch_client_for', lambda *_args, **_kwargs: Client())
    monkeypatch.setattr(stations_presets, 'probe_stream_reachability', stream_probe)
    with app_db.SessionLocal() as db:
        device = Device(device_id='PRESET-300', ip_address='192.0.2.42')
        station = Station(name='Example', stream_url=location, stream_url_resolved=location)
        db.add_all([device, station])
        db.flush()
        db.add(Preset(device_id=device.device_id, button=1, station_id=station.id,
                      source='LOCAL_INTERNET_RADIO', source_account='', location=location,
                      content_item_xml=item))
        save_runtime_state(db, device.device_id, {'providers': {
            'LOCAL_INTERNET_RADIO': {'available': True, 'source_observed': True, 'source_available': True}
        }})
        db.commit()
        result = asyncio.run(stations_presets.preset_status(device.device_id, probe=True, db=db))
    slot = result['slots'][0]
    provider = next(check for check in slot['checks'] if check['id'] == 'provider_availability')
    physical = next(check for check in slot['checks'] if check['id'] == 'hardware_button_playability')
    assert provider['status'] == expected
    assert physical['status'] == 'UNKNOWN' and physical['affects_verdict'] is False
    if observation == 'wrong_room':
        assert result['radio_error'] == 'RADIO_IDENTITY_MISMATCH'
        assert slot['verdict'] == 'BROKEN' and result['radio_observed_at'] is None
        assert calls == ['/presets', '/sources']
    else:
        assert slot['verdict'] == expected
        assert calls == ['/presets', '/sources', '/serviceAvailability']


@pytest.mark.parametrize("age,service,expected", [
    (10, True, "VALID"), (10, False, "BROKEN"), (10, "false", "UNKNOWN"),
    (180, False, "UNKNOWN"), (86400, True, "UNKNOWN"), (-120, False, "UNKNOWN"),
])
def test_cached_checker_cannot_promote_a_previous_session_or_untyped_value(age, service, expected):
    now = utc_now()
    with app_db.SessionLocal() as db:
        device_id = "CACHE-PRESET"
        db.add(Device(device_id=device_id, ip_address="192.0.2.45"))
        db.add(Preset(device_id=device_id, button=1, source="LOCAL_INTERNET_RADIO",
                      location="https://example.invalid/channel.mp3"))
        save_runtime_state(db, device_id, {
            "playback_keepalive": {"playback_started_at": (now - timedelta(seconds=90)).isoformat()},
            "providers": {"LOCAL_INTERNET_RADIO": {
                "service_observed": True, "service_available": service,
                "service_seen_at": (now - timedelta(seconds=age)).isoformat(),
                "source_observed": True, "source_available": True, "source_seen_at": now.isoformat(),
                "last_seen": now.isoformat(), "ready": True,
            }},
        })
        result = asyncio.run(stations_presets.preset_status(device_id, probe=False, db=db))
    check = next(c for c in result["slots"][0]["checks"] if c["id"] == "provider_availability")
    assert check["status"] == expected
