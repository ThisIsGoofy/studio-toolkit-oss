"""Offline guards for input paths and for media files that make ffmpeg open OTHER files (network audit).

1. `network_path(p)`: True when `p` names a network location: `\\\\host\\share\\...`, `//host/share/...`
   (Windows), `\\\\?\\UNC\\...`, or a drive letter Windows reports as a mapped network drive. Pure string work
   (plus GetDriveTypeW, answered from local state): call it BEFORE any filesystem call, because stat-ing
   or opening such a path makes Windows contact the host (SMB, then WebDAV over HTTP).
2. `reference_format(head, path)`: the name of an ffmpeg input format that reads a list of OTHER
   files or URLs (HLS playlist, DASH manifest, IMF composition, ffconcat script, SDP session, AviSynth /
   VapourSynth script), else None. ffmpeg opens the entries of such a list as given, so a playlist inside
   an allowed folder can name `\\\\host\\share\\seg.ts` (an SMB connection) or a file anywhere on the disk.
   The default `file,crypto,data` protocol whitelist that ffmpeg applies under a `file:` input stops
   http/rtp entries, but not network paths, which are ordinary `file` paths on Windows.
"""
from __future__ import annotations

import os
import sys

# How much of the file ffmpeg may read while probing (its default probesize is 5 000 000 bytes).
PROBE_BYTES = 5_000_000

_REFERENCE_EXT = {".m3u8": "hls", ".m3u": "hls", ".hls": "hls", ".mpd": "dash", ".sdp": "sdp",
                  ".ffconcat": "concat", ".avs": "avisynth", ".vpy": "vapoursynth"}


def _remote_drive(letter: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(letter + ":\\") == 4  # DRIVE_REMOTE
    except Exception:  # pragma: no cover
        return False


def network_path(p: str) -> bool:
    if not isinstance(p, str) or sys.platform != "win32":
        return False  # on POSIX a leading // is a local path; NFS/SMB mounts look like local folders
    s = p.replace("/", "\\")
    if s[:5].lower() == "file:":
        s = s[5:]
    if s.startswith("\\\\"):
        return True  # \\host\share, \\?\UNC\..., \\.\UNC\...; other device paths are refused too (not local files)
    if s.upper().startswith("\\??\\"):
        return True
    return len(s) >= 2 and s[1] == ":" and s[0].isalpha() and _remote_drive(s[0])


def reference_format(head: bytes, path: str = "") -> str | None:
    """`head`: the first PROBE_BYTES bytes of the file (fewer if it is shorter)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in _REFERENCE_EXT:
        return _REFERENCE_EXT[ext]
    start = head[:4096]
    for bom in (b"\xef\xbb\xbf",):
        if start.startswith(bom):
            start = start[len(bom):]
    start = start.lstrip(b" \t\r\n\f\v").lower()
    if start.startswith(b"#extm3u"):
        return "hls"
    if start.startswith(b"ffconcat"):
        return "concat"
    if start.startswith(b"v=0"):
        return "sdp"
    low = head.lower()
    if b"<mpd" in low and (b"dash:profile" in low or b"3gpp:pss:profile:dash" in low):
        return "dash"
    if b"<compositionplaylist" in low:
        return "imf"
    return None


def network_arg(ns) -> tuple[str, str] | None:
    """(option name, value) of the first parsed command-line value that names a network location."""
    for key, val in sorted(vars(ns).items()):
        for v in (val if isinstance(val, (list, tuple)) else [val]):
            if network_path(v):
                return key, v
    return None
