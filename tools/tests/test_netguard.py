"""Self-test of the opt-in network guard (tools/tests/netguard.py). No host is contacted: the guard
refuses before the OS call, which the timing bound (a real connect to the TEST-NET address 192.0.2.10
would wait for its timeout) and the guard's own error text confirm."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import netguard  # noqa: E402


@pytest.fixture(autouse=True)
def guard():
    was = netguard._INSTALLED
    netguard.install()
    yield
    if not was:
        netguard.uninstall()


def test_connect_to_testnet_is_blocked_before_the_os_call():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5)
    try:
        with netguard.expect() as ex:
            t0 = time.perf_counter()
            with pytest.raises(OSError, match="netguard"):
                s.connect(("192.0.2.10", 445))
            assert time.perf_counter() - t0 < 1.0
    finally:
        s.close()
    assert [a["kind"] for a in ex.seen] == ["socket.connect"]


def test_create_connection_and_dns_are_blocked():
    with netguard.expect() as ex:
        t0 = time.perf_counter()
        with pytest.raises(OSError):
            socket.create_connection(("192.0.2.10", 80), timeout=5)
        with pytest.raises(OSError):
            socket.getaddrinfo("example.invalid", 80)
        assert time.perf_counter() - t0 < 1.0
    assert {a["kind"] for a in ex.seen} >= {"dns.getaddrinfo"}


def test_loopback_and_socketpair_are_allowed():
    a, b = socket.socketpair()  # AF_INET loopback on Windows
    try:
        a.sendall(b"x")
        assert b.recv(1) == b"x"
    finally:
        a.close(), b.close()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    c = socket.create_connection(srv.getsockname(), timeout=5)
    c.close(), srv.close()
    assert socket.getaddrinfo("localhost", 80)


@pytest.mark.skipif(sys.platform != "win32", reason="UNC paths are network paths on Windows only")
@pytest.mark.parametrize("p", [r"\\192.0.2.10\share\x.mp4", "//192.0.2.10/share/x.mp4", r"\\?\UNC\192.0.2.10\share\x",
                               "file:\\\\192.0.2.10\\share\\x"])
def test_filesystem_calls_on_network_paths_are_blocked(p):
    with netguard.expect() as ex:
        t0 = time.perf_counter()
        for call in (lambda: open(p, "rb"), lambda: os.stat(p), lambda: os.path.realpath(p),
                     lambda: os.path.exists(p) or (_ for _ in ()).throw(OSError("x")), lambda: os.listdir(p),
                     lambda: Path(p).read_bytes()):
            with pytest.raises(OSError):
                call()
        assert time.perf_counter() - t0 < 1.0
    assert ex.seen and all(a["kind"] == "fs" for a in ex.seen)


def test_subprocess_with_network_argument_is_blocked():
    with netguard.expect() as ex:
        # not launched: the guard refuses before Popen looks for the program
        with pytest.raises(OSError, match="netguard"):
            subprocess.run(["ffprobe", "-i", "http://192.0.2.10/x.mp4"])
        with pytest.raises(OSError, match="netguard"):
            subprocess.run(["ffmpeg", "-i", "crypto+http://192.0.2.10/k"])
        if sys.platform == "win32":
            with pytest.raises(OSError, match="netguard"):
                subprocess.run(["ffprobe", "file:\\\\192.0.2.10\\share\\x.mp4"])
        # a Python child started with an env that drops the guard is checked by its command line too
        with pytest.raises(OSError, match="netguard"):
            subprocess.run([sys.executable, "-c", "pass", "http://192.0.2.10/x"], env={"PATH": os.environ.get("PATH", "")})
    assert len(ex.seen) >= 3
    r = subprocess.run([sys.executable, "-c", "pass", "http://127.0.0.1:9/v1"])  # loopback: allowed
    assert r.returncode == 0


def test_child_python_is_guarded_and_reports(tmp_path):
    log = tmp_path / "child.jsonl"
    env = dict(os.environ, NETGUARD_LOG=str(log),
               PYTHONPATH=str(HERE / "netguard_site") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    code = ("import socket\n"
            "try:\n    socket.create_connection(('192.0.2.10', 80), timeout=5)\n"
            "except OSError as e:\n    print('blocked' if 'netguard' in str(e) else 'other', e)\n")
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert time.perf_counter() - t0 < 10.0  # interpreter start-up; a real connect would wait 5 s more
    assert r.stdout.startswith("blocked"), r.stdout + r.stderr
    assert '"socket.connect"' in log.read_text(encoding="utf-8") or '"dns.' in log.read_text(encoding="utf-8")


def test_classification():
    assert netguard.is_loopback_host("127.0.0.1") and netguard.is_loopback_host("::1")
    assert netguard.is_loopback_host("localhost") and not netguard.is_loopback_host("192.0.2.10")
    assert netguard.is_network_url("rtmp://192.0.2.10/live") and netguard.is_network_url("crypto+http://192.0.2.10/k")
    assert not netguard.is_network_url("http://127.0.0.1:8080/v1") and not netguard.is_network_url("file:C:/x.mp4")
    assert not netguard.is_network_path("C:\\x") and not netguard.is_network_path("relative\\x")
    assert not netguard.is_network_url("file:///C:/x/src") and not netguard.is_network_url("file://localhost/C:/x")
    if sys.platform == "win32":
        assert netguard.is_network_url("file://192.0.2.10/share/x")
