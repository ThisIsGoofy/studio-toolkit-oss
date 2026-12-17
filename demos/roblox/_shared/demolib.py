"""Shared helpers for the Roblox demos (standard library only).

Every demo:
- deletes and recreates its own ``out/`` folder (git-ignored), so it always starts from nothing;
- calls the toolkit only through its public command lines (``python -m <package>``, the same entry
  functions ``pip install -e`` exposes as ``tig-*``) and ``lune run <script>``;
- builds ``out/index.html`` from what the tools printed, never from numbers typed into the page;
- checks its own expected outcome and exits 1 when anything differs (77 when Lune is missing).

Paths written into reports are relative to the demo's ``out/`` folder or to the repository root,
never absolute machine paths.
"""
from __future__ import annotations

import html
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # demos/roblox/_shared/demolib.py -> repository root
SKIP = 77

# public command-line entry points (python/*/pyproject.toml [project.scripts]) -> python -m module
ENTRY_MODULES = {
    "tig-evidence": "evidence_core",
    "tig-motion": "motion_specs",
    "tig-asset": "asset_readiness",
    "tig-media": "media_core",
}


def find_lune() -> str | None:
    c = os.environ.get("TIG_LUNE") or shutil.which("lune")
    return c if c and Path(c).is_file() else None


def tool_env() -> dict[str, str]:
    """Environment in which `python -m <package>` finds every package of this repository."""
    srcs = [str(p) for p in sorted((ROOT / "python").glob("*/src")) if p.is_dir()]
    analyzer = ROOT / "luau" / "tweentrace" / "analyzer"
    if analyzer.is_dir():
        srcs.append(str(analyzer))
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(srcs + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def rel(p: Path | str, base: Path) -> str:
    """POSIX path of p relative to base (or to the repository root), never absolute."""
    p = Path(p).resolve()
    for b in (Path(base).resolve(), ROOT):
        try:
            return p.relative_to(b).as_posix()
        except ValueError:
            continue
    return p.name


@dataclass
class Ran:
    display: str
    code: int
    seconds: float
    stdout: str
    stderr: str

    def json(self) -> dict:
        try:
            return json.loads(self.stdout)
        except ValueError as exc:
            raise RuntimeError(f"not one JSON object from `{self.display}` (exit {self.code}): "
                               f"{self.stderr.strip()[-400:]}") from exc


@dataclass
class Demo:
    name: str
    here: Path
    out: Path = field(init=False)
    commands: list[Ran] = field(default_factory=list)
    checks: list[tuple[bool, str]] = field(default_factory=list)
    started: float = field(default_factory=time.perf_counter)

    def __post_init__(self) -> None:
        self.out = self.here / "out"

    # ------------------------------------------------------------------ set-up
    def fresh(self) -> None:
        if self.out.exists():
            def unlock(func, path, _exc):  # git object files are read-only on Windows
                os.chmod(path, 0o700)
                func(path)
            shutil.rmtree(self.out, onexc=unlock)
        self.out.mkdir(parents=True)

    # ------------------------------------------------------------------ running
    def run(self, argv: list[str], display: list[str] | None = None, cwd: Path | None = None,
            stdout_to: Path | None = None, timeout: int = 900) -> Ran:
        cwd = cwd or self.out
        t0 = time.perf_counter()
        r = subprocess.run(argv, cwd=cwd, env=tool_env(), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        dt = time.perf_counter() - t0
        shown = " ".join(shlex.quote(a) for a in (display or argv))
        if stdout_to is not None:
            stdout_to.write_text(r.stdout, encoding="utf-8")
            shown += " > " + rel(stdout_to, cwd)
        ran = Ran(shown, r.returncode, dt, r.stdout, r.stderr)
        self.commands.append(ran)
        print(f"exit {r.returncode:<3} {dt:6.2f}s  {shown[:150]}")
        return ran

    def tool(self, entry: str, args: list[str], **kw) -> Ran:
        """Run a tig-* command line through `python -m` (no installation needed)."""
        return self.run([sys.executable, "-m", ENTRY_MODULES[entry], *args], display=[entry, *args], **kw)

    def lune(self, lune: str, script: Path, args: list[str], cwd: Path | None = None, **kw) -> Ran:
        cwd = cwd or self.out
        return self.run([lune, "run", str(script), *args],
                        display=["lune", "run", rel(script, cwd), *args], cwd=cwd, **kw)

    def python(self, script: Path, args: list[str], cwd: Path | None = None, **kw) -> Ran:
        cwd = cwd or self.out
        return self.run([sys.executable, str(script), *args], display=["python", rel(script, cwd), *args],
                        cwd=cwd, **kw)

    # ------------------------------------------------------------------ checks
    def expect(self, cond: bool, what: str) -> bool:
        self.checks.append((bool(cond), what))
        print(("ok   " if cond else "FAIL ") + what)
        return bool(cond)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(ok for ok, _ in self.checks)

    def seconds(self) -> float:
        return time.perf_counter() - self.started

    def finish(self) -> int:
        status = {"demo": self.name, "passed": self.passed, "seconds": round(self.seconds(), 2),
                  "checks": [{"ok": ok, "what": w} for ok, w in self.checks],
                  "commands": [{"command": c.display, "exit": c.code, "seconds": round(c.seconds, 3)}
                               for c in self.commands]}
        (self.out / "demo-status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        print(f"RESULT: {'PASSED' if self.passed else 'FAILED'} "
              f"({sum(ok for ok, _ in self.checks)}/{len(self.checks)} checks, {self.seconds():.1f} s)")
        print("report:", rel(self.out / "index.html", ROOT))
        return 0 if self.passed else 1


# ---------------------------------------------------------------------- HTML

def esc(v) -> str:
    return html.escape(str(v), quote=True)


CSS = """
:root{--ink:#1f2430;--muted:#5d6475;--line:#d9dde5;--bg:#f7f8fa;--card:#fff;--ok:#1f8a4c;--bad:#c23b32;
--warn:#b7791f;--info:#3a6ea5;--na:#8a909c}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
color:var(--ink);background:var(--bg)}main{max-width:1180px;margin:0 auto;padding:24px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:28px 0 8px}h3{font-size:16px;margin:18px 0 6px}
.lead{color:var(--muted);margin:0 0 14px}.card{background:var(--card);border:1px solid var(--line);
border-radius:10px;padding:16px;margin:12px 0}.banner{background:#fff6e0;border:1px solid #e9c46a;
border-radius:10px;padding:10px 14px;margin:12px 0}table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}
th{background:#eef1f5;font-weight:600}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
code,pre{font:12.5px/1.45 ui-monospace,Consolas,monospace}pre{background:#0f1420;color:#e8ecf3;
padding:10px 12px;border-radius:8px;overflow:auto;white-space:pre-wrap;word-break:break-all}
.pill{display:inline-block;padding:1px 9px;border-radius:999px;font-size:12px;font-weight:600;color:#fff}
.ok{background:var(--ok)}.bad{background:var(--bad)}.warn{background:var(--warn)}.info{background:var(--info)}
.na{background:var(--na)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px}
svg{max-width:100%;height:auto;display:block}.small{font-size:12.5px;color:var(--muted)}
"""


def pill(text: str, kind: str) -> str:
    return f'<span class="pill {esc(kind)}">{esc(text)}</span>'


def table(headers: list[str], rows: list[list], num_cols: set[int] | None = None, raw: bool = False) -> str:
    num_cols = num_cols or set()
    h = "".join(f'<th class="{"num" if i in num_cols else ""}">{esc(x)}</th>' for i, x in enumerate(headers))
    body = []
    for r in rows:
        cells = []
        for i, x in enumerate(r):
            cls = "num" if i in num_cols else ""
            cells.append(f'<td class="{cls}">{x if raw else esc(x)}</td>')
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{h}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def commands_html(demo: Demo) -> str:
    rows = [[f"<code>{esc(c.display)}</code>", esc(c.code), f"{c.seconds:.2f} s"] for c in demo.commands]
    return table(["Command (run from the demo's out/ folder)", "Exit", "Time"], rows, {1, 2}, raw=True)


def checks_html(demo: Demo) -> str:
    rows = [[pill("PASS" if ok else "FAIL", "ok" if ok else "bad"), esc(w)] for ok, w in demo.checks]
    return table(["", "Expected outcome checked by the demo"], rows, raw=True)


OFFLINE_BANNER = ("<div class=\"banner\"><b>Offline demonstration.</b> Everything on this page was produced "
                  "on this computer with Lune and Python, without Roblox Studio and without the Roblox engine. "
                  "These results are <b>not Roblox engine measurements</b>: they show what the tools report "
                  "on synthetic, generated inputs.</div>")


def page(demo: Demo, title: str, lead: str, body: str, command: str) -> str:
    verdict = pill("ALL CHECKS PASSED" if demo.passed else "A CHECK FAILED", "ok" if demo.passed else "bad")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><style>{CSS}</style></head><body><main>
<h1>{esc(title)}</h1><p class="lead">{lead}</p>{OFFLINE_BANNER}
<div class="card">{verdict} &nbsp; <span class="small">regenerate with <code>{esc(command)}</code>
from the repository root; run time {demo.seconds():.1f} s</span></div>
{body}
<h2>Commands that produced this page</h2><div class="card">{commands_html(demo)}</div>
<h2>Checks</h2><div class="card">{checks_html(demo)}</div>
<p class="small">Generated by {esc(rel(demo.here / 'run.py', ROOT))}. No network, no external fonts or scripts.</p>
</main></body></html>
"""


def write_page(demo: Demo, title: str, lead: str, body: str, command: str) -> Path:
    p = demo.out / "index.html"
    p.write_text(page(demo, title, lead, body, command), encoding="utf-8")
    return p


def write_preview(demo: Demo, svg: str, enabled: bool) -> None:
    """Writes the committed preview (preview.svg next to run.py) only when asked (--update-preview),
    so a normal run never changes tracked files. The SVG must stay under 300 KB."""
    data = svg.encode("utf-8")
    if len(data) >= 300_000:
        raise SystemExit(f"preview too large: {len(data)} bytes")
    (demo.out / "preview.svg").write_bytes(data)
    if enabled:
        (demo.here / "preview.svg").write_bytes(data)
        print("preview updated:", rel(demo.here / "preview.svg", ROOT))


def fmt(v, digits: int = 1) -> str:
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:,.{digits}f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)
