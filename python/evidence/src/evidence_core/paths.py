"""Path safety for paths recorded inside evidence (CONTRACTS section 5).

A recorded path is a relative POSIX path under a declared root. The string rules here are
deliberately stricter than any one OS, so that one record means the same file on every OS.
"""
from __future__ import annotations

import os
import re
import stat
import unicodedata

MAX_PATH_CHARS = 4096
MAX_SEGMENT_CHARS = 255
# "~" followed by a digit is the shape of a Windows 8.3 short name (PROGRA~1): on Windows such a
# segment can alias another file, so one record could name different files on different OSes.
_SHORT_NAME = re.compile(r"~[0-9]")
_WINDOWS_DEVICES = {"con", "prn", "aux", "nul", "conin$", "conout$"} | {
    f"{p}{n}" for p in ("com", "lpt") for n in list("123456789") + ["¹", "²", "³"]
}


class UnsafePathError(ValueError):
    """The path is unsafe (absolute, traversal, escapes the root, not a regular file...)."""


class MissingArtifactError(FileNotFoundError):
    """The path is safe but nothing exists there."""


class NotRegularFileError(ValueError):
    """The path is safe and inside the root, but names a directory, FIFO, device or socket."""


def path_problem(path: object) -> str | None:
    """Return why `path` is not an acceptable recorded path, or None when it is."""
    if not isinstance(path, str):
        return "path is not a string"
    if path == "":
        return "path is empty"
    if len(path) > MAX_PATH_CHARS:
        return f"path longer than {MAX_PATH_CHARS} characters"
    if "\x00" in path:
        return "path contains a NUL byte"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        return "path contains a control character"
    if "\\" in path:
        return "path contains a backslash (use forward slashes)"
    if path.startswith("/"):
        return "path is absolute"
    if ":" in path:
        return "path contains ':' (drive letter, stream name or URL scheme)"
    for seg in path.split("/"):
        if seg == "":
            return "path has an empty segment ('//' or a trailing '/')"
        if seg in (".", ".."):
            return f"path has a '{seg}' segment"
        if len(seg) > MAX_SEGMENT_CHARS:
            return f"path segment longer than {MAX_SEGMENT_CHARS} characters"
        if seg.endswith((".", " ")):
            return "path segment ends with '.' or a space (aliased on Windows)"
        if seg.split(".", 1)[0].rstrip(" ").casefold() in _WINDOWS_DEVICES:
            return f"path segment {seg!r} is a reserved device name on Windows"
        if _SHORT_NAME.search(seg):
            return f"path segment {seg!r} contains '~' and a digit (Windows 8.3 short-name form)"
    return None


def path_key(path: str) -> str:
    """Key used to find paths that name the same file on a case-insensitive or normalising FS."""
    return unicodedata.normalize("NFC", path).casefold()


def _within(root_real: str, real: str) -> bool:
    r = os.path.normcase(root_real)
    p = os.path.normcase(real)
    try:
        return os.path.commonpath([r, p]) == r
    except ValueError:  # different drives on Windows
        return False


def resolve_root(root: str) -> str:
    """Resolve the declared root. Raises FileNotFoundError / NotADirectoryError, or UnsafePathError (a
    ValueError) for a network root or a root reached through a link to a network location."""
    from ._netpath import link_problem, network_path
    if network_path(root):
        raise UnsafePathError("network paths are not accepted (offline tool)")
    why = link_problem(root)  # before realpath, which would follow a link to \\host\share
    if why:
        raise UnsafePathError(why)
    real = os.path.realpath(root, strict=True)
    if not os.path.isdir(real):
        raise NotADirectoryError(root)
    return real


def resolve_under_root(root_real: str, rel: str) -> str:
    """Return the real absolute path of `rel` under `root_real`.

    Raises UnsafePathError if the string is unsafe or the path resolves outside the root (symlink,
    junction); MissingArtifactError if nothing exists there; NotRegularFileError if something
    other than a regular file is there. Nothing is opened.
    """
    problem = path_problem(rel)
    if problem:
        raise UnsafePathError(problem)
    candidate = os.path.join(root_real, *rel.split("/"))
    # A link under the root may point at a network share: realpath would follow it and contact the host.
    from ._netpath import link_problem
    why = link_problem(candidate)
    if why:
        raise UnsafePathError(why)
    # Containment is checked on the non-strict resolution first, so a dangling link that points
    # outside the root is reported as an escape, not as a missing file.
    loose = os.path.realpath(candidate)
    if not _within(root_real, loose):
        raise UnsafePathError("path resolves outside the root (symlink or junction)")
    try:
        real = os.path.realpath(candidate, strict=True)
    except FileNotFoundError:
        raise MissingArtifactError(rel) from None
    except OSError as exc:  # symlink loop, permission
        raise UnsafePathError(f"path cannot be resolved: {exc.strerror or exc}") from None
    if not _within(root_real, real):
        raise UnsafePathError("path resolves outside the root (symlink or junction)")
    try:
        st = os.stat(real)
    except FileNotFoundError:
        raise MissingArtifactError(rel) from None
    if not stat.S_ISREG(st.st_mode):
        raise NotRegularFileError("not a regular file (directory, FIFO, device or socket)")
    return real
