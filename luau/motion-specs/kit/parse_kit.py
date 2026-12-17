"""Parse the motion-specs Studio check kit's output into a JSON result (stdlib only).

Reads a Studio log file (or a saved Output text) and finds the kit's lines

    MSKIT|_start|INFO|session=<id> kit=<v> motion=<v> engine=<v> cases=<a,b,...>
    MSKIT|<case>|INFO|<key=value ...>
    MSKIT|<case>|PASS|<key=value ...>
    MSKIT|<case>|FAIL|<key=value ...> problems=<free text>
    MSKIT|_done|INFO|session=<id> passed=<n> failed=<m>
    MotionSpecsKit: session <id> finished: <n> passed, <m> failed

and reports the LAST session in the file. A kit line counts only after a
session header (``_start``): lines with no header before them are ignored and
noted. A marker counts only when ANCHORED: at the start of the line, after an
Output timestamp ("10:41:07.512  "), or after a Studio log prefix
("<time>,<num>,<hex>,<num> [FLog::CreatorOutput] " as Studio 0.751 writes
prints, or "[FLog::Output] "). When the Output's context suffix is present
(" - Client - MotionSpecsKitRunner:123") it must name the kit's runner.

The same line written twice (a log that carries a print under two FLog
channels) counts once; a case reported twice with different text makes the
result partial.

Usage:
    python parse_kit.py <log-or-output.txt> [--json] [--out FILE] [--overwrite]
    python parse_kit.py --latest [--logs-dir DIR] [--json] ...

--latest picks the newest *_Studio_*_last.log in DIR (default
%LOCALAPPDATA%\\Roblox\\logs; on macOS ~/Library/Logs/Roblox).

Exit codes:
    0  complete: a session header, every kit case, and a matching _done line
    2  input error (missing or unreadable file, no log found, bad arguments,
       --out exists without --overwrite)
    3  partial: a case or the _done line is missing, counts disagree, or a
       kit line in the session is malformed or contradicts another
    5  empty: no kit session header in the input
A FAIL row does not change the exit code: read result.all_passed.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import sys
from typing import Any

SCHEMA = "tig.motion-kit-result/v0"
TOOL = "motion-kit-parse"
TOOL_VERSION = "0.1.0"

# kit/RunnerCore.luau RunnerCore.CASES, in order (a test keeps them equal)
KIT_CASES = [
    "tween_conflict",
    "delayed_start_value",
    "two_motion_instances",
    "completion",
    "chain_completion",
    "tween_conflict_chain",
]

EXIT_OK, EXIT_INPUT, EXIT_PARTIAL, EXIT_EMPTY = 0, 2, 3, 5

_MARK = "MSKIT|"
_PREFIX = (
    r"^\s*"
    r"(?:\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s+(?:-\s+)?)?"                       # Output timestamp
    r"(?:(?:\S+\s+)?\[FLog::(?:CreatorOutput|Output)\]\s+)?"                # Studio log prefix
)
_ANCHOR = re.compile(_PREFIX + r"MSKIT\|")
_HUMAN = re.compile(_PREFIX + r"MotionSpecsKit: session (\S+) finished: (\d+) passed, (\d+) failed")
_CONTEXT_SUFFIX = re.compile(r"\s+-\s+(Client|Server|Edit|Studio)\s+-\s+(\S.*)$")
_KIT_SOURCE = re.compile(r"(?:^|\.)MotionSpecsKitRunner:\d+\s*$")
_CASE_NAME = re.compile(r"^[A-Za-z0-9_]+$")
_VERDICTS = {"PASS", "FAIL", "INFO"}


class InputError(Exception):
    pass


def split_details(details: str) -> tuple[dict[str, str], str | None]:
    """key=value fields, and the free-text problems field (always last)."""
    problems = None
    head = details
    if details.startswith("problems="):
        head, problems = "", details[len("problems="):]
    else:
        i = details.find(" problems=")
        if i >= 0:
            head, problems = details[:i], details[i + len(" problems="):]
    kv: dict[str, str] = {}
    for token in head.split():
        if "=" in token:
            k, v = token.split("=", 1)
            kv[k] = v
    return kv, problems


def _strip_context(body: str) -> tuple[str, bool]:
    ctx = _CONTEXT_SUFFIX.search(body)
    if ctx is None:
        return body, True
    if not _KIT_SOURCE.search(ctx.group(2)):
        return body, False
    return body[:ctx.start()], True


def parse_lines(lines: list[str]) -> dict[str, Any]:
    """Parse text lines into kit sessions. Pure function; no I/O."""
    sessions: list[dict[str, Any]] = []
    warnings: dict[str, dict[str, Any]] = {}

    def warn(code: str, message: str) -> None:
        w = warnings.setdefault(code, {"code": code, "message": message, "count": 0})
        w["count"] += 1

    current: dict[str, Any] | None = None
    for lineno, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        h = _HUMAN.match(line)
        if h is not None:
            if current is not None and current["session"] == h.group(1):
                current["human"] = {"passed": int(h.group(2)), "failed": int(h.group(3))}
            continue
        if _MARK not in line:
            continue
        m = _ANCHOR.match(line)
        if m is None:
            warn("UNANCHORED_MARKER", "a line contains MSKIT| but not in the kit's line format; not counted")
            continue
        body, ours = _strip_context(line[m.end():])
        if not ours:
            warn("FOREIGN_SOURCE", "an MSKIT line came from a script other than MotionSpecsKitRunner; not counted")
            continue
        parts = body.split("|", 2)
        if len(parts) != 3 or not _CASE_NAME.match(parts[0]) or parts[1] not in _VERDICTS:
            if current is not None:
                current["malformed"] += 1
            warn("MALFORMED_LINE", "an MSKIT line did not match MSKIT|<case>|PASS/FAIL/INFO|<details>")
            continue
        case, verdict, details = parts[0], parts[1], parts[2].strip()
        if case == "_start":
            kv, _ = split_details(details)
            sid = kv.get("session")
            if current is not None and sid is not None and current["session"] == sid:
                continue  # the same header logged twice
            current = {
                "session": sid,
                "kit": kv.get("kit"),
                "motion": kv.get("motion"),
                "engine": kv.get("engine"),
                "announced_cases": [c for c in kv.get("cases", "").split(",") if c],
                "rows": {},
                "seen": set(),
                "done": None,
                "human": None,
                "malformed": 0,
                "conflicts": 0,
                "start_line": lineno,
            }
            sessions.append(current)
            continue
        if current is None:
            warn("NO_SESSION_HEADER", "MSKIT lines appeared before any session header; not counted")
            continue
        if (case, verdict, details) in current["seen"]:
            continue  # the same line logged twice
        current["seen"].add((case, verdict, details))
        if case == "_done":
            kv, _ = split_details(details)
            current["done"] = {
                "session": kv.get("session"),
                "passed": int(kv["passed"]) if kv.get("passed", "").isdigit() else None,
                "failed": int(kv["failed"]) if kv.get("failed", "").isdigit() else None,
            }
            continue
        row = current["rows"].setdefault(case, {"case": case, "verdict": None, "fields": {}, "problems": None, "info": [], "line": None})
        kv, problems = split_details(details)
        if verdict == "INFO":
            row["info"].append(kv)
            continue
        if row["verdict"] is not None:
            current["conflicts"] += 1
            warn("DUPLICATE_CASE", "a case was reported twice with different text in one session; FAIL wins")
            if verdict != "FAIL":
                continue
        row["verdict"] = verdict
        row["fields"] = kv
        row["problems"] = problems
        row["line"] = lineno
    for s in sessions:
        s.pop("seen", None)
    return {"sessions": sessions, "warnings": list(warnings.values())}


def evaluate(parsed: dict[str, Any]) -> dict[str, Any]:
    """Pick the last session and judge completeness. Pure function."""
    sessions = parsed["sessions"]
    warnings = list(parsed["warnings"])
    if not sessions:
        return {"status": "empty", "exit_code": EXIT_EMPTY, "session": None, "warnings": warnings,
                "reasons": ["no kit session header (MSKIT|_start) in the input"]}
    s = sessions[-1]
    reasons: list[str] = []
    rows = s["rows"]
    missing = [c for c in KIT_CASES if c not in rows or rows[c]["verdict"] is None]
    for c in s["announced_cases"]:
        if c not in KIT_CASES:
            reasons.append(f"the session announced an unknown case {c!r}")
    if missing:
        reasons.append("missing cases: " + ", ".join(missing))
    extra = [c for c in rows if c not in KIT_CASES]
    if extra:
        reasons.append("unknown cases reported: " + ", ".join(sorted(extra)))
    passed = sum(1 for c in KIT_CASES if c in rows and rows[c]["verdict"] == "PASS")
    failed = sum(1 for c in KIT_CASES if c in rows and rows[c]["verdict"] == "FAIL")
    done = s["done"]
    if done is None:
        reasons.append("no _done line (the run was stopped early or the log was cut)")
    else:
        if done["session"] != s["session"]:
            reasons.append("the _done line names another session")
        if done["passed"] != passed or done["failed"] != failed:
            reasons.append(f"_done says passed={done['passed']} failed={done['failed']}, rows say passed={passed} failed={failed}")
    if s["human"] is not None and (s["human"]["passed"], s["human"]["failed"]) != (passed, failed):
        reasons.append("the 'finished' line's counts differ from the rows")
    if s["malformed"]:
        reasons.append(f"{s['malformed']} malformed kit line(s) in the session")
    if s["conflicts"]:
        reasons.append(f"{s['conflicts']} case(s) reported twice with different text")
    status = "complete" if not reasons else "partial"
    delayed = rows.get("delayed_start_value")
    observed = None
    if delayed is not None:
        for info in delayed["info"]:
            observed = info.get("observed", observed)
        observed = delayed["fields"].get("observed", observed)
    chain = rows.get("tween_conflict_chain")
    result_rows = []
    for c in KIT_CASES + sorted(extra):
        r = rows.get(c)
        if r is None:
            result_rows.append({"case": c, "verdict": "MISSING", "fields": {}, "problems": None, "info": []})
        else:
            result_rows.append(r)
    return {
        "status": status,
        "exit_code": EXIT_OK if status == "complete" else EXIT_PARTIAL,
        "reasons": reasons,
        "session": s["session"],
        "kit": s["kit"],
        "motion": s["motion"],
        "engine": s["engine"],
        "sessions_in_input": len(sessions),
        "announced_cases": s["announced_cases"],
        "passed": passed,
        "failed": failed,
        "all_passed": status == "complete" and failed == 0,
        "findings": {
            "delayed_start_value_read_at": observed,
            "tween_conflict_chain_final_owner": chain["fields"].get("final_owner") if chain else None,
        },
        "rows": result_rows,
        "warnings": warnings,
    }


def newest_log(logs_dir: str) -> str:
    pattern = os.path.join(logs_dir, "*_Studio_*_last.log")
    found = [p for p in glob.glob(pattern) if os.path.isfile(p)]
    if not found:
        raise InputError(f"no *_Studio_*_last.log in {logs_dir}")
    return max(found, key=lambda p: (os.path.getmtime(p), p))


def default_logs_dir() -> str:
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Logs/Roblox")
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        raise InputError("LOCALAPPDATA is not set; pass --logs-dir")
    return os.path.join(base, "Roblox", "logs")


def read_input(path: str) -> tuple[list[str], dict[str, Any]]:
    if not os.path.isfile(path):
        raise InputError(f"not a file: {path}")
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise InputError(f"cannot read {path}: {e}") from e
    text = data.decode("utf-8", errors="replace")
    return text.splitlines(), {"path": os.path.abspath(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def summary(result: dict[str, Any]) -> str:
    out = [f"status: {result['status']}"]
    if result.get("session"):
        out.append(f"session {result['session']} kit {result['kit']} engine {result['engine']}: "
                   f"{result['passed']} passed, {result['failed']} failed"
                   + (" (all passed)" if result.get("all_passed") else ""))
        for r in result["rows"]:
            line = f"  {r['verdict']:<7} {r['case']}"
            if r.get("problems"):
                line += f": {r['problems']}"
            out.append(line)
        f = result.get("findings", {})
        out.append(f"delayed tween reads its start value at: {f.get('delayed_start_value_read_at')}")
    for reason in result.get("reasons", []):
        out.append(f"  ! {reason}")
    for w in result.get("warnings", []):
        out.append(f"  warning {w['code']} x{w['count']}: {w['message']}")
    return "\n".join(out)


def _network_arg(ns):
    """Network audit (docs/security/network-audit.md): a `\\\\host\\share`, `//host/share`, `\\\\?\\UNC` path or
    a mapped network drive is refused before any filesystem call; on Windows touching it makes the OS
    contact the host (SMB, then WebDAV) and can send the user's credentials hash. Pure string work."""
    if sys.platform != "win32":
        return None
    import ctypes
    for k, v in sorted(vars(ns).items()):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            s = x.replace("/", "\\") if isinstance(x, str) else ""
            if s.startswith("\\\\") or s.upper().startswith("\\??\\") or (
                    len(s) >= 2 and s[1] == ":" and s[0].isalpha()
                    and ctypes.windll.kernel32.GetDriveTypeW(s[0] + ":\\") == 4):  # DRIVE_REMOTE
                return k, x
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="parse_kit.py", description="Parse the motion-specs Studio check kit's output.")
    ap.add_argument("file", nargs="?", help="Studio log or saved Output text")
    ap.add_argument("--latest", action="store_true", help="use the newest *_Studio_*_last.log")
    ap.add_argument("--logs-dir", help="folder for --latest (default: Studio's log folder)")
    ap.add_argument("--json", action="store_true", help="print the JSON result instead of a summary")
    ap.add_argument("--out", help="also write the JSON result to this file")
    ap.add_argument("--overwrite", action="store_true", help="replace an existing --out file")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return EXIT_INPUT if e.code not in (0, None) else 0
    bad = _network_arg(args)
    if bad:
        print(f"parse_kit: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return EXIT_INPUT
    try:
        if args.latest == (args.file is not None):
            raise InputError("give a file or --latest (one of them)")
        if args.logs_dir and not args.latest:
            raise InputError("--logs-dir needs --latest")
        path = newest_log(args.logs_dir or default_logs_dir()) if args.latest else args.file
        if args.out and os.path.exists(args.out) and not args.overwrite:
            raise InputError(f"{args.out} exists; pass --overwrite to replace it")
        lines, source = read_input(path)
    except InputError as e:
        print(f"parse_kit: {e}", file=sys.stderr)
        return EXIT_INPUT
    result = evaluate(parse_lines(lines))
    full = {"schema": SCHEMA, "tool": TOOL, "tool_version": TOOL_VERSION, "source": source, "result": result}
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(full, f, indent=2, sort_keys=False)
            f.write("\n")
    if args.json:
        print(json.dumps(full, indent=2))
    else:
        print(f"source: {source['path']}")
        print(summary(result))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
