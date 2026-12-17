"""Checks for the skills in this folder: front matter, size, commands, machine paths and secrets.

Used by the tests; also runnable: `python skills/tests/skillcheck.py` prints every command
reference and how it resolved. Standard library only.

Command references are taken from fenced code blocks (all but json/text/lua/luau/diff blocks)
and from inline code spans that start with a command. Recognised commands:
- `tig-<name> [sub] [--flags]`: must be a `[project.scripts]` entry point in a pyproject.toml of
  this repository; `<entry> <sub> --help` is run and every flag must appear in THAT subcommand's
  help; a flag the help shows with a metavar (`--out OUT`) must be given a value;
- `python -m <module> [sub] [--flags]`: the module must exist in this repository; flags as above;
- `python <script.py> [--flags]`: the script must exist relative to the repository root (or to
  the folder of an enclosing `( cd <dir> && ... )` subshell); flags as above;
- `"${TIG_LUNE:-lune}" run <script> [sub] [--flags]`: the script must exist. Scripts in
  LUNE_HELP_SAFE document `--help --json` (a tig.help/v0 object), so their subcommand must be in
  its command list and each flag must be valid for that subcommand; for other scripts flags must
  appear as string literals in their Luau sources (running them could do work). Bare `lune run`
  is an error: Lune is located through TIG_LUNE, then PATH;
- `python "$TIG_TOOLKIT/tig.py" <tool> [sub] [--flags]`: the no-install launcher; <tool> must be one
  of its tools, checked like the `tig-*` entry point it stands for (target = that entry point);
- `pip install -e <paths>`: each path must be a package folder.
A `cd` is only allowed inside a subshell `( cd <dir> && ... )`; it applies to that line only.
`tig-evidence run-receipt ... -- <cmd>` checks the wrapped command too.

Paths may start with `${CLAUDE_SKILL_DIR}` (the skill's own folder; Claude Code fills it in) or
`$TIG_TOOLKIT` / `${TIG_TOOLKIT}` (the toolkit checkout): they are resolved to this skill folder and
this repository. portability_problems() requires that form for every script, Lune script, pip path
and subshell `cd` of a SKILL.md, so the commands work from another project's `.claude/skills/`.

Modules listed in PENDING are not in this repository yet: a reference to one is reported as a
pending dependency (never silently skipped) and must sit in a paragraph carrying its marker text.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]

HERE = Path(__file__).resolve().parent
SKILLS_DIR = HERE.parent
SIZE_LIMIT = 6 * 1024
ALLOWED_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SKIP_LANGS = {"json", "text", "lua", "luau", "diff", "yaml", "md", "markdown"}
LUNE_VAR = "${TIG_LUNE:-lune}"
SKILL_DIR_VARS = ("${CLAUDE_SKILL_DIR}", "$CLAUDE_SKILL_DIR")
TOOLKIT_VARS = ("${TIG_TOOLKIT}", "$TIG_TOOLKIT")
COMMAND_START = re.compile(r"^(tig-[a-z0-9-]+|python3?\s|lune\s+run\s|" + re.escape(LUNE_VAR) + r"\s+run\s|pip\s+install\s)")
PLACEHOLDER = re.compile(r"<[^<>\s][^<>\n]*>")
# Lune scripts whose README documents `--help` (and `--help --json`) as side-effect free.
LUNE_HELP_SAFE = {"lune/roblox-inspector/inspect.luau"}

# Modules other streams are still building. Each entry: why, where its spec is, and the marker
# text that must appear in the same paragraph as every reference. The Lead turns an entry into a
# hard check by deleting it once the package is merged (test_pending_list_is_current enforces it).
PENDING = {}  # video_mcp removed by the Lead on 2026-12-16 after Stream E merged: now hard-checked


def repo_root() -> Path:
    for p in [HERE, *HERE.parents]:
        if (p / "docs" / "contracts" / "CONTRACTS.md").is_file():
            return p
    raise RuntimeError("repository root not found (docs/contracts/CONTRACTS.md)")


ROOT = repo_root()


def skill_dirs() -> list[Path]:
    return sorted(p for p in SKILLS_DIR.iterdir()
                  if p.is_dir() and not p.name.startswith((".", "_")) and p.name != "tests")


# ---------------------------------------------------------------- front matter

def parse_scalar(raw: str) -> tuple[str | None, str | None]:
    """One YAML 1.2 flow scalar on one line (the subset front matter needs): (value, error)."""
    v = raw.strip()
    if not v:
        return "", None
    if v[0] == '"':
        out, i = [], 1
        while i < len(v):
            ch = v[i]
            if ch == "\\" and i + 1 < len(v):
                nxt = v[i + 1]
                esc = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "/": "/"}.get(nxt)
                if esc is None:
                    return None, f"unsupported escape \\{nxt} in a double-quoted value"
                out.append(esc)
                i += 2
                continue
            if ch == '"':
                if v[i + 1:].strip():
                    return None, "text after the closing quote"
                return "".join(out), None
            out.append(ch)
            i += 1
        return None, "double-quoted value is not closed"
    if v[0] == "'":
        out, i = [], 1
        while i < len(v):
            if v[i] == "'":
                if v[i + 1:i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                if v[i + 1:].strip():
                    return None, "text after the closing quote"
                return "".join(out), None
            out.append(v[i])
            i += 1
        return None, "single-quoted value is not closed"
    if v[0] in "|>[{&*!%@`,?-#" and not (v[0] == "-" and len(v) > 1 and v[1] not in " \t"):
        return None, "a plain value may not start with a YAML indicator character (quote it)"
    if ": " in v or v.endswith(":"):
        return None, "a plain value may not contain ': ' (quote it)"
    if " #" in v or "\t#" in v:
        return None, "a plain value may not contain ' #' (YAML reads a comment; quote it)"
    return v, None


def parse_front_matter(text: str) -> tuple[dict[str, str], list[str]]:
    """`key: value` lines (plus indented lines under `metadata`), each value a YAML scalar."""
    errors: list[str] = []
    if not text.startswith("---\n"):
        return {}, ["SKILL.md must start with a '---' front matter line"]
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, ["front matter is not closed with '---'"]
    fm: dict[str, str] = {}
    current = None
    for ln in text[4:end].split("\n"):
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ln[0] in " \t":
            if current == "metadata":
                continue
            errors.append(f"unexpected indented line: {ln.strip()[:40]}")
            continue
        key, sep, val = ln.partition(":")
        key = key.strip()
        if not sep or (val and val[0] not in " \t"):
            errors.append(f"not a 'key: value' line: {ln[:40]}")
            continue
        if key in fm:
            errors.append(f"duplicate key: {key}")
        value, err = parse_scalar(val)
        if err:
            errors.append(f"{key}: {err}")
        fm[key] = value or ""
        current = key
    return fm, errors


def frontmatter_problems(skill: Path) -> list[str]:
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    fm, errors = parse_front_matter(text)
    for k in fm:
        if k not in ALLOWED_KEYS:
            errors.append(f"unknown front matter key: {k}")
    name, desc = fm.get("name", ""), fm.get("description", "")
    if not name:
        errors.append("name missing")
    elif name != skill.name:
        errors.append(f"name {name!r} does not match folder {skill.name!r}")
    elif len(name) > 64 or not NAME_RE.match(name):
        errors.append(f"name {name!r}: 1-64 lowercase letters, digits and single hyphens")
    if not desc:
        errors.append("description missing")
    elif len(desc) > 1024:
        errors.append(f"description is {len(desc)} characters (max 1024)")
    elif "Use when" not in desc and "Use it when" not in desc:
        errors.append("description must say when to use the skill ('Use when ...')")
    return errors


# ---------------------------------------------------------------- command extraction

@dataclass
class Ref:
    skill: str
    line: str
    kind: str
    target: str
    status: str = "ok"          # ok | pending | error
    detail: str = ""
    flags: list[str] = field(default_factory=list)
    context: str = ""           # the paragraph or code block it came from


def code_blocks(text: str) -> list[tuple[str, str, int]]:
    """(language, body, offset) of each fenced block."""
    out = []
    for m in re.finditer(r"^[ \t]*```([^\n`]*)\n(.*?)^[ \t]*```[ \t]*$", text, re.S | re.M):
        out.append((m.group(1).strip().lower(), m.group(2), m.start()))
    return out


def paragraph_at(text: str, pos: int) -> str:
    start = text.rfind("\n\n", 0, pos)
    end = text.find("\n\n", pos)
    return text[start + 2 if start >= 0 else 0: end if end >= 0 else len(text)]


def logical_lines(body: str) -> list[str]:
    lines, buf = [], ""
    for raw in body.split("\n"):
        s = raw.strip()
        if s.endswith("\\"):
            buf += s[:-1] + " "
            continue
        lines.append(buf + s)
        buf = ""
    if buf:
        lines.append(buf)
    return lines


def split_commands(line: str) -> list[str]:
    """Split a shell line on &&, ||, ; and | outside quotes and <placeholders>; drop a # comment."""
    parts, buf, quote, angle, i = [], "", None, False, 0
    while i < len(line):
        ch = line[i]
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif angle:
            buf += ch
            if ch == ">":
                angle = False
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch == "<" and i + 1 < len(line) and not line[i + 1].isspace() and line[i + 1] not in "<(":
            angle = True
            buf += ch
        elif ch == "#" and (not buf or buf[-1].isspace()):
            break
        elif line.startswith(("&&", "||"), i):
            parts.append(buf)
            buf = ""
            i += 1
        elif ch in ";|":
            parts.append(buf)
            buf = ""
        else:
            buf += ch
        i += 1
    parts.append(buf)
    parts = [p.strip() for p in parts]
    if parts and parts[0].startswith("$ "):
        parts[0] = parts[0][2:]
    return [p for p in parts if p]


def tokens_of(cmd: str) -> list[str]:
    try:
        toks = shlex.split(cmd, posix=True)
    except ValueError:
        toks = cmd.split()
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
            continue
        if t in (">", ">>", "2>", "<", "2>&1"):
            skip = t != "2>&1"
            continue
        if re.match(r"^\d?>>?", t):
            continue
        out.append(t)
    while out and re.match(r"^[A-Z_][A-Z0-9_]*=", out[0]):
        out.pop(0)
    return out


def subshell(line: str) -> str | None:
    """The inside of `( ... )`, optionally followed by one output redirect, else None."""
    m = re.match(r"^\(\s*(.*?)\s*\)\s*(?:\d?>>?\s*\S+\s*)?$", line.strip())
    return m.group(1) if m else None


def extract(skill: Path, text: str | None = None) -> list[tuple[list[str], Path, str, str]]:
    """(tokens, cwd, original line, context) for every command reference in a SKILL.md.

    A token list `["cd", ...]` outside a subshell is returned as is, so resolve() reports it.
    """
    text = text if text is not None else (skill / "SKILL.md").read_text(encoding="utf-8")
    found = []
    for lang, body, off in code_blocks(text):
        if lang in SKIP_LANGS:
            continue
        for ln in logical_lines(body):
            inner = subshell(ln)
            cwd = ROOT
            for cmd in split_commands(inner if inner is not None else ln):
                toks = tokens_of(cmd)
                if not toks:
                    continue
                if toks[0] == "cd":
                    if inner is None:
                        found.append((toks, cwd, cmd, body))
                    elif len(toks) == 2:
                        cwd = (cwd / expand(toks[1], skill)).resolve()
                    continue
                if COMMAND_START.match(" ".join(toks) + " "):
                    found.append((toks, cwd, cmd, body))
    stripped = re.sub(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", "", text, flags=re.S | re.M)
    for m in re.finditer(r"`([^`\n]+)`", stripped):
        span = m.group(1).strip()
        if COMMAND_START.match(span + " "):
            found.append((tokens_of(span), ROOT, span, paragraph_at(stripped, m.start())))
    return found


# ---------------------------------------------------------------- resolution

@functools.lru_cache(maxsize=None)
def entry_points() -> dict[str, tuple[str, str, Path]]:
    """tig-* name -> (module, function, src dir), from every pyproject.toml outside skills/."""
    eps: dict[str, tuple[str, str, Path]] = {}
    for pp in ROOT.rglob("pyproject.toml"):
        if SKILLS_DIR in pp.parents or any(part.startswith(".") for part in pp.relative_to(ROOT).parts):
            continue
        text = pp.read_text(encoding="utf-8")
        if tomllib is not None:
            scripts = tomllib.loads(text).get("project", {}).get("scripts", {})
        else:
            m = re.search(r"^\[project\.scripts\]\n(.*?)(?:^\[|\Z)", text, re.S | re.M)
            scripts = dict(re.findall(r'^([\w.-]+)\s*=\s*"([^"]+)"', m.group(1), re.M)) if m else {}
        for name, target in scripts.items():
            mod, _, fn = target.partition(":")
            src = pp.parent / "src"
            eps[name] = (mod, fn, src if (src / mod.split(".")[0]).is_dir() else pp.parent)
    return eps


@functools.lru_cache(maxsize=None)
def module_dir(module: str) -> Path | None:
    """The folder to put on PYTHONPATH for a top-level module of this repository, or None."""
    top = module.split(".")[0]
    for init in ROOT.rglob(f"{top}/__init__.py"):
        rel = init.relative_to(ROOT).parts
        if SKILLS_DIR in init.parents or any(p.startswith(".") or p in ("tests", "node_modules") for p in rel):
            continue
        return init.parent.parent
    return None


@functools.lru_cache(maxsize=None)
def help_text(argv: tuple[str, ...], pythonpath: str | None, cwd: str) -> tuple[int, str]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if pythonpath:
        env["PYTHONPATH"] = os.pathsep.join([pythonpath] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    try:
        r = subprocess.run(list(argv), cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return r.returncode, r.stdout + r.stderr


METAVAR = r"(?:[A-Z][A-Z0-9_=]*|\{[^}\s]*\})"


def option_specs(help_txt: str) -> dict[str, dict]:
    """flag -> {"nargs": n, "desc": first words} from argparse-style help option lines."""
    specs: dict[str, dict] = {}
    for m in re.finditer(rf"^\s+(?:-\w(?: {METAVAR})?, )?(--[\w-]+)((?: {METAVAR})*)(.*)$", help_txt, re.M):
        nargs = len(m.group(2).split())
        specs.setdefault(m.group(1), {"nargs": nargs, "desc": m.group(3).strip()})
    # usage lines also show metavars: [--out OUT]; fill flags absent from the option list
    for m in re.finditer(rf"\[?(--[\w-]+)((?: {METAVAR})*)", help_txt):
        specs.setdefault(m.group(1), {"nargs": len(m.group(2).split()), "desc": ""})
    return specs


def flags_of(args: list[str]) -> list[str]:
    return [a.split("=", 1)[0] for a in args if a.startswith("--") and len(a) > 2]


def flag_in(flag: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", text) is not None


def value_problems(args: list[str], specs: dict[str, dict]) -> list[str]:
    """A flag the help shows with N metavars must be followed by N values (or use --flag=value)."""
    out = []
    for i, a in enumerate(args):
        if not a.startswith("--") or "=" in a:
            continue
        n = specs.get(a, {}).get("nargs", 0)
        vals = args[i + 1:i + 1 + n]
        if len(vals) < n or any(v.startswith("--") or (v.startswith("-") and not re.match(r"^-[\d.]", v)) for v in vals):
            out.append(f"{a} needs {n} value(s)")
    return out


def split_nested(args: list[str]) -> tuple[list[str], list[str] | None]:
    if "--" in args:
        i = args.index("--")
        return args[:i], args[i + 1:]
    return args, None


def check_python_cli(ref: Ref, base: list[str], args: list[str], pythonpath: str | None, cwd: Path,
                     has_sub: bool) -> None:
    own, _ = split_nested(args)
    sub = [own[0]] if has_sub and own and not own[0].startswith("-") and not own[0].startswith("<") else []
    # a subshell's folder may not exist until an earlier step makes it; --help needs no folder
    code, text = help_text(tuple(base + sub + ["--help"]), pythonpath, str(cwd if cwd.is_dir() else ROOT))
    if code != 0:
        ref.status, ref.detail = "error", f"`{' '.join(sub) or '(no subcommand)'} --help` exited {code}: {text.strip()[-200:]}"
        return
    ref.flags = flags_of(own)
    problems = [f"flag not in `{' '.join(sub)} --help`: {f}" for f in ref.flags if not flag_in(f, text)]
    problems += value_problems(own, option_specs(text))
    if problems:
        ref.status, ref.detail = "error", "; ".join(problems)


def find_lune() -> str | None:
    c = os.environ.get("TIG_LUNE") or shutil.which("lune")
    return c if c and Path(c).is_file() else None


def check_lune(ref: Ref, path: Path, args: list[str]) -> None:
    rel = path.relative_to(ROOT).as_posix() if ROOT in path.parents else None
    ref.flags = flags_of(args)
    lune = find_lune()
    if rel in LUNE_HELP_SAFE and lune:
        code, text = help_text((lune, "run", str(path), "--help", "--json"), None, str(ROOT))
        try:
            doc = json.loads(text.strip().splitlines()[-1] if text.strip() else "")
            commands, usage = doc["commands"], doc["usage"]
        except (ValueError, KeyError, IndexError):
            ref.status, ref.detail = "error", f"`--help --json` did not give a tig.help/v0 object (exit {code})"
            return
        pos = [a for a in args if not a.startswith("-")]
        sub = pos[0] if pos else None
        problems = []
        if sub is None or (sub not in commands and not sub.startswith("<")):
            problems.append(f"subcommand {sub!r} not in {commands}")
        specs = option_specs(usage)
        for f in ref.flags:
            if f not in specs:
                problems.append(f"flag not in --help: {f}")
                continue
            first = (specs[f]["desc"].split() or [""])[0].rstrip(":")
            if first in commands and sub in commands and first != sub:
                problems.append(f"{f} is for `{first}`, not `{sub}`")
        problems += value_problems(args, specs)
        if problems:
            ref.status, ref.detail = "error", "; ".join(problems)
        return
    src = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in path.parent.rglob("*.luau")
                    if "tests" not in p.relative_to(path.parent).parts)
    missing = [f for f in ref.flags if f'"{f}"' not in src and f"'{f}'" not in src]
    if missing:
        ref.status, ref.detail = "error", f"flag(s) not defined in the Lune sources: {', '.join(missing)}"
    elif rel in LUNE_HELP_SAFE:
        ref.detail = "Lune not found: flags checked against the sources only (weaker)"


def resolve(skill: Path, toks: list[str], cwd: Path, line: str, context: str) -> list[Ref]:
    refs: list[Ref] = []
    head = toks[0]
    py = [sys.executable]
    if head == "cd":
        refs.append(Ref(skill.name, line, "cd", " ".join(toks[1:]), "error",
                        "a bare `cd` changes the folder for every later step: use a subshell `( cd <dir> && ... )`",
                        context=context))
    elif head.startswith("tig-"):
        ref = Ref(skill.name, line, "entry-point", head, context=context)
        ep = entry_points().get(head)
        if not ep:
            ref.status, ref.detail = "error", f"no [project.scripts] entry point named {head}"
        else:
            mod, fn, src = ep
            base = py + ["-c", f"import sys; sys.argv[0] = {head!r}; from {mod} import {fn} as f; sys.exit(f())"]
            check_python_cli(ref, base, toks[1:], str(src), cwd, has_sub=True)
        refs.append(ref)
        _, nested = split_nested(toks[1:])
        if nested and COMMAND_START.match(" ".join(nested) + " "):
            refs += resolve(skill, nested, cwd, " ".join(nested), context)
    elif head in ("python", "python3") and len(toks) >= 3 and toks[1] == "-m":
        mod = toks[2]
        ref = Ref(skill.name, line, "module", mod, context=context)
        d = module_dir(mod)
        if d is None:
            if mod.split(".")[0] in PENDING:
                p = PENDING[mod.split(".")[0]]
                ref.status, ref.detail = "pending", f"{p['why']} (spec {p['spec']})"
                if p["marker"] not in context:
                    ref.status, ref.detail = "error", f"pending dependency {mod} not marked '{p['marker']}' in its paragraph"
            else:
                ref.status, ref.detail = "error", f"module {mod} not found in this repository"
        else:
            check_python_cli(ref, py + ["-m", mod], toks[3:], str(d), cwd, has_sub=True)
        refs.append(ref)
    elif head in ("python", "python3") and len(toks) >= 3 and toks[1].endswith(".py") \
            and (cwd / expand(toks[1], skill)).resolve() == (ROOT / "tig.py").resolve():
        tools = launcher_tools()
        tool = toks[2]
        if tool not in tools:
            refs.append(Ref(skill.name, line, "toolkit", f"tig.py {tool}", "error",
                            f"tig.py has no tool {tool!r} (tools: {', '.join(sorted(tools))})", context=context))
        else:
            ref = Ref(skill.name, line, "toolkit", tools[tool][1], context=context)
            check_python_cli(ref, py + [str(ROOT / "tig.py"), tool], toks[3:], None, cwd, has_sub=True)
            refs.append(ref)
            _, nested = split_nested(toks[3:])
            if nested and COMMAND_START.match(" ".join(nested) + " "):
                refs += resolve(skill, nested, cwd, " ".join(nested), context)
    elif head in ("python", "python3") and len(toks) >= 2 and toks[1].endswith(".py"):
        ref = Ref(skill.name, line, "script", toks[1], context=context)
        path = cwd / expand(toks[1], skill)   # the repository root, or an enclosing subshell's folder
        if not path.is_file():
            ref.status, ref.detail = "error", f"script {toks[1]} not found from {'the repository root' if cwd == ROOT else cwd.relative_to(ROOT).as_posix()}"
        elif flags_of(toks[2:]):
            check_python_cli(ref, py + [str(path)], toks[2:], None, path.parent, has_sub=False)
        refs.append(ref)
    elif head in ("lune", LUNE_VAR) and len(toks) >= 3 and toks[1] == "run":
        ref = Ref(skill.name, line, "lune", toks[2], context=context)
        cands = [cwd / (expand(toks[2], skill) + ext) for ext in ("", ".luau", ".lua")]
        path = next((c for c in cands if c.is_file()), None)
        if head == "lune":
            ref.status, ref.detail = "error", f'bare `lune`: write "{LUNE_VAR}" run ... (TIG_LUNE, then PATH)'
        elif path is None:
            ref.status, ref.detail = "error", f"Lune script {toks[2]} not found"
        else:
            check_lune(ref, path, toks[3:])
        refs.append(ref)
    elif head == "pip" and "install" in toks:
        for t in toks[toks.index("install") + 1:]:
            if t.startswith("-"):
                continue
            ref = Ref(skill.name, line, "pip-path", t, context=context)
            p = expand(t.split("[", 1)[0], skill)
            if not ((cwd / p).is_dir() and ((cwd / p / "pyproject.toml").is_file())):
                ref.status, ref.detail = "error", f"pip install path {t} is not a package folder"
            refs.append(ref)
    elif head in ("python", "python3"):
        refs.append(Ref(skill.name, line, "python", " ".join(toks[1:3]), "error",
                        "unrecognised python invocation (use -m <module> or a .py path)", context=context))
    return refs


def expand(token: str, skill: Path) -> str:
    """`${CLAUDE_SKILL_DIR}/x` -> <skill>/x and `$TIG_TOOLKIT/x` -> <repo>/x (other text unchanged)."""
    for v in SKILL_DIR_VARS:
        if token == v or token.startswith(v + "/"):
            return str(skill) + token[len(v):]
    for v in TOOLKIT_VARS:
        if token == v or token.startswith(v + "/"):
            return str(ROOT) + token[len(v):]
    return token


def is_portable(token: str) -> bool:
    return any(token == v or token.startswith(v + "/") for v in SKILL_DIR_VARS + TOOLKIT_VARS)


@functools.lru_cache(maxsize=None)
def launcher_tools() -> dict[str, tuple[str, str, tuple[str, ...]]]:
    """tig.py's TOOLS table: tool -> (entry "module:function", installed command, source folders)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("tig_launcher_for_skillcheck", ROOT / "tig.py")
    if spec is None or spec.loader is None:
        return {}
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return dict(mod.TOOLS)


def check_skill(skill: Path, text: str | None = None) -> list[Ref]:
    refs: list[Ref] = []
    for toks, cwd, line, context in extract(skill, text):
        refs += resolve(skill, toks, cwd, line, context)
    return refs


# ---------------------------------------------------------------- portability (copied skills)

def _command_lines(text: str):
    """(line, is_inline) for every code-block line and inline command span of a SKILL.md."""
    for lang, body, _ in code_blocks(text):
        if lang in SKIP_LANGS:
            continue
        for ln in logical_lines(body):
            if ln.strip():
                yield ln, False
    stripped = re.sub(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", "", text, flags=re.S | re.M)
    for m in re.finditer(r"`([^`\n]+)`", stripped):
        span = m.group(1).strip()
        if COMMAND_START.match(span + " "):
            yield span, True


def portability_problems(skill: Path, text: str | None = None) -> list[str]:
    """Commands that only work from this repository's root. A skill folder is copied into another
    project's `.claude/skills/` (or `.agents/skills/`), so its own scripts must be named through
    `${CLAUDE_SKILL_DIR}` and toolkit files (scripts, Lune scripts, packages to install, folders to
    `cd` into) through `$TIG_TOOLKIT`. Installed commands (`tig-*`, `python -m`) and the project's own
    files (`out/<run>/...`, `--root .`) need neither."""
    text = text if text is not None else (skill / "SKILL.md").read_text(encoding="utf-8")
    bad: list[str] = []
    for ln, _inline in _command_lines(text):
        inner = subshell(ln)
        portable_cwd = False
        for cmd in split_commands(inner if inner is not None else ln):
            toks = tokens_of(cmd)
            if not toks:
                continue
            head = toks[0]
            if head == "cd" and inner is not None and len(toks) == 2:
                target = toks[1]
                portable_cwd = is_portable(target)
                if not portable_cwd and not target.startswith("out/"):
                    bad.append(f"`cd {target}`: name toolkit folders as \"$TIG_TOOLKIT/...\" ({ln[:80]})")
                continue
            paths: list[str] = []
            if head in ("python", "python3") and len(toks) >= 2 and toks[1].endswith(".py"):
                paths.append(toks[1])
            elif head in ("lune", LUNE_VAR) and len(toks) >= 3 and toks[1] == "run":
                paths.append(toks[2])
            elif head == "pip" and "install" in toks:
                paths += [t for t in toks[toks.index("install") + 1:] if not t.startswith("-")]
                if sum(1 for t in toks if t == "-e") not in (0, len(paths)):
                    bad.append(f"`pip install -e a b` installs only the first path editable: one -e per path ({ln[:80]})")
            for pth in paths:
                if is_portable(pth) or (portable_cwd and not pth.startswith(("/", "..")) and ":" not in pth):
                    if pth.startswith(SKILL_DIR_VARS):
                        real = Path(expand(pth, skill)).resolve()
                        if skill.resolve() not in real.parents:
                            bad.append(f"{pth}: ${{CLAUDE_SKILL_DIR}} must name a file inside this skill")
                    continue
                bad.append(f"{pth}: works only from the toolkit root; write \"${{CLAUDE_SKILL_DIR}}/...\" for this "
                           f"skill's files or \"$TIG_TOOLKIT/...\" for the toolkit's ({ln[:80]})")
    return bad


# ---------------------------------------------------------------- operator-chosen options

def option_values(text: str, flag: str) -> list[str]:
    """Values given to `flag` in the code blocks of a SKILL.md (placeholders kept whole)."""
    vals = []
    for lang, body, _ in code_blocks(text):
        if lang in SKIP_LANGS:
            continue
        for m in re.finditer(rf"(?<![\w-]){re.escape(flag)}[ =](<[^<>\n]+>|\S+)", body):
            vals.append(m.group(1))
    return vals


# ---------------------------------------------------------------- paths and secrets

def _p(*parts: str) -> str:
    return "".join(parts)


MACHINE_PATH_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s`'\"]*"),       # drive letters
    re.compile(_p(r"/", r"Users/[^\s/`]+")), re.compile(_p(r"/", r"home/[^\s/`<]+")),
    re.compile(_p(r"/", r"Volumes/[^\s/`]+")),
    re.compile(_p(r"\\\\", r"Users\\\\")), re.compile(_p("App", "Data"), re.I),
    re.compile(r"/(?:private/)?tmp/[^\s`]+"), re.compile(_p("~", r"[/\\]")),
    re.compile(_p(r"\$", r"\{?HOME\}?[/\\]")), re.compile(_p(r"\$", r"(?:env:)?USERPROFILE"), re.I),
    re.compile(_p("%", r"(?:USERPROFILE|", "APP", "DATA|LOCAL", "APP", "DATA|HOMEPATH|HOMEDRIVE)%"), re.I),
]
SECRET_PATTERNS = [
    re.compile(_p("sk-", r"[A-Za-z0-9_-]{16,}")), re.compile(_p("gh", r"[pousr]_[A-Za-z0-9]{20,}")),
    re.compile(_p("AK", r"IA[0-9A-Z]{16}")), re.compile(_p("-----BEGIN ", r"[A-Z ]*PRIVATE KEY-----")),
    re.compile(_p(r"\.ROBLO", "SECURITY")), re.compile(_p("xox", r"[baprs]-[A-Za-z0-9-]{10,}")),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-/+]{16,}"),
]


def scan_text(text: str) -> list[str]:
    hits = []
    for pat in MACHINE_PATH_PATTERNS:
        for m in pat.finditer(text):
            hits.append(f"machine path: {m.group(0)[:60]}")
    for pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            hits.append(f"possible secret: {m.group(0)[:12]}...")
    return hits


def scannable_files() -> list[Path]:
    out = []
    for p in SKILLS_DIR.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".md", ".py", ".luau", ".json", ".txt", ".toml", ".sh", ".ps1"):
            out.append(p)
    return sorted(out)


if __name__ == "__main__":
    bad = 0
    for s in skill_dirs():
        for r in check_skill(s):
            bad += r.status == "error"
            print(f"{r.status:<7} {s.name:<28} {r.kind:<11} {r.target:<34} {' '.join(r.flags)} {r.detail}")
        for prob in portability_problems(s):
            bad += 1
            print(f"error   {s.name:<28} portable    {prob}")
    sys.exit(1 if bad else 0)
