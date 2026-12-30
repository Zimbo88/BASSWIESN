"""LAB projections from identified readbacks and the existing interaction ledger."""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import sqrt
import re
from statistics import median
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from xml.etree.ElementTree import Element

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from basswiesn.app.models import ArtworkCacheEntry, Device, DeviceInteraction, DiagnosticEvent, Station
from basswiesn.app.services.firmware_lab import player_selection, radio_item_name
from basswiesn.app.services.remote_playback import transport
from basswiesn.app.services.room_transfer_preview import station_location_matches


def _text(root: Element, path: str) -> str | None:
    nodes = root.findall(path)
    if len(nodes) != 1 or len(nodes[0]):
        return None
    value = " ".join((nodes[0].text or "").split())
    return value if 0 < len(value) <= 256 and value.isprintable() else None


def _number(raw: str | None, maximum: int) -> int | None:
    if raw and re.fullmatch(r"[0-9]{1,9}", raw) and int(raw) <= maximum:
        return int(raw)
    return None


def safe_origin(url: str) -> str | None:
    # Query strings, paths and fragments may carry private playback credentials.
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
            return None
        if not re.fullmatch(r"[a-zA-Z0-9.\[\]:_-]+", parsed.netloc) or len(parsed.netloc) > 250:
            return None
        return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
    except ValueError:
        return None


def _cached_art(db: Session, value: str | None) -> str | None:
    if not value:
        return None
    match = re.fullmatch(r"/api/artwork-cache/([0-9a-f]{64})", value)
    clause = (ArtworkCacheEntry.cache_key == match[1] if match else
              ArtworkCacheEntry.source_url_hash == sha256(value.encode()).hexdigest())
    row = db.query(ArtworkCacheEntry).filter(
        clause, ArtworkCacheEntry.expires_at > datetime.now(UTC),
        ArtworkCacheEntry.cached_path.isnot(None), ArtworkCacheEntry.cached_path != "",
        ArtworkCacheEntry.failure_status.is_(None),
    ).order_by(ArtworkCacheEntry.updated_at.desc(), ArtworkCacheEntry.id.desc()).first()
    if row and re.fullmatch(r"[a-f0-9]{64}", row.cache_key):
        return f"/api/artwork-cache/{row.cache_key}"
    return None


def playback(db: Session, identity: str, xml: str, observed_at: int) -> dict[str, Any]:
    selection, root = player_selection(xml, identity)
    station = _text(root, "stationName") or radio_item_name(root)
    title = _text(root, "track") or _text(root, "title")
    artist = _text(root, "artist")
    if title and station and title.casefold() == station.casefold() and not artist:
        title = None
    # A standby/error envelope can still carry fields from the previous stream.
    # They are not measurements of the current selection.
    status = "INVALID_SOURCE" if selection.source == "INVALID_SOURCE" else selection.play_status
    inactive = selection.source == "STANDBY" or status not in {
        "PLAY_STATE", "PAUSE_STATE", "BUFFERING_STATE", "STOP_STATE",
    }
    playing = not inactive and status == "PLAY_STATE"
    seconds = root.findall("time")
    elapsed = _number(_text(root, "time"), 8640000)
    total = _number(seconds[0].get("total"), 8640000) if len(seconds) == 1 else None
    matches = []
    if not inactive and station and selection.source == "LOCAL_INTERNET_RADIO" and selection.location:
        rows = db.query(Station).filter_by(name=station, provider=selection.source, internal=False,
                                           purpose="", lab_only=False).limit(3).all()
        matches = [r for r in rows if station_location_matches(selection.location, r)] if len(rows) < 3 else []
    saved = matches[0] if len(matches) == 1 else None
    # Some sources keep reporting the previous song throughout an ad break.
    advertisement = not inactive and transport(root).get("isAdvertisement") is True
    if inactive:
        station = None
    if inactive or advertisement:
        title = artist = elapsed = total = None
    elif total and elapsed is not None and elapsed > total:
        elapsed = total = None
    return {
        "observed_at": observed_at, "source": selection.source, "playing": playing,
        "is_advertisement": True if advertisement else None,
        "status": status, "station": station, "title": title, "artist": artist,
        "album": _text(root, "album") if title else None,
        "art": _cached_art(db, _text(root, "art") or _text(root, "imageUrl")) if title else None,
        "elapsed_seconds": elapsed, "total_seconds": total or None,
        "codec": None if inactive else _text(root, "codec") or _text(root, "streamCodec"),
        "sample_rate_hz": None if inactive else _number(_text(root, "sampleRateHz"), 768000) or None,
        "bitrate_kbps": None if inactive else _number(_text(root, "bitrateKbps"), 100000) or None,
        "catalog_codec": saved.stream_codec or None if saved else None,
        "origin": safe_origin(saved.stream_url) if saved else None,
    }


def status_display(db: Session, device: Device, result: dict[str, Any],
                   history: dict[str, Any]) -> dict[str, Any]:
    # A successful /info does not prove that the radio can reach the server.
    # Only use a timestamped, attributed inbound report for that direction.
    report = db.query(DiagnosticEvent.occurred_at).filter(
        DiagnosticEvent.device_id == device.device_id, DiagnosticEvent.domain == "REPORTING",
        DiagnosticEvent.code == "REPORT_OK", DiagnosticEvent.occurred_at <= datetime.now(UTC),
    ).order_by(DiagnosticEvent.occurred_at.desc()).first()
    wifi = result.get("wifi") or {}
    return {
        "version": 1, "observed_at": result["observed_at"],
        "wifi": wifi.get("wireless_signal_label") if wifi.get("wireless_interface_running") is True else None,
        "role": result["group"], "source": result["source"],
        "last_inbound_report": int(report[0].replace(tzinfo=UTC).timestamp()) if report else None,
        "previous_faults": history.get("fault_codes", []), "faults_observed_at": history.get("faults_observed_at"),
        "uptime_seconds": history.get("uptime_seconds"), "uptime_observed_at": history.get("uptime_observed_at"),
    }


def patterns(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Flag observed runs, never interpolate a network outage across idle periods."""
    streak = worst = 0
    last = -1
    missing_at = None
    gap_start = None
    recoveries = 0
    for row in history:
        if row["ok"] or row["status"] is not None:
            if streak >= 3 and row["at"] - last <= 180:
                recoveries += 1
            streak = 0
        else:
            if row["at"] - last > 180:
                streak = 0
            if not streak:
                gap_start = row["at"]
            streak += 1
            if streak >= 3:
                missing_at = gap_start
            worst = max(worst, streak)
        last = row["at"]
    return {"longest_no_http_run": worst, "last_burst_start": missing_at,
            "http_returns_after_burst": recoveries, "tail_without_http": streak}


def _recent(device: Device, now: datetime, hours: int) -> Select[tuple[datetime, int, str, int, str]]:
    cutoff = now - timedelta(hours=hours)
    return select(DeviceInteraction.started_at, DeviceInteraction.status_code, DeviceInteraction.result,
                  DeviceInteraction.duration_ms, DeviceInteraction.endpoint).where(
        DeviceInteraction.device_id == device.device_id, DeviceInteraction.started_at >= cutoff,
        DeviceInteraction.started_at <= now, DeviceInteraction.ended_at <= now,
        DeviceInteraction.skipped.is_(False), DeviceInteraction.cache_hit.is_(False),
        # A successful TELNET reboot also has status 0, not a missing HTTP response.
        DeviceInteraction.method.in_(("GET", "POST")),
        DeviceInteraction.result.in_(("ok", "error")),
    ).order_by(DeviceInteraction.started_at.desc(), DeviceInteraction.id.desc())


def network_summary(db: Session, device: Device, now: datetime, hours: int, *,
                    around: int | None = None) -> dict[str, Any]:
    """Room comparison: aggregate the same recent window, never send its private details."""
    recent = _recent(device, now, hours)
    clipped = False
    if around is not None:
        # Match the timeline's whole UTC seconds, including both boundary
        # seconds. Filter before capping so busy rooms can show older events.
        start = datetime.fromtimestamp(around - 90, UTC)
        stop = datetime.fromtimestamp(around + 91, UTC)
        clipped = start < now - timedelta(hours=hours) or stop > now
        recent = recent.where(DeviceInteraction.started_at >= start, DeviceInteraction.started_at < stop)
    window = recent.limit(2000).subquery()
    row = window.c
    success = (row.result == "ok") & row.status_code.between(200, 299)
    timed = success & (row.duration_ms >= 0)
    count, failures, avg, latest, more, replies = db.execute(select(
        func.count(), func.sum(case((success, 0), else_=1)),
        func.avg(case((timed, row.duration_ms))), func.max(row.started_at),
        recent.offset(2000).limit(1).exists(), func.count(case((row.status_code > 0, 1))),
    ).select_from(window)).one()
    result: dict[str, Any] = {"device_id": device.device_id, "hours": hours, "source": "DEVICE_INTERACTIONS",
            "radio_contacted": False, "sample_count": count, "limited": more, "failures": failures or 0,
            "mean_ms": round(avg, 1) if avg is not None else None,
            "latest_at": int(latest.replace(tzinfo=UTC).timestamp()) if latest else None}
    if around is not None:
        result.update(around=around, replies=replies, partial=clipped or more)
    return result


def network(db: Session, device: Device, now: datetime, hours: int) -> dict[str, Any]:
    """Only completed transport transactions count. HTTP errors are not IP packet loss."""
    rows = db.execute(_recent(device, now, hours).limit(2001)).all()
    history = []
    errors: Counter[str] = Counter()
    samples = []
    playback_samples = []
    for row in reversed(rows[:2000]):
        ok = row.result == "ok" and 200 <= row.status_code < 300
        ms = row.duration_ms if row.duration_ms >= 0 else None
        if ok and ms is not None:
            samples.append(ms)
            if row.endpoint == "/now_playing":
                playback_samples.append(ms)
        if not ok:
            errors["HTTP" if row.status_code > 0 else "TRANSPORT"] += 1
        history.append({"at": int(row.started_at.replace(tzinfo=UTC).timestamp()),
                        "ok": ok, "ms": ms, "status": row.status_code or None})
    avg = sum(samples) / len(samples) if samples else None
    variation = (sqrt(sum((v - avg)**2 for v in samples) / len(samples))
                 if avg is not None and len(samples) >= 2 else None)
    findings = patterns(history)
    if len(playback_samples) >= 15:
        recent = median(playback_samples[-5:])
        reference = median(playback_samples[-55:-5])
        findings.update({"player_recent_ms": recent, "player_previous_ms": reference,
                         "player_slowdown": recent >= max(reference * 3, 250)})
    return {"name": device.name, "device_id": device.device_id, "ip": device.ip_address,
            "patterns": findings,
            "model": device.model, "firmware": device.firmware, "hours": hours,
            "sample_count": len(history), "limited": len(rows) > 2000, "failures": errors.total(),
            "errors": dict(errors), "mean_ms": round(avg, 1) if avg is not None else None,
            "variation_ms": round(variation, 1) if variation is not None else None,
            "last_seen": int(device.last_seen.replace(tzinfo=UTC).timestamp()) if device.last_seen else None,
            "timeline": history, "radio_contacted": False, "source": "DEVICE_INTERACTIONS"}
