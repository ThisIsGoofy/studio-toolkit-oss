"""Regression tests for security fixes F2 (easing cross-check is judged) and F4 (transport and
collect resource bounds), plus the Studio 0.751 [FLog::CreatorOutput] log format seen in the
first real run. Every fixture is generated here."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from synth import Seg, Spec, as_log, encode_chunks, make_dump
from test_collect import dumps_for, session_lines
from tweentrace_analyzer import collect as col
from tweentrace_analyzer.analyze import analyze_dumps
from tweentrace_analyzer.transport import MAX_TOTAL_CHUNKS, TransportError, decode_lines

ANALYZER = Path(__file__).resolve().parent.parent


def cli(*args, timeout=60):
    p = subprocess.run([sys.executable, "-m", "tweentrace_analyzer", *args], cwd=ANALYZER, capture_output=True,
                       timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")


# ------------------------------------------------------------------ F2

def _forged(style="Quad", direction="Out", physical=True):
    """A Linear tween whose dump claims another easing (and optionally a phone run)."""
    dump, _ = make_dump(Spec(segs=[Seg(style="Linear", direction="In")]))
    for t in dump["tweens"]:
        t["style"], t["direction"] = style, direction
    if physical:
        dump["meta"]["device_class"] = "physical"
        dump["meta"]["is_studio"] = False
    return dump


def _cross(result):
    return [c for s in result["scenarios"] for c in s["checks"] if c["name"].endswith(".easing_crosscheck")]


def test_sec_f2_forged_easing_fails_the_crosscheck(criteria):
    r = analyze_dumps([_forged()], criteria)
    cross = _cross(r)
    assert len(cross) == 1 and cross[0]["verdict"] == "FAIL", cross
    assert cross[0]["measured"] > criteria["easing_crosscheck_max"]
    assert r["summary"] == {"FAIL": 1}
    # the device class is reported as the dump's own claim, and the log as unauthenticated
    assert r["device_class"] == "physical" and r["device_class_source"] == "self-reported"
    assert r["log_authenticated"] is False


def test_sec_f2_forged_easing_cli(tmp_path):
    log = tmp_path / "forged.log"
    log.write_text(as_log(encode_chunks(_forged())), encoding="utf-8")
    code, out, _ = cli("analyze", str(log), "--json")
    env = json.loads(out)
    assert code == 0  # a FAIL verdict is in the result (CONTRACTS §9, no --fail-on-fail here)
    assert env["result"]["summary"] == {"FAIL": 1}
    assert [c["verdict"] for c in _cross(env["result"])] == ["FAIL"]


@pytest.mark.parametrize("style,direction", [("Linear", "In"), ("Quad", "Out"), ("Sine", "InOut"), ("Bounce", "Out")])
def test_sec_f2_honest_easing_passes_the_crosscheck(criteria, style, direction):
    dump, _ = make_dump(Spec(segs=[Seg(style=style, direction=direction)]))
    cross = _cross(analyze_dumps([dump], criteria))
    assert [c["verdict"] for c in cross] == ["PASS"]


def test_sec_f2_divergent_easings_use_their_own_documented_limit(criteria):
    # a Linear tween declared Elastic/InOut: judged against the wider documented limit
    r = analyze_dumps([_forged("Elastic", "InOut", physical=False)], criteria)
    cross = _cross(r)
    assert cross[0]["limit"] == criteria["easing_crosscheck_divergent_max"]
    assert criteria["easing_crosscheck_divergent_max"] > criteria["easing_crosscheck_max"]


# ------------------------------------------------------------------ F4 (a) and (b)

def test_sec_f4a_huge_total_is_refused_without_allocating(tmp_path):
    t0 = time.perf_counter()
    with pytest.raises(TransportError) as e:
        decode_lines(["TTRACE|r1|1/100000000|x|"])
    assert e.value.reason == "TOTAL_TOO_LARGE"
    assert time.perf_counter() - t0 < 1.0
    log = tmp_path / "dos.log"
    log.write_text("TTRACE|r1|1/100000000|x|\n", encoding="utf-8")
    code, out, _ = cli("analyze", str(log), "--json")
    env = json.loads(out)
    assert code == 2 and env["code"] == "INPUT_UNREADABLE" and env["details"]["reason"] == "TOTAL_TOO_LARGE"


def test_sec_f4a_missing_chunks_are_counted_not_listed():
    t0 = time.perf_counter()
    with pytest.raises(TransportError) as e:
        decode_lines([f"TTRACE|r1|1/{MAX_TOTAL_CHUNKS}|x|"])
    assert e.value.reason == "MISSING_CHUNKS"
    assert f"{MAX_TOTAL_CHUNKS - 1} missing" in str(e.value)
    assert len(str(e.value)) < 300
    assert time.perf_counter() - t0 < 2.0


def test_sec_f4b_bigint_total_is_input_error_not_internal(tmp_path):
    log = tmp_path / "bigint.log"
    log.write_text("TTRACE|r1|1/" + "9" * 5000 + "|x|\n", encoding="utf-8")
    code, out, err = cli("analyze", str(log), "--json")
    env = json.loads(out)
    assert code == 2, err
    assert env["code"] == "INPUT_UNREADABLE" and env["details"]["reason"] == "TOTAL_TOO_LARGE"
    assert "Traceback" not in err


# ------------------------------------------------------------------ F4 (c)

def _naive_lines(sessions, lines):
    return {s.session: [l for l in lines if f"TTRACE|{s.session}-" in l or f"|{s.session}|" in l and "TTRACE-" in l]
            for s in sessions}


def test_sec_f4c_find_sessions_is_one_pass():
    lines = [f"TTRACE-START|s{i}|1|desktop-studio|all" for i in range(16000)]
    t0 = time.perf_counter()
    found = col.find_sessions(Path("x.log"), lines)
    assert time.perf_counter() - t0 < 2.0  # was ~20 s (O(sessions x lines))
    assert len(found) == 16000 and all(len(s.lines) == 1 for s in found)


def test_sec_f4c_one_pass_keeps_the_same_lines():
    a, b = dumps_for("aaa-111", 2), dumps_for("aaa", 2)   # one id is a dash-prefix of the other
    lines = session_lines("aaa-111", a) + ["noise |aaa| TTRACE-X"] + session_lines("aaa", b)
    found = col.find_sessions(Path("x.log"), lines)
    want = _naive_lines(found, lines)
    assert {s.session: s.lines for s in found} == want
    assert all(s.lines for s in found)


def test_sec_f4c_log_over_the_cap_is_resource_limit(tmp_path):
    log = tmp_path / "big.log"
    lines = session_lines("ccc333", dumps_for("ccc333", 1))
    log.write_text("\n".join(lines) + "\n" + "x" * (2 * 1024 * 1024) + "\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    code, out, _ = cli("collect", "--log", str(log), "--out", str(out_dir), "--timeout", "0", "--max-log-mb", "1",
                       "--json")
    env = json.loads(out)
    assert code == 6 and env["code"] == "RESOURCE_LIMIT", out
    code, out, _ = cli("analyze", str(log), "--max-log-mb", "1", "--json")
    assert code == 6 and json.loads(out)["code"] == "RESOURCE_LIMIT"
    # under the cap it works
    code, out, _ = cli("collect", "--log", str(log), "--out", str(out_dir), "--timeout", "0", "--json")
    assert code == 0, out


# ------------------------------------------------------------------ real run: [FLog::CreatorOutput]

def test_creatoroutput_log_lines_are_collected(tmp_path):
    """Studio 0.751 writes print output as '<iso>,<secs>,<thread>,<n>,Info [FLog::CreatorOutput] ...'
    (first real run, 2026-12-16). collect searches for its markers anywhere in a line, so this
    format needs no special case; this test pins that."""
    ts = "2026-12-16T18:36:29.421Z,38.421803,13ec0,6,Info [FLog::CreatorOutput] "
    lines = session_lines("e6286356", dumps_for("e6286356", 2))
    text = "\n".join(["2026-12-16T18:36:28.613Z,37.613087,162d0,6,Info [FLog::AutoSaveDelayOnUserInputLog] x"]
                     + [ts + l for l in lines]) + "\n"
    log = tmp_path / "studio.log"
    log.write_text(text, encoding="utf-8")
    s = col.pick_session([log], None)
    assert s is not None and s.session == "e6286356" and s.done is not None
    dumps, problems = col.decode_session(s)
    assert problems == [] and sorted(dumps) == ["e6286356-001", "e6286356-002"]


# ------------------------------------------------------------------ F7: launch.ps1 (dry runs only: Studio never starts)

import os
import shutil

KIT = ANALYZER.parent
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
needs_ps = pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")


def _lune():
    p = os.environ.get("TIG_LUNE")
    return p if p and Path(p).is_file() else None


def ps(*args, extra_env=None):
    e = dict(os.environ)
    e["TIG_LUNE"] = _lune() or ""
    e["TIG_PYTHON"] = sys.executable
    e.update(extra_env or {})
    p = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(KIT / "launch.ps1"), *args], capture_output=True, env=e, timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


@needs_ps
@pytest.mark.parametrize("flag", ["-Out", "-Log", "-Lune", "-Python"])
@pytest.mark.parametrize("bad", ["out dir\\", 'q"x'])
def test_sec_f7_path_params_with_trailing_backslash_or_quote_are_refused(tmp_path, flag, bad):
    code, out, err = ps("-DryRun", flag, str(tmp_path) + "\\" + bad, "-Timeout", "5")
    assert code == 2, out + err
    assert ("must not end with a backslash" in err) or ("must not contain a double quote" in err), err
    assert not (tmp_path / "out dir").exists()


def test_sec_f7_launcher_does_not_open_the_rbxl_by_association():
    text = (KIT / "launch.ps1").read_text(encoding="ascii")
    assert "Start-Process -FilePath $Place" not in text
    assert "-task EditFile -localPlaceFile" in text and "TIG_STUDIO" in text and "Roblox\\Versions" in text


@needs_ps
@pytest.mark.skipif(_lune() is None, reason="TIG_LUNE does not name a Lune binary")
def test_sec_f7_dry_run_names_the_studio_it_would_start(tmp_path):
    fake = tmp_path / "Studio Dir" / "RobloxStudioBeta.exe"
    fake.parent.mkdir()
    fake.write_bytes(b"")  # never run: -DryRun
    code, out, err = ps("-DryRun", "-Timeout", "5", extra_env={"TIG_STUDIO": str(fake)})
    assert code == 0, out + err
    assert f'would run: "{fake}" -task EditFile -localPlaceFile "' in out, out
    assert "tweentrace-desktop.rbxl\"" in out


@needs_ps
@pytest.mark.skipif(_lune() is None, reason="TIG_LUNE does not name a Lune binary")
def test_sec_f7_dry_run_finds_newest_version_under_localappdata(tmp_path):
    versions = tmp_path / "Roblox" / "Versions"
    old, new = versions / "version-old" / "RobloxStudioBeta.exe", versions / "version-new" / "RobloxStudioBeta.exe"
    for p in (old, new):
        p.parent.mkdir(parents=True)
        p.write_bytes(b"")
    now = time.time()
    os.utime(old, (now - 1000, now - 1000))
    os.utime(new, (now, now))
    code, out, err = ps("-DryRun", "-Timeout", "5", extra_env={"TIG_STUDIO": "", "LOCALAPPDATA": str(tmp_path)})
    assert code == 0, out + err
    assert f'"{new}" -task EditFile' in out, out


@needs_ps
@pytest.mark.skipif(_lune() is None, reason="TIG_LUNE does not name a Lune binary")
def test_sec_f7_no_studio_found_tells_the_user_and_still_collects(tmp_path):
    from test_collect import as_studio_log, dumps_for, session_lines
    log = tmp_path / "studio.log"
    log.write_text(as_studio_log(session_lines("lnch08", dumps_for("lnch08", 1))), encoding="utf-8")
    code, out, err = ps("-DryRun", "-Log", str(log), "-Out", str(tmp_path / "res"), "-Timeout", "5",
                        extra_env={"TIG_STUDIO": str(tmp_path / "missing.exe")})
    assert code == 0, out + err
    assert "File > Open from File..." in out and "TIG_STUDIO is set but is not a file" in out
    assert (tmp_path / "res" / "tweentrace-lnch08-summary.md").is_file()
