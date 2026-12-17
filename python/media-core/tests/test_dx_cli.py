"""DX fixes for the tig-media command line (fresh-clone evaluation, items 6 and 11).

- JSON inputs (`av-offset --visual-events`) are read as UTF-8 with or without a BOM and as UTF-16
  (Windows PowerShell 5.1's `>` writes UTF-16LE with a BOM), not refused as "not a readable JSON file";
- `--out FILE` writes the JSON result, so no shell redirect is needed (refused if FILE exists unless
  --overwrite, checked before the measurement); commands whose --out is a folder keep it;
- `--json` is accepted before the command too (`tig-media --json probe x`), as in tig-evidence and tig-kb;
- human-readable errors carry the error code (`error: INPUT_NOT_FOUND: ...`), as the other tools print it.
Bare WAV inputs are read without ffmpeg, so these tests need no external tool.
"""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def run(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=str(SRC))
    return subprocess.run([sys.executable, "-m", "media_core", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


@pytest.fixture
def click(tmp_path) -> Path:
    """1 s mono WAV, silent but for a 50 ms 1 kHz tone at 0.5 s."""
    fs, p = 48000, tmp_path / "click.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes(b"".join(struct.pack("<h", int(20000 * math.sin(2 * math.pi * 1000 * n / fs))
                                           if 24000 <= n < 26400 else 0) for n in range(fs)))
    return p


EVENTS = {"schema": "tig.media-result/v0", "result": {"events": [{"start": 0.5, "end": 0.6}]}}
ENCODINGS = {
    "utf-8": lambda t: t.encode("utf-8"),
    "utf-8-bom": lambda t: b"\xef\xbb\xbf" + t.encode("utf-8"),
    "utf-16-le-bom (PowerShell 5.1 >)": lambda t: t.encode("utf-16"),  # BOM + native order (LE here)
    "utf-16-be-bom": lambda t: b"\xfe\xff" + t.encode("utf-16-be"),
    "utf-16-le-no-bom": lambda t: t.encode("utf-16-le"),
}


# ------------------------------------------------------------------ JSON inputs: BOMs and UTF-16

@pytest.mark.parametrize("enc", list(ENCODINGS))
def test_visual_events_json_any_encoding(tmp_path, click, enc):
    ev = tmp_path / "events.json"
    ev.write_bytes(ENCODINGS[enc](json.dumps(EVENTS, indent=2) + "\r\n"))
    r = run("av-offset", str(click), "--visual-events", str(ev), "--json", cwd=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    doc = json.loads(r.stdout)
    assert doc["params"]["visual_count"] == 1


def test_decode_json_bytes_unit():
    sys.path.insert(0, str(SRC))
    try:
        from media_core._contracts import decode_json_bytes
    finally:
        sys.path.remove(str(SRC))
    text = '{"a": "مكان"}'
    for enc, f in ENCODINGS.items():
        assert json.loads(decode_json_bytes(f(text))) == {"a": "مكان"}, enc
    with pytest.raises(UnicodeDecodeError):
        decode_json_bytes(b"\xff\x00\xd8")  # odd-length UTF-16 without a BOM: still an error, never guessed


def test_garbage_json_is_still_argument_invalid(tmp_path, click):
    ev = tmp_path / "events.json"
    ev.write_bytes(b"\x80\x81 not json")
    r = run("av-offset", str(click), "--visual-events", str(ev), "--json", cwd=tmp_path)
    assert r.returncode == 2 and json.loads(r.stdout)["code"] == "ARGUMENT_INVALID"


# ------------------------------------------------------------------ --out FILE

def test_out_file_writes_the_result(tmp_path, click):
    out = tmp_path / "sub dir" / "مكان.json"
    r = run("audio-info", str(click), "--out", str(out), cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    raw = out.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and raw.endswith(b"\n")
    doc = json.loads(raw.decode("utf-8"))
    assert doc["schema"] == "tig.media-result/v0" and doc["command"] == "audio-info"
    assert r.stdout.strip() and not r.stdout.lstrip().startswith("{"), "stdout keeps the human text without --json"
    # with --json: the same object on stdout and in the file
    out2 = tmp_path / "two.json"
    r = run("audio-info", str(click), "--json", "--out", str(out2), cwd=tmp_path)
    assert r.returncode == 0 and json.loads(r.stdout) == json.loads(out2.read_text(encoding="utf-8"))


def test_out_file_exists_refused_before_measuring_then_overwrite(tmp_path, click):
    out = tmp_path / "r.json"
    out.write_text("keep me", encoding="utf-8")
    r = run("loudness", str(click), "--out", str(out), "--json", cwd=tmp_path)
    assert r.returncode == 2 and json.loads(r.stdout)["code"] == "OUTPUT_EXISTS"
    assert out.read_text(encoding="utf-8") == "keep me"
    r = run("loudness", str(click), "--out", str(out), "--overwrite", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["command"] == "loudness"


def test_out_file_that_is_a_folder_is_refused(tmp_path, click):
    r = run("audio-info", str(click), "--out", str(tmp_path), "--overwrite", "--json", cwd=tmp_path)
    assert r.returncode == 2 and json.loads(r.stdout)["code"] == "OUTPUT_UNSAFE"


def test_out_file_not_written_on_error(tmp_path):
    out = tmp_path / "r.json"
    r = run("audio-info", str(tmp_path / "missing.wav"), "--out", str(out), "--json", cwd=tmp_path)
    assert r.returncode == 2 and not out.exists()


def test_every_command_can_write_its_json_without_a_redirect(tmp_path):
    """Every command has --out: a FILE for its JSON result, or the folder it already writes into."""
    sys.path.insert(0, str(SRC))
    try:
        from media_core import cli
        cmds = cli._load_commands()
        parser = cli.build_parser(cmds)
    finally:
        sys.path.remove(str(SRC))
    sub = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction")
    assert set(sub.choices) == set(cmds)
    for name, sp in sub.choices.items():
        out = [a for a in sp._actions if "--out" in a.option_strings]
        assert len(out) == 1, name
        if out[0].dest == "_out_file":
            assert out[0].metavar == "FILE" and any("--overwrite" in a.option_strings for a in sp._actions), name
        else:
            assert name in ("sheet", "frames"), f"{name}: --out is neither FILE nor its known output folder"


# ------------------------------------------------------------------ --json position, coded text errors

def test_json_before_the_command(tmp_path, click):
    r = run("--json", "audio-info", str(click), cwd=tmp_path)
    assert r.returncode == 0 and json.loads(r.stdout)["command"] == "audio-info"
    r = run("--json", "audio-info", str(tmp_path / "nope.wav"), cwd=tmp_path)
    assert r.returncode == 2 and json.loads(r.stdout)["code"] == "INPUT_NOT_FOUND"


def test_text_errors_carry_the_code(tmp_path):
    r = run("audio-info", str(tmp_path / "nope.wav"), cwd=tmp_path)
    assert r.returncode == 2
    assert "error: INPUT_NOT_FOUND: " in r.stderr
