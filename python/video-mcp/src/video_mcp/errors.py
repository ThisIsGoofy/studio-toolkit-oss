"""Tool-level errors, reported as `tig.error/v0` objects inside `isError` tool results."""
from __future__ import annotations

from typing import Any

# Exit-code class per error code (CONTRACTS §3). The MCP server has no process exit per call,
# but every error object still carries the class its CLI equivalent would exit with.
_EXIT = {
    "INPUT_NOT_FOUND": 2, "INPUT_NOT_A_FILE": 2, "INPUT_UNREADABLE": 2, "INPUT_UNSUPPORTED": 2,
    "INPUT_NO_STREAM": 2, "INPUT_CHANGED": 2, "ARGUMENT_INVALID": 2, "OUTPUT_EXISTS": 2, "OUTPUT_UNSAFE": 2,
    "DEPENDENCY_MISSING": 4, "RESOURCE_LIMIT": 6, "INTERNAL": 1,
    "EVIDENCE_INVALID": 2, "EVIDENCE_TAMPERED": 7, "EVIDENCE_UNVERIFIABLE": 7, "CLAIM_FAILED": 7,
}

TOOL_NAME = "video-mcp"


class ToolError(Exception):
    """A failure that becomes `isError: true` with a `tig.error/v0` text body."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None,
                 exit_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.exit_code = exit_code if exit_code is not None else _EXIT.get(code, 1)

    def to_obj(self, command: str) -> dict[str, Any]:
        return error_obj(command, self.code, self.message, self.details, self.exit_code)


def error_obj(command: str, code: str, message: str, details: dict[str, Any] | None = None,
              exit_code: int | None = None) -> dict[str, Any]:
    return {
        "schema": "tig.error/v0",
        "tool": TOOL_NAME,
        "command": command,
        "code": code,
        "exit_code": exit_code if exit_code is not None else _EXIT.get(code, 1),
        "message": message,
        "details": details or {},
    }
