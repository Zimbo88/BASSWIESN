"""Verified setup sequences for one radio.

Only the coordinator may commit checkpoints or declare job success. Every adapter
operation goes through its step callback, including on the restore-only path.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.orm import Session

from basswiesn.app.models import SetupRebuildDeviceState
from .evidence import is_digest
from .server_target import ServerTarget
from .states import SetupState

DeviceOperation = Callable[[SetupRebuildDeviceState], Awaitable[dict[str, Any]]]


class SetupDeviceAdapter(Protocol):
    async def identify(self, row: Any) -> dict[str, Any]: ...
    async def presentation_preflight(self, row: Any) -> dict[str, Any]: ...
    async def presentation_prepare(self, row: Any) -> dict[str, Any]: ...
    async def presentation_activate(self, row: Any) -> dict[str, Any]: ...
    async def presentation_verify(self, row: Any) -> dict[str, Any]: ...
    async def configure_presentation(self, row: Any) -> dict[str, Any]: ...
    async def restore_prepare(self, row: Any) -> dict[str, Any]: ...
    async def restore_activate(self, row: Any) -> dict[str, Any]: ...
    async def restore_verify(self, row: Any) -> dict[str, Any]: ...
    async def configure_defaults(self, row: Any) -> dict[str, Any]: ...
    async def backup(self, row: Any) -> dict[str, Any]: ...
    async def ssh_status(self, row: Any) -> dict[str, Any]: ...
    async def activate_ssh(self, row: Any) -> dict[str, Any]: ...
    async def persist_ssh(self, row: Any) -> dict[str, Any]: ...
    async def reboot_verify_ssh(self, row: Any) -> dict[str, Any]: ...
    async def backup_routing(self, row: Any) -> dict[str, Any]: ...
    async def route(self, row: Any, target: ServerTarget) -> dict[str, Any]: ...
    async def verify_route(self, row: Any, target: ServerTarget) -> dict[str, Any]: ...
    async def reboot(self, row: Any) -> dict[str, Any]: ...
    async def reconnect(self, row: Any) -> dict[str, Any]: ...
    async def pair_account(self, row: Any, target: ServerTarget) -> dict[str, Any]: ...
    async def read_presets(self, row: Any) -> dict[str, Any]: ...
    async def playback_test(self, row: Any, target: ServerTarget) -> dict[str, Any]: ...
    async def rollback(self, row: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class DeviceFlow:
    db: Session
    row: SetupRebuildDeviceState
    adapter: SetupDeviceAdapter
    step: Callable[[SetupState, DeviceOperation], Awaitable[dict[str, Any]]]
    transition: Callable[[SetupState], Awaitable[None]]

    async def identify_and_backup(self, *, presentation: bool) -> None:
        identity = await self.step(SetupState.DISCOVERED, self.adapter.identify)
        if identity.get("verified") is not True or identity.get("device_id") != self.row.device_id:
            raise RuntimeError("Die Radio-Identität konnte nicht bestätigt werden.")
        await self.transition(SetupState.IDENTIFIED)
        if presentation:
            await self.step(SetupState.PRESENTATION_PREFLIGHT, self.adapter.presentation_preflight)
        await self.transition(SetupState.BACKUP_PENDING)
        await self.step(SetupState.BACKUP_COMPLETE, self.adapter.backup)

    async def restore_original(self) -> None:
        prepared = await self.step(SetupState.ORIGINAL_PREPARED, self.adapter.restore_prepare)
        if prepared.get("restore_prepared") is not True:
            raise RuntimeError("RESTORE_BACKUP_UNVERIFIED")
        configured = await self.step(SetupState.ORIGINAL_CONFIGURED, self.adapter.restore_activate)
        if configured.get("restore_configured") is not True:
            raise RuntimeError("RESTORE_CONFIGURATION_UNCONFIRMED")
        await self._verified_restart(restoring=True)
        result = await self.step(SetupState.ORIGINAL_VERIFIED, self.adapter.restore_verify)
        if result.get("original_verified") is not True:
            raise RuntimeError("RESTORE_READBACK_UNVERIFIED")
        await self.step(SetupState.VERIFIED, lambda _row: asyncio.sleep(0, result={
            "verified": True, "presentation_mode": "original", "playback_test": "not_requested"}))

    async def configure_access(self, *, ssh_required: bool, patched: bool) -> None:
        if ssh_required:
            await self.transition(SetupState.SSH_STATUS_PENDING)
            status = await self.step(SetupState.SSH_STATUS_PENDING, self.adapter.ssh_status)
            self.row.ssh_status = str(status.get("ssh_status") or "SSH_UNKNOWN")
            self.row.ssh_profile_key = str(status.get("profile_key") or "")
            self.db.commit()
            if status.get("already_active"):
                await self.transition(SetupState.SSH_ALREADY_ACTIVE)
            else:
                await self.transition(SetupState.SSH_ACTIVATION_PENDING)
                await self.step(SetupState.SSH_TEMPORARY_ACTIVE, self.adapter.activate_ssh)
            await self.step(SetupState.SSH_PERSISTENCE_PENDING, self.adapter.persist_ssh)
            reboot = await self.step(SetupState.SSH_REBOOT_PENDING, self.adapter.reboot_verify_ssh)
            verified = await self.step(SetupState.SSH_VERIFIED, lambda _row: asyncio.sleep(0, result=reboot))
            if verified.get("verified") is not True:
                raise RuntimeError("SSH konnte nach dem Neustart nicht bestätigt werden.")
        else:
            self.row.ssh_status = "PINNED_SSH_PRESENTATION" if patched else "NOT_REQUIRED"
            self.db.commit()

    async def route(self, target: ServerTarget) -> None:
        await self.transition(SetupState.BASSWIESN_ROUTE_PENDING)
        route = await self.step(SetupState.BASSWIESN_ROUTE_ACTIVE, lambda _row: self.adapter.route(_row, target))
        if (route.get("route_verified") is not True or route.get("routing_status") != "active"
                or route.get("target") != target.to_public_dict()):
            raise RuntimeError("SETUP_ROUTING_READBACK_UNVERIFIED")

    async def _verified_restart(self, *, restoring: bool) -> None:
        expected_id = self.row.device_id
        await self.transition(SetupState.RADIO_REBOOT_PENDING)
        reboot = await self.step(SetupState.RADIO_REBOOTED, self.adapter.reboot)
        if reboot.get("reboot_requested") is not True:
            if restoring:
                raise RuntimeError("RESTORE_REBOOT_UNCONFIRMED")
            raise RuntimeError("Der kontrollierte Radio-Neustart wurde nicht bestätigt.")
        await self.transition(SetupState.RADIO_RECONNECT_PENDING)
        reachable = await self.step(SetupState.RADIO_REACHABLE, self.adapter.reconnect)
        # Older adapters attest identity without echoing the ID. An explicit
        # conflicting ID always invalidates the attestation, even on restore.
        if (reachable.get("reachable") is not True
                or reachable.get("listener_identity_verified") is not True
                or reachable.get("control_plane_ready") is not True
                or self.row.device_id != expected_id
                or reachable.get("device_id", expected_id) != expected_id):
            if restoring:
                raise RuntimeError("RESTORE_RECONNECT_UNCONFIRMED")
            raise RuntimeError("Das Radio war nach der Umstellung nicht wieder erreichbar.")

    async def reboot_and_reconnect(self, target: ServerTarget, *, pair_account: bool) -> None:
        await self._verified_restart(restoring=False)
        if not pair_account:
            checked = await self.step(SetupState.RADIO_REACHABLE, lambda _row: self.adapter.verify_route(_row, target))
            if checked.get("routing_verified_after_reboot") is not True:
                raise RuntimeError("SETUP_ROUTING_AFTER_REBOOT_UNVERIFIED")

    async def apply_preferences(self, *, patched: bool, dry_run: bool) -> None:
        if patched:
            result = await self.step(SetupState.PRESENTATION_VERIFIED, self.adapter.configure_presentation)
            if result.get("presentation_preferences_verified") is not True:
                raise RuntimeError("PRESENTATION_READBACK_UNVERIFIED")
        else:
            result = await self.step(SetupState.RADIO_REACHABLE, self.adapter.configure_defaults)
            if result.get("radio_defaults_verified") is not True:
                raise RuntimeError("SETUP_DEFAULTS_READBACK_UNVERIFIED")
        if not dry_run and not is_digest(result.get("preferences_sha256")):
            raise RuntimeError("SETUP_PREFERENCES_BACKUP_UNVERIFIED")

    async def verify_services(self, target: ServerTarget, *, pair_account: bool, playback_test: bool) -> None:
        if pair_account:
            await self.transition(SetupState.MARGE_ACCOUNT_PENDING)
            account = await self.step(
                SetupState.MARGE_ACCOUNT_ACTIVE,
                lambda _row: self.adapter.pair_account(_row, target),
            )
            if account.get("account_paired") is not True or account.get("routing_restored_after_pairing") is not True:
                raise RuntimeError("Das lokale Radio-Konto konnte nicht bestätigt werden.")
        await self.step(SetupState.PRESETS_READABLE, self.adapter.read_presets)
        if playback_test:
            await self.step(SetupState.PLAYBACK_READY, lambda _row: self.adapter.playback_test(_row, target))
