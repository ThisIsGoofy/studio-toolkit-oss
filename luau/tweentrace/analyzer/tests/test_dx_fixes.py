"""DX fixes (fresh-clone evaluation, items 2 and 3).

- collect --log <missing file> fails at once: INPUT_NOT_FOUND, exit 2 (it used to wait --timeout).
- numpy missing in the analyzer's Python: DEPENDENCY_MISSING, exit 4 (it used to be INTERNAL, 1).
- launch.ps1 / launch.sh preflight the chosen Python (numpy + the analyzer) BEFORE building or
  opening Studio: exit 4 naming TIG_PYTHON. Relative -Log/-Out (--log/--out) are taken from the
  folder the launcher was started in, not from the kit folder it moves to.
Studio is never started: every launcher run here fails its preflight or is a dry run.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import venv
from pathlib import Path

import pytest

from conftest import lune_path
from test_collect import as_studio_log, dumps_for, session_lines

ANALYZER = Path(__file__).resolve().parent.parent
KIT = ANALYZER.parent
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
SH = shutil.which("bash") or shutil.which("sh")
if SH and sys.platform == "win32" and "system32" in SH.lower():
    SH = None  # the WSL launcher runs in another system


def synthetic_log(folder: Path, session="dxfix1") -> Path:
    log = folder / "studio.log"
    log.write_text(as_studio_log(session_lines(session, dumps_for(session, 2))), encoding="utf-8")
    return log


def cli(*args, block_numpy=False, timeout=120):
    pre = "import sys; sys.modules['numpy'] = None; " if block_numpy else "import sys; "
    code = pre + f"sys.path.insert(0, {str(ANALYZER)!r}); from tweentrace_analyzer.cli import main; sys.exit(main())"
    r = subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return r.returncode, r.stdout, r.stderr


# ------------------------------------------------------------------ item 3: collect --log missing

def test_collect_missing_log_fails_at_once(tmp_path):
    t0 = time.monotonic()
    code, out, err = cli("collect", "--log", str(tmp_path / "no-such.log"), "--out", str(tmp_path / "res"),
                         "--timeout", "20", "--poll", "0.5", "--json")
    elapsed = time.monotonic() - t0
    assert code == 2, (out, err)
    doc = json.loads(out)
    assert doc["code"] == "INPUT_NOT_FOUND" and doc["exit_code"] == 2
    assert "no-such.log" in doc["message"]
    assert elapsed < 10, f"waited {elapsed:.1f} s for a file that does not exist"
    assert not (tmp_path / "res").exists(), "nothing is written for a missing input"


def test_collect_existing_log_still_works(tmp_path):
    log = synthetic_log(tmp_path)
    code, out, err = cli("collect", "--log", str(log), "--out", str(tmp_path / "res"), "--timeout", "5", "--json")
    assert code == 0, err
    assert json.loads(out)["status"] == "ok"


# ------------------------------------------------------------------ item 2: numpy missing => exit 4

@pytest.mark.parametrize("command", ["analyze", "collect"])
def test_missing_numpy_is_dependency_missing_not_internal(tmp_path, command):
    log = synthetic_log(tmp_path)
    args = ["analyze", str(log)] if command == "analyze" else ["collect", "--log", str(log), "--out", str(tmp_path / "r")]
    code, out, err = cli(*args, "--json", block_numpy=True)
    assert code == 4, (out, err)
    doc = json.loads(out)
    assert doc["code"] == "DEPENDENCY_MISSING" and doc["exit_code"] == 4
    assert doc["details"] == {"module": "numpy"}
    assert "numpy" in doc["message"] and "TIG_PYTHON" in doc["message"]
    assert "Traceback" not in err, "a missing dependency is not a bug: no traceback"


def test_help_still_needs_no_numpy():
    code, out, err = cli("collect", "--help", block_numpy=True)
    assert code == 0 and "--log" in out


def test_other_missing_module_is_still_internal(tmp_path, monkeypatch):
    """Only the named optional dependencies become exit 4; a missing module of our own is a bug."""
    sys.path.insert(0, str(ANALYZER))
    try:
        from tweentrace_analyzer import cli as tcli

        def boom(args):
            raise ModuleNotFoundError("No module named 'tweentrace_analyzer.gone'", name="tweentrace_analyzer.gone")
        monkeypatch.setattr(tcli, "_analyze", boom)
        log = synthetic_log(tmp_path)
        assert tcli.main(["analyze", str(log), "--json"]) == 1
    finally:
        sys.path.remove(str(ANALYZER))


# ------------------------------------------------------------------ item 2: launcher preflight

@pytest.fixture(scope="module")
def python_without_numpy(tmp_path_factory):
    """A real interpreter with no numpy: a fresh venv (no pip, nothing downloaded)."""
    d = tmp_path_factory.mktemp("nonumpy") / "venv"
    venv.EnvBuilder(with_pip=False, system_site_packages=False).create(d)
    exe = d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    r = subprocess.run([str(exe), "-c", "import numpy"], capture_output=True)
    if r.returncode == 0:
        pytest.skip("the fresh venv can import numpy (system site packages leak in)")
    return exe


def launcher_env(python: str) -> dict:
    e = dict(os.environ)
    e["TIG_LUNE"] = lune_path() or "lune-not-needed-before-the-preflight"
    e["TIG_PYTHON"] = python
    return e


def ps(*args, env, cwd=None):
    p = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(KIT / "launch.ps1"), *args], capture_output=True, env=env, cwd=cwd, timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def sh(*args, env, cwd=None):
    p = subprocess.run([SH, str(KIT / "launch.sh").replace("\\", "/"), *args], capture_output=True, env=env, cwd=cwd,
                       timeout=300)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def place_mtime(name: str):
    p = KIT / "out" / name
    return p.stat().st_mtime_ns if p.exists() else None


@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")
def test_ps1_preflight_stops_before_building(python_without_numpy):
    before = place_mtime("tweentrace-desktop.rbxl")
    code, out, err = ps("-DryRun", "-Timeout", "5", env=launcher_env(str(python_without_numpy)))
    assert code == 4, out + err
    assert "TIG_PYTHON" in err and "numpy" in err
    assert "building" not in out and "PLACE:" not in out and "Studio" not in out.replace("Studio was not opened", "")
    assert place_mtime("tweentrace-desktop.rbxl") == before, "the place was rebuilt"


@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")
def test_ps1_python_not_found_is_exit_4(tmp_path):
    code, out, err = ps("-DryRun", env=launcher_env(str(tmp_path / "no-python.exe")))
    assert code == 4, out + err
    assert "TIG_PYTHON" in err and "building" not in out


@pytest.mark.skipif(SH is None, reason="no POSIX shell on this machine")
def test_sh_preflight_stops_before_building(python_without_numpy, tmp_path):
    before = place_mtime("tweentrace-desktop.rbxl")
    code, out, err = sh("--dry-run", "--timeout", "5", env=launcher_env(str(python_without_numpy).replace("\\", "/")))
    assert code == 4, out + err
    assert "TIG_PYTHON" in err and "numpy" in err
    assert "building" not in out and "PLACE:" not in out
    assert place_mtime("tweentrace-desktop.rbxl") == before
    code, out, err = sh("--dry-run", env=launcher_env(str(tmp_path / "no-python").replace("\\", "/")))
    assert code == 4 and "building" not in out, out + err


needs_lune = pytest.mark.skipif(lune_path() is None, reason="TIG_LUNE does not name a Lune binary (the place is built)")


@needs_lune
@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this machine")
def test_ps1_relative_log_and_out_are_taken_from_the_start_folder(tmp_path):
    synthetic_log(tmp_path, "dxrel1")
    code, out, err = ps("-DryRun", "-Log", "studio.log", "-Out", "results", "-Timeout", "5",
                        env=launcher_env(sys.executable), cwd=tmp_path)
    assert code == 0, out + err
    assert (tmp_path / "results" / "tweentrace-dxrel1-report.json").is_file()
    assert not (KIT / "results").exists()


@needs_lune
@pytest.mark.skipif(SH is None, reason="no POSIX shell on this machine")
def test_sh_relative_log_and_out_are_taken_from_the_start_folder(tmp_path):
    synthetic_log(tmp_path, "dxrel2")
    code, out, err = sh("--dry-run", "--log", "studio.log", "--out", "results", "--timeout", "5",
                        env=launcher_env(sys.executable.replace("\\", "/")), cwd=tmp_path)
    assert code == 0, out + err
    assert (tmp_path / "results" / "tweentrace-dxrel2-report.json").is_file()
    assert not (KIT / "results").exists()
