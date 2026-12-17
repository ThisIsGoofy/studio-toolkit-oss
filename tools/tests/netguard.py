"""Opt-in network guard for test runs (tests-only; never installed, never imported by package code).

Use as a pytest plugin from the repository root or a package folder:

    PYTHONPATH=<repo>/tools/tests python -m pytest -p netguard -q

While it is active it BLOCKS and RECORDS, instead of performing:

- socket connections, datagrams and DNS lookups to anything that is not loopback
  (`socket.connect/connect_ex/sendto/sendmsg`, `socket.getaddrinfo/gethostbyname*`; AF_UNIX and loopback
  are allowed, e.g. the AF_INET loopback pair Windows uses for `socket.socketpair()`);
- filesystem calls whose path names a network location: `\\\\host\\share`, `//host/share`,
  `\\\\?\\UNC\\...`, `\\??\\UNC\\...` and drive letters Windows reports as remote. On Windows these calls make
  the OS contact the host over SMB (then WebDAV/HTTP), so they are refused before they reach the OS
  (`OSError(ENETUNREACH)`): `open`, `os.open/stat/lstat/access/listdir/scandir/readlink/mkdir/...`,
  `os.path.realpath/exists/isfile/isdir/...`;
- subprocess launches whose arguments carry a network path or a network URL (`http://`, `rtmp://`, ...).

Every attempt is written as one JSON line to `$NETGUARD_LOG` (the plugin sets it to a temporary file and
puts `tools/tests/netguard_site` first on PYTHONPATH, so child Python processes started by the tests are
guarded and report to the same log). At the end of the run the attempts are listed, and the run fails
(exit status 1) unless `NETGUARD_STRICT=0`.

Limitations: code that is not Python (ffmpeg, lune, git) is only checked through its command line; a child
started with an explicit `env=` that drops PYTHONPATH is not guarded; C extensions that open files or
sockets themselves are not seen.
"""
from __future__ import annotations

import builtins
import errno
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import traceback

_ATTEMPTS: list[dict] = []
_LOCK = threading.Lock()
_INSTALLED = False
_IN_GUARD = threading.local()

_URL = re.compile(r"(?i)(?<![a-z0-9.\-])(?:https?|rtmp[a-z]*|rtsps?|rtp|srtp|udp|udplite|tcp|tls|dtls|ftp|sftp|"
                  r"gophers?|mmsh|mmst|srt|zmq|ipfs|ipns|icecast|smb|webdav|ws|wss|ldap|ssh|git)://")


# ----------------------------------------------------------------------------------- classification
def _as_text(p) -> str | None:
    if isinstance(p, int) or p is None:
        return None
    try:
        p = os.fspath(p)
    except TypeError:
        return None
    if isinstance(p, bytes):
        try:
            return os.fsdecode(p)
        except Exception:
            return None
    return p if isinstance(p, str) else None


def _remote_drive(letter: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") == 4  # DRIVE_REMOTE
    except Exception:
        return False


def is_network_path(p) -> bool:
    """True when `p` names a network location. Pure string work plus GetDriveTypeW for a drive letter
    (answered from the local redirector state)."""
    s = _as_text(p)
    if not s:
        return False
    if s[:7].lower() == "file://":  # file:///C:/x and file://localhost/x are local; file://host/share is not
        rest = s[7:]
        if rest.startswith("/"):
            s = rest[1:] if len(rest) > 2 and rest[2] == ":" else rest
        elif rest.lower().startswith("localhost/"):
            s = rest[9:]
        else:
            s = "//" + rest
    elif s[:5].lower() == "file:":
        s = s[5:]
    if sys.platform != "win32":
        return False  # a leading // is a local path on POSIX
    s = s.replace("/", "\\")
    low = s.lower()
    if low.startswith(("\\\\?\\unc\\", "\\??\\unc\\", "\\\\.\\unc\\")):
        return True
    if low.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        rest = s[4:]
        return len(rest) >= 2 and rest[1] == ":" and _remote_drive(rest[0])
    if s.startswith("\\\\"):
        return True
    if len(s) >= 2 and s[1] == ":" and s[0].isalpha():
        return _remote_drive(s[0])
    return False


def is_network_url(a) -> bool:
    """A command-line argument that names a non-loopback network URL (anywhere in it, e.g. `--x=http://h/`)
    or a network path."""
    s = _as_text(a)
    if not s:
        return False
    import urllib.parse
    for m in _URL.finditer(s):
        try:
            host = urllib.parse.urlsplit(s[m.start():]).hostname
        except ValueError:
            return True
        if not is_loopback_host(host or "unparsable.invalid"):
            return True
    return is_network_path(s) or is_network_path(s.split("=", 1)[1] if s.startswith("-") and "=" in s else "")


def is_loopback_host(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    host = str(host).strip("[]").split("%", 1)[0]
    if host in ("", "localhost") or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ----------------------------------------------------------------------------------- recording
_EXPECTED: list[list[dict]] = []  # stack of collectors for attempts a test makes on purpose


class expect:
    """Context manager for the guard's own tests: attempts inside it are collected in `.seen` and NOT
    reported as findings of the run (they are still blocked)."""

    def __enter__(self) -> "expect":
        self.seen: list[dict] = []
        with _LOCK:
            _EXPECTED.append(self.seen)
        return self

    def __exit__(self, *exc) -> None:
        with _LOCK:
            _EXPECTED.remove(self.seen)


def _record(kind: str, target: str) -> None:
    if getattr(_IN_GUARD, "busy", False):
        return
    with _LOCK:
        if _EXPECTED:
            _EXPECTED[-1].append({"kind": kind, "target": target})
            return
    _IN_GUARD.busy = True
    try:
        stack = [f"{f.filename}:{f.lineno} {f.name}" for f in traceback.extract_stack()[:-2]
                 if "netguard" not in f.filename][-6:]
        item = {"kind": kind, "target": target, "pid": os.getpid(),
                "test": os.environ.get("PYTEST_CURRENT_TEST", ""), "stack": stack}
        with _LOCK:
            _ATTEMPTS.append(item)
            log = os.environ.get("NETGUARD_LOG")
            if log:
                try:
                    with _ORIG_OPEN(log, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(item) + "\n")
                except OSError:
                    pass
    finally:
        _IN_GUARD.busy = False


def attempts() -> list[dict]:
    with _LOCK:
        return list(_ATTEMPTS)


def clear() -> None:
    with _LOCK:
        _ATTEMPTS.clear()


def _blocked(kind: str, target: str) -> OSError:
    _record(kind, target)
    return OSError(errno.ENETUNREACH, f"netguard: blocked {kind} to {target!r}")


# ----------------------------------------------------------------------------------- patches
_ORIG_OPEN = builtins.open
_PATCHED: list[tuple[object, str, object]] = []


def _patch(obj, name: str, make) -> None:
    orig = getattr(obj, name, None)
    if orig is None:
        return
    setattr(obj, name, make(orig))
    _PATCHED.append((obj, name, orig))


def _path_guard(kind: str, nargs: int = 1):
    def make(orig):
        def guarded(*a, **k):
            for p in a[:nargs]:
                if is_network_path(p):
                    raise _blocked(kind, _as_text(p) or "")
            for key in ("path", "file", "src", "dst"):
                if key in k and is_network_path(k[key]):
                    raise _blocked(kind, _as_text(k[key]) or "")
            return orig(*a, **k)
        guarded.__wrapped__ = orig
        return guarded
    return make


def _sock_addr_host(addr):
    if isinstance(addr, tuple) and addr:
        return addr[0]
    return None  # AF_UNIX path or similar


def _install_socket() -> None:
    def connect_guard(orig):
        def f(self, addr, *a, **k):
            if self.family in (socket.AF_INET, getattr(socket, "AF_INET6", -1)) and \
                    not is_loopback_host(_sock_addr_host(addr)):
                raise _blocked("socket.connect", repr(addr))
            return orig(self, addr, *a, **k)
        return f

    def sendto_guard(orig):
        def f(self, data, *rest):
            addr = rest[-1] if rest else None
            if addr is not None and self.family in (socket.AF_INET, getattr(socket, "AF_INET6", -1)) and \
                    not is_loopback_host(_sock_addr_host(addr)):
                raise _blocked("socket.sendto", repr(addr))
            return orig(self, data, *rest)
        return f

    def resolve_guard(kind):
        def make(orig):
            def f(host, *a, **k):
                if not is_loopback_host(host):
                    raise socket.gaierror(socket.EAI_NONAME, str(_blocked(kind, str(host))))
                return orig(host, *a, **k)
            return f
        return make

    _patch(socket.socket, "connect", connect_guard)
    _patch(socket.socket, "connect_ex", connect_guard)
    _patch(socket.socket, "sendto", sendto_guard)
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        _patch(socket, name, resolve_guard(f"dns.{name}"))
    # socket.create_connection looks up getaddrinfo through the module global: covered above.


def _install_fs() -> None:
    one = _path_guard("fs")
    two = _path_guard("fs", 2)
    _patch(builtins, "open", one)
    _patch(io, "open", one)
    for name in ("open", "stat", "lstat", "access", "listdir", "scandir", "readlink", "mkdir", "makedirs",
                 "remove", "unlink", "rmdir", "chdir", "utime", "chmod", "startfile"):
        _patch(os, name, one)
    for name in ("rename", "replace", "link"):
        _patch(os, name, two)

    def symlink_guard(orig):  # creating a link stores its target as a string: only the link's own path is touched
        def f(src, dst, *a, **k):
            if is_network_path(dst):
                raise _blocked("fs", _as_text(dst) or "")
            return orig(src, dst, *a, **k)
        return f
    _patch(os, "symlink", symlink_guard)
    import os.path as osp
    for name in ("realpath", "exists", "lexists", "isfile", "isdir", "islink", "isjunction", "ismount",
                 "getsize", "getmtime", "samefile"):
        _patch(osp, name, one if name != "samefile" else two)
    if sys.platform == "win32":
        import ntpath
        for name in ("_getfinalpathname", "_getfinalpathname_nonstrict", "_nt_readlink", "_readlink_deep"):
            _patch(ntpath, name, one)
    import shutil
    for name in ("copyfile", "copy", "copy2", "copytree", "move", "rmtree"):
        _patch(shutil, name, one if name == "rmtree" else two)


def _install_subprocess() -> None:
    def make(orig_init):
        def init(self, args, *a, **k):
            argv = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args)
            env = k.get("env")
            exe = os.path.basename(_as_text(k.get("executable") or (argv[0] if argv else "")) or "").lower()
            guarded_child = exe.startswith(("python", "py.exe")) and (env is None or "NETGUARD_LOG" in env)
            # a Python child of a guarded run is guarded itself (netguard_site/sitecustomize.py), so what it
            # does with its arguments is checked there; anything else is checked by its command line here
            for x in ([] if guarded_child else argv):
                if is_network_url(x):
                    raise _blocked("subprocess", _as_text(x) or "")
            exe = k.get("executable")
            if exe is not None and is_network_path(exe):
                raise _blocked("subprocess", _as_text(exe) or "")
            cwd = k.get("cwd")
            if cwd is not None and is_network_path(cwd):
                raise _blocked("subprocess", _as_text(cwd) or "")
            return orig_init(self, args, *a, **k)
        return init
    _patch(subprocess.Popen, "__init__", make)


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    _install_socket()
    _install_fs()
    _install_subprocess()


def uninstall() -> None:
    global _INSTALLED
    while _PATCHED:
        obj, name, orig = _PATCHED.pop()
        setattr(obj, name, orig)
    _INSTALLED = False


# ----------------------------------------------------------------------------------- pytest plugin
_SITE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "netguard_site")


def pytest_configure(config) -> None:
    import tempfile
    if not os.environ.get("NETGUARD_LOG"):
        fd, log = tempfile.mkstemp(prefix="netguard-", suffix=".jsonl")
        os.close(fd)
        os.environ["NETGUARD_LOG"] = log
        config._netguard_log_owned = True
    pp = os.environ.get("PYTHONPATH", "")
    if _SITE not in pp.split(os.pathsep):
        os.environ["PYTHONPATH"] = _SITE + (os.pathsep + pp if pp else "")
    install()


def _read_log() -> list[dict]:
    log = os.environ.get("NETGUARD_LOG")
    out: list[dict] = []
    if log and os.path.isfile(log):
        with _ORIG_OPEN(log, encoding="utf-8") as fh:
            for ln in fh:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    return out


def pytest_sessionfinish(session, exitstatus) -> None:
    found = _read_log()
    session.config._netguard_found = found
    if found and os.environ.get("NETGUARD_STRICT", "1") != "0" and exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:
    found = getattr(config, "_netguard_found", None)
    if found is None:
        found = _read_log()
    tr = terminalreporter
    if not found:
        tr.write_line("netguard: 0 network attempts (sockets to non-loopback, DNS, network paths, URL subprocesses)")
    else:
        tr.write_sep("=", f"netguard: {len(found)} blocked network attempt(s)", red=True)
        for it in found:
            tr.write_line(f"- [{it['kind']}] {it['target']}  pid={it['pid']}  test={it['test']}")
            for fr in it.get("stack", [])[-3:]:
                tr.write_line(f"      {fr}")
    if getattr(config, "_netguard_log_owned", False):
        try:
            os.remove(os.environ["NETGUARD_LOG"])
        except OSError:
            pass
