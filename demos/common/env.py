"""Locate the repository, the package sources, ffmpeg; run the packages' public CLIs.

Everything is found relative to this file, so no machine path is ever written into a
committed file. ffmpeg/ffprobe come from TIG_FFMPEG / TIG_FFPROBE, then PATH.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SRC = {
    "media_core": REPO / "python" / "media-core" / "src",
    "evidence_core": REPO / "python" / "evidence" / "src",
    "agent_kb": REPO / "python" / "agent-kb" / "src",
    "video_mcp": REPO / "python" / "video-mcp" / "src",
}


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    paths = [str(p) for p in SRC.values()]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def find_tool(name: str) -> str:
    var = "TIG_" + name.upper()
    val = os.environ.get(var)
    if val and Path(val).is_file():
        return val
    hit = shutil.which(name)
    if hit:
        return hit
    sys.stderr.write(f"error: {name} not found: set {var} or put {name} on PATH\n")
    raise SystemExit(4)


def ffmpeg() -> str:
    return find_tool("ffmpeg")


def ffprobe() -> str:
    return find_tool("ffprobe")


@dataclass
class Run:
    argv: list[str]
    exit_code: int
    stdout: str
    stderr: str
    seconds: float
    data: Any = None

    def display_argv(self, root: Path | None = None) -> str:
        """The command as text, with local paths shown relative to `root` (never absolute)."""
        out = []
        for a in self.argv:
            out.append(_rel_text(a, root))
        return " ".join(_quote(a) for a in out)


def _quote(a: str) -> str:
    return a if a and all(c.isalnum() or c in "-_./=:,+@%" for c in a) else '"' + a.replace('"', '\\"') + '"'


def _rel_text(a: str, root: Path | None) -> str:
    if a == sys.executable:
        return "python"
    for base, label in ((root, ""), (REPO, "")):
        if base is None:
            continue
        b = str(base)
        if a.startswith(b):
            rest = a[len(b):].lstrip("\\/").replace("\\", "/")
            return rest or "."
    if os.path.isabs(a):
        return Path(a).name
    return a


def run_cli(module: str, args: list[str], *, cwd: Path | None = None, stdin: str | None = None,
            timeout: float = 600) -> Run:
    """Run `python -m <module> <args>` and parse stdout as one JSON object when it is one."""
    argv = [sys.executable, "-m", module, *args]
    t0 = time.perf_counter()
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=child_env(), cwd=str(cwd) if cwd else None, input=stdin, timeout=timeout)
    dt = time.perf_counter() - t0
    r = Run(argv, p.returncode, p.stdout, p.stderr, dt)
    try:
        r.data = json.loads(p.stdout) if p.stdout.strip() else None
    except json.JSONDecodeError:
        r.data = None
    return r


def run_ffmpeg(args: list[str], stdin_bytes: bytes | None = None) -> None:
    argv = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args]
    if stdin_bytes is not None:
        argv.remove("-nostdin")
    p = subprocess.run(argv, input=stdin_bytes, capture_output=True)
    if p.returncode != 0:
        sys.stderr.write(p.stderr.decode("utf-8", "replace"))
        raise SystemExit(f"ffmpeg failed (exit {p.returncode})")


def fresh_dir(path: Path) -> Path:
    """Delete and recreate a demo's out/ folder (only ever called on <demo>/out)."""
    if path.name != "out":
        raise ValueError("fresh_dir only clears a folder named 'out'")
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


@dataclass
class Checks:
    """Ground-truth checks: each compares a measurement with the truth and a stated tolerance."""
    rows: list[dict[str, Any]] = field(default_factory=list)

    def near(self, name: str, measured: float | None, truth: float, tol: float, unit: str = "") -> bool:
        ok = measured is not None and abs(measured - truth) <= tol
        self.rows.append({"name": name, "measured": measured, "truth": truth, "tolerance": tol,
                          "unit": unit, "error": None if measured is None else measured - truth, "ok": ok})
        return ok

    def equal(self, name: str, measured: Any, truth: Any) -> bool:
        ok = measured == truth
        self.rows.append({"name": name, "measured": measured, "truth": truth, "tolerance": "exact",
                          "unit": "", "error": None, "ok": ok})
        return ok

    @property
    def ok(self) -> bool:
        return all(r["ok"] for r in self.rows)

    def report(self) -> str:
        lines = []
        for r in self.rows:
            mark = "PASS" if r["ok"] else "FAIL"
            lines.append(f"  [{mark}] {r['name']}: measured {fmt(r['measured'])} truth {fmt(r['truth'])}"
                         f" tolerance {fmt(r['tolerance'])} {r['unit']}".rstrip())
        return "\n".join(lines)


def fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.1e}" if v != 0 and abs(v) < 1e-3 else f"{v:.4f}"
    return str(v)


def write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
