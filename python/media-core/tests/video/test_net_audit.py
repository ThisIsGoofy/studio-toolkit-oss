"""Network audit (stream net-audit) for media-core: network paths are refused before any filesystem call,
and playlists / manifests / scripts that make ffmpeg open OTHER files are refused before ffmpeg runs.

No network host is contacted: the playlist tests use local files only (a playlist entry that is an
absolute local path outside the playlist's folder stands in for `\\\\host\\share\\seg.ts`: ffmpeg opens both
the same way, through its `file` protocol), and the network-path tests fail if any filesystem call or
subprocess is reached.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from media_core import _contracts as C
from media_core import cli
from media_core._netpath import network_path, reference_format

FF = os.environ.get("TIG_FFMPEG")
FP = os.environ.get("TIG_FFPROBE")


def _segment(tmp_path, ffmpeg):
    out = tmp_path / "outside"
    out.mkdir()
    seg = out / "seg.ts"
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=d=1:s=64x64:r=10", "-c:v", "mpeg2video", str(seg)], check=True, capture_output=True)
    return seg


def _playlist(folder, name, entry):
    folder.mkdir(exist_ok=True)
    p = folder / name
    p.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{entry}\n#EXT-X-ENDLIST\n", encoding="utf-8")
    return p


@pytest.mark.needs_ffmpeg
def test_ffmpeg_itself_opens_playlist_entries_outside_the_folder(tmp_path, ffmpeg, ffprobe):
    """Why the refusal exists: ffprobe on `file:<playlist>` opens an absolute entry anywhere (a UNC entry the
    same way, which is an SMB connection). http entries are stopped by ffmpeg's default whitelist."""
    seg = _segment(tmp_path, ffmpeg)
    pl = _playlist(tmp_path / "in", "clip.m3u8", str(seg))
    r = subprocess.run([ffprobe, "-hide_banner", "-loglevel", "verbose", "-show_entries", "format=format_name",
                        "-of", "json", "-i", "file:" + str(pl)], capture_output=True, text=True, timeout=60)
    assert "hls" in json.loads(r.stdout)["format"]["format_name"]
    # The log line differs by ffmpeg version: "Opening '<path>' for reading" (9.0 on Windows) or
    # "HLS request for url 'file:<path>'" (8.0 on Linux, 9.1 on macOS; CI 2026-12-17). Both show the open.
    assert (f"Opening '{seg}' for reading" in r.stderr or f"HLS request for url 'file:{seg}'" in r.stderr
            or f"HLS request for url '{seg}'" in r.stderr), r.stderr[-1500:]
    pl2 = _playlist(tmp_path / "in", "web.m3u8", "http://127.0.0.1:9/seg.ts")  # loopback discard port
    t0 = time.perf_counter()
    r2 = subprocess.run([ffprobe, "-hide_banner", "-loglevel", "verbose", "-i", "file:" + str(pl2)],
                        capture_output=True, text=True, timeout=60)
    assert "not on whitelist" in r2.stderr and time.perf_counter() - t0 < 5.0


@pytest.mark.needs_ffmpeg
@pytest.mark.parametrize("name", ["clip.m3u8", "clip.mp4"])
@pytest.mark.parametrize("command", ["probe", "scan", "audio-info", "loudness"])
def test_playlist_input_is_refused_before_ffmpeg_runs(tmp_path, ffmpeg, monkeypatch, capsys, name, command):
    seg = _segment(tmp_path, ffmpeg)
    pl = _playlist(tmp_path / "in", name, str(seg))
    launched: list = []
    real_popen = subprocess.Popen

    def popen(args, *a, **k):
        launched.append(args)
        return real_popen(args, *a, **k)
    monkeypatch.setattr(subprocess, "Popen", popen)
    rc = cli.main([command, str(pl), "--json"])
    err = json.loads(capsys.readouterr().out)
    assert rc == 2 and err["code"] == "INPUT_UNSUPPORTED"
    assert err["details"]["reason"] == "reference_format" and err["details"]["format"] == "hls"
    assert launched == []


@pytest.mark.parametrize("head,name,kind", [
    (b"#EXTM3U\n#EXTINF:1,\nx.ts\n", "a.bin", "hls"),
    (b"\xef\xbb\xbf  \r\n#extm3u\n", "a.mp4", "hls"),
    (b"ffconcat version 1.0\nfile a.mp4\n", "a.txt", "concat"),
    (b"v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\nc=IN IP4 127.0.0.1\r\n", "a.dat", "sdp"),
    (b'<?xml version="1.0"?>\n<MPD profiles="urn:mpeg:dash:profile:isoff-live:2011">', "a.xml", "dash"),
    (b'<?xml version="1.0"?><CompositionPlaylist xmlns="x"><ContentTitle>t</ContentTitle>', "a.xml", "imf"),
    (b"anything", "x.M3U8", "hls"),
    (b"anything", "x.avs", "avisynth"),
    (b"anything", "x.mpd", "dash"),
])
def test_reference_format_detection(head, name, kind):
    assert reference_format(head, name) == kind


@pytest.mark.parametrize("head", [b"\x00\x00\x00\x18ftypmp42", b"RIFF\x00\x00\x00\x00WAVEfmt ", b"\x1aE\xdf\xa3",
                                  b"ID3\x04" + b"#EXTM3U", b"text <MPD without a profile"])
def test_ordinary_media_is_not_a_reference_format(head):
    assert reference_format(head, "clip.mp4") is None


@pytest.mark.skipif(sys.platform != "win32", reason="UNC paths are network paths on Windows only")
@pytest.mark.parametrize("p", [r"\\192.0.2.10\share\x.mp4", "//192.0.2.10/share/x.mp4", r"\\?\UNC\192.0.2.10\s\x"])
def test_network_input_refused_before_any_filesystem_call(monkeypatch, p):
    calls: list[str] = []
    for name in ("stat", "lstat", "open", "access"):
        orig = getattr(C.os, name)
        monkeypatch.setattr(C.os, name, lambda *a, _n=name, _o=orig, **k: calls.append(_n) or _o(*a, **k))
    monkeypatch.setattr("builtins.open", lambda *a, **k: calls.append("open()") or (_ for _ in ()).throw(OSError()))
    t0 = time.perf_counter()
    with pytest.raises(C.MediaError) as ei:
        C.check_input_file(p)
    assert time.perf_counter() - t0 < 1.0 and calls == []
    assert ei.value.code == "ARGUMENT_INVALID" and ei.value.details["reason"] == "network_path"
    assert network_path(p)


def test_network_path_classification():
    assert not network_path("clip.mp4") and not network_path("C:/x/clip.mp4" if sys.platform == "win32" else "/x")
    if sys.platform == "win32":
        assert network_path("file://192.0.2.10/share/x")
    else:
        assert not network_path("//host/share/x")  # a local path on POSIX
