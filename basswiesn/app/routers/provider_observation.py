"""LAB reports and a bounded user-supplied sample; no outbound requests."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from basswiesn.app.db import get_db
from basswiesn.app.services.media_mp3 import MAX_CHUNK_BYTES, MP3Error
from basswiesn.app.services.provider_observation import (
    SampleQuality,
    SpotifyObservation,
    sample_quality,
    spotify_observation,
)
from basswiesn.app.services.release_scope import require_lab

router = APIRouter(tags=["provider-observation"])
MAX_SAMPLE_BYTES = 1_048_576


@router.get("/api/lab/provider-observation")
def cached_spotify_signals(response: Response, db: Session = Depends(get_db)) -> SpotifyObservation:
    response.headers["Cache-Control"] = "no-store"
    with db.no_autoflush:
        require_lab(db)
        return spotify_observation(db, datetime.now(UTC))


async def _sample_blocks(request: Request) -> AsyncIterator[bytes]:
    remaining = MAX_SAMPLE_BYTES
    async for block in request.stream():
        remaining -= len(block)
        if remaining < 0:
            raise HTTPException(413, detail={"code": "SAMPLE_TOO_LARGE"})
        for offset in range(0, len(block), MAX_CHUNK_BYTES):
            yield block[offset : offset + MAX_CHUNK_BYTES]


@router.post(
    "/api/lab/provider-observation/sample",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "audio/mpeg": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def measure_sample(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> SampleQuality:
    response.headers["Cache-Control"] = "no-store"
    with db.no_autoflush:
        require_lab(db)
    if request.headers.get("X-BASSWIESN-Sample") != "confirm":
        raise HTTPException(400, detail={"code": "SAMPLE_CONFIRMATION_REQUIRED"})
    if (
        request.headers.get("Content-Type", "").lower() != "audio/mpeg"
        or request.headers.get("Content-Encoding", "identity").lower() != "identity"
    ):
        raise HTTPException(415, detail={"code": "RAW_MP3_REQUIRED"})
    try:
        async with asyncio.timeout(10):
            return await sample_quality(_sample_blocks(request))
    except TimeoutError:
        raise HTTPException(408, detail={"code": "SAMPLE_TIMEOUT"}) from None
    except MP3Error:
        raise HTTPException(422, detail={"code": "INVALID_MP3_SAMPLE"}) from None
