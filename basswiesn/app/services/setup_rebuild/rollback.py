"""Decide from durable setup evidence, not from whichever files still exist."""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
from typing import Any

from .backup import baseline_root, decode_json_artifact
from .cli17000 import extract_route_values, route_commands_from_values, route_diff
from .evidence import is_digest
from .presentation import SetupPresentation, read_private
from .presentation_model import PresentationError
from .presentation_rollback import PresentationRollback, preflight_presentation
from .server_target import ServerTarget


class RollbackReviewRequired(RuntimeError):
    """Local evidence is inconclusive. No restore step may be started."""


def routing_started(row: Any) -> bool:
    try:
        e = json.loads(row.evidence_json)
    except (ValueError, TypeError, RecursionError) as exc:
        raise RollbackReviewRequired("ROLLBACK_HISTORY_INVALID") from exc
    if not isinstance(e, dict):
        raise RollbackReviewRequired("ROLLBACK_HISTORY_INVALID")
    if e.get("routing_write_started") is True:
        return True
    # Missing intent in an old or damaged job is not evidence of no writes.
    if (e.get("routing_write_started") is not False
            or e.get("presentation_write_started") is not False
            or e.get("preferences_write_started") is not False
            or row.routing_status not in ("unknown", "", None)
            or any(key in e for key in ("route_verified", "routing_status", "routing_target",
                                       "account_paired", "presentation_changed", "radio_defaults_verified",
                                       "presentation_preferences_verified", "preferences_sha256"))):
        raise RollbackReviewRequired("ROLLBACK_WRITE_HISTORY_UNCLEAR")
    return False


def no_routing_write() -> dict[str, Any]:
    return {"rollback_scope": "NO_ROUTING_WRITE", "preflight_verified": True,
            "rolled_back": False, "fully_restored": False, "routing_readback": False,
            "route_changed": False, "persistence_validation": "NOT_APPLICABLE"}


@dataclass(frozen=True)
class RestorePlan:
    routes: dict[str, str]
    target: ServerTarget
    identity: dict[str, str]
    presentation: PresentationRollback

    def check_identity(self, actual: dict[str, Any]) -> None:
        if actual.get("verified") is not True or any(actual.get(k) != v for k, v in self.identity.items()):
            raise RollbackReviewRequired("ROLLBACK_DEVICE_MISMATCH")

    def needs_routing(self, current: dict[str, str]) -> bool:
        # A partial previous batch can leave a mixture of the saved and
        # intended values. Never overwrite a third, independently edited URL.
        for item in route_diff(current, self.target):
            if item["changed"] and item["current"] != self.routes[str(item["tag"])]:
                raise RollbackReviewRequired("ROLLBACK_ROUTING_DIVERGED")
        return current != self.routes


def preflight(row: Any, presentation: SetupPresentation) -> RestorePlan:
    try:
        plan = preflight_routes(row)
        return replace(plan, presentation=preflight_presentation(presentation, row))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            RecursionError, PresentationError) as exc:
        raise RollbackReviewRequired("ROLLBACK_BACKUP_INVALID") from exc


def preflight_routes(row: Any) -> RestorePlan:
    """Verify only the server baseline; never authorize preferences or patch changes."""
    try:
        return _preflight_routes(row)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            RecursionError, PresentationError) as exc:
        raise RollbackReviewRequired("ROLLBACK_BACKUP_INVALID") from exc


def _preflight_routes(row: Any) -> RestorePlan:
    root = Path(row.backup_path).absolute()
    if (not row.backup_path or ".." in root.parts or len(root.parents) < 3
            or root != baseline_root(root.parents[1].name, row.device_id).absolute()):
        raise RollbackReviewRequired("ROLLBACK_BACKUP_PATH_MISMATCH")
    evidence = json.loads(row.evidence_json)
    hashes = json.loads(row.backup_sha256_json)
    if (evidence["device_id"] != row.device_id or evidence["backup_path"] != row.backup_path
            or evidence["routing_backup"] is not True):
        raise RollbackReviewRequired("ROLLBACK_BACKUP_MISMATCH")

    def checked(name: str) -> str:
        expected = hashes[name]
        if not is_digest(expected):
            raise RollbackReviewRequired("ROLLBACK_CHECKSUM_REQUIRED")
        raw = read_private(root / name, 1048576)
        if hashlib.sha256(raw).hexdigest() != expected:
            raise RollbackReviewRequired("ROLLBACK_CHECKSUM_MISMATCH")
        return raw.decode("utf-8")

    manifest = json.loads(checked("backup-manifest.json"))
    meta = json.loads(checked("baseline-metadata.json"))["metadata"]
    if (not row.job_id or meta["job_id"] != row.job_id or meta["device_id"] != row.device_id
            or meta["model"] != row.expected_model or meta["ip_address"] != row.ip_address
            or {**manifest["artifacts"], "backup-manifest.json": hashes["backup-manifest.json"]} != evidence["sha256"]
            or manifest["artifacts"]["baseline-metadata.json"] != hashes["baseline-metadata.json"]):
        raise RollbackReviewRequired("ROLLBACK_BASELINE_MISMATCH")
    identity = {key: evidence[key] for key in ("device_id", "model", "firmware", "platform",
                                               "variant", "product_id", "write_profile")}
    if any(identity[k] != meta[k] for k in ("firmware", "platform", "variant", "product_id")):
        raise RollbackReviewRequired("ROLLBACK_PROFILE_MISMATCH")
    for name in ("route-before.json", "route-before.txt"):
        if hashes[name] != evidence["routing_backup_sha256"][name]:
            raise RollbackReviewRequired("ROLLBACK_ROUTE_CHECKSUM_MISMATCH")
    # Use these exact verified bytes for the write. Never reopen the path.
    routes = decode_json_artifact(checked("route-before.json"))
    if (not isinstance(routes, dict) or len(routes) != 4 or routes != evidence["routing_values"]
            or routes != extract_route_values(checked("route-before.txt"))):
        raise RollbackReviewRequired("ROLLBACK_ROUTE_VALUES_MISMATCH")
    route_commands_from_values(routes)
    destination = evidence["routing_target"]
    ports = destination["ports"]
    target = ServerTarget(destination["host"], ports["web"], ports["cloud"], ports["debug"])
    return RestorePlan(routes, target, identity, PresentationRollback())
