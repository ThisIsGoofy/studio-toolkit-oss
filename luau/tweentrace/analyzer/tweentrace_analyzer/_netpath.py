"""Network paths are refused before any filesystem call (network audit: docs/security/network-audit.md).

On Windows, stat-ing or opening `\\\\host\\share\\x`, `//host/share/x`, `\\\\?\\UNC\\...` or a path on a mapped
network drive makes the OS contact that host (SMB, then WebDAV over HTTP) and can send the user's NTLM
credentials hash. This tool is offline, so such paths are refused from the command line before anything
touches them. Pure string work plus GetDriveTypeW (answered from local state). On POSIX a leading `//` is a
local path and network mounts look like local folders: nothing is refused there.
"""
from __future__ import annotations

import sys
from typing import Any


def _remote_drive(letter: str) -> bool:
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(letter + ":\\") == 4  # DRIVE_REMOTE
    except Exception:  # pragma: no cover
        return False


def network_path(p: Any) -> bool:
    if not isinstance(p, str) or sys.platform != "win32":
        return False
    s = p.replace("/", "\\")
    if s[:5].lower() == "file:":
        s = s[5:]
    if s.startswith("\\\\") or s.upper().startswith("\\??\\"):
        return True
    return len(s) >= 2 and s[1] == ":" and s[0].isalpha() and _remote_drive(s[0])


def network_arg(ns: Any) -> tuple[str, str] | None:
    """(option name, value) of the first parsed command-line value that names a network location."""
    for key, val in sorted(vars(ns).items()):
        for v in (val if isinstance(val, (list, tuple)) else [val]):
            if network_path(v):
                return key, v
    return None
