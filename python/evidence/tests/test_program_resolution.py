"""run-receipt program resolution: argv[0] is resolved explicitly (child PATH / PATHEXT), never
through the parent's image directory; batch programs are refused unless allowed."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from conftest import run_subprocess
from evidence_core import errors as E
from evidence_core.receipt import (check_batch, has_path_separator, is_batch_program, resolve_program,
                                   run_receipt, venv_warning)

WIN = os.name == "nt"


def _touch(p: Path, executable: bool = True) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    if executable and not WIN:
        p.chmod(0o755)
    return p


def _same(a: str | os.PathLike, b: str | os.PathLike) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _in_venv() -> bool:
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


# -- the resolution function ---------------------------------------------------------------------

@pytest.mark.parametrize("program,windows,expected", [
    ("python", True, False), ("python", False, False),
    ("bin/python", True, True), ("bin/python", False, True),
    ("bin\\python", True, True), ("bin\\python", False, False),
    ("C:python", True, True), ("C:python", False, False),
    ("./tool", False, True), (".\\tool", True, True),
])
def test_has_path_separator(program, windows, expected):
    assert has_path_separator(program, windows) is expected


def test_path_order_first_match_wins(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _touch(a / "tool.exe")
    _touch(b / "tool.exe")
    env = {"PATH": f"{a};{b}", "PATHEXT": ".EXE"}
    assert _same(resolve_program("tool", env, windows=True), a / "tool.exe")
    env["PATH"] = f"{b};{a}"
    assert _same(resolve_program("tool", env, windows=True), b / "tool.exe")


@pytest.mark.skipif(WIN, reason="':' is part of drive letters on Windows")
def test_posix_path_and_executable_bit(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _touch(a / "ptool", executable=False)
    _touch(b / "ptool")
    assert _same(resolve_program("ptool", {"PATH": f"{a}:{b}"}, windows=False), b / "ptool")
    assert resolve_program("ptool", {"PATH": f"{a}"}, windows=False) is None


def test_pathext_order_and_child_pathext(tmp_path):
    d = tmp_path / "d"
    _touch(d / "tool.cmd")
    _touch(d / "tool.exe")
    assert _same(resolve_program("tool", {"PATH": str(d), "PATHEXT": ".EXE;.CMD"}, windows=True),
                 d / "tool.exe")
    assert _same(resolve_program("tool", {"PATH": str(d), "PATHEXT": ".CMD;.EXE"}, windows=True),
                 d / "tool.cmd")
    # The CHILD's PATHEXT decides: an extension missing from it is not tried.
    _touch(d / "only.foo")
    assert resolve_program("only", {"PATH": str(d), "PATHEXT": ".EXE"}, windows=True) is None
    assert _same(resolve_program("only", {"PATH": str(d), "PATHEXT": ".EXE;.FOO"}, windows=True),
                 d / "only.foo")
    # A name that already ends in a PATHEXT extension is tried as is (not tool.exe.exe).
    assert _same(resolve_program("tool.exe", {"PATH": str(d), "PATHEXT": ".EXE"}, windows=True),
                 d / "tool.exe")
    # Unset PATHEXT falls back to .COM;.EXE;.BAT;.CMD.
    assert _same(resolve_program("tool", {"PATH": str(d)}, windows=True), d / "tool.exe")


def test_windows_env_names_case_insensitive_and_quoted_entries(tmp_path):
    d = tmp_path / "with space"
    _touch(d / "tool.exe")
    env = {"Path": f'"{d}"', "PathExt": ".EXE"}
    assert _same(resolve_program("tool", env, windows=True), d / "tool.exe")


def test_empty_entries_and_cwd_are_never_searched(tmp_path, monkeypatch):
    here = tmp_path / "here"
    _touch(here / "tool.exe")
    _touch(here / "tool")
    monkeypatch.chdir(here)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert resolve_program("tool", {"PATH": f";{empty};", "PATHEXT": ".EXE"}, windows=True) is None
    if not WIN:  # ':' is part of drive letters on Windows
        assert resolve_program("tool", {"PATH": f":{empty}:"}, windows=False) is None
    assert resolve_program("tool", {}, windows=True) is None
    # Written as a path, the current directory is used as given.
    assert _same(resolve_program("./tool", {"PATH": "", "PATHEXT": ".EXE"}, windows=True), here / "tool.exe")
    assert _same(resolve_program("./tool", {"PATH": ""}, windows=False), here / "tool")


def test_path_with_separator_is_used_as_given_not_searched(tmp_path, monkeypatch):
    d = tmp_path / "d"
    _touch(d / "tool.exe")
    monkeypatch.chdir(tmp_path)
    env = {"PATH": str(d), "PATHEXT": ".EXE"}
    assert _same(resolve_program("d/tool", env, windows=True), d / "tool.exe")
    assert _same(resolve_program(str(d / "tool.exe"), env, windows=True), d / "tool.exe")
    # 'x/tool' does not exist as given; PATH holds a tool, but a path is never searched on PATH.
    assert resolve_program("x/tool", env, windows=True) is None
    # A directory is not a program.
    (tmp_path / "dir.exe").mkdir()
    assert resolve_program("dir", {"PATH": str(tmp_path), "PATHEXT": ".EXE"}, windows=True) is None
    assert resolve_program("", env, windows=True) is None
    assert resolve_program("to\0ol", env, windows=True) is None


# -- batch programs ------------------------------------------------------------------------------

def test_batch_policy():
    assert is_batch_program(r"C:\x\run.BAT", windows=True)
    assert is_batch_program("C:/x/run.cmd", windows=True)
    assert is_batch_program(r"C:\Windows\System32\cmd.exe", windows=True)
    assert not is_batch_program(r"C:\x\run.exe", windows=True)
    assert not is_batch_program("/x/run.bat", windows=False)
    with pytest.raises(E.EvidenceError) as ei:
        check_batch(["run", "hello"], r"C:\x\run.bat", allow_batch_shim=False, windows=True)
    assert ei.value.code == E.ARGUMENT_INVALID
    check_batch(["run", "hello", "--flag=1"], r"C:\x\run.bat", allow_batch_shim=True, windows=True)
    for ch in ['"', "&", "|", "<", ">", "^", "%", "!", "\n", "\r"]:
        with pytest.raises(E.EvidenceError) as ei:
            check_batch(["run", f"a{ch}b"], r"C:\x\run.bat", allow_batch_shim=True, windows=True)
        assert ei.value.code == E.ARGUMENT_INVALID and ch in ei.value.details["characters"]
    with pytest.raises(E.EvidenceError):
        check_batch(["run", "ok"], r"C:\a&b\run.bat", allow_batch_shim=True, windows=True)
    # Not a batch program: metacharacters are fine (no shell is involved).
    check_batch(["tool", "a&b"], r"C:\x\tool.exe", allow_batch_shim=False, windows=True)


@pytest.mark.skipif(not WIN, reason="batch files are a Windows concern")
def test_run_receipt_batch_end_to_end(tmp_path):
    bat = tmp_path / "t.bat"
    bat.write_bytes(b"@echo off\r\necho ARGS %*\r\n")
    out = tmp_path / "r.json"
    cp = run_subprocess("run-receipt", "--json", "--out", out, "--", bat, "x&ver")
    assert cp.returncode == 2 and json.loads(cp.stdout)["code"] == "ARGUMENT_INVALID"
    assert not out.exists()
    cp = run_subprocess("run-receipt", "--json", "--allow-batch-shim", "--out", out, "--", bat, "x&ver")
    assert cp.returncode == 2 and json.loads(cp.stdout)["code"] == "ARGUMENT_INVALID"
    assert not out.exists()
    cp = run_subprocess("run-receipt", "--json", "--allow-batch-shim", "--out", out, "--", bat, "hello")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert _same(rec["summary"]["program_resolved"], bat)
    assert rec["argv"] == [str(bat), "hello"]
    assert rec["exit_code"] == 0


# -- VIRTUAL_ENV ---------------------------------------------------------------------------------

def test_venv_warning(tmp_path):
    venv = tmp_path / "venv"
    inside = _touch(venv / "Scripts" / "python.exe")
    outside = _touch(tmp_path / "base" / "python.exe")
    assert venv_warning(str(inside), {"VIRTUAL_ENV": str(venv)}) is None
    msg = venv_warning(str(outside), {"VIRTUAL_ENV": str(venv)})
    assert msg is not None and str(venv) in msg and str(outside) in msg
    assert venv_warning(str(outside), {}) is None


def test_run_receipt_reports_venv_warning(tmp_path):
    exe_dir = os.path.dirname(sys.executable)
    env = dict(os.environ)
    env["PATH"] = exe_dir
    env["VIRTUAL_ENV"] = str(tmp_path / "not-this-one")
    warnings: list = []
    rec = run_receipt([os.path.basename(sys.executable), "-c", "pass"], env=env, warnings=warnings)
    assert rec["exit_code"] == 0
    assert [w["code"] for w in warnings] == ["PROGRAM_OUTSIDE_VIRTUAL_ENV"]
    assert os.path.dirname(rec["summary"]["program_resolved"]) and _same(
        os.path.dirname(rec["summary"]["program_resolved"]), exe_dir)


# -- end to end: the reproduced defect -----------------------------------------------------------

@pytest.mark.skipif(not _in_venv(), reason="needs to run inside a virtual environment")
def test_run_receipt_python_follows_path_into_venv(tmp_path, monkeypatch):
    scripts = os.path.dirname(sys.executable)  # the venv's Scripts (Windows) or bin (POSIX) folder
    assert _same(os.path.commonpath([os.path.realpath(scripts), os.path.realpath(sys.prefix)]), sys.prefix)
    monkeypatch.setenv("PATH", scripts + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    out = tmp_path / "r.json"
    code = "import sys; sys.stdout.buffer.write(sys.prefix.encode('utf-8'))"
    cp = run_subprocess("run-receipt", "--json", "--kind", "test-run", "--out", out, "--", "python", "-c", code)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    env = json.loads(cp.stdout)
    assert env["warnings"] == []
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec["argv"] == ["python", "-c", code]  # exactly as typed
    resolved = rec["summary"]["program_resolved"]
    assert _same(os.path.dirname(resolved), scripts)
    assert rec["exit_code"] == 0
    # stdout was the venv's prefix, not the base interpreter's.
    assert rec["stdout_sha256"] == hashlib.sha256(sys.prefix.encode("utf-8")).hexdigest()
    assert rec["summary"]["stdout_bytes"] == len(sys.prefix.encode("utf-8"))


def test_run_receipt_never_uses_parent_image_dir(tmp_path, monkeypatch):
    """With PATH pointing only at an empty folder, a bare name must not be found next to the
    parent interpreter (CreateProcess would have found python.exe there)."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    out = tmp_path / "r.json"
    name = os.path.splitext(os.path.basename(sys.executable))[0]
    cp = run_subprocess("run-receipt", "--json", "--out", out, "--", name, "-c", "pass")
    assert cp.returncode == 2, cp.stdout + cp.stderr
    assert json.loads(cp.stdout)["code"] == "INPUT_NOT_FOUND"
    assert not out.exists()
