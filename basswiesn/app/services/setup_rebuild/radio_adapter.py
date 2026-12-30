"""Real, allowlisted radio adapter for the setup-rebuild coordinator.

The adapter is intentionally narrow: it accepts only database-backed,
profile-verified devices, a fixed set of SoundTouch HTTP/XML paths, fixed
CLI-17000 operations, and fixed expert-only SSH operation IDs. It never
accepts a shell command from the browser as an execution primitive.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
from html import escape as html_escape
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree as ET

from defusedxml import ElementTree as SafeET  # type: ignore[import-untyped]

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.direct_selection import Selection, _volume as _verified_volume
from basswiesn.app.services.network_safety import assert_transport_allowed
from basswiesn.app.services.network_security import validate_outbound_host
from basswiesn.app.services.playback_safety_gate import capture_provider_hold, retire_provider_hold
from basswiesn.app.services.preset_observation import validated_preset_count
from basswiesn.app.services.zone_changes import Zone
from basswiesn.app.services.setup_rebuild.audio_station import setup_selection
from basswiesn.app.services.setup_rebuild.backup import (
    baseline_root,
    write_artifact,
    write_json_artifact,
)
from basswiesn.app.services.setup_rebuild.http_baseline import BaselineTarget, capture_http_baseline
from basswiesn.app.services.setup_rebuild.reconnect import wait_for_control, wait_for_identity
from basswiesn.app.services.setup_rebuild.cli17000 import (
    CliResult,
    CliWriteOutcomeUnknown,
    apply_route,
    apply_route_values,
    route_commands_from_values,
    extract_route_values,
    read_current_config,
    reboot as cli_reboot,
    route_diff,
)
from basswiesn.app.services.setup_rebuild.profiles import DeviceFacts, SshProfile, detect_profile
from basswiesn.app.services.setup_rebuild.profiles.verification import parse_ssh_state
from basswiesn.app.services.setup_rebuild.server_target import ServerTarget
from basswiesn.app.services.setup_rebuild.ssh_runner import (
    SshConfig,
    probe_ssh_port,
    run_internal_operation,
)
from basswiesn.app.services.setup_rebuild.states import SshStatus
from basswiesn.app.services.setup_rebuild.audio_safety import (
    clear_audio_safety,
    load_audio_safety,
    lock_audio_safety,
)
from basswiesn.app.services.action_journal import record_transport_attempt


_REDACTION_RE = re.compile(
    r"(?is)(password|passwd|secret|token|authorization|private[_ -]?key)"
    r"(\s*[=:]\s*|\s*>\s*)([^<\s,;\"']+)"
)


def _local_account_id(device_id: str) -> str:
    normalized = str(device_id or "").strip().upper()
    digest = hashlib.sha256(normalized.encode("ascii", errors="ignore")).digest()
    return str(1_000_000 + int.from_bytes(digest[:4], "big") % 9_000_000)


def _read_or_create_marge_auth_token() -> str:
    """Load an explicit secret or create a private per-install token.

    A normal user must not need to discover and configure a hidden environment
    variable.  The generated token is an implementation detail stored with
    restrictive permissions below the configured data directory.
    """

    path = str(getattr(get_settings(), "marge_auth_token_file", "") or "").strip()
    if not path:
        path = str(get_settings().data_dir / "setup-rebuild" / "marge-auth-token")
    from basswiesn.app.core.private_secret import load_or_create
    return load_or_create(Path(path))


def _redact(value: str) -> str:
    return _REDACTION_RE.sub(r"\1\2***REDACTED***", str(value or ""))


def _json(value: str) -> dict[str, Any]:
    try:
        result = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return result if isinstance(result, dict) else {}


def _xml_root(value: str) -> ET.Element:
    return ET.fromstring(value or "")


class _AudioGuardFailure(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(f"VOLUME_SAFETY_LOCK: {reason}")


def _volume_state(value: str, device_id: str = "", *, require_one: bool = False) -> tuple[int, bool]:
    # A target can still be in flight. It may prevent release, but must
    # never substitute for the actual hardware observation.
    actual, muted = _verified_volume(value, device_id, require_settled=True)
    if require_one and actual != 1:
        raise _AudioGuardFailure(f"Lautstärke 1 nicht stabil bestätigt (Istwert {actual}).")
    return actual, muted


async def _audio_level(client: SoundTouchClient, *, require_one: bool = False) -> tuple[int, bool]:
    try:
        return _volume_state(await client.get_xml("/volume"), client.device_id, require_one=require_one)
    except _AudioGuardFailure:
        raise
    except Exception as exc:
        raise _AudioGuardFailure("Lautstärke oder Stummschaltung nicht eindeutig bestätigt.") from exc


async def _standalone(client: SoundTouchClient) -> None:
    zone = Zone.parse(await client.get_xml("/getZone"), device_id=client.device_id)
    if not zone.standalone(client.device_id):
        raise RuntimeError("Audio-Sicherheitsprüfung erfordert ein einzelnes Radio ohne Gruppe.")


async def _standby(client: SoundTouchClient, *, attempts: int = 1) -> None:
    for attempt in range(attempts):
        selection = Selection.read(await client.get_xml("/now_playing"), client.device_id)
        if selection.source == "STANDBY" and selection.play_status == "STOP_STATE":
            return
        if attempt + 1 < attempts:
            await asyncio.sleep(0.1)
    raise RuntimeError("Audio-Sicherheitsprüfung fehlgeschlagen: Standby nicht bestätigt.")


def _firmware(root: ET.Element) -> str:
    return root.findtext(".//softwareVersion", "").strip()


def _device_expected(row: Any) -> tuple[str, dict[str, str]]:
    ip_address = str(getattr(row, "ip_address", "")).strip()
    device_id = str(getattr(row, "device_id", "")).strip().upper()
    expected = {
        "device_id": device_id,
        "name": str(getattr(row, "name", "") or device_id),
        "model": str(getattr(row, "expected_model", "") or ""),
    }
    if not ip_address or not device_id or not expected["model"]:
        raise RuntimeError("Der gespeicherte Radio-Datensatz ist unvollständig.")
    target = assert_transport_allowed(
        ip_address,
        device_id=device_id,
        transport="setup-rebuild",
        approved_only=False,
    )
    return target, expected


def _baseline_for(row: Any, timestamp: str) -> Path:
    ip_address, expected = _device_expected(row)
    del ip_address
    return baseline_root(timestamp, expected["device_id"])


class RadioSetupAdapter:
    """Perform one sequential setup run against validated local radios."""

    def __init__(self, *, ssh_config: SshConfig | None = None, reboot_timeout: int = 180,
                 presentation_by_device: dict[str, list[str]] | None = None):
        self.ssh_config = ssh_config or SshConfig.from_settings()
        # Independent explicit operations must not overwrite each other's
        # baselines merely because two adapters were created in one second.
        self.timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex
        self.reboot_timeout = max(30, int(reboot_timeout))
        from .presentation import SetupPresentation
        self.presentation = SetupPresentation(self, presentation_by_device)

    async def presentation_preflight(self, row: Any) -> dict[str, Any]:
        from basswiesn.app.services.zone_changes import Zone
        from .presentation_preferences import clock, language
        client = self._client(row)
        if not Zone.parse(await client.get_xml("/getZone"), device_id=row.device_id).standalone(row.device_id):
            raise RuntimeError("PRESENTATION_STANDALONE_RADIO_REQUIRED")
        clock(await client.get_xml("/clockDisplay"))
        language(await client.get_xml("/language"))
        return await self.presentation.preflight(row)

    async def presentation_prepare(self, row: Any) -> dict[str, Any]:
        return await self.presentation.prepare(row)

    async def restore_prepare(self, row: Any) -> dict[str, Any]:
        from .presentation_restore import PresentationRestore
        return await PresentationRestore(self.presentation).prepare(row)

    async def restore_activate(self, row: Any) -> dict[str, Any]:
        from .presentation_restore import PresentationRestore
        await self._presentation_standby(row)
        return await PresentationRestore(self.presentation).activate(row)

    async def restore_verify(self, row: Any) -> dict[str, Any]:
        from .presentation_restore import PresentationRestore
        return await PresentationRestore(self.presentation).verify(row)

    async def _presentation_standby(self, row: Any) -> None:
        from basswiesn.app.services.zone_changes import Zone
        await self.identify(row)
        client = self._client(row)
        if not Zone.parse(await client.get_xml("/getZone"), device_id=row.device_id).standalone(row.device_id):
            raise RuntimeError("PRESENTATION_STANDALONE_RADIO_REQUIRED")
        if SafeET.fromstring(await client.get_xml("/now_playing")).get("source") == "STANDBY":
            return
        await self._stop_and_standby(client)
        if SafeET.fromstring(await client.get_xml("/now_playing")).get("source") != "STANDBY":
            raise RuntimeError("PRESENTATION_STANDBY_READBACK_REQUIRED")

    async def presentation_activate(self, row: Any) -> dict[str, Any]:
        self.presentation.validate_backup(row)
        await self._presentation_standby(row)
        return await self.presentation.activate(row)

    async def presentation_verify(self, row: Any) -> dict[str, Any]:
        return await self.presentation.verify(row)

    async def configure_presentation(self, row: Any) -> dict[str, Any]:
        from .presentation_preferences import configure
        receipt = await configure(self.presentation, row, patched="display" in self.presentation.selection(row))
        return {**receipt, "presentation_preferences_verified": True}

    async def configure_defaults(self, row: Any) -> dict[str, Any]:
        from .presentation_preferences import configure
        receipt = await configure(self.presentation, row, patched=False)
        return {**receipt, "radio_defaults_verified": True, "firmware_files_changed": False}

    def _client(self, row: Any) -> SoundTouchClient:
        ip_address, expected = _device_expected(row)
        return SoundTouchClient(
            ip_address,
            device_id=expected["device_id"],
            request_purpose="setup_rebuild",
            trigger="setup_rebuild_coordinator",
        )

    async def identify(self, row: Any) -> dict[str, Any]:
        client = self._client(row)
        _, expected = _device_expected(row)
        raw = await client.get_xml("/info")
        root = _xml_root(raw)
        actual_id = root.attrib.get("deviceID", "").strip().upper()
        model = root.findtext("type", "").strip()
        firmware = _firmware(root)
        variant = root.findtext("variant", "").strip()
        platform = root.findtext("moduleType", "").strip()
        observed_product_id = next(
            (
                str(root.findtext(tag, "") or "").strip()
                for tag in ("productID", "productId", "product_id", "productCode")
                if str(root.findtext(tag, "") or "").strip()
            ),
            "",
        )
        network_ip = ""
        for node in root.findall("networkInfo"):
            if node.findtext("ipAddress", "").strip():
                network_ip = node.findtext("ipAddress", "").strip()
                break
        if actual_id != expected["device_id"]:
            raise RuntimeError("radio identity changed during setup")
        if expected["model"].lower() not in model.lower():
            raise RuntimeError("radio model does not match the approved profile")
        match = detect_profile(
            DeviceFacts(
                expected["device_id"],
                str(getattr(row, "ip_address", "")),
                model,
                firmware,
                product_id=observed_product_id,
                variant=variant,
                platform=platform,
            )
        )
        if match.profile is None:
            raise RuntimeError(f"Critical writes are blocked: {match.reason}")
        return {
            "verified": True,
            "device_id": actual_id,
            "model": model,
            "firmware": firmware,
            "firmware_build": firmware.split()[0],
            "product_id": match.product_id,
            "product_id_provenance": "RADIO_INFO" if observed_product_id else "PROFILE_DERIVED",
            "variant": variant,
            "platform": platform,
            "write_profile": match.profile.key,
            "network_ip": network_ip,
            "name": root.findtext("name", "").strip(),
        }

    async def backup(self, row: Any) -> dict[str, Any]:
        client = self._client(row)
        ip_address, expected = _device_expected(row)
        target = BaselineTarget.from_evidence(
            str(getattr(row, "job_id", "") or ""), expected["device_id"], ip_address,
            expected["model"], _json(getattr(row, "evidence_json", "{}")),
        )
        return await capture_http_baseline(client, target, _baseline_for(row, self.timestamp), _redact)

    def _facts(self, row: Any) -> DeviceFacts:
        evidence = _json(getattr(row, "evidence_json", "{}"))
        return DeviceFacts(
            device_id=str(row.device_id),
            ip_address=str(row.ip_address),
            model=str(evidence.get("model") or row.expected_model),
            firmware=str(evidence.get("firmware") or ""),
            product_id=str(evidence.get("product_id") or ""),
            variant=str(evidence.get("variant") or ""),
            platform=str(evidence.get("platform") or ""),
        )

    async def ssh_status(self, row: Any) -> dict[str, Any]:
        ip_address, expected = _device_expected(row)
        facts = self._facts(row)
        match = detect_profile(facts)
        if match.profile is None:
            return {
                "ssh_status": SshStatus.SSH_SERVICE_FAILED.value,
                "already_active": False,
                "persistent": False,
                "profile_key": "",
                "reason": match.reason,
            }
        port_open = await probe_ssh_port(
            ip_address,
            device_id=expected["device_id"],
            port=match.profile.port,
            timeout=self.ssh_config.timeout_seconds,
            approved_only=False,
        )
        if not port_open:
            return {
                "ssh_status": SshStatus.SSH_DISABLED.value,
                "already_active": False,
                "persistent": False,
                "profile_key": match.profile.key,
                "reason": "SSH port is closed",
            }
        result = await run_internal_operation(
            ip_address,
            expected["device_id"],
            match.profile.status_operation,
            config=self.ssh_config,
            approved_only=False,
        )
        verified = parse_ssh_state(
            facts,
            port_reachable=True,
            operation_ok=result.status == SshStatus.SSH_REACHABLE.value,
            output=result.output,
        )
        return {
            "ssh_status": verified.status.value,
            "already_active": result.status == SshStatus.SSH_REACHABLE.value,
            "persistent": verified.persistence_detected,
            "profile_key": match.profile.key,
            "daemon_detected": verified.daemon_detected,
            "read_only_command_ok": verified.read_only_command_ok,
            "reason": verified.reason,
        }

    def _profile_for_row(self, row: Any) -> SshProfile:
        match = detect_profile(self._facts(row))
        if match.profile is None:
            raise RuntimeError(match.reason)
        return match.profile

    async def activate_ssh(self, row: Any) -> dict[str, Any]:
        ip_address, expected = _device_expected(row)
        profile = self._profile_for_row(row)
        result = await run_internal_operation(
            ip_address,
            expected["device_id"],
            profile.temporary_operation,
            config=self.ssh_config,
            approved_only=False,
        )
        if result.status != SshStatus.SSH_REACHABLE.value:
            raise RuntimeError("profile-fixed temporary SSH activation failed")
        return {"ssh_status": SshStatus.SSH_TEMPORARILY_ENABLED.value, "profile_key": profile.key}

    async def persist_ssh(self, row: Any) -> dict[str, Any]:
        ip_address, expected = _device_expected(row)
        profile = self._profile_for_row(row)
        evidence = _json(getattr(row, "evidence_json", "{}"))
        if evidence.get("persistent") or evidence.get("ssh_status") == SshStatus.SSH_PERSISTENTLY_ENABLED.value:
            return {
                "ssh_status": SshStatus.SSH_PERSISTENTLY_ENABLED.value,
                "profile_key": profile.key,
                "changed": False,
            }
        result = await run_internal_operation(
            ip_address,
            expected["device_id"],
            profile.persistent_operation,
            config=self.ssh_config,
            approved_only=False,
        )
        if result.status != SshStatus.SSH_REACHABLE.value:
            raise RuntimeError("profile-fixed persistent SSH activation failed")
        return {
            "ssh_status": SshStatus.SSH_PERSISTENTLY_ENABLED.value,
            "profile_key": profile.key,
            "changed": True,
        }

    async def _wait_for_identity(self, row: Any) -> dict[str, Any]:
        return await wait_for_identity(lambda: self.identify(row), timeout=self.reboot_timeout, require_reboot=False)

    async def _wait_for_reboot_identity(self, row: Any) -> dict[str, Any]:
        return await wait_for_identity(lambda: self.identify(row), timeout=self.reboot_timeout, require_reboot=True)

    async def _wait_for_setup_control_readiness(self, row: Any) -> dict[str, Any]:
        _, expected = _device_expected(row)
        return await wait_for_control(
            lambda: self.identify(row), self._client(row), device_id=expected["device_id"], timeout=self.reboot_timeout,
        )

    async def reboot_verify_ssh(self, row: Any) -> dict[str, Any]:
        ip_address, expected = _device_expected(row)
        profile = self._profile_for_row(row)
        result = await run_internal_operation(
            ip_address,
            expected["device_id"],
            profile.reboot_operation,
            config=self.ssh_config,
            approved_only=False,
        )
        if result.status not in {SshStatus.SSH_REACHABLE.value, SshStatus.SSH_SERVICE_FAILED.value}:
            raise RuntimeError("controlled reboot operation was not dispatched")
        await self._wait_for_reboot_identity(row)
        port_open = await probe_ssh_port(
            ip_address,
            device_id=expected["device_id"],
            port=profile.port,
            timeout=self.ssh_config.timeout_seconds,
            approved_only=False,
        )
        ssh = await run_internal_operation(
            ip_address,
            expected["device_id"],
            profile.status_operation,
            config=self.ssh_config,
            approved_only=False,
        )
        if not port_open or ssh.status != SshStatus.SSH_REACHABLE.value:
            raise RuntimeError("SSH did not verify after reboot")
        parsed = parse_ssh_state(
            self._facts(row),
            port_reachable=True,
            operation_ok=True,
            output=ssh.output,
            after_reboot=True,
        )
        if parsed.status != SshStatus.SSH_VERIFIED_AFTER_REBOOT:
            raise RuntimeError("SSH daemon did not verify after reboot")
        return {
            "ssh_status": parsed.status.value,
            "verified": True,
            "persistent": parsed.persistence_detected,
            "profile_key": profile.key,
        }

    async def _read_current_route_with_retry(self, row: Any) -> Any:
        """Wait for CLI-17000 separately; HTTP and SSH return at different times."""

        ip_address, expected = _device_expected(row)
        deadline = asyncio.get_running_loop().time() + min(90, self.reboot_timeout)
        last_error: BaseException | None = None
        while asyncio.get_running_loop().time() < deadline:
            try:
                return await read_current_config(ip_address, expected["device_id"])
            except (OSError, TimeoutError, asyncio.TimeoutError) as exc:
                last_error = exc
                await asyncio.sleep(2)
        if last_error is not None:
            raise last_error
        raise RuntimeError("CLI-17000 did not return after reboot")

    async def backup_routing(self, row: Any) -> dict[str, Any]:
        ip_address, expected = _device_expected(row)
        root = _baseline_for(row, self.timestamp)
        result = await self._read_current_route_with_retry(row)
        values = extract_route_values(result.output)
        if len(values) != 4:
            raise RuntimeError("routing readback is incomplete; no route write is permitted")
        route_commands_from_values(values)  # Reject a snapshot we cannot safely restore.
        raw_artifact = write_artifact(root, "route-before.txt", _redact(result.output))
        values_artifact = write_json_artifact(root, "route-before.json", values)
        return {
            "routing_backup": True,
            "routing_values": values,
            "sha256": {
                "route-before.txt": raw_artifact.sha256,
                "route-before.json": values_artifact.sha256,
            },
        }

    async def _server_ports(self, target: ServerTarget) -> None:
        for port in (target.web_port, target.cloud_port, target.debug_port):
            validation = validate_outbound_host(target.host, port=port)
            if not validation.ok:
                raise RuntimeError(f"BASSWIESN server target blocked: {validation.reason}")
            try:
                _reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(validation.addresses[0], port), timeout=3
                )
            except (OSError, TimeoutError, asyncio.TimeoutError) as exc:
                raise RuntimeError(f"BASSWIESN server port {port} is unreachable") from exc
            writer.close()
            await writer.wait_closed()

    async def _apply_route_with_retry(self, row: Any, target: ServerTarget) -> CliResult:
        """Wait read-only for CLI readiness, then submit one route batch.

        The method name is retained for compatibility with existing setup
        adapters.  Only the read-only readiness/readback operations retry.
        Once any route command may have reached the socket, the write batch is
        never replayed automatically.
        """

        ip_address, expected = _device_expected(row)
        await self._read_current_route_with_retry(row)
        try:
            return await apply_route(ip_address, expected["device_id"], target)
        except CliWriteOutcomeUnknown as exc:
            # A timeout after writer.write()/drain() is not evidence that the
            # write failed.  Reconcile with the actual radio state instead of
            # repeating a potentially partially applied persistent batch.
            try:
                readback = await self._read_current_route_with_retry(row)
            except (OSError, TimeoutError, asyncio.TimeoutError) as readback_error:
                raise RuntimeError(
                    "CLI_ROUTE_WRITE_OUTCOME_UNKNOWN: readback unavailable; "
                    "the route batch was not replayed"
                ) from readback_error
            differences = route_diff(extract_route_values(readback.output), target)
            if not any(bool(item["changed"]) for item in differences):
                return CliResult("apply_route_reconciled", (), readback.output)
            raise RuntimeError(
                "CLI_ROUTE_WRITE_OUTCOME_UNKNOWN: readback does not match the target; "
                "the route batch was not replayed and reconciliation is required"
            ) from exc

    async def _verify_route_target(self, row: Any, target: ServerTarget) -> Any:
        """Require authoritative CLI readback after a route operation."""

        readback = await self._read_current_route_with_retry(row)
        differences = route_diff(extract_route_values(readback.output), target)
        if any(bool(item["changed"]) for item in differences):
            raise RuntimeError("BASSWIESN route readback does not match the target")
        return readback

    async def route(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        await self._server_ports(target)
        ip_address, expected = _device_expected(row)
        result = await self._apply_route_with_retry(row, target)
        readback = await self._verify_route_target(row, target)
        root = _baseline_for(row, self.timestamp)
        artifact = write_artifact(root, "route-after.txt", _redact(readback.output))
        return {
            "routing_status": "active",
            "target": target.to_public_dict(),
            "route_verified": True,
            "route_sha256": artifact.sha256,
            "commands_accepted": len(result.responses),
        }

    async def verify_route(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        await self._verify_route_target(row, target)
        return {"routing_verified_after_reboot": True}

    async def reboot(self, row: Any) -> dict[str, Any]:
        ip_address, expected = _device_expected(row)
        result = await cli_reboot(ip_address, expected["device_id"])
        del result
        return {"reboot_requested": True}

    async def reconnect(self, row: Any) -> dict[str, Any]:
        await self._wait_for_reboot_identity(row)
        readiness = await self._wait_for_setup_control_readiness(row)
        return {
            "reachable": True,
            "ssh_status": "NOT_REQUIRED",
            **readiness,
        }

    async def pair_account(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        """Pair the approved radio with its deterministic local BASSWIESN account.

        SoundTouch firmware keeps the Marge source catalogue empty until the
        local account callback has completed.  Routing alone is therefore not
        sufficient for an existing radio.  The account ID is device-scoped,
        contains no credential, and is never accepted from the browser.
        """

        ip_address, expected = _device_expected(row)
        client = self._client(row)
        before = await client.get_xml("/info")
        root = _xml_root(before)
        current = root.findtext("margeAccountUUID", "").strip()
        # Preserve an existing valid association. A factory-fresh radio with
        # no association receives a deterministic, installation-independent
        # local ID; no personal radio mapping is compiled into the product.
        account_id = current if current.isdecimal() else _local_account_id(expected["device_id"])
        artifact_root = _baseline_for(row, self.timestamp)
        before_artifact = write_artifact(artifact_root, "marge-account-before-info.xml", _redact(before))
        if current == account_id:
            # Account identity and server routing are separate contracts. In
            # particular, SM2 can retain the local account while restoring a
            # Bose Marge URL during reboot. Always reapply and read back the
            # validated route before accepting this idempotent account case.
            await self._apply_route_with_retry(row, target)
            await self._verify_route_target(row, target)
            return {
                "account_paired": True,
                "account_changed": False,
                "account_id": account_id,
                "account_backup_sha256": before_artifact.sha256,
                "routing_restored_after_pairing": True,
            }
        cloud_url = target.urls["cloud"]
        auth_token = _read_or_create_marge_auth_token()
        body = (
            f"<PairDeviceWithAccount><accountId>{account_id}</accountId>"
            f"<userAuthToken>{html_escape(auth_token)}</userAuthToken>"
            f"<boseServer>{cloud_url}</boseServer><updateServer>{cloud_url}</updateServer>"
            "<accountEmail>local@basswiesn.invalid</accountEmail></PairDeviceWithAccount>"
        )
        await client.post_xml("/setMargeAccount", body)
        # Account pairing can restart network-facing services (and on SM2 can
        # make both HTTP and CLI unavailable for more than a minute). Require
        # a fresh identity readback before restoring the validated route; the
        # generic CLI retry alone is not an authoritative reconnect signal.
        await self._wait_for_identity(row)
        # FW 27 copies updateServer into the runtime Marge URL. Restore every
        # validated route field after pairing before accepting the result.
        await self._apply_route_with_retry(row, target)
        await self._verify_route_target(row, target)
        last_info = ""
        for _ in range(20):
            await asyncio.sleep(0.5)
            last_info = await client.get_xml("/info")
            if _xml_root(last_info).findtext("margeAccountUUID", "").strip() == account_id:
                after_artifact = write_artifact(artifact_root, "marge-account-after-info.xml", _redact(last_info))
                return {
                    "account_paired": True,
                    "account_changed": True,
                    "account_id": account_id,
                    "account_backup_sha256": before_artifact.sha256,
                    "account_after_sha256": after_artifact.sha256,
                    "routing_restored_after_pairing": True,
                }
        raise RuntimeError("local Marge account did not persist after /setMargeAccount")

    async def read_presets(self, row: Any) -> dict[str, Any]:
        client = self._client(row)
        raw = await client.get_xml("/presets")
        count = validated_preset_count(raw, row.device_id)
        artifact = write_artifact(
            _baseline_for(row, self.timestamp),
            "presets-after.xml",
            _redact(raw),
        )
        return {"presets_readable": True, "presets_validated": True, "count": count, "sha256": artifact.sha256}

    async def _stop_and_standby(self, client: SoundTouchClient) -> None:
        for state in ("press", "release"):
            # SoundTouch firmware accepts the established local-control
            # sender here.  The setup engine keeps this as a fixed safety
            # operation; it is not user-provided command input.
            await client.post_xml("/key", f'<key state="{state}" sender="Gabbo">STOP</key>')
        try:
            await client.get_xml("/standby")
        except Exception as exc:
            record_transport_attempt(
                ip_address=client.ip_address,
                device_id=client.device_id,
                action="HTTP_GET /standby",
                trigger=client.trigger or "setup_rebuild",
                phase="mutating_get",
                requested_state={"standby": True},
                result="failed",
                error_category=exc.__class__.__name__,
            )
            raise
        record_transport_attempt(
            ip_address=client.ip_address,
            device_id=client.device_id,
            action="HTTP_GET /standby",
            trigger=client.trigger or "setup_rebuild",
            phase="mutating_get",
            requested_state={"standby": True},
            result="success",
        )

    async def _test_device(self, row: Any, client: SoundTouchClient,
                           expected: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            identity = await self.identify(row)
            if (identity.get("verified") is not True or identity.get("device_id") != client.device_id
                    or (expected is not None and identity != expected)):
                raise ValueError("unverified identity")
            await _standalone(client)
            return identity
        except Exception as exc:
            raise _AudioGuardFailure("Radioprofil oder Einzelbetrieb nicht bestätigt.") from exc

    async def _test_source(self, client: SoundTouchClient, requested: Selection, *, muted: bool) -> None:
        # A buffered stream may need time to start. Observe only the selected
        # station; a different content item is not authority to release sound.
        for attempt in range(10 if muted else 1):
            try:
                playing = Selection.read(await client.get_xml("/now_playing"), client.device_id)
            except Exception as exc:
                raise _AudioGuardFailure("Wiedergabestatus nicht eindeutig bestätigt.") from exc
            if not playing.same_content(requested):
                raise _AudioGuardFailure("Das Radio meldet nicht den gewählten Testsender.")
            if playing.play_status == "PLAY_STATE":
                return
            if playing.play_status not in {"BUFFERING", "BUFFERING_STATE"} or attempt >= 9 or not muted:
                break
            if not (await _audio_level(client, require_one=True))[1]:
                raise _AudioGuardFailure("Stummschaltung während des Pufferns verloren.")
            await asyncio.sleep(0.5)
        raise _AudioGuardFailure("Laufende Wiedergabe des Testsenders nicht bestätigt.")

    async def _set_mute(self, client: SoundTouchClient, enabled: bool, *,
                        require_muted: bool = False) -> tuple[int, bool]:
        # MUTE is a toggle. Nothing may intervene between this fresh check
        # and the single key pair. A delayed or ambiguous read never retries.
        current = await _audio_level(client, require_one=True)
        if require_muted and not current[1]:
            raise _AudioGuardFailure("Stummschaltung vor der Tonfreigabe verloren.")
        if current[1] != enabled:
            try:
                for state in ("press", "release"):
                    await client.post_xml("/key", f'<key state="{state}" sender="Gabbo">MUTE</key>')
            except Exception as exc:
                raise _AudioGuardFailure("Ergebnis der Stummschaltung unklar. Kein erneuter Tastendruck.") from exc
            # An accepted key pair can precede the volume/mute readback by
            # several hundred milliseconds on SCM. Observe the one action;
            # repeating the toggle would undo the requested correction.
            for attempt in range(20):
                current = await _audio_level(client, require_one=True)
                if current[1] == enabled:
                    break
                if attempt < 19:
                    await asyncio.sleep(0.1)
        if current[1] != enabled:
            expected = "aktiv" if enabled else "deaktiviert"
            raise _AudioGuardFailure(f"Stummschaltung konnte nicht {expected} bestätigt werden")
        return current

    def _mark_audio_test_locked(self, row: Any, reason: str) -> None:
        """Persist a hardware safety lock before propagating an audio error."""

        evidence = _json(getattr(row, "evidence_json", "{}"))
        evidence.update(
            {
                "audio_test_locked": True,
                "audio_lock_reason": str(reason)[:500],
                "audio_lock_volume_limit": 1,
                "audio_lock_recovery": "manual review after STOP/STANDBY and volume-1 readback",
            }
        )
        row.evidence_json = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        session = app_db.SessionLocal()
        try:
            lock_audio_safety(session, str(getattr(row, "device_id", "")), reason)
        finally:
            session.close()
        backup_dir = str(getattr(row, "backup_path", "") or "")
        if backup_dir and Path(backup_dir).is_dir():
            try:
                write_json_artifact(
                    Path(backup_dir),
                    "audio-safety-lock.json",
                    {
                        "locked": True,
                        "reason": str(reason)[:500],
                        "volume_limit": 1,
                        "recovery": "manual review after STOP/STANDBY and volume-1 readback",
                    },
                )
            except OSError as exc:
                evidence["audio_lock_artifact_error"] = f"{exc.__class__.__name__}: {str(exc)[:180]}"
                row.evidence_json = json.dumps(evidence, ensure_ascii=False, sort_keys=True)

    async def playback_test(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        evidence = _json(getattr(row, "evidence_json", "{}"))
        safety_session = app_db.SessionLocal()
        try:
            persistent_safety = load_audio_safety(
                safety_session, str(getattr(row, "device_id", ""))
            )
        finally:
            safety_session.close()
        if evidence.get("audio_test_locked") or persistent_safety.locked:
            raise RuntimeError(
                "VOLUME_SAFETY_LOCK: Audiotest ist nach einer früheren Lautstärkeabweichung gesperrt; "
                "bitte zuerst die sichtbare Audio-Sicherheitsprüfung ausführen"
            )
        try:
            return await self._guarded_playback_test(row, target)
        except _AudioGuardFailure as exc:
            # A previous manual clearance takes precedence over historical
            # job evidence. Replace it, not just the current job's history.
            self._mark_audio_test_locked(row, str(exc))
            raise

    async def _end_audio_test(
        self, row: Any, client: SoundTouchClient, identity: dict[str, Any],
    ) -> None:
        # Never send STOP or standby to an IP that changed owner or to
        # a newly joined zone. Cleanup itself needs verified ownership.
        await self._test_device(row, client, identity)
        try:
            try:
                await self._stop_and_standby(client)
                await _standby(client, attempts=10)
            finally:
                level, _ = await _audio_level(client)
                if level != 1:
                    await self._test_device(row, client, identity)
                    await client.post_xml("/volume", "<volume>1</volume>")
                    await _audio_level(client, require_one=True)
                    raise _AudioGuardFailure(f"Pegelabweichung beim Beenden (Istwert {level}).")
        except Exception as exc:
            if isinstance(exc, _AudioGuardFailure):
                raise
            raise _AudioGuardFailure("Sicheres Beenden des Audiotests nicht bestätigt.") from exc

    async def _guarded_playback_test(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        client = self._client(row)
        identity = await self._test_device(row, client)
        with app_db.SessionLocal() as session, session.begin():
            station_name, xml = setup_selection(session, target)
        requested = Selection.content(_xml_root(xml))
        volume_before, muted_before = await _audio_level(client)
        if volume_before != 1:
            await client.post_xml("/volume", "<volume>1</volume>")
        await self._set_mute(client, True)
        try:
            await self._test_device(row, client, identity)
            if not (await _audio_level(client, require_one=True))[1]:
                raise _AudioGuardFailure("Stummschaltung vor der Quellenauswahl verloren.")
            try:
                await client.post_xml("/select", xml)
            except Exception as exc:
                response = getattr(exc, "response", None)
                status = getattr(response, "status_code", "")
                detail = _redact(getattr(response, "text", "")) if response is not None else ""
                suffix = f" response={detail[:180]}" if detail else ""
                raise RuntimeError(
                    f"radio rejected BASSWIESN playback select ({status or 'transport error'}){suffix}"
                ) from exc
            # Some radios recall a different level when the source changes.
            # Even a transient excursion invalidates this test: never correct
            # and immediately unmute on the same authorization.
            if not (await _audio_level(client, require_one=True))[1]:
                raise _AudioGuardFailure("Stummschaltung bei der Quellenauswahl verloren.")
            await asyncio.sleep(1)
            await self._test_source(client, requested, muted=True)
            await self._test_device(row, client, identity)
            if muted_before:
                if not (await _audio_level(client, require_one=True))[1]:
                    raise _AudioGuardFailure("Ursprüngliche Stummschaltung verloren.")
            else:
                await self._set_mute(client, False, require_muted=True)
                await asyncio.sleep(1)
                await self._test_source(client, requested, muted=False)
                if (await _audio_level(client, require_one=True))[1]:
                    raise _AudioGuardFailure("Tonfreigabe nach der Wiedergabe nicht mehr bestätigt.")
        finally:
            await self._end_audio_test(row, client, identity)
        return {
            "playback_ready": True,
            "station": station_name,
            "volume_before": volume_before,
            "volume_verified": 1,
            "muted_during_select": True,
            "muted_before": muted_before,
            "unmuted_at_volume_one": not muted_before,
            "audible_at_volume_one": None,
            "source_volume_changed_while_muted": False,
            "stopped": True,
            "standby": True,
        }

    async def verify_audio_safety(self, row: Any) -> dict[str, Any]:
        """Human-triggered non-audio recovery for a persistent volume lock."""

        _, expected = _device_expected(row)
        async with device_transaction([expected["device_id"]]):
            return await self._verify_audio_safety_locked(row, expected["device_id"])

    async def _verify_audio_safety_locked(self, row: Any, device_id: str) -> dict[str, Any]:
        with app_db.SessionLocal() as session:
            provider_hold = capture_provider_hold(session, device_id)
        identity = await self.identify(row)
        client = self._client(row)

        await _standalone(client)
        volume_before, _ = await _audio_level(client)
        if volume_before != 1:
            await client.post_xml("/volume", "<volume>1</volume>")
        volume_readback, _ = await _audio_level(client, require_one=True)
        await self._stop_and_standby(client)
        # A standby acknowledgement is not proof of silence. Never unmute
        # while waiting for the receiver to stop or normalize its volume.
        await _standby(client, attempts=10)
        await self._test_device(row, client, identity)
        stopped_volume, _ = await _audio_level(client)
        if stopped_volume != 1:
            await client.post_xml("/volume", "<volume>1</volume>")
            await _audio_level(client, require_one=True)
        await _standby(client)
        await self._set_mute(client, False)
        if await self.identify(row) != identity:
            raise RuntimeError("Radioidentität während der Sicherheitsprüfung geändert.")
        await _standalone(client)
        await _standby(client)
        final_volume, final_muted = await _audio_level(client, require_one=True)
        if final_muted:
            raise RuntimeError("Audio-Sicherheitsprüfung fehlgeschlagen: Radio blieb nach STOP/STANDBY stummgeschaltet.")
        with app_db.SessionLocal() as session:
            # One database commit: a failed/replaced hold must not clear the
            # independent setup lock, or leave the provider half unlocked.
            retire_provider_hold(session, device_id, provider_hold)
            state = clear_audio_safety(
                session,
                device_id,
                "Identität bestätigt; Lautstärke 1 vor und nach STOP/STANDBY gelesen",
            )
        record_transport_attempt(
            ip_address=client.ip_address,
            device_id=client.device_id,
            action="audio_safety_verification",
            trigger="human_setup_ui",
            phase="readback",
            requested_state={"volume": 1, "stopped": True, "standby": True},
            result="success",
            readback={"volume": final_volume, "muted": final_muted, "identity": identity["device_id"],
                      "standby": True, "provider_hold_retired": provider_hold is not None},
            verified=True,
        )
        return {
            "device_id": identity["device_id"],
            "identity_verified": True,
            "volume_before": volume_before,
            "volume_readback": volume_readback,
            "final_volume": final_volume,
            "final_muted": final_muted,
            "stopped": True,
            "standby": True,
            "provider_hold_retired": provider_hold is not None,
            "audio_safety": state.public_dict(),
        }

    async def rollback(self, row: Any) -> dict[str, Any]:
        from .rollback import no_routing_write, preflight, routing_started

        if not routing_started(row):
            return no_routing_write()
        plan = preflight(row, self.presentation)
        ip_address, expected = _device_expected(row)
        plan.check_identity(await self.identify(row))
        current = await self._read_current_route_with_retry(row)
        change_route = plan.needs_routing(extract_route_values(current.output))
        presentation_undo = False
        if plan.presentation.preferences:
            from .presentation_preferences import configure
            await configure(self.presentation, row, restore=True, expected_sha256=plan.presentation.preferences_sha256)
        if plan.presentation.undo:
            await self._presentation_standby(row)
            presentation_undo = await self.presentation.undo(row, expected_sha256=plan.presentation.transaction_sha256)
        if plan.presentation.preferences or plan.presentation.undo:
            plan.check_identity(await self.identify(row))
            current = await self._read_current_route_with_retry(row)
            change_route = plan.needs_routing(extract_route_values(current.output))
        if change_route:
            await apply_route_values(ip_address, expected["device_id"], plan.routes)
        if change_route or presentation_undo:
            await cli_reboot(ip_address, expected["device_id"])
            plan.check_identity(await self._wait_for_reboot_identity(row))
        archive: dict[str, Any] | None = None
        if presentation_undo:
            from .presentation_restore import archive_undone
            await self.presentation.verify_undo(row)
            archive = await archive_undone(self.presentation, row)
        readback = await self._read_current_route_with_retry(row)
        if extract_route_values(readback.output) != plan.routes:
            raise RuntimeError("routing rollback readback did not match the backup")
        return {
            "preflight_verified": True,
            "rolled_back": True,
            "fully_restored": False,
            "route_changed": change_route,
            "presentation_restored": presentation_undo,
            **({"presentation_archive": archive} if archive is not None else {}),
            "routing_readback": True,
            "rollback_scope": "ROUTING_RUNTIME_READBACK",
            "persistence_validation": "OPEN_AFTER_LATER_REBOOT",
            "limitation": (
                "Account-, Environment- und spätere Boot-Persistenz wurden nicht "
                "restauriert; ein späterer Reboot kann einzelne URLs erneut setzen."
            ),
        }
