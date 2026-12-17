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


_NAME_SURROGATE = 0x20000000  # reparse tags with this bit redirect a name: symlinks, junctions, ...
MAX_LINK_HOPS = 40


def _split_anchor(p: str) -> tuple[str, list[str]]:
    import os
    drive, rest = os.path.splitdrive(p)
    seps = os.sep + (os.altsep or "")
    anchor = drive + (os.sep if rest[:1] and rest[0] in seps else "")
    return anchor, [c for c in rest.replace(os.altsep or os.sep, os.sep).split(os.sep) if c]


def _plain_target(t: str) -> str:
    """`\\\\?\\UNC\\h\\s` / `\\??\\UNC\\h\\s` -> `\\\\h\\s`; `\\\\?\\C:\\x` / `\\??\\C:\\x` -> `C:\\x`; others unchanged
    (`\\\\?\\Volume{...}` stays a device path and counts as not local)."""
    if sys.platform != "win32":
        return t
    s = t.replace("/", "\\")
    for pre in ("\\\\?\\UNC\\", "\\??\\UNC\\", "\\\\.\\UNC\\"):
        if s[:len(pre)].upper() == pre:
            return "\\\\" + s[len(pre):]
    for pre in ("\\\\?\\", "\\??\\", "\\\\.\\"):
        rest = s[len(pre):]
        if s.startswith(pre) and len(rest) >= 2 and rest[1] == ":" and rest[0].isalpha():
            return rest
    return s


def link_problem(candidate: str, lstat: Any = None, readlink: Any = None) -> str | None:
    """Walk `candidate` one component at a time WITHOUT following links (`lstat`), reading each link's stored
    target (`readlink`: symlinks, and junctions on Windows) and following it as a string. Returns why the
    path is refused (a link to a network or device location, an unreadable link, too many links), else
    None. Nothing here opens a link's target, so a link to `\\\\host\\share` is caught before `realpath` or
    `stat` would make Windows contact the host. `lstat`/`readlink` are parameters for tests."""
    import os
    import stat as _stat
    lstat = lstat or os.lstat
    readlink = readlink or os.readlink
    cur, pending = _split_anchor(os.path.abspath(candidate))
    hops = 0
    while pending:
        comp = pending.pop(0)
        if comp == ".":
            continue
        if comp == "..":
            cur = os.path.dirname(cur) or cur
            continue
        nxt = os.path.join(cur, comp) if cur else comp
        try:
            st = lstat(nxt)
        except (FileNotFoundError, NotADirectoryError):
            return None  # the rest does not exist: nothing further is followed
        except OSError as exc:
            return f"cannot inspect {nxt}: {exc.strerror or exc}"
        if not (_stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) & _NAME_SURROGATE):
            cur = nxt
            continue
        hops += 1
        if hops > MAX_LINK_HOPS:
            return "too many links"
        try:
            target = _plain_target(os.fsdecode(readlink(nxt)))
        except (OSError, ValueError) as exc:
            return f"a link that cannot be read: {nxt}: {getattr(exc, 'strerror', None) or exc}"
        if network_path(target):
            return f"a link to a network or device location: {nxt} -> {target}"
        joined = os.path.join(os.path.dirname(nxt), target)
        if sys.platform == "win32":
            joined = os.path.normpath(joined)  # Windows resolves `..` in a link target lexically
        cur, rest = _split_anchor(joined)
        pending = rest + pending
    return None
