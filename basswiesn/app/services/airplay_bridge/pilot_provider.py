"""A bounded three-route provider for an explicitly owned AirPlay trial.

No application startup hooks, discovery, metadata probing or administration.
Reuse the real BMX contracts while leaving the production listener untouched.
This is not an installation or an unauthenticated alternate administration API.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from urllib.parse import unquote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from basswiesn.app.core.errors import install_rejection_handler
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from basswiesn.app.core.device_ingress import DeviceIngress, canonical_peer, reject
from basswiesn.app.models import Device, Station
from basswiesn.app.services import orion_reporting
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data, playback_response
from basswiesn.app.services.playback_safety_gate import (
    PROVIDER_POLL_SECONDS, PROVIDER_WAIT_SECONDS, PlaybackSafetyGateError,
    load_playback_safety_gate, provider_gate_result,
)
from basswiesn.app.services.protected_devices import is_device_access_protected
from .display_session import is_bridge_station


class PilotProvider:
    def __init__(self, session_factory: Callable[[], Session], *, station: Station,
                 peers: Mapping[str, str], base_url: str, guard: Callable[[], None]) -> None:
        base = urlsplit(base_url)
        if (base.scheme != 'http' or not canonical_peer(base.hostname or '') or not base.port
                or base.path or base.query or base.fragment or base.username or base.password
                or not is_bridge_station(station) or not peers
                or len(set(peers.values())) != len(peers)
                or any(not canonical_peer(ip) or not identity for ip, identity in peers.items())):
            raise ValueError('AIRPLAY_PRIVATE_PROVIDER_SCOPE_REQUIRED')
        self.factory, self.peers, self.guard = session_factory, dict(peers), guard
        self.host, self.station_id, self.base_url = base.netloc, station.id, base_url
        self.snapshot = self.fingerprint(station)
        descriptor = self._reference_descriptor(station)
        self.encoded = unquote(encode_orion_data(descriptor))
        self.location = f'{base_url}{ORION_STATION_PATH}?data={encode_orion_data(descriptor)}'
        self.now_path = f'/bmx/orion/now-playing/station/{station.id}'
        self.report_path = f'/bmx/orion/reporting/station/{station.id}'
        self.paths = {('GET', ORION_STATION_PATH), ('GET', self.now_path), ('POST', self.report_path)}
        # This URL is fixed by the trusted local owner. It remains hidden
        # until the same post-select safety gate allows sending the contract.
        self.station_payload = playback_response(self._response_descriptor(descriptor), base_url=base_url)
        app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        install_rejection_handler(app)

        @app.get(ORION_STATION_PATH)
        async def station_response(request: Request) -> JSONResponse:
            if (list(request.query_params.keys()) != ['data']
                    or len(request.query_params.multi_items()) != 1
                    or request.query_params['data'] != self.encoded):
                return JSONResponse({'error': 'AIRPLAY_STATION_MISMATCH'}, status_code=403)
            try:
                peer, identity = self._request_peer(request)
                await self._await_gate(peer, identity)
                self.guard()  # The owner may have retired while the DB was read.
            except Exception as exc:
                raise HTTPException(status_code=503, detail='AIRPLAY_STATION_SAFETY_UNVERIFIED') from exc
            # Do not invoke the production Orion diagnostic writes here. On
            # the Pi, a synchronous SQLite writer wait starved the controller
            # on this same event loop before it could finish source startup.
            return JSONResponse(self.station_payload, headers={'Cache-Control': 'no-store'})

        @app.get(self.now_path)
        async def metadata_response(request: Request) -> JSONResponse:
            payload, _ = await self._metadata_for(request)
            return JSONResponse(payload)

        @app.post(self.report_path)
        async def reporting_response(request: Request) -> JSONResponse:
            await orion_reporting.parse_bmx_report(request.stream())
            payload, interval = await self._metadata_for(request)
            return JSONResponse({'nextReportIn': interval,
                '_links': {'bmx_reporting': {'href': self.base_url + self.report_path}},
                '_embedded': {'bmx_nowplaying': payload}},
                headers={'X-BASSWIESN-Reporting-Storage': 'lab-read-only'})

        self.app = app
        self.ingress = DeviceIngress(tuple(peers))

    def _reference_descriptor(self, station: Station) -> StationDescriptor:
        return StationDescriptor(station.name, station.stream_url, '', str(station.id),
            stream_url_resolved=station.stream_url, stream_format='mp3', stream_mime='audio/mpeg')

    def _response_descriptor(self, reference: StationDescriptor) -> StationDescriptor:
        return reference

    def _provider_released(self, gate: dict[str, object]) -> bool:
        return provider_gate_result(gate) is not None

    def _load_gate(self, db: Session, identity: str) -> dict[str, object]:
        return load_playback_safety_gate(db, identity)

    @staticmethod
    def fingerprint(station: Station) -> tuple[object, ...]:
        return (station.id, station.name, station.stream_url, station.stream_url_resolved,
                station.provider_station_id, station.internal, station.lab_only, station.purpose)

    def _checked_device(self, db: Session, peer: str, identity: str) -> Device:
        if is_device_access_protected(peer, identity):
            raise ValueError('protected')
        known = db.query(Device).filter_by(device_id=identity, ip_address=peer).one_or_none()
        row = db.get(Station, self.station_id)
        if known is None or row is None or self.fingerprint(row) != self.snapshot:
            raise ValueError('scope changed')
        return known

    def _verify_catalog(self, peer: str, identity: str) -> None:
        with self.factory() as db:
            self._checked_device(db, peer, identity)

    def _request_peer(self, request: Request) -> tuple[str, str]:
        # DeviceIngress sets this only after socket-peer and inventory checks.
        peer = getattr(request.state, 'device_ingress_peer', None)
        if not isinstance(peer, str) or peer not in self.peers:
            raise ValueError('AIRPLAY_PROVIDER_PEER_UNVERIFIED')
        return peer, self.peers[peer]

    async def _await_gate(self, peer: str, identity: str) -> None:
        def ready() -> bool:
            with self.factory() as db:
                gate = self._load_gate(db, identity)
                if gate and gate.get('station_id') != self.station_id:
                    raise PlaybackSafetyGateError('AIRPLAY_STATION_GATE_SCOPE_CHANGED')
                if not self._provider_released(gate):
                    return False
                self._checked_device(db, peer, identity)
                return True

        async with asyncio.timeout(PROVIDER_WAIT_SECONDS):
            while True:
                self.guard()
                if await run_in_threadpool(ready):
                    return
                await asyncio.sleep(PROVIDER_POLL_SECONDS)

    async def _metadata_for(self, request: Request) -> tuple[dict[str, object], int]:
        def project(peer: str, identity: str) -> tuple[dict[str, object], int]:
            with self.factory() as db:
                # Keep the exact row in this session's identity map through the
                # fingerprint check. A public provider ID can equal its numeric PK.
                station = db.get(Station, self.station_id)
                if station is None:
                    raise ValueError('scope changed')
                device = self._checked_device(db, peer, identity)
                payload = orion_reporting.now_playing_payload(
                    db, device, str(self.station_id), private_station=station, persist_projection=False,
                )
                interval = orion_reporting.provider_interval(db, 'bmx_reporting_interval_seconds', 6, minimum=1)
                return payload, interval

        try:
            peer, identity = self._request_peer(request)
            payload, interval = await run_in_threadpool(project, peer, identity)
            self.guard()
            return payload, interval
        except Exception as exc:
            raise HTTPException(status_code=503, detail='AIRPLAY_PROVIDER_OWNER_UNAVAILABLE') from exc

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            # Uvicorn is explicitly configured with lifespan="off".
            return
        peer = canonical_peer(str((scope.get('client') or ('', 0))[0]))
        identity = self.peers.get(peer)
        headers = scope.get('headers', [])
        hosts = [value for key, value in headers if key.lower() == b'host']
        claims = [value.decode('ascii', errors='replace').strip().upper() for key, value in headers
                  if key.lower() in {b'x-basswiesn-device-id', b'x-bose-device-id', b'x-device-id'}]
        if ((scope.get('method'), scope.get('path')) not in self.paths
                or identity is None or hosts != [self.host.encode('ascii')]
                or any(value != identity for value in claims)):
            await reject(send, 'AIRPLAY_PROVIDER_SCOPE_DENIED', 403)
            return
        try:
            self.guard()
            await run_in_threadpool(self._verify_catalog, peer, identity)
            self.guard()
        except Exception:
            await reject(send, 'AIRPLAY_PROVIDER_OWNER_UNAVAILABLE', 503)
            return
        await self.ingress(self.app, scope, receive, send, device_id=identity)
