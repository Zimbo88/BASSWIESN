"""A manual, bounded observation bound to one room or exactly two stereo candidates."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from sqlalchemy.orm import Session

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.routers.lab_dependencies import (
    RoomBusy, RoomID, ZoneConsent, inspection_client as _client, lab_db, reserve_rooms, target,
)
from basswiesn.app.services.audio_lab import AudioReport, Snapshot, report, sample
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.release_scope import require_lab

router = APIRouter(prefix="/api/lab/audio", tags=["audio-lab"])


class AudioConsent(ZoneConsent):
    """Same explicit consent, redaction and distinct-room rules as the zone observer."""

    device_ids: list[RoomID] = Field(min_length=1, max_length=2)


@router.post("/observe")
async def inspect_audio_targets(body: AudioConsent, response: Response,
                                db: Session = Depends(lab_db)) -> AudioReport:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})

    def addresses() -> dict[str, str]:
        result: dict[str, str] = {}
        require_lab(db)
        for device_id in body.device_ids:
            device = target(db, device_id)
            address = canonical_peer(device.ip_address)
            if (not address or device.device_id != device_id or address in result.values()
                    or not is_safe_radio_host(address)):
                raise HTTPException(409)
            result[device_id.upper()] = address
        db.rollback()
        return result

    # Check every target before creating either transport. Hold the same
    # per-radio ownership as setup and playback, without holding a DB read.
    try:
        with immediate_policy_reads():
            selected = addresses()
            with reserve_rooms(*selected.values()):
                async with asyncio.timeout(12), device_transaction(selected):
                    if addresses() != selected:
                        raise HTTPException(409)
                    tasks: list[asyncio.Task[Snapshot]] = []
                    async with asyncio.TaskGroup() as group:
                        for identity in body.device_ids:
                            client = _client(selected[identity.upper()], identity)
                            tasks.append(group.create_task(sample(client, identity, selected, stereo=len(selected) == 2)))
                    if addresses() != selected:
                        raise HTTPException(409)
                    return report([task.result() for task in tasks], list(selected))
    except HTTPException as exc:
        raise HTTPException(exc.status_code, detail={"code": "ROOM_ACCESS_DENIED"}) from None
    except (RoomBusy, DeviceBusy, DeviceLockUnavailable):
        raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
    except TimeoutError:
        raise HTTPException(504, detail={"code": "TIMEOUT"}) from None
    except Exception:
        # Never pass XML, private addresses or exceptions from the task group through.
        raise HTTPException(502, detail={"code": "AUDIO_READ_UNCONFIRMED"}) from None
