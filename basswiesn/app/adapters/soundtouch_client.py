"""HTTP adapter for the local SoundTouch device API."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
import re
import time
from xml.etree import ElementTree as ET

import httpx
from fastapi import HTTPException

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.core.errors import UnsafeActionBlocked
from basswiesn.app.services.catalogs import KEY_COMMANDS
from basswiesn.app.config import get_settings
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.services.network_security import (
    pinned_http_target,
    validate_outbound_http_url,
)
from basswiesn.app.services.protected_devices import reject_protected_device_access
from basswiesn.app.services.support_export import redact_text


SECRET_RE = re.compile(
    r"(?i)(password|passphrase|token|secret|authorization|cookie|api_key|private_key|ssh_key|credential)([\"'=:\s]+)([^\s\"',}<]+)"
)


@dataclass(frozen=True, slots=True)
class ReadTiming:
    endpoint: str
    started_at: datetime
    duration_ms: int
    status_code: int
    timeout: float
    error_class: str


def _redact_text(value: str, limit: int = 240) -> str:
    text = " ".join((value or "").split())
    text = redact_text(text, anonymize_ips=False)
    text = SECRET_RE.sub(r"\1\2***REDACTED***", text)
    return text[:limit]


def _xml_root_name(value: str) -> str:
    try:
        return parse_xml(value or "").tag.rsplit("}", 1)[-1]
    except ET.ParseError:
        return ""


_RECONNECT_INTENT_PATHS = frozenset({"/key", "/select", "/setZone", "/addZoneSlave", "/removeZoneSlave"})
_KNOWN_KEYS = frozenset(item["key"] for item in KEY_COMMANDS)


def _supersedes_live_reconnect(path: str, body: str) -> bool:
    """Return whether an explicit write invalidates an armed recovery.

    A native key command is a press/release pair.  The press is the user
    intent and must cancel any older automatic recovery.  The release merely
    completes that same physical gesture.  Treating it as a second intent can
    cancel the *new* live-radio contract which the press started in the short
    interval between both requests.

    Malformed or unknown key XML remains fail-closed and invalidates recovery.
    """
    if path not in _RECONNECT_INTENT_PATHS:
        return False
    if path != "/key":
        return True
    try:
        root = parse_xml(body or "")
    except ET.ParseError:
        return True
    return not (
        root.tag == "key" and root.get("state") == "release" and not len(root)
        and (root.text or "").strip() in _KNOWN_KEYS
    )


class SoundTouchClient:
    """Access one SoundTouch device through its local HTTP/XML API.

    An externally managed ``http_client`` can be injected for tests and for a
    future application-level connection pool. When omitted, request lifecycle
    behavior remains compatible with the previous implementation.
    """

    def __init__(
        self,
        ip_address: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        radio_port: int | None = None,
        get_timeout: float = 5.0,
        post_timeout: float = 8.0,
        device_id: str = "",
        request_purpose: str = "unspecified",
        trigger: str = "",
        retry_number: int = 0,
        policy_context: dict | None = None,
    ) -> None:
        self.ip_address = ip_address
        self.base_url = f"http://{ip_address}:{radio_port or get_settings().radio_port}"
        self._http_client = http_client
        self.get_timeout = get_timeout
        self.post_timeout = post_timeout
        self.device_id = device_id
        self.request_purpose = request_purpose
        self.trigger = trigger
        self.retry_number = retry_number
        self.policy_context = policy_context or {}

    _read_timings: list[ReadTiming] | None = None

    @contextmanager
    def measure_reads(self, target: list[ReadTiming]) -> Iterator[None]:
        """Only for a private, single-poll client. Never retain bodies or exception messages."""
        previous, self._read_timings = self._read_timings, target
        try:
            yield
        finally:
            self._read_timings = previous

    def _context(self, path: str, method: str, timeout: float, body: str = "") -> dict:
        policy = self.policy_context
        return {
            "device_id": self.device_id or policy.get("device_id", ""),
            "radio_ip": self.ip_address,
            "device_class": policy.get("device_class", "unknown"),
            "request_purpose": self.request_purpose,
            "method": method,
            "endpoint": path,
            "timeout": timeout,
            "retry_number": self.retry_number,
            "trigger": self.trigger,
            "polling_profile": policy.get("polling_profile", ""),
            "safe_mode_active": policy.get("safe_mode_active", False),
            "circuit_breaker_state": policy.get("circuit_state", ""),
            "body_root": _xml_root_name(body) if body else "",
            "body_preview": _redact_text(body) if body else "",
        }

    def _request_target(self, path: str, method: str) -> tuple[str, dict[str, str], dict[str, str]]:
        url = f"{self.base_url}{path}"
        validation = validate_outbound_http_url(url)
        if not validation.ok:
            for address in validation.addresses:
                reject_protected_device_access(
                    address,
                    device_id=self.device_id,
                    action=self.request_purpose or "device access",
                    requester=self.trigger or "soundtouch_client",
                    method=method,
                    endpoint=path,
                )
            raise OSError(validation.reason)
        target = validation.addresses[0]
        reject_protected_device_access(
            target,
            device_id=self.device_id,
            action=self.request_purpose or "device access",
            requester=self.trigger or "soundtouch_client",
            method=method,
            endpoint=path,
        )
        return pinned_http_target(url, validation)

    def _log_request(
        self,
        *,
        path: str,
        method: str,
        timeout: float,
        started_at: datetime,
        duration_ms: int,
        result: str,
        status_code: int = 0,
        error: BaseException | None = None,
        body: str = "",
    ) -> None:
        if self._read_timings is not None and method == "GET" and (
            status_code or isinstance(error, httpx.TransportError)
        ):
            self._read_timings.append(ReadTiming(
                path, started_at, duration_ms, status_code, timeout, type(error).__name__ if error else "",
            ))
        payload = self._context(path, method, timeout, body)
        payload.update({
            "started_at": started_at.isoformat(),
            "duration_ms": duration_ms,
            "result": result,
            "status_code": status_code,
            "error_class": error.__class__.__name__ if error is not None else "",
            "error": _redact_text(str(error or "")),
        })
        write_masterlog("device_interaction", **payload)

    def _write_ledger(
        self,
        *,
        path: str,
        body: str,
        result: str,
        duration_ms: int,
        status_code: int = 0,
        error: BaseException | None = None,
    ) -> None:
        """Persist one append-only row without making transport success depend on DB I/O."""

        try:
            from basswiesn.app import db as app_db
            from basswiesn.app.models import Device
            from basswiesn.app.services.action_journal import record_action

            db = app_db.SessionLocal()
            try:
                device_id = str(self.device_id or "").strip().upper()
                if not device_id:
                    row = db.query(Device).filter(Device.ip_address == self.ip_address).one_or_none()
                    device_id = str(row.device_id if row is not None else "").strip().upper()
                record_action(
                    db,
                    job_id=str(self.policy_context.get("job_id") or ""),
                    device_id=device_id,
                    ip_address=self.ip_address,
                    action=f"HTTP_POST {path}",
                    trigger=self.trigger or self.request_purpose or "unknown",
                    phase=self.request_purpose or "device_write",
                    requested_state={"xml": _redact_text(body, limit=4096)},
                    result=f"{result};status={status_code}",
                    duration_ms=duration_ms,
                    error_category=error.__class__.__name__ if error is not None else "",
                    verified=False,
                )
                db.commit()
            finally:
                db.close()
        except Exception as ledger_error:
            write_masterlog(
                "write_ledger_failed",
                device_id=self.device_id,
                radio_ip=self.ip_address,
                endpoint=path,
                error_type=ledger_error.__class__.__name__,
            )

    async def get_xml(self, path: str) -> str:
        reject_protected_device_access(
            self.ip_address,
            device_id=self.device_id,
            action=self.request_purpose or "device read",
            requester=self.trigger or "soundtouch_client",
            method="GET",
            endpoint=path,
        )
        pinned_url, pinned_headers, extensions = self._request_target(path, "GET")
        started_at = datetime.now(UTC)
        started = time.monotonic()
        status_code = 0
        try:
            if self._http_client is not None:
                response = await self._http_client.get(
                    pinned_url,
                    headers=pinned_headers,
                    extensions=extensions,
                    timeout=self.get_timeout,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=self.get_timeout,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    response = await client.get(
                        pinned_url,
                        headers=pinned_headers,
                        extensions=extensions,
                    )
            status_code = response.status_code
            response.raise_for_status()
            duration_ms = int((time.monotonic() - started) * 1000)
            self._log_request(
                path=path,
                method="GET",
                timeout=self.get_timeout,
                started_at=started_at,
                duration_ms=duration_ms,
                result="ok",
                status_code=status_code,
            )
            return response.text
        except Exception as exc:
            self._log_request(
                path=path,
                method="GET",
                timeout=self.get_timeout,
                started_at=started_at,
                duration_ms=int((time.monotonic() - started) * 1000),
                result="error",
                status_code=status_code,
                error=exc,
            )
            raise

    async def post_xml(self, path: str, body: str, headers: dict[str, str] | None = None) -> str:
        reject_protected_device_access(
            self.ip_address,
            device_id=self.device_id,
            action=self.request_purpose or path,
            requester=self.trigger,
            method="POST",
            endpoint=path,
        )
        pinned_url, pinned_headers, extensions = self._request_target(path, "POST")
        if self.request_purpose != "live_radio_reconnect" and path in _RECONNECT_INTENT_PATHS:
            # An explicit command wins over a queued automatic reconnect,
            # across WebGUI/cloud processes. A key release is continuation of
            # the already-cancelling press, not a second command; cancelling on
            # release can otherwise erase the fresh contract started by press.
            # Never obstruct a user's STOP merely because diagnostic
            # persistence is temporarily unavailable.
            ownership_checked = False
            try:
                from basswiesn.app import db as app_db
                from basswiesn.app.services.live_radio_ledger import cancel, command_target
                with app_db.SessionLocal() as db:
                    target_id = command_target(db, self.device_id, self.ip_address)
                    if target_id and not self.device_id:
                        reject_protected_device_access(
                            self.ip_address, device_id=target_id, action=self.request_purpose or path,
                            requester=self.trigger, method="POST", endpoint=path,
                        )
                    ownership_checked = target_id is not None
                    if target_id is not None and _supersedes_live_reconnect(path, body):
                        cancel(db, target_id)
                        db.commit()
            except (HTTPException, UnsafeActionBlocked):
                # Identity disagreement is not a diagnostic-storage failure.
                # Do not send even a release to a different address owner.
                raise
            except Exception as exc:
                write_masterlog("live_radio_reconnect_cancel_failed", error_type=type(exc).__name__)
                if ownership_checked and path == "/key":
                    try:
                        key = parse_xml(body)
                        user_stop = key.tag == "key" and not len(key) and key.text == "STOP" and key.get("state") == "press"
                    except ET.ParseError:
                        user_stop = False
                else:
                    user_stop = False
                if not user_stop:
                    raise UnsafeActionBlocked("Radio intent could not be safely verified.") from exc
        request_headers = {"Content-Type": "application/xml"}
        # A library query can contain personal searches, folder names and an
        # account ID. Keep the auditable operation and result, not its body.
        # LAB selections may contain NAS account data or short-lived playback URLs.
        journal_body = "" if (path in {"/navigate", "/search"} or self.request_purpose in {
            "native_album", "announcement_lab", "stereo_lab", "ma_player",
        }) else body
        request_headers.update(pinned_headers)
        if headers:
            request_headers.update(headers)

        started_at = datetime.now(UTC)
        started = time.monotonic()
        status_code = 0
        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    pinned_url,
                    content=body,
                    headers=request_headers,
                    extensions=extensions,
                    timeout=self.post_timeout,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=self.post_timeout,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    response = await client.post(
                        pinned_url,
                        content=body,
                        headers=request_headers,
                        extensions=extensions,
                    )
            status_code = response.status_code
            response.raise_for_status()
            duration_ms = int((time.monotonic() - started) * 1000)
            self._log_request(
                path=path,
                method="POST",
                timeout=self.post_timeout,
                started_at=started_at,
                duration_ms=duration_ms,
                result="ok",
                status_code=status_code,
                body=journal_body,
            )
            self._write_ledger(
                path=path,
                body=journal_body,
                result="success",
                duration_ms=duration_ms,
                status_code=status_code,
            )
            return response.text
        except Exception as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            self._log_request(
                path=path,
                method="POST",
                timeout=self.post_timeout,
                started_at=started_at,
                duration_ms=duration_ms,
                result="error",
                status_code=status_code,
                error=exc,
                body=journal_body,
            )
            self._write_ledger(
                path=path,
                body=journal_body,
                result="failed",
                duration_ms=duration_ms,
                status_code=status_code,
                error=exc,
            )
            raise

    async def info(self) -> dict[str, str]:
        xml_text = await self.get_xml("/info")
        root = parse_xml(xml_text)
        return {
            "device_id": root.attrib.get("deviceID", ""),
            "ip_address": self.ip_address,
            "name": root.findtext("name", ""),
            "model": root.findtext("type", ""),
            "marge_url": root.findtext("margeURL", ""),
            "raw": xml_text,
        }
