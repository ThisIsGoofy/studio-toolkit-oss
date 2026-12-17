"""Run a SKILL.md's command sequence literally, in bash, with placeholders filled.

The dry runs use this so a broken step (a missing `mkdir -p`, a wrong path, a flag the tool does
not take) fails a test instead of the operator. Every logical line of every bash code block runs,
in order, as its own `bash -c` from the given root (a repository root), with:
- every `<placeholder>` replaced from the dry run's map; a placeholder left unfilled is an error;
- `CLAUDE_SKILL_DIR` set to the skill folder being run and `TIG_TOOLKIT` to this repository (as
  Claude Code and the operator set them), so `${CLAUDE_SKILL_DIR}/...` and `$TIG_TOOLKIT/...` work
  from any project folder;
- the `tig-*` entry points of this repository on PATH as small bash shims (the same entry
  functions `pip install -e` would expose) and the running Python first on PATH as `python`;
  make_env(shims=False) leaves the shims and the repository's source folders out, so a skill that
  runs the toolkit through `python "$TIG_TOOLKIT/tig.py" ...` proves it needs no install;
- `pip install` lines NOT run (they would change the Python environment); they are reported.
Standard library only. Needs bash: TIG_BASH, else `bash` on PATH (Git Bash on Windows; the WSL
launcher in the Windows system folder is refused).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import skillcheck as sc  # noqa: E402

SKIP = 77


@dataclass
class Step:
    line: str
    code: int | None
    out: str
    err: str
    ran: bool = True


def find_bash() -> str | None:
    c = os.environ.get("TIG_BASH") or shutil.which("bash")
    if not c or not Path(c).is_file():
        return None
    if "system32" in c.lower().replace("\\", "/"):
        return None  # the WSL launcher: a different machine, different paths
    return c


def command_lines(skill: Path) -> list[str]:
    # TIG_SKILLRUN_SKILL_MD: a test runs a dry run against a mutated copy of the SKILL.md, to
    # prove the dry run fails when a step is broken (e.g. its `mkdir -p` removed)
    override = os.environ.get("TIG_SKILLRUN_SKILL_MD")
    text = Path(override if override else skill / "SKILL.md").read_text(encoding="utf-8")
    lines = []
    for lang, body, _ in sc.code_blocks(text):
        if lang not in ("bash", "sh", ""):
            continue
        for ln in sc.logical_lines(body):
            if ln.strip() and not ln.strip().startswith("#"):
                lines.append(ln.strip())
    return lines


def fill(line: str, values: dict) -> tuple[str, list[str]]:
    """Replace placeholders; a value may be a function, called when the line runs (so it can read
    what earlier steps wrote, e.g. a measured number)."""
    out = line
    for k in sorted(values, key=len, reverse=True):
        if k in out:
            v = values[k]
            out = out.replace(k, str(v() if callable(v) else v))
    left = sc.PLACEHOLDER.findall(out)
    return out, left


def posix(p: str | Path) -> str:
    return str(p).replace("\\", "/")


def make_env(tmp: Path, shims: bool = True) -> dict[str, str]:
    """PATH with tig-* shims and this Python; PYTHONPATH with every package of the repository.
    shims=False: only this Python on PATH and nothing of the repository on PYTHONPATH (no install)."""
    if not shims:
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
        env["PYTHONIOENCODING"] = "utf-8"
        env["TIG_TOOLKIT"] = posix(sc.ROOT)
        return env
    bindir = tmp / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    srcs = sorted({str(src) for _, _, src in sc.entry_points().values()})
    analyzer = sc.module_dir("tweentrace_analyzer")
    if analyzer:
        srcs.append(str(analyzer))
    # A command started by name from inside Python (run-receipt's `-- python ...`) is found by
    # Windows next to the BASE interpreter of a venv, not on PATH: give it the venv's packages too.
    import site
    srcs += [p for p in site.getsitepackages() if p.endswith("site-packages")]
    py = posix(sys.executable)
    for name, (mod, fn, _src) in sc.entry_points().items():
        code = f"import sys; sys.argv[0] = {name!r}; from {mod} import {fn} as f; sys.exit(f())"
        (bindir / name).write_text(f'#!/usr/bin/env bash\nexec "{py}" -c {shlex.quote(code)} "$@"\n', encoding="utf-8",
                                   newline="\n")
        os.chmod(bindir / name, 0o755)
    env = dict(os.environ)
    # the caller's PYTHONPATH first: a test can put a mutated copy of a package ahead of the repo's
    env["PYTHONPATH"] = os.pathsep.join(([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []) + srcs)
    env["PATH"] = os.pathsep.join([str(bindir), str(Path(sys.executable).parent), env.get("PATH", "")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["TIG_TOOLKIT"] = posix(sc.ROOT)
    return env


def run_skill(skill: Path, values: dict, cwd: Path, env: dict[str, str], bash: str,
              log=print, before: dict | None = None) -> list[Step]:
    """`before`: {substring: callable}; each callable runs once, just before the first line that
    contains its substring (it plays the operator's manual step, e.g. saving Studio's Output). It
    must not create folders: a SKILL.md that forgot its `mkdir -p` then fails here too."""
    steps: list[Step] = []
    pending = dict(before or {})
    env = dict(env)
    env["CLAUDE_SKILL_DIR"] = posix(skill.resolve())
    env.setdefault("TIG_TOOLKIT", posix(sc.ROOT))
    for raw in command_lines(skill):
        for sub in [s for s in pending if s in raw]:
            try:
                pending.pop(sub)()
            except OSError as exc:
                steps.append(Step(raw, None, "", f"manual step before this line failed: {exc}", ran=False))
                log(f"FAIL manual step: {exc}")
        line, left = fill(raw, values)
        if left:
            steps.append(Step(raw, None, "", f"unfilled placeholder(s): {left}", ran=False))
            log(f"FAIL unfilled {left}: {raw[:90]}")
            continue
        if re.match(r"^pip\s+install\b", line):
            steps.append(Step(line, None, "", "not run: would change the Python environment", ran=False))
            log(f"skip  {line[:100]}")
            continue
        r = subprocess.run([bash, "-c", line], cwd=cwd, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        steps.append(Step(line, r.returncode, r.stdout, r.stderr))
        log(f"exit {r.returncode:<3} {line[:110]}")
    for sub in pending:
        steps.append(Step(sub, None, "", "manual step never ran: no line contains its marker", ran=False))
    return steps


def check_steps(steps: list[Step], expected: dict[str, set[int]], failures: list[str]) -> None:
    """Every step ran; exit codes as expected (0 unless a substring of the line maps to others)."""
    for s in steps:
        if not s.ran:
            if "not run" not in s.err:
                failures.append(f"{s.line[:80]}: {s.err}")
            continue
        want = {0}
        for sub, codes in expected.items():
            if sub in s.line:
                want = codes
        bad_shell = re.search(r"No such file or directory|command not found|syntax error", s.err)
        if s.code not in want or (bad_shell and s.code != 0):
            failures.append(f"exit {s.code} (want {sorted(want)}): {s.line[:100]} :: {s.err.strip()[-300:]}")
