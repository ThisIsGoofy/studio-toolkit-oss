"""Tests for the repo-root no-install launcher `tig.py` (DX item 1).

`python tig.py <tool> ...` must be an exact equivalent of every installed `tig-*` command: the
same entry function, the same argv[0], the arguments passed through untouched and the exit code
passed back unchanged, from any working folder. Standard library + pytest only.
"""
from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TIG = ROOT / "tig.py"

sys.path.insert(0, str(ROOT))
import tig  # noqa: E402

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]

HAS_NUMPY = True
try:
    import numpy  # noqa: F401
except ImportError:
    HAS_NUMPY = False


def run(*args: str, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    e = dict(os.environ, PYTHONIOENCODING="utf-8")
    e.pop("PYTHONPATH", None)  # prove the launcher needs nothing on PYTHONPATH
    e.update(env or {})
    return subprocess.run([sys.executable, str(TIG), *args], cwd=cwd or ROOT, env=e, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)


def project_scripts() -> dict[str, str]:
    """Every [project.scripts] entry of every package in the repository: name -> "module:function"."""
    out = {}
    for pp in ROOT.rglob("pyproject.toml"):
        rel = pp.relative_to(ROOT).parts
        if any(p.startswith(".") for p in rel) or "skills" in rel or "node_modules" in rel:
            continue
        text = pp.read_text(encoding="utf-8")
        if tomllib is not None:
            scripts = tomllib.loads(text).get("project", {}).get("scripts", {})
        else:
            m = re.search(r"^\[project\.scripts\]\n(.*?)(?:^\[|\Z)", text, re.S | re.M)
            scripts = dict(re.findall(r'^([\w.-]+)\s*=\s*"([^"]+)"', m.group(1), re.M)) if m else {}
        out.update(scripts)
    return out


def png_bytes(w: int = 4, h: int = 4) -> bytes:
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * w for _ in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ------------------------------------------------------------------ coverage of the documented commands

def test_every_entry_point_has_a_launcher_tool():
    scripts = project_scripts()
    assert scripts, "no [project.scripts] found: the scan is broken"
    by_command = {cmd: ep for ep, cmd, _ in tig.TOOLS.values()}
    for name, target in scripts.items():
        assert name in by_command, f"{name} has no `python tig.py <tool>` equivalent"
        assert by_command[name] == target, f"{name}: tig.py calls {by_command[name]}, the package {target}"
    for tool, (_ep, cmd, rels) in tig.TOOLS.items():
        assert cmd in scripts, f"tig.py tool {tool} maps to {cmd}, which no package declares"
        for r in rels:
            assert (ROOT / r).is_dir(), f"{tool}: source folder {r} missing"


# ------------------------------------------------------------------ help and usage

def test_help_and_list():
    r = run("--help")
    assert r.returncode == 0 and "python tig.py <tool>" in r.stdout
    for tool in tig.TOOLS:
        assert tool in r.stdout
    r = run("--list")
    assert r.returncode == 0 and all(cmd in r.stdout for _, cmd, _ in tig.TOOLS.values())


def test_no_tool_and_unknown_tool_exit_2():
    r = run()
    assert r.returncode == 2 and "usage" in r.stderr
    r = run("no-such-tool", "--help")
    assert r.returncode == 2 and "unknown tool 'no-such-tool'" in r.stderr


@pytest.mark.parametrize("tool", sorted(tig.TOOLS))
def test_tool_help_matches_installed_entry_point(tool, tmp_path):
    """`python tig.py <tool> --help` prints exactly what the installed command prints, from any folder."""
    ep, cmd, rels = tig.TOOLS[tool]
    mod, _, fn = ep.partition(":")
    r = run(tool, "--help", cwd=tmp_path)
    assert r.returncode == 0, r.stderr[-500:]
    # the console script pip would write: argv[0] = command name, then the entry function
    code = f"import sys; sys.argv[0] = {cmd!r}; from {mod} import {fn} as f; sys.exit(f())"
    env = dict(os.environ, PYTHONIOENCODING="utf-8",
               PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in rels))
    ref = subprocess.run([sys.executable, "-c", code, "--help"], cwd=tmp_path, env=env, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=120)
    assert ref.returncode == 0
    assert r.stdout == ref.stdout


# ------------------------------------------------------------------ exit codes pass through

def test_exit_code_input_error_passes_through(tmp_path):
    r = run("evidence", "validate", str(tmp_path / "missing.json"), "--json", cwd=tmp_path)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert json.loads(r.stdout)["code"] == "INPUT_NOT_FOUND"


def test_exit_code_dependency_missing_passes_through(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\0" * 64)
    r = run("media", "probe", str(clip), "--json", cwd=tmp_path,
            env={"TIG_FFPROBE": str(tmp_path / "no-ffprobe.exe"), "TIG_FFMPEG": str(tmp_path / "no-ffmpeg.exe")})
    assert r.returncode == 4, (r.stdout, r.stderr)
    assert json.loads(r.stdout)["code"] == "DEPENDENCY_MISSING"


def test_exit_code_argument_error_passes_through():
    r = run("kb", "no-such-subcommand")
    assert r.returncode == 2


def test_exit_code_zero_passes_through(tmp_path):
    r = run("kb", "--help", cwd=tmp_path)
    assert r.returncode == 0


def test_systemexit_string_and_none_mapping(monkeypatch, tmp_path):
    """In-process: SystemExit(None) is 0, SystemExit('text') is 1 with the text on stderr."""
    pkg = tmp_path / "fake_tool"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "cli.py").write_text(
        "import sys\n"
        "def run():\n"
        "    if sys.argv[1:] == ['none']:\n        raise SystemExit(None)\n"
        "    if sys.argv[1:] == ['text']:\n        raise SystemExit('broken')\n"
        "    return int(sys.argv[1])\n", encoding="utf-8")
    monkeypatch.setitem(tig.TOOLS, "fake", ("fake_tool.cli:run", "tig-fake", ()))
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    real_prepare = tig.prepare
    monkeypatch.setattr(tig, "prepare", lambda tool, environ=None: (tig.TOOLS[tool][0], [str(tmp_path)])
                        if tool == "fake" else real_prepare(tool, environ))
    saved_argv = list(sys.argv)
    try:
        assert tig.main(["fake", "none"]) == 0
        assert tig.main(["fake", "text"]) == 1
        assert tig.main(["fake", "5"]) == 5
        assert sys.argv[0] == "tig-fake"
    finally:
        sys.argv[:] = saved_argv
        sys.modules.pop("fake_tool", None)
        sys.modules.pop("fake_tool.cli", None)


# ------------------------------------------------------------------ arguments are passed through untouched

@pytest.mark.skipif(not HAS_NUMPY, reason="tig-asset needs numpy in this Python")
def test_arguments_with_spaces_and_arabic(tmp_path):
    folder = tmp_path / "مجلد مع مسافة"
    folder.mkdir()
    name = "مكان ü a b.png"
    (folder / name).write_bytes(png_bytes())
    r = run("asset", "check", name, "--json", cwd=folder)
    assert r.returncode == 0, r.stderr[-500:]
    doc = json.loads(r.stdout)
    assert doc["input"]["files"][0]["path"] == name
    assert doc["result"]["files"][0]["input"]["path"] == name
    # an absolute path with both, too
    r = run("asset", "check", str(folder / name), "--json", cwd=tmp_path)
    assert r.returncode == 0 and json.loads(r.stdout)["input"]["files"][0]["path"] == str(folder / name)


@pytest.mark.skipif(os.name != "nt" and not Path("/bin/sh").exists(), reason="needs a shell")
def test_arguments_through_a_shell(tmp_path):
    """The documented shell form, with the path quoted once, reaches the tool as one argument."""
    target = tmp_path / "ملف مفقود.json"
    if os.name == "nt":
        cmd = f'"{sys.executable}" "{TIG}" evidence validate "{target}" --json'
    else:
        import shlex
        cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(TIG))} evidence validate {shlex.quote(str(target))} --json"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env.pop("PYTHONPATH", None)
    r = subprocess.run(cmd, shell=True, cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120)
    assert r.returncode == 2, (r.stdout, r.stderr)
    doc = json.loads(r.stdout)
    assert doc["code"] == "INPUT_NOT_FOUND" and "ملف مفقود.json" in doc["message"]


# ------------------------------------------------------------------ video-mcp child path

def test_video_mcp_media_core_path_set_only_when_unset():
    env: dict = {}
    tig.prepare("video-mcp", env)
    assert env["VIDEO_MCP_MEDIA_CORE_PATH"] == str(ROOT / "python" / "media-core" / "src")
    env = {"VIDEO_MCP_MEDIA_CORE_PATH": "mine"}
    tig.prepare("video-mcp", env)
    assert env["VIDEO_MCP_MEDIA_CORE_PATH"] == "mine"
    env = {}
    tig.prepare("media", env)
    assert env == {}


def test_repo_root_is_not_an_import_root(monkeypatch, tmp_path):
    """Like an installed command, the launcher does not make the repository's top-level folders
    (tools/, docs/ ...) importable: the entry function runs with ROOT off sys.path and the tool's
    source folders first."""
    pkg = tmp_path / "probe_tool"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "cli.py").write_text("import sys\nSEEN = []\ndef run():\n    SEEN.append(list(sys.path))\n    return 0\n",
                                encoding="utf-8")
    monkeypatch.setitem(tig.TOOLS, "probe", ("probe_tool.cli:run", "tig-probe", ()))
    monkeypatch.setattr(tig, "prepare", lambda tool, environ=None: (tig.TOOLS[tool][0], [str(tmp_path)]))
    saved_path, saved_argv = list(sys.path), list(sys.argv)
    try:
        sys.path.insert(0, str(ROOT))
        assert tig.main(["probe"]) == 0
        seen = sys.modules["probe_tool.cli"].SEEN[0]
        assert seen[0] == str(tmp_path)
        assert all(os.path.abspath(p) != str(ROOT) for p in seen if p)
    finally:
        sys.path[:] = saved_path
        sys.argv[:] = saved_argv
        sys.modules.pop("probe_tool", None)
        sys.modules.pop("probe_tool.cli", None)
