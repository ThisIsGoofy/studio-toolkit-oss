"""Error type for unreadable input (CONTRACTS section 3, exit 2)."""
from __future__ import annotations

from typing import Any

INPUT_NOT_FOUND = "INPUT_NOT_FOUND"
INPUT_NOT_A_FILE = "INPUT_NOT_A_FILE"
INPUT_UNREADABLE = "INPUT_UNREADABLE"
INPUT_UNSUPPORTED = "INPUT_UNSUPPORTED"
ARGUMENT_INVALID = "ARGUMENT_INVALID"
INTERNAL = "INTERNAL"


class AssetError(Exception):
    """Input that cannot be inspected. ``reason`` is a specific machine-readable cause."""

    def __init__(self, reason: str, message: str, code: str = INPUT_UNREADABLE,
                 details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        d = {"code": self.code, "reason": self.reason, "message": self.message}
        if self.details:
            d["details"] = self.details
        return d


def fail(reason: str, message: str, **details: Any) -> AssetError:
    return AssetError(reason, message, details=details or None)
