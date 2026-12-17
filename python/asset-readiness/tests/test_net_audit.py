"""Network audit (stream net-audit): a file reference inside an asset (glTF uri, OBJ mtllib, MTL map) that
reaches a symlink or junction pointing at a network share is refused before realpath/stat would follow it
(Windows would contact the host over SMB). No host is contacted: links are faked through
os.lstat/os.readlink, sockets and DNS fail the test, and realpath through a fake link fails the test."""
from __future__ import annotations

import os
import socket
import stat
import sys

import pytest

from asset_readiness.safepath import UnsafeReference, resolve_inside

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
@pytest.mark.parametrize("junction", [False, True])
def test_reference_through_link_to_network_is_refused(tmp_path, fake_links, junction):
    fake_links({str(tmp_path / "textures"): "\\\\?\\UNC\\192.0.2.10\\share"}, junction)
    with pytest.raises(UnsafeReference, match="network or device"):
        resolve_inside(str(tmp_path), "textures/albedo.png")


@win_only
def test_asset_folder_through_link_to_network_is_refused(tmp_path, fake_links):
    fake_links({str(tmp_path / "pack"): UNC})
    with pytest.raises(UnsafeReference):
        resolve_inside(str(tmp_path / "pack"), "albedo.png")


def test_ordinary_reference_still_resolves(tmp_path):
    (tmp_path / "tex").mkdir()
    (tmp_path / "tex" / "a.png").write_bytes(b"\x89PNG")
    assert os.path.normcase(resolve_inside(str(tmp_path), "tex/a.png")) == \
        os.path.normcase(os.path.realpath(tmp_path / "tex" / "a.png"))
