"""Error type shared by every command (codes and exits from docs/contracts/CONTRACTS.md §3)."""
from __future__ import annotations

from typing import Any

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_INPUT = 2
EXIT_PARTIAL = 3
EXIT_DEPENDENCY = 4
EXIT_EMPTY = 5
EXIT_RESOURCE = 6
EXIT_VERIFICATION = 7  # conform --fail-on-fail with a FAIL verdict (CONTRACTS §8, as extended by the Lead)


class MotionError(Exception):
    """A failure that maps to a contract error object.

    ``code`` is one of the contract's error codes (``ARGUMENT_INVALID``,
    ``INPUT_NOT_FOUND``...), ``exit_code`` the process exit status and
    ``details`` extra machine-readable data (for example the list of
    validation errors).
    """

    def __init__(self, code: str, exit_code: int, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.message = message
        self.details = details or {}
