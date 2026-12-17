"""Exit codes, error codes and the exception type that carries them (CONTRACTS section 3)."""
from __future__ import annotations

from typing import Any

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_INPUT_ERROR = 2
EXIT_PARTIAL = 3
EXIT_DEPENDENCY_MISSING = 4
EXIT_EMPTY = 5
EXIT_RESOURCE_LIMIT = 6
EXIT_VERIFICATION_FAILED = 7

# Error-object codes (tig.error/v0).
INPUT_NOT_FOUND = "INPUT_NOT_FOUND"
INPUT_NOT_A_FILE = "INPUT_NOT_A_FILE"
INPUT_UNREADABLE = "INPUT_UNREADABLE"
INPUT_UNSUPPORTED = "INPUT_UNSUPPORTED"
ARGUMENT_INVALID = "ARGUMENT_INVALID"
DEPENDENCY_MISSING = "DEPENDENCY_MISSING"
OUTPUT_EXISTS = "OUTPUT_EXISTS"
OUTPUT_UNSAFE = "OUTPUT_UNSAFE"
RESOURCE_LIMIT = "RESOURCE_LIMIT"
INTERNAL = "INTERNAL"
EVIDENCE_INVALID = "EVIDENCE_INVALID"
EVIDENCE_TAMPERED = "EVIDENCE_TAMPERED"
EVIDENCE_UNVERIFIABLE = "EVIDENCE_UNVERIFIABLE"
CLAIM_FAILED = "CLAIM_FAILED"

_EXIT_FOR_CODE = {
    INPUT_NOT_FOUND: EXIT_INPUT_ERROR,
    INPUT_NOT_A_FILE: EXIT_INPUT_ERROR,
    INPUT_UNREADABLE: EXIT_INPUT_ERROR,
    INPUT_UNSUPPORTED: EXIT_INPUT_ERROR,
    ARGUMENT_INVALID: EXIT_INPUT_ERROR,
    OUTPUT_EXISTS: EXIT_INPUT_ERROR,
    OUTPUT_UNSAFE: EXIT_INPUT_ERROR,
    EVIDENCE_INVALID: EXIT_INPUT_ERROR,
    DEPENDENCY_MISSING: EXIT_DEPENDENCY_MISSING,
    RESOURCE_LIMIT: EXIT_RESOURCE_LIMIT,
    INTERNAL: EXIT_INTERNAL,
    EVIDENCE_TAMPERED: EXIT_VERIFICATION_FAILED,
    CLAIM_FAILED: EXIT_VERIFICATION_FAILED,
    EVIDENCE_UNVERIFIABLE: EXIT_PARTIAL,
}


def exit_code_for(code: str) -> int:
    return _EXIT_FOR_CODE.get(code, EXIT_INTERNAL)


class EvidenceError(Exception):
    """An expected failure that maps to a tig.error/v0 object and an exit code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None,
                 exit_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.exit_code = exit_code if exit_code is not None else exit_code_for(code)
