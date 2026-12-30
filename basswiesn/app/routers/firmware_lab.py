"""On-demand, read-only SoundTouch inspection. No browser-supplied URLs."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Literal
from xml.etree.ElementTree import ParseError

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from sqlalchemy.orm import Session

from basswiesn.app.adapters.radio_notifications import QuietWindow, listen_for_change as listen
from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.routers.lab_dependencies import (
    Consent, PrivateInput, RoomBusy, RoomID, ZoneConsent, inspection_client as _client, lab_db, reserve_rooms, target,
)
from basswiesn.app.services import accessory_history
from basswiesn.app.services import firmware_lab as lab
from basswiesn.app.services.audio_output import inspect_output, recent_hold
from basswiesn.app.services.firmware_accessories import inspect_bluetooth, inspect_remote
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts
from basswiesn.app.services.zone_observation import ZoneObservation, observe_zone

router = APIRouter(prefix="/api/lab/firmware", tags=["firmware-lab"])


# Register before the two-segment single-room route. One POST authorizes
# one sample, never a server background job or discovery of other members.
@router.post("/zone/observe")
async def inspect_zone(body: ZoneConsent, response: Response, db: Session = Depends(lab_db)) -> ZoneObservation:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})
    with immediate_policy_reads():
        addresses: dict[str, str] = {}
        for device_id in body.device_ids:
            try:
                device = target(db, device_id)
            except HTTPException as exc:
                raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
            address = device.ip_address
            if device.device_id != device_id or not is_safe_radio_host(address) or address in addresses.values():
                raise HTTPException(409, detail={"code": "INVALID_ROOM"})
            addresses[device_id] = address
        db.rollback()
        try:
            with reserve_rooms(*addresses.values()):
                async with asyncio.timeout(12):
                    clients = {key: _client(host, key) for key, host in addresses.items()}
                    return await observe_zone(clients, addresses=addresses)
        except RoomBusy:
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except TimeoutError:
            raise HTTPException(504, detail={"code": "TIMEOUT"}) from None
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        except Exception:
            raise HTTPException(502, detail={"code": "UNAVAILABLE"}) from None


class AccessoryCapture(PrivateInput):
    text: str = Field(min_length=1, max_length=accessory_history.MAX_BYTES)


@router.post("/accessory-history", dependencies=[Depends(lab_db)], response_model_exclude_none=True)
def inspect_accessory_history(body: AccessoryCapture, response: Response) -> accessory_history.History:
    response.headers["Cache-Control"] = "no-store"
    try:
        return accessory_history.inspect(body.text)
    except (ValueError, ParseError, LookupError):
        raise HTTPException(422, detail={"code": "INVALID_ACCESSORY_HISTORY"}) from None


@router.post("/{device_id}/{operation}")
async def inspect_radio(device_id: RoomID, operation: Literal["events", "audio", "bluetooth", "stereo", "recents", "track",
                                                              "media", "connections", "recovery", "balance",
                                                              "intelligence", "silence", "wifi",
                                                              "bluetooth-check", "remote"], body: Consent,
                        response: Response, db: Session = Depends(lab_db)) -> lab.Report:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})
    with immediate_policy_reads():
        try:
            device = target(db, device_id)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        address = device.ip_address
        if not is_safe_radio_host(address) or device.device_id != device_id:
            raise HTTPException(409, detail={"code": "INVALID_ROOM"})
        db.rollback()  # Never hold an inventory transaction during a live observation.
        try:
            with reserve_rooms(address):
                async with asyncio.timeout(12):
                    client = _client(address, device_id)
                    bind_info = lab.bound_observation if operation in {"bluetooth", "bluetooth-check", "remote", "media"} else bound_xml
                    info = bind_info(await client.get_xml("/info"), device_id, "info")
                    if operation == "wifi":
                        from basswiesn.app.services.wifi_inspection import inspect_wifi
                        return await inspect_wifi(client, device_id, info)
                    if operation == "silence":
                        return await inspect_output(client, device_id, db)
                    if operation == "intelligence":
                        from basswiesn.app.services.radio_intelligence import inspect_intelligence
                        return await inspect_intelligence(client, device_id, info)
                    if operation == "recovery":
                        report = await lab.recovery(client, device_id)
                        if blocked := recent_hold(db, device_id):
                            report.readings.append(blocked)
                        return report
                    if operation == "connections":
                        from basswiesn.app.services.firmware_audio import connections
                        return await connections(client, device_id)
                    if operation == "balance":
                        from basswiesn.app.services.firmware_audio import read_balance
                        return lab.Report(status="OBSERVED", readings=[await read_balance(client, device_id)])
                    if operation == "audio":
                        from basswiesn.app.services.firmware_audio import inspect_audio
                        return await inspect_audio(client, device_id)
                    if operation in {"bluetooth", "bluetooth-check"}:
                        from basswiesn.app.services.radio_intelligence import diagnostic_facts
                        try:
                            facts = replace(diagnostic_facts(info), device_id=device_id, ip_address=address)
                        except ValueError:
                            facts = DeviceFacts(device_id, address, "", "")
                        if operation == "bluetooth":
                            return await lab.bluetooth(client, facts)
                        return await inspect_bluetooth(client, facts)
                    if operation == "remote":
                        return await inspect_remote(client, device_id, info)
                    if operation == "stereo":
                        return await lab.stereo(client, device_id)
                    if operation == "recents":
                        from basswiesn.app.services.firmware_media import recent_selections
                        return await recent_selections(client, device_id)
                    if operation == "media":
                        from basswiesn.app.services.native_media import inspect_media
                        return await inspect_media(client, device_id)
                    if operation == "track":
                        from basswiesn.app.services.firmware_media import track
                        return await track(client, device_id)
                    return await lab.events(client, device_id, lambda: listen(address, device_id))
        except RoomBusy:
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        except QuietWindow:
            return lab.Report(status="NO_CHANGE_OBSERVED", readings=[])
        except (TimeoutError, httpx.TimeoutException):
            return lab.Report(status="TIMEOUT", readings=[])
        except ValueError as exc:
            code = "IDENTITY_MISMATCH" if str(exc) == "IDENTITY_MISMATCH" else "INVALID_RESPONSE"
            return lab.Report(status=code, readings=[])
        except Exception:
            return lab.Report(status="UNAVAILABLE", readings=[])
