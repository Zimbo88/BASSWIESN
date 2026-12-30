"""Expected operation failures, independent of the web and persistence layers."""
from __future__ import annotations

from typing import ClassVar


class OperationRejected(Exception):
    """Only public information belongs in detail, never a transport exception."""

    code: ClassVar[str] = "OPERATION_REJECTED"

    def __init__(self, detail: str | dict[str, object]) -> None:
        self.detail = detail
        super().__init__(self.code)


class InvalidInput(OperationRejected):
    code = "INVALID_INPUT"


class TargetNotFound(OperationRejected):
    code = "TARGET_NOT_FOUND"


class StateConflict(OperationRejected):
    code = "STATE_CONFLICT"


class FeatureRetired(OperationRejected):
    code = "FEATURE_RETIRED"


class InvalidSelection(OperationRejected):
    code = "INVALID_SELECTION"


class PayloadTooLarge(OperationRejected):
    code = "PAYLOAD_TOO_LARGE"


class ReadbackUnavailable(OperationRejected):
    code = "READBACK_UNAVAILABLE"
