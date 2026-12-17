"""Allowed roots for media inputs and the single output directory (spec §2, CONTRACTS §5).

- An input path is resolved (symlinks followed, `..` collapsed) and must land inside one of the
  roots; relative paths are taken relative to the first root.
- Outputs are written only in fresh, server-named sub-directories of `--out`.
- Network locations (UNC paths, mapped network drives) are refused before any filesystem call unless a root
  is on that share, and so is a path through a symlink/junction whose stored target is one (`check_links`,
  read with lstat/readlink, before realpath could follow it). Playlists and manifests that make ffmpeg open
  other files (HLS, DASH, IMF, ffconcat, SDP, AviSynth) are refused (docs/security/network-audit.md).
"""
from __future__ import annotations

import hashlib
import os
import secrets
import stat
import sys
import threading
import time

from .errors import ToolError

MAX_PATH_CHARS = 4096


def _canon(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def network_share(p: str) -> tuple[str, str] | None:
    """(server, share), lower-cased, when `p` names a network location (`\\\\host\\share`, `//host/share`,
    mixed separators), else None. Pure string work: no filesystem or network call."""
    s = p.replace("/", "\\") if sys.platform == "win32" else p
    sep = "\\" if sys.platform == "win32" else "/"
    if not s.startswith(sep * 2):
        return None
    parts = s[2:].split(sep)
    server = parts[0].lower() if parts else ""
    share = parts[1].lower() if len(parts) > 1 else ""
    return server, share


def _remote_drive(p: str) -> str | None:
    """The lower-case drive letter when `p` starts with a drive that Windows reports as remote (a mapped
    network drive), else None. GetDriveTypeW answers from the local redirector state; nothing is opened."""
    if sys.platform != "win32" or len(p) < 2 or p[1] != ":" or not p[0].isalpha():
        return None
    try:
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(p[0] + ":\\") == 4:  # DRIVE_REMOTE
            return p[0].lower()
    except Exception:  # pragma: no cover - ctypes unavailable
        return None
    return None


def network_key(p: str) -> tuple[str, str] | None:
    """A key for the network location `p` is on: (server, share) for a UNC path, ("<drive>", "x:") for a
    mapped network drive, else None. No filesystem or network call."""
    share = network_share(p)
    if share is not None:
        return share
    d = _remote_drive(p)
    return ("<drive>", d + ":") if d else None


_NAME_SURROGATE = 0x20000000  # reparse tags with this bit redirect a name: symlinks, junctions, ...


def link_target_path(target: str) -> str:
    """A link's stored target as an ordinary path: `\\\\?\\UNC\\h\\s` and `\\??\\UNC\\h\\s` -> `\\\\h\\s`,
    `\\\\?\\C:\\x` -> `C:\\x`. Other device forms (`\\\\?\\Volume{...}`) are kept as they are."""
    if sys.platform != "win32":
        return target
    t = target.replace("/", "\\")
    for pre in ("\\\\?\\UNC\\", "\\??\\UNC\\", "\\\\.\\UNC\\"):
        if t[:len(pre)].upper() == pre:
            return "\\\\" + t[len(pre):]
    for pre in ("\\\\?\\", "\\??\\", "\\\\.\\"):
        rest = t[len(pre):]
        if t.startswith(pre) and len(rest) >= 2 and rest[1] == ":" and rest[0].isalpha():
            return rest
    return t


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _split_anchor(p: str) -> tuple[str, list[str]]:
    drive, rest = os.path.splitdrive(p)
    seps = os.sep + (os.altsep or "")
    anchor = drive + (os.sep if rest[:1] and rest[0] in seps else "")
    parts = [c for c in rest.replace(os.altsep or os.sep, os.sep).split(os.sep) if c]
    return anchor, parts


MAX_LINK_HOPS = 40


def check_links(candidate: str, allowed: set, lstat=None, readlink=None) -> dict | None:
    """Walk `candidate` one component at a time WITHOUT following links (`lstat`), reading every link's
    stored target (`readlink`: symlinks, and junctions / other name-surrogate reparse points on Windows)
    and following it as a path string. Returns a refusal detail dict for the first link whose target is
    on a network location not in `allowed` (or a link that cannot be read, or too many links), else None.

    Nothing here opens a link's target, so a link to `\\\\host\\share` is found before `realpath` would make
    Windows contact the host. `lstat` and `readlink` are parameters so the walk can be tested without the
    privilege to create symlinks."""
    lstat = lstat or os.lstat
    readlink = readlink or os.readlink
    anchor, pending = _split_anchor(os.path.abspath(candidate))
    cur = anchor
    hops = 0
    while pending:
        comp = pending.pop(0)
        if comp == ".":
            continue
        if comp == "..":
            parent = os.path.dirname(cur)
            cur = parent if parent else cur
            continue
        nxt = os.path.join(cur, comp) if cur else comp
        try:
            st = lstat(nxt)
        except (FileNotFoundError, NotADirectoryError):
            return None  # the rest does not exist; realpath finds no link there either
        except OSError as exc:
            return {"reason": "uninspectable_path", "at": nxt, "error": exc.strerror or str(exc)}
        if not _is_link(st):
            cur = nxt
            continue
        hops += 1
        if hops > MAX_LINK_HOPS:
            return {"reason": "link_loop", "at": nxt}
        try:
            raw = readlink(nxt)
        except (OSError, ValueError) as exc:
            return {"reason": "unreadable_link", "at": nxt, "error": getattr(exc, "strerror", None) or str(exc)}
        target = link_target_path(os.fsdecode(raw))
        if sys.platform == "win32" and target.replace("/", "\\").startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
            # a device form that is not a drive path (`\\?\Volume{...}`, `\\?\GLOBALROOT\Device\Mup\...`):
            # it cannot be classified as local from the string alone
            return {"reason": "device_link", "at": nxt, "target": target}
        key = network_key(target)
        if key is not None and key not in allowed:
            return {"reason": "network_link", "at": nxt, "target": target}
        joined = os.path.join(os.path.dirname(nxt), target)
        if sys.platform == "win32":
            joined = os.path.normpath(joined)  # Windows resolves `..` in a link target lexically
        new_anchor, new_parts = _split_anchor(joined)
        cur = new_anchor
        pending = new_parts + pending
    return None


# ffmpeg input formats that read a list of OTHER files or URLs and open each entry as given: an HLS
# playlist inside a root can name `\\\\host\\share\\seg.ts` (an SMB connection) or any file on the disk. The
# `file,crypto,data` protocol whitelist ffmpeg applies under a `file:` input stops http/rtp entries only.
PROBE_BYTES = 5_000_000  # ffmpeg's default probesize: how far its format probes may look
_REFERENCE_EXT = {".m3u8": "hls", ".m3u": "hls", ".hls": "hls", ".mpd": "dash", ".sdp": "sdp",
                  ".ffconcat": "concat", ".avs": "avisynth", ".vpy": "vapoursynth"}


def reference_format(head: bytes, path: str = "") -> str | None:
    """The reference format (`hls`, `dash`, `imf`, `concat`, `sdp`, `avisynth`, `vapoursynth`) that `head`
    (the file's first PROBE_BYTES bytes) or the file name would make ffmpeg use, else None."""
    ext = os.path.splitext(path)[1].lower()
    if ext in _REFERENCE_EXT:
        return _REFERENCE_EXT[ext]
    start = head[:4096]
    if start.startswith(b"\xef\xbb\xbf"):
        start = start[3:]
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


def is_within(path: str, root: str) -> bool:
    """True when canonical `path` equals or is below canonical `root` (both already canonical)."""
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # different drives on Windows
        return False


class Sandbox:
    def __init__(self, roots: list[str], out: str | None) -> None:
        if not roots:
            roots = [os.getcwd()]
        canon: list[str] = []
        for r in roots:
            if not os.path.isdir(r):
                raise ValueError(f"--root is not a directory: {r}")
            canon.append(_canon(r))
        self.roots = canon
        # network shares that a configured root itself lives on: the only ones an input may name
        self.root_shares = {sh for sh in (network_key(r) for r in canon + [os.path.realpath(r) for r in roots]
                                          + [os.path.abspath(r) for r in roots])
                            if sh is not None}
        self.root_display = [os.path.realpath(r) for r in roots]
        self.out = os.path.realpath(out) if out else os.path.join(self.root_display[0], ".video-mcp-out")

    # ---------------------------------------------------------------- inputs
    def input_file(self, path: object, arg: str = "path") -> str:
        """Return the real path of an allowed, existing regular file, or raise ToolError.

        An input path the sandbox refuses (outside the roots, a network share, a device path) is an INPUT
        error: ARGUMENT_INVALID with `details.reason` (DX fix; it was OUTPUT_UNSAFE, a code CONTRACTS §3
        groups with outputs). Output-side refusals keep OUTPUT_UNSAFE."""
        if not isinstance(path, str) or not path:
            raise ToolError("ARGUMENT_INVALID", f"{arg} must be a non-empty string")
        if "\x00" in path:
            raise ToolError("ARGUMENT_INVALID", f"{arg} contains a NUL byte")
        if len(path) > MAX_PATH_CHARS:
            raise ToolError("ARGUMENT_INVALID", f"{arg} is longer than {MAX_PATH_CHARS} characters")
        if sys.platform == "win32":
            drive, rest = os.path.splitdrive(path)
            if ":" in rest:
                raise ToolError("ARGUMENT_INVALID", f"{arg} contains ':' outside the drive (alternate data streams are not allowed)")
            if path.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./", "\\??\\", "/??/")):
                raise ToolError("ARGUMENT_INVALID", f"{arg}: device and extended-length paths are not allowed",
                                {"path": path, "reason": "device_path"})
        # Network paths are refused BEFORE any filesystem call: resolving or stat-ing `\\\\host\\share\\x`
        # makes Windows contact the host (SMB, then WebDAV over HTTP), which leaks the user's credentials
        # hash and can hang for many seconds. Allowed only when a configured root is on that very share.
        share = network_key(path)
        if share is not None and share not in self.root_shares:
            raise ToolError("ARGUMENT_INVALID", f"{arg}: network (UNC) paths are not allowed",
                            {"path": path, "reason": "network_path"})
        candidate = path if os.path.isabs(path) else os.path.join(self.root_display[0], path)
        # A symlink or junction on the way may point at a network share: realpath would follow it and
        # contact the host. Every link's stored target is read (never followed) and checked first.
        bad = check_links(candidate, self.root_shares)
        if bad is not None:
            what = {"network_link": "a link on the path points at a network location",
                    "link_loop": "too many links on the path",
                    "device_link": "a link on the path points at a device path",
                    "unreadable_link": "a link on the path cannot be read",
                    "uninspectable_path": "a folder on the path cannot be inspected"}[bad["reason"]]
            raise ToolError("OUTPUT_UNSAFE", f"{arg}: {what}; not allowed", {"path": path, **bad})
        try:
            real = os.path.realpath(candidate)
        except (OSError, ValueError) as exc:
            raise ToolError("ARGUMENT_INVALID", f"{arg} cannot be resolved: {exc}", {"path": path})
        canon = os.path.normcase(real)
        if not any(is_within(canon, r) for r in self.roots):
            raise ToolError("ARGUMENT_INVALID", f"{arg} is outside the allowed roots",
                            {"path": path, "reason": "outside_roots", "roots": self.root_display})
        try:
            st = os.stat(real)
        except FileNotFoundError:
            raise ToolError("INPUT_NOT_FOUND", f"no such file: {path}", {"path": path})
        except OSError as exc:
            raise ToolError("INPUT_UNREADABLE", f"cannot stat {path}: {exc.strerror or exc}", {"path": path})
        if not stat.S_ISREG(st.st_mode):
            raise ToolError("INPUT_NOT_A_FILE", f"not a regular file: {path}", {"path": path})
        if not os.access(real, os.R_OK):
            raise ToolError("INPUT_UNREADABLE", f"not readable: {path}", {"path": path})
        return real

    def in_roots(self, real: str) -> bool:
        canon = os.path.normcase(real)
        return any(is_within(canon, r) for r in self.roots)

    def open_input(self, path: object, arg: str = "path") -> "VerifiedInput":
        """Resolve and check `path`, open it once, and verify the *opened handle's* final path is inside
        a root. The returned object carries that verified path (what subprocesses get) and the file's
        identity, so a later swap (a link or junction put in place of a directory) is detected."""
        real = self.input_file(path, arg)
        try:
            fd = os.open(real, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except FileNotFoundError:
            raise ToolError("INPUT_NOT_FOUND", f"no such file: {path}", {"path": path})
        except OSError as exc:
            raise ToolError("INPUT_UNREADABLE", f"cannot open {path}: {exc.strerror or exc}", {"path": path})
        try:
            final = _final_path(fd) or real
            if not self.in_roots(final):
                raise ToolError("ARGUMENT_INVALID", f"{arg} is outside the allowed roots (resolved while opening)",
                                {"path": path, "reason": "outside_roots", "roots": self.root_display})
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ToolError("INPUT_NOT_A_FILE", f"not a regular file: {path}", {"path": path})
            head = os.read(fd, PROBE_BYTES)
            os.lseek(fd, 0, os.SEEK_SET)
            kind = reference_format(head, final)
            if kind is not None:
                raise ToolError("INPUT_UNSUPPORTED", f"{arg}: {kind} playlists, manifests and scripts are not read "
                                f"(ffmpeg would open the files they list)",
                                {"path": path, "reason": "reference_format", "format": kind})
            vi = VerifiedInput(given=path, path=final, fd=fd, ident=_ident(st))
            vi.verify()  # the path a subprocess will open is this same file, right now
            return vi
        except BaseException:
            os.close(fd)
            raise

    def relative_to_root(self, real: str) -> str:
        """POSIX path of `real` relative to the root that contains it."""
        canon = os.path.normcase(real)
        for r, disp in zip(self.roots, self.root_display):
            if is_within(canon, r):
                return os.path.relpath(real, disp).replace(os.sep, "/")
        raise ToolError("OUTPUT_UNSAFE", "path is outside the allowed roots")

    # ---------------------------------------------------------------- outputs
    def new_out_dir(self, tool: str) -> str:
        """Create and return a fresh sub-directory of --out. Write failures are exit-2 class errors."""
        try:
            os.makedirs(self.out, exist_ok=True)
        except OSError as exc:
            raise ToolError("OUTPUT_UNSAFE", f"cannot create the output directory: {exc.strerror or exc}",
                            {"out": self.out})
        if not os.path.isdir(self.out):
            raise ToolError("OUTPUT_UNSAFE", "the output path is not a directory", {"out": self.out})
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        for _ in range(5):
            name = f"{tool}-{stamp}-{secrets.token_hex(4)}"
            target = os.path.join(self.out, name)
            try:
                os.mkdir(target)
            except FileExistsError:
                continue
            except OSError as exc:
                raise ToolError("OUTPUT_UNSAFE", f"cannot create an output directory: {exc.strerror or exc}",
                                {"out": self.out})
            # refuse if something swapped the new directory for a link elsewhere
            if os.path.normcase(os.path.realpath(target)) != os.path.normcase(os.path.join(os.path.realpath(self.out), name)):
                raise ToolError("OUTPUT_UNSAFE", "the output directory resolved somewhere else", {"out": target})
            return target
        raise ToolError("OUTPUT_UNSAFE", "could not create a unique output directory", {"out": self.out})

    def is_inside_out(self, path: str) -> bool:
        return is_within(_canon(path), _canon(self.out))


def _ident(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _final_path(fd: int) -> str | None:
    """The path of the file an open descriptor refers to (links and junctions already resolved)."""
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
            k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
            h = msvcrt.get_osfhandle(fd)
            n = 1024
            while True:
                buf = ctypes.create_unicode_buffer(n)
                got = k32.GetFinalPathNameByHandleW(h, buf, n, 0)
                if got == 0:
                    return None
                if got < n:
                    break
                n = got + 1
            p = buf.value
            if p.startswith("\\\\?\\UNC\\"):
                return "\\\\" + p[8:]
            if p.startswith("\\\\?\\"):
                return p[4:]
            return p
        except Exception:
            return None
    if os.path.isdir("/proc/self/fd"):
        try:
            return os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            return None
    try:
        import fcntl
        if hasattr(fcntl, "F_GETPATH"):
            return fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0].decode()
    except Exception:
        return None
    return None


class VerifiedInput:
    """An input file held open for the whole call. `path` is the verified final path handed to
    subprocesses; `verify()` raises INPUT_CHANGED if that path no longer names the same, unmodified file."""

    def __init__(self, given: str, path: str, fd: int, ident: tuple) -> None:
        self.given = given
        self.path = path
        self.fd = fd
        self.ident = ident
        self._lock = threading.Lock()
        self._sha: str | None = None

    def verify(self) -> None:
        try:
            now = _ident(os.stat(self.path))
            held = _ident(os.fstat(self.fd))
        except OSError as exc:
            raise ToolError("INPUT_CHANGED", f"the input changed while it was being measured: {exc.strerror or exc}",
                            {"path": self.given})
        if now != self.ident or held != self.ident:
            raise ToolError("INPUT_CHANGED", "the input was replaced or modified while it was being measured; "
                                             "no result is reported", {"path": self.given})

    @property
    def size(self) -> int:
        return self.ident[2]

    def sha256(self, cancel: threading.Event | None = None) -> str:
        """SHA-256 of the held file (read through the open descriptor, not the path)."""
        with self._lock:
            if self._sha is None:
                h = hashlib.sha256()
                os.lseek(self.fd, 0, os.SEEK_SET)
                while True:
                    if cancel is not None and cancel.is_set():
                        from .common import Cancelled
                        raise Cancelled()
                    b = os.read(self.fd, 1 << 20)
                    if not b:
                        break
                    h.update(b)
                self._sha = h.hexdigest()
            return self._sha

    def close(self) -> None:
        if self.fd >= 0:
            try:
                os.close(self.fd)
            finally:
                self.fd = -1

    def __enter__(self) -> "VerifiedInput":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
