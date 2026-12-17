"""Network audit (stream net-audit): a symlink or junction under the evidence root that points at a network
share is refused before realpath/stat would follow it (Windows would contact the host over SMB). No host is
contacted: links are faked through os.lstat/os.readlink (creating a real symlink to a UNC target needs the
symlink privilege), sockets and DNS fail the test, and realpath through a fake link fails the test."""
from __future__ import annotations

import os
import socket
import stat
import sys
import time

import pytest

from evidence_core import paths as EP
from evidence_core._netpath import link_problem

UNC = r"\\192.0.2.10\share"
win_only = pytest.mark.skipif(sys.platform != "win32", reason="UNC paths and junctions are Windows-only")


class _FakeLink:
    def __init__(self, junction: bool = False) -> None:
        self.st_mode = (stat.S_IFDIR | 0o755) if junction else (stat.S_IFLNK | 0o777)
        self.st_reparse_tag = 0xA0000003 if junction else 0xA000000C


@pytest.fixture
def fake_links(monkeypatch):
    """install(links): make os.lstat/os.readlink report `links` (path -> target) as symlinks. Any socket
    connection, DNS lookup, filesystem call on a network path, or realpath through a fake link fails the
    test (it would follow the link to the share)."""
    def boom(*a, **k):
        raise AssertionError(f"network attempted: {a!r}")
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    real_lstat, real_readlink, real_realpath = os.lstat, os.readlink, os.path.realpath

    def install(links: dict[str, str], junction: bool = False):
        norm = {os.path.normcase(str(k)): v for k, v in links.items()}

        def check(p):
            s = os.fspath(p)
            if s.replace("/", "\\").startswith("\\\\"):
                raise AssertionError(f"filesystem call on a network path: {s!r}")
            return os.path.normcase(s)

        def lstat(p, *a, **k):
            return _FakeLink(junction) if check(p) in norm else real_lstat(p, *a, **k)

        def readlink(p, *a, **k):
            return norm[check(p)] if check(p) in norm else real_readlink(p, *a, **k)

        def realpath(p, *a, **k):
            s = os.path.normcase(os.path.abspath(os.fspath(p)))
            for link in norm:
                if s == link or s.startswith(link + os.sep):
                    raise AssertionError(f"realpath through the link {link!r}: it would follow it to the share")
            return real_realpath(p, *a, **k)
        monkeypatch.setattr(os, "lstat", lstat)
        monkeypatch.setattr(os, "readlink", readlink)
        monkeypatch.setattr(os.path, "realpath", realpath)
    return install


@win_only
@pytest.mark.parametrize("target", [UNC, "\\\\?\\UNC\\192.0.2.10\\share", "\\??\\UNC\\192.0.2.10\\share",
                                    "\\\\?\\GLOBALROOT\\Device\\Mup\\192.0.2.10\\share"])
@pytest.mark.parametrize("junction", [False, True])
def test_artifact_through_link_to_network_is_unsafe(tmp_path, fake_links, target, junction):
    root = EP.resolve_root(str(tmp_path))
    fake_links({os.path.join(root, "media"): target}, junction)
    t0 = time.perf_counter()
    with pytest.raises(EP.UnsafePathError, match="network or device"):
        EP.resolve_under_root(root, "media/clip.mp4")
    assert time.perf_counter() - t0 < 1.0


@win_only
def test_root_through_link_to_network_is_refused(tmp_path, fake_links):
    fake_links({str(tmp_path / "packet"): UNC})
    with pytest.raises(EP.UnsafePathError):
        EP.resolve_root(str(tmp_path / "packet"))
    with pytest.raises(EP.UnsafePathError):
        EP.resolve_root(UNC + "\\packet")


@win_only
def test_relative_link_chain_to_network(tmp_path, fake_links):
    (tmp_path / "sub").mkdir()
    root = EP.resolve_root(str(tmp_path))
    fake_links({os.path.join(root, "a"): "sub\\b", os.path.join(root, "sub", "b"): UNC})
    assert "network" in link_problem(os.path.join(root, "a", "x.bin"))


def test_local_link_loop_and_unreadable(tmp_path, fake_links):
    loop = str(tmp_path / "loop")
    fake_links({loop: loop})
    assert link_problem(os.path.join(loop, "x")) == "too many links"

    def bad(p):
        raise OSError(22, "unreadable")
    assert "cannot be read" in link_problem(os.path.join(loop, "x"), readlink=bad)


@win_only
def test_real_junction_inside_root_still_resolves(tmp_path):
    import _winapi
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "a.bin").write_bytes(b"x")
    _winapi.CreateJunction(str(tmp_path / "real"), str(tmp_path / "jn"))
    root = EP.resolve_root(str(tmp_path))
    assert os.path.normcase(EP.resolve_under_root(root, "jn/a.bin")) == \
        os.path.normcase(os.path.realpath(tmp_path / "real" / "a.bin"))
