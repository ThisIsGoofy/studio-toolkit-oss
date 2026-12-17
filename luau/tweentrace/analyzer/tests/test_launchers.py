"""The launchers' non-opening parts: build, exact path, collect.

Every run here uses the dry-run flag (or the physical pass, which never
opens anything), so Studio is never started. With --log the collector reads
a synthetic log instead of waiting for Studio."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import lune_path
from test_collect import as_studio_log, dumps_for, session_lines

KIT = Path(__file__).resolve().parent.parent.parent
pytestmark = pytest.mark.needs_lune
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
SH = shutil.which("bash") or shutil.which("sh")
if SH and sys.platform == "win32" and "system32" in SH.lower():
    SH = None  # the WSL launcher runs in another system; use Git Bash or skip


def env():
    e = dict(os.environ)
    e["TIG_LUNE"] = lune_path() or ""
    e["TIG_PYTHON"] = sys.executable
    return e


def ps(*args):
    p = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(KIT / "launch.ps1"), *args],
                       capture_output=True, env=env(), timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def sh(*args):
    p = subprocess.run([SH, str(KIT / "launch.sh").replace("\\", "/"), *args], capture_output=True, env=env(), timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def place_line(out: str) -> Path:
    lines = [l for l in out.splitlines() if l.startswith("PLACE: ")]
    assert len(lines) == 1, out
    return Path(lines[0][len("PLACE: "):].strip())


def synthetic_log(tmp_path, session="lnch01"):
    log = tmp_path / "studio.log"
    log.write_text(as_studio_log(session_lines(session, dumps_for(session, 2))), encoding="utf-8")
    return log


needs_lune = pytest.mark.skipif(lune_path() is None, reason="TIG_LUNE does not name a Lune binary")


@needs_lune
@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")
def test_ps1_dry_run_builds_prints_path_and_does_not_open():
    code, out, err = ps("-DryRun", "-Timeout", "5")
    assert code == 0, out + err
    place = place_line(out)
    assert place.is_absolute() and place.name == "tweentrace-desktop.rbxl" and place.is_file()
    assert "DRY RUN: not opening Studio" in out
    assert "would run: python -m tweentrace_analyzer collect" in out and "--since" in out


@needs_lune
@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")
def test_ps1_dry_run_with_log_collects(tmp_path):
    log = synthetic_log(tmp_path)
    out_dir = tmp_path / "results"
    code, out, err = ps("-DryRun", "-Pass", "emulator", "-Log", str(log), "-Out", str(out_dir), "-Timeout", "5")
    # the log says desktop-studio while the place was built for emulator: the
    # collector reports what the runs say, it does not relabel them
    assert code == 0, out + err
    assert place_line(out).name == "tweentrace-emulator.rbxl"
    assert "DONE: all scenarios collected" in out
    assert (out_dir / "tweentrace-lnch01-summary.md").is_file()
    assert (out_dir / "tweentrace-lnch01-evidence-draft.json").is_file()


@needs_lune
@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")
def test_ps1_physical_never_opens_and_rejects_bad_pass():
    code, out, err = ps("-Pass", "physical")
    assert code == 0, out + err
    assert "Physical pass: the place is built but not opened" in out
    assert place_line(out).name == "tweentrace-physical.rbxl"
    code, out, err = ps("-Pass", "tablet", "-DryRun")
    assert code != 0


@needs_lune
@pytest.mark.skipif(SH is None, reason="no POSIX shell on this machine")
def test_sh_dry_run_and_collect(tmp_path):
    code, out, err = sh("--dry-run", "--timeout", "5")
    assert code == 0, out + err
    assert place_line(out).name == "tweentrace-desktop.rbxl"
    assert "DRY RUN: not opening Studio" in out and "--since" in out
    log = synthetic_log(tmp_path, "lnch02")
    out_dir = tmp_path / "results"
    code, out, err = sh("--dry-run", "--log", str(log).replace("\\", "/"), "--out", str(out_dir).replace("\\", "/"), "--timeout", "5")
    assert code == 0, out + err
    assert json.loads((out_dir / "tweentrace-lnch02-report.json").read_text(encoding="utf-8"))["status"] == "ok"
    assert sh("--pass", "tablet")[0] == 2
    assert sh("--timeout", "soon")[0] == 2
    assert sh("--bogus")[0] == 2


@pytest.mark.skipif(SH is None, reason="no POSIX shell on this machine")
def test_sh_help_needs_no_tools():
    p = subprocess.run([SH, str(KIT / "launch.sh").replace("\\", "/"), "--help"], capture_output=True, timeout=60)
    assert p.returncode == 0 and b"--dry-run" in p.stdout
