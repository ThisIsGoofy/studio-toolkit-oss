"""Network audit (stream net-audit): links inside a root that point at a network share, mapped network
drives, and ffmpeg reference formats (HLS / DASH / IMF / concat playlists) that open other files.

No test here contacts a network host. Link targets use the TEST-NET address 192.0.2.10; every test that
could reach the network blocks `socket` connections and DNS, and the link tests also make `realpath`
fail the test if it is reached, so a regression shows up as a failure rather than as an SMB attempt.
Creating a real symlink to `\\\\192.0.2.10\\share` needs the symlink privilege (or Developer Mode): when
it is missing those tests use a fake `lstat`/`readlink` instead, and the real-link test is skipped.
"""
from __future__ import annotations

import os
import socket
import stat
import sys
import time

import pytest

from video_mcp import paths as P
from video_mcp.errors import ToolError

UNC = r"\\192.0.2.10\share"
win_only = pytest.mark.skipif(sys.platform != "win32", reason="UNC paths and junctions are Windows-only")


class _FakeLink:
    """lstat result for a link: a symlink (S_IFLNK) or a junction (directory + mount-point reparse tag)."""

    def __init__(self, junction: bool = False) -> None:
        self.st_mode = (stat.S_IFDIR | 0o755) if junction else (stat.S_IFLNK | 0o777)
        self.st_reparse_tag = 0xA0000003 if junction else 0xA000000C
        self.st_file_attributes = 0x410 if junction else 0x400


@pytest.fixture
def no_network(monkeypatch):
    """Any socket connection or DNS lookup to a non-loopback host fails the test before it happens."""
    hits: list[str] = []

    def connect(self, addr, *a, **k):
        hits.append(repr(addr))
        raise AssertionError(f"network connection attempted: {addr!r}")

    def lookup(host, *a, **k):
        hits.append(str(host))
        raise AssertionError(f"DNS lookup attempted: {host!r}")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(socket, "create_connection", lambda addr, *a, **k: connect(None, addr))
    return hits


def _fake_links(monkeypatch, links: dict[str, tuple[str, bool]]):
    """Make `os.lstat` / `os.readlink` report the given paths as links (path -> (target, is_junction)).
    Any filesystem call on a network path, and any realpath call, fails the test."""
    real_lstat, real_readlink, real_realpath = os.lstat, os.readlink, os.path.realpath
    calls: list[tuple[str, str]] = []
    norm = {os.path.normcase(k): v for k, v in links.items()}

    def guard(name, p):
        s = os.fspath(p)
        calls.append((name, s))
        if P.network_share(s) is not None:
            raise AssertionError(f"{name} reached the network path {s!r}")

    def lstat(p, *a, **k):
        guard("lstat", p)
        if os.path.normcase(os.fspath(p)) in norm:
            return _FakeLink(norm[os.path.normcase(os.fspath(p))][1])
        return real_lstat(p, *a, **k)

    def readlink(p, *a, **k):
        guard("readlink", p)
        if os.path.normcase(os.fspath(p)) in norm:
            return norm[os.path.normcase(os.fspath(p))][0]
        return real_readlink(p, *a, **k)

    def realpath(p, *a, **k):
        guard("realpath", p)
        s = os.path.normcase(os.path.abspath(os.fspath(p)))
        for link in norm:
            if s == link or s.startswith(link + os.sep):
                raise AssertionError(f"realpath was called on a path through the link {link!r}: it would follow it")
        return real_realpath(p, *a, **k)

    monkeypatch.setattr(P.os, "lstat", lstat)
    monkeypatch.setattr(P.os, "readlink", readlink)
    monkeypatch.setattr(P.os.path, "realpath", realpath)
    return calls


# --------------------------------------------------------------------------- 1. links to network shares
@win_only
@pytest.mark.parametrize("target,junction", [
    (UNC, False),                              # what os.readlink gives for a print name
    ("\\\\?\\UNC\\192.0.2.10\\share", False),  # substitute name, Win32 form
    ("\\??\\UNC\\192.0.2.10\\share", True),    # raw NT form (a crafted mount point)
    ("//192.0.2.10/share", False),
])
def test_link_inside_root_to_unc_is_refused_before_realpath(tmp_path, monkeypatch, no_network, target, junction):
    sb = P.Sandbox([str(tmp_path)], None)
    link = str(tmp_path / "media")
    calls = _fake_links(monkeypatch, {link: (target, junction)})
    t0 = time.perf_counter()
    with pytest.raises(ToolError) as ei:
        sb.input_file(os.path.join(link, "x.mp4"))
    assert time.perf_counter() - t0 < 1.0
    assert ei.value.code == "OUTPUT_UNSAFE" and ei.value.details["reason"] == "network_link"
    assert P.network_share(ei.value.details["target"]) == ("192.0.2.10", "share")
    assert not any(n == "realpath" for n, _ in calls)
    assert no_network == []


@win_only
def test_relative_link_chain_ending_at_unc_is_refused(tmp_path, monkeypatch, no_network):
    (tmp_path / "sub").mkdir()
    sb = P.Sandbox([str(tmp_path)], None)
    a, b = str(tmp_path / "a"), str(tmp_path / "sub" / "b")
    _fake_links(monkeypatch, {a: ("sub\\b", False), b: (UNC + "\\deep", False)})
    with pytest.raises(ToolError) as ei:
        sb.input_file("a/x.mp4")  # relative to the first root
    assert ei.value.details["reason"] == "network_link" and ei.value.details["at"].lower() == b.lower()
    assert no_network == []


@win_only
def test_link_to_dotdot_then_unc_in_target(tmp_path, monkeypatch, no_network):
    sb = P.Sandbox([str(tmp_path)], None)
    link = str(tmp_path / "l")
    _fake_links(monkeypatch, {link: ("..\\..\\" + UNC.lstrip("\\"), False)})  # relative: stays local
    # `..\..\192.0.2.10\share` is a LOCAL relative path, not a share: not refused as network
    assert P.check_links(os.path.join(link, "x"), sb.root_shares) is None


def test_link_loop_is_refused(tmp_path, monkeypatch, no_network):
    link = str(tmp_path / "loop")
    _fake_links(monkeypatch, {link: (link, False)})
    bad = P.check_links(os.path.join(link, "x"), set())
    assert bad is not None and bad["reason"] == "link_loop"


def test_unreadable_link_is_refused(tmp_path, monkeypatch):
    link = str(tmp_path / "odd")
    monkeypatch.setattr(P.os, "lstat", lambda p, *a, **k: _FakeLink(True) if os.fspath(p) == link else os.stat(p))

    def readlink(p, *a, **k):
        raise OSError(22, "not a name-surrogate we can read")
    bad = P.check_links(os.path.join(link, "x"), set(), readlink=readlink)
    assert bad is not None and bad["reason"] == "unreadable_link"


@win_only
def test_link_to_allowed_share_is_followed_as_a_string(tmp_path, monkeypatch, no_network):
    link = str(tmp_path / "media")

    def lstat(p, *a, **k):
        if os.path.normcase(os.fspath(p)) == os.path.normcase(link):
            return _FakeLink()
        if P.network_share(os.fspath(p)) is not None:
            raise FileNotFoundError(p)  # stand-in for the share: never touched for real
        return os.stat(p)
    allowed = {("192.0.2.10", "share")}
    assert P.check_links(os.path.join(link, "x.mp4"), allowed, lstat=lstat, readlink=lambda p: UNC) is None
    assert P.check_links(os.path.join(link, "x.mp4"), set(), lstat=lstat, readlink=lambda p: UNC)["reason"] \
        == "network_link"


@win_only
def test_real_junction_inside_root_still_works(tmp_path, no_network):
    import _winapi
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "clip.bin").write_bytes(b"x")
    _winapi.CreateJunction(str(tmp_path / "real"), str(tmp_path / "jn"))
    assert os.readlink(tmp_path / "jn").startswith("\\\\?\\")
    sb = P.Sandbox([str(tmp_path)], None)
    got = sb.input_file(str(tmp_path / "jn" / "clip.bin"))
    assert os.path.normcase(got) == os.path.normcase(os.path.realpath(tmp_path / "real" / "clip.bin"))


@win_only
def test_real_junction_out_of_root_still_refused_as_outside(tmp_path, no_network):
    import _winapi
    root, other = tmp_path / "root", tmp_path / "other"
    root.mkdir(), other.mkdir()
    (other / "clip.bin").write_bytes(b"x")
    _winapi.CreateJunction(str(other), str(root / "jn"))
    sb = P.Sandbox([str(root)], None)
    with pytest.raises(ToolError) as ei:
        sb.input_file(str(root / "jn" / "clip.bin"))
    assert ei.value.details["reason"] == "outside_roots"


@win_only
def test_real_symlink_to_unc_if_the_os_allows_creating_it(tmp_path, monkeypatch, no_network):
    link = tmp_path / "share-link"
    try:
        os.symlink(UNC, link, target_is_directory=True)  # creating a link does not open its target
    except OSError as exc:
        pytest.skip(f"cannot create a symlink here (needs the symlink privilege or Developer Mode): {exc}")
    sb = P.Sandbox([str(tmp_path)], None)
    real_realpath = os.path.realpath

    def realpath(p, *a, **k):
        raise AssertionError("realpath reached: it would follow the link to the share")
    monkeypatch.setattr(P.os.path, "realpath", realpath)
    t0 = time.perf_counter()
    with pytest.raises(ToolError) as ei:
        sb.input_file(str(link / "x.mp4"))
    assert time.perf_counter() - t0 < 1.0 and ei.value.details["reason"] == "network_link"
    monkeypatch.setattr(P.os.path, "realpath", real_realpath)


# --------------------------------------------------------------------------- 2. mapped network drives
@win_only
def test_mapped_network_drive_input_is_refused_before_any_call(tmp_path, monkeypatch, no_network):
    sb = P.Sandbox([str(tmp_path)], None)
    monkeypatch.setattr(P, "_remote_drive", lambda p: "q" if p[:2].lower() == "q:" else None)
    calls = _fake_links(monkeypatch, {})
    with pytest.raises(ToolError) as ei:
        sb.input_file(r"Q:\clips\x.mp4")
    assert ei.value.details["reason"] == "network_path" and calls == []


@win_only
def test_link_to_mapped_network_drive_is_refused(tmp_path, monkeypatch, no_network):
    sb = P.Sandbox([str(tmp_path)], None)
    monkeypatch.setattr(P, "_remote_drive", lambda p: "q" if p[:2].lower() == "q:" else None)
    link = str(tmp_path / "m")
    _fake_links(monkeypatch, {link: ("\\\\?\\Q:\\clips", False)})
    with pytest.raises(ToolError) as ei:
        sb.input_file(os.path.join(link, "x.mp4"))
    assert ei.value.details["reason"] == "network_link" and ei.value.details["target"] == "Q:\\clips"


def test_link_target_path_forms():
    if sys.platform == "win32":
        assert P.link_target_path("\\\\?\\UNC\\h\\s\\x") == "\\\\h\\s\\x"
        assert P.link_target_path("\\??\\unc\\h\\s") == "\\\\h\\s"
        assert P.link_target_path("\\\\?\\C:\\x") == "C:\\x"
        assert P.link_target_path("\\\\?\\Volume{1234}\\x") == "\\\\?\\Volume{1234}\\x"
        bad = P.check_links("C:\\v\\x", set(), lstat=lambda p: _FakeLink(True) if p.lower() == "c:\\v" else os.stat(p),
                            readlink=lambda p: "\\\\?\\GLOBALROOT\\Device\\Mup\\192.0.2.10\\share")
        assert bad["reason"] == "device_link"
    assert P.link_target_path("rel/x") in ("rel/x", "rel\\x")


# --------------------------------------------------------------------------- 3. ffmpeg reference formats
def _playlist(folder, name, entry):
    p = folder / name
    p.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{entry}\n#EXT-X-ENDLIST\n", encoding="utf-8")
    return p


@pytest.mark.parametrize("name", ["clip.m3u8", "clip.mp4", "clip.m3u"])
def test_playlist_inside_root_is_refused_before_ffmpeg(tmp_path, no_network, name):
    root = tmp_path / "root"
    root.mkdir()
    entry = UNC + "\\seg.ts" if sys.platform == "win32" else "/etc/hostname"  # never opened: refused first
    pl = _playlist(root, name, entry)
    sb = P.Sandbox([str(root)], None)
    with pytest.raises(ToolError) as ei:
        sb.open_input(str(pl))
    assert ei.value.code == "INPUT_UNSUPPORTED"
    assert ei.value.details["reason"] == "reference_format" and ei.value.details["format"] == "hls"


@pytest.mark.parametrize("body,kind", [
    (b'<?xml version="1.0"?><MPD profiles="urn:mpeg:dash:profile:isoff-on-demand:2011"><BaseURL>'
     b'\\\\192.0.2.10\\share\\</BaseURL></MPD>', "dash"),
    (b"<CompositionPlaylist><ContentTitle>x</ContentTitle></CompositionPlaylist>", "imf"),
    (b"ffconcat version 1.0\nfile seg.ts\n", "concat"),
    (b"v=0\r\nc=IN IP4 192.0.2.10\r\nm=video 5004 RTP/AVP 96\r\n", "sdp"),
])
def test_other_reference_formats_refused(tmp_path, no_network, body, kind):
    (tmp_path / "x.bin").write_bytes(body)
    with pytest.raises(ToolError) as ei:
        P.Sandbox([str(tmp_path)], None).open_input(str(tmp_path / "x.bin"))
    assert ei.value.details["format"] == kind


def test_ordinary_file_still_opens_and_hashes_from_the_start(tmp_path, no_network):
    data = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 10
    (tmp_path / "ok.mp4").write_bytes(data)
    import hashlib
    with P.Sandbox([str(tmp_path)], None).open_input("ok.mp4") as vi:
        assert vi.sha256() == hashlib.sha256(data).hexdigest()  # the sniff read did not move the hash start
