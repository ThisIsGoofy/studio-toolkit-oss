"""Parse CameraLease runtime-kit output into a JSON matrix (stdlib only).

Reads a saved Studio Output text or a Studio log file, finds the lines

    CLEASE|<case>|PASS|<details>
    CLEASE|<case>|FAIL|<details>
    CLEASE|_start|INFO|session=<id> kit=<v> cases=<a,b,...>
    CLEASE|_done|INFO|session=<id> passed=<n> failed=<m>

and reports one row per end-path case for the LAST session in the file.
When the file holds more than one session, a FAIL row in ANY earlier session
makes the result partial (EARLIER_SESSION_FAILED, exit 3) and all_passed false:
an earlier failure is never hidden behind a later clean run. Every session is
summarised in result.sessions.

A line counts only when the marker is ANCHORED: at the start of the line, or
right after an Output timestamp ("10:41:07.512  "), or after a Studio log
prefix ("<iso-time>,<num>,<hex>,<num> [FLog::Output] ", or the Studio 0.751 form
"<iso-time>,<num>,<hex>,<num>,Info [FLog::CreatorOutput] ", seen in a real run). When the Output's
context suffix is present (" - Client - CameraLeaseKitRunner:212") it must
name the kit's runner script. Any other line containing "CLEASE|" is not
counted and makes the result partial (UNANCHORED_MARKER / FOREIGN_SOURCE).

Source identity (security fix F1): only the Output context suffix proves which
script printed a line. A counted line carries the runner identity only when its
suffix names CameraLeaseKitRunner; result.source_authenticated is true only when
every counted line does. Rules, strictest first:
  * once any CLEASE line in the file carries the runner suffix, a CLEASE line
    without a suffix is not counted (MISSING_CONTEXT, partial);
  * Studio log-file lines ("[FLog::Output]" prefix) have no context at all, so a
    session read from a log file is UNAUTHENTICATED_SOURCE: partial (exit 3) and
    all_passed false. The log file stays usable for diagnosis, never as a pass;
  * plain lines (no prefix, no suffix: an Output copy without context, the Lune
    offline sample) are counted but source_authenticated is false, and
    skills/verify-camera-restoration/scripts/matrix_check.py refuses them for any
    studio/emulator/device claim.
The _done line must name the same session and its passed/failed counts must
equal the rows; otherwise the result is partial. The log prefix formats are
INFERRED from Studio output seen in docs and examples, not verified here.

Kit versions (KIT_CASES): the case list each kit version runs. For a known
version (0.2.0: 11 cases; 0.3.0: those 11 unchanged plus 7) every case of that
version is expected, announced or not, so a subset run (the Runner's Cases
attribute) reports the rest MISSING; an announced case the version does not
know is UNKNOWN_CASE (partial). Unknown or absent versions (older logs, test
fixtures) keep the old rule: the announced cases plus the spec end paths.

Session nonce (kit 0.3.0 and later, NONCE_KITS): the Runner draws a random
nonce per session (HttpService GUID, 32 hex digits) and prints nonce=<hex> as
the first token of EVERY CLEASE line, plus runner=<script name> in _start. A
line of that session whose first token is not the header's nonce is not
counted (NONCE_MISMATCH, partial). result.session_bound is true when the
header nonce is well formed and no line of the session lacked it;
result.runner_named is true when _start says runner=CameraLeaseKitRunner.
Threat model, decided: the nonce proves CONSISTENCY, not IDENTITY. It stops
lines injected by a script that does not read the Output, lines replayed from
another session, and sessions spliced together. It does not stop a script in
the same place (or a Studio plugin) that reads the Output through LogService
(MessageOut / GetLogHistory), copies the nonce and prints matching lines; and
runner= is self-reported text. No secret can be hidden from such a script
inside the place, so no in-place token can prove which script printed a line.
Therefore a Studio log file stays UNAUTHENTICATED_SOURCE (partial,
source_authenticated false) even when session_bound is true; the only identity
evidence remains the Output window's context suffix, which Studio writes, not
the script. For nonce kits source_authenticated additionally requires
session_bound (suffix on every line AND the nonce on every line).

Usage:
    python clease_parse.py <output-or-log.txt> [--json] [--out FILE] [--overwrite]
                           [--fail-empty]

Exit codes (docs/contracts/CONTRACTS.md §3):
    0  parsed; every case the session announced and every spec end path is present
    2  input error (missing, not a file, unreadable, bad arguments, unsafe --out)
    3  partial: CLEASE markers present but none counted, a case is missing, the _done line is missing, lines are malformed,
       an earlier session in the file FAILED, or the lines are unauthenticated
       (Studio log file, or suffix-less lines next to runner-suffixed ones)
    5  no CLEASE lines and --fail-empty
A FAIL row in the reported (last) session does not change the exit code: read
result.all_passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import traceback
from typing import Any

SCHEMA = "tig.cameralease-matrix/v0"
TOOL = "clease-parse"
TOOL_VERSION = "0.3.0"

# The cases each runtime-kit version runs (kit/RunnerCore.luau CASES). Never edit
# an existing entry: old logs must keep parsing against the list they ran.
_CASES_020 = ["complete", "skip", "preempt", "busy", "timeout", "double_acquire",
              "gui_disabled", "gui_removed", "respawn", "camera_replaced", "destroyed"]
KIT_CASES: dict[str, list[str]] = {
    "0.2.0": list(_CASES_020),
    "0.3.0": _CASES_020 + ["queued_interrupt", "respawn_held_timeout", "respawn_twice",
                           "timeout_during_respawn", "competing_writer", "preempt_during_respawn",
                           "release_no_character"],
}
# Kit versions whose lines carry the session nonce.
NONCE_KITS = frozenset({"0.3.0"})
KIT_RUNNER_NAME = "CameraLeaseKitRunner"
_NONCE = re.compile(r"^[0-9A-Fa-f]{16,64}$")

# The end paths specs/camera-lease.md §4 requires the kit to check on Play,
# mapped to the kit's case names (GUI close is checked both ways).
SPEC_END_PATHS: dict[str, list[str]] = {
    "complete": ["complete"],
    "skip": ["skip"],
    "preempt": ["preempt"],
    "respawn": ["respawn"],
    "timeout": ["timeout"],
    "double_acquire": ["double_acquire"],
    "gui_close": ["gui_disabled", "gui_removed"],
}

_MARK = "CLEASE|"
_ANCHOR = re.compile(
    r"^\s*"
    r"(?:\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s+(?:-\s+)?)?"            # Output timestamp
    # Studio log: "<iso>,<secs>,<thread>,<n> [FLog::Output] " (older) or
    # "<iso>,<secs>,<thread>,<n>,Info [FLog::CreatorOutput] " (Studio 0.751, seen 2026-12-16)
    r"(?:\d{4}-\d{2}-\d{2}T\S*?,[\d.]+,[0-9A-Fa-f]+,\d+(?:,[A-Za-z]+)?\s+\[FLog::(?:Output|CreatorOutput)\]\s+)?"
    r"CLEASE\|"
)
_CONTEXT_SUFFIX = re.compile(r"\s+-\s+(Client|Server|Edit|Studio)\s+-\s+(\S.*)$")
_KIT_SOURCE = re.compile(r"(?:^|\.)CameraLeaseKitRunner:\d+\s*$")
_LOG_PREFIX = re.compile(r"\[FLog::(?:Output|CreatorOutput)\]")
_CASE_NAME = re.compile(r"^[A-Za-z0-9_]+$")
_VERDICTS = {"PASS", "FAIL", "INFO"}


class InputError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _kv(details: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for token in details.split():
        if "=" in token:
            k, v = token.split("=", 1)
            out[k] = v
    return out


def parse_lines(lines: list[str]) -> dict[str, Any]:
    """Parse text lines into sessions. Pure function; no I/O."""
    sessions: list[dict[str, Any]] = []
    warnings: dict[str, dict[str, Any]] = {}

    def warn(code: str, message: str) -> None:
        w = warnings.setdefault(code, {"code": code, "message": message, "count": 0})
        w["count"] += 1

    # Does any anchored CLEASE line carry the runner's context suffix? Then every
    # counted line must (a suffix-less line next to them is another script's).
    context_mode = False
    for raw in lines:
        if _MARK in raw:
            m = _ANCHOR.match(raw)
            if m is not None:
                ctx = _CONTEXT_SUFFIX.search(raw[m.end():].rstrip("\r\n"))
                if ctx is not None and _KIT_SOURCE.search(ctx.group(2)):
                    context_mode = True
                    break

    current: dict[str, Any] | None = None
    for lineno, raw in enumerate(lines, start=1):
        if _MARK not in raw:
            continue
        m = _ANCHOR.match(raw)
        if m is None:
            warn("UNANCHORED_MARKER", "a line contains CLEASE| but not in the kit's line format; not counted")
            continue
        body = raw[m.end():].rstrip("\r\n")
        ctx = _CONTEXT_SUFFIX.search(body)
        if ctx is not None:
            if not _KIT_SOURCE.search(ctx.group(2)):
                warn("FOREIGN_SOURCE", "a CLEASE line came from a script other than CameraLeaseKitRunner; not counted")
                continue
            body = body[:ctx.start()]
            origin = "runner"
        elif context_mode:
            warn("MISSING_CONTEXT", "a CLEASE line without the runner's context suffix in output that has it; "
                                    "not counted")
            continue
        elif _LOG_PREFIX.search(raw[:m.end()]):
            origin = "studio-log"
        else:
            origin = "plain"
        parts = body.split("|", 2)
        if len(parts) != 3 or not _CASE_NAME.match(parts[0]) or parts[1] not in _VERDICTS:
            warn("MALFORMED_LINE", "a CLEASE line did not match CLEASE|<case>|PASS/FAIL/INFO|<details>")
            continue
        case, verdict, details = parts[0], parts[1], parts[2].strip()
        if case == "_start":
            kv = _kv(details)
            cases = [c for c in kv.get("cases", "").split(",") if c]
            kit = kv.get("kit")
            nonce = kv.get("nonce")
            needs_nonce = kit in NONCE_KITS
            nonce_ok = bool(nonce) and _NONCE.match(nonce) is not None
            if needs_nonce and not nonce_ok:
                warn("NONCE_MISSING", "a kit session that must carry a nonce has none (or a malformed one) in _start; "
                                      "its lines cannot be bound to it")
            current = {
                "session": kv.get("session"),
                "kit": kit,
                "announced_cases": cases,
                "rows": {},
                "order": [],
                "done": None,
                "start_line": lineno,
                "origins": {origin},
                "needs_nonce": needs_nonce,
                "nonce": nonce if nonce_ok else None,
                "nonce_rejected": 0,
                "runner": kv.get("runner"),
            }
            sessions.append(current)
            continue
        if current is None:
            # lines before any _start: keep them in an anonymous session
            current = {"session": None, "kit": None, "announced_cases": [], "rows": {},
                       "order": [], "done": None, "start_line": None, "origins": set(),
                       "needs_nonce": False, "nonce": None, "nonce_rejected": 0, "runner": None}
            sessions.append(current)
            warn("NO_START_LINE", "CLEASE lines appeared before a _start line")
        if current["needs_nonce"]:
            first, _, rest = details.partition(" ")
            if current["nonce"] is None or first != f"nonce={current['nonce']}":
                current["nonce_rejected"] += 1
                warn("NONCE_MISMATCH", "a CLEASE line does not carry its session's nonce (another script, another "
                                       "session, or a cut line); not counted")
                continue
            details = rest.strip()
        current["origins"].add(origin)
        if case == "_done":
            kv = _kv(details)
            current["done"] = {k: kv.get(k) for k in ("session", "passed", "failed")}
            continue
        if verdict == "INFO":
            warn("UNEXPECTED_INFO", "an INFO line for a case was ignored")
            continue
        rows = current["rows"]
        if case in rows:
            warn("DUPLICATE_CASE", "a case was reported twice in one session; FAIL wins")
            prev = rows[case]
            prev["count"] += 1
            if verdict == "FAIL":
                prev["status"] = "FAIL"
                prev["details"] = details
            prev["lines"].append(lineno)
        else:
            rows[case] = {"case": case, "status": verdict, "details": details,
                          "count": 1, "lines": [lineno]}
            current["order"].append(case)
    return {"sessions": sessions, "warnings": list(warnings.values())}


def build_matrix(parsed: dict[str, Any]) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Return (status, result, warnings) for the last session."""
    warnings = list(parsed["warnings"])
    sessions = parsed["sessions"]
    if not sessions:
        result = {"sessions_found": 0, "session": None, "cases": [], "spec_end_paths": [],
                  "missing": [], "all_passed": False, "done": False, "source_authenticated": False,
                  "sessions": []}
        if warnings:
            # CLEASE markers were there but none could be counted (an unknown log format,
            # forged or foreign lines): that is damaged input, not "found nothing".
            warnings.append({"code": "NO_COUNTED_LINES",
                             "message": "the file has CLEASE markers but none in a recognised kit line; "
                                        "nothing was measured", "count": 1})
            return "partial", result, warnings
        return "empty", result, warnings
    summaries = []
    for sess in sessions:
        srows = sess["rows"].values()
        summaries.append({"session": sess["session"], "start_line": sess["start_line"],
                          "pass": sum(1 for r in srows if r["status"] == "PASS"),
                          "fail": sum(1 for r in srows if r["status"] == "FAIL"),
                          "failed_cases": [r["case"] for r in srows if r["status"] == "FAIL"],
                          "done": sess["done"] is not None})
    earlier_failed = [x for x in summaries[:-1] if x["fail"]]
    if len(sessions) > 1:
        warnings.append({"code": "MULTIPLE_SESSIONS",
                         "message": "several sessions in the file; the matrix is for the last one",
                         "count": len(sessions)})
    if earlier_failed:
        warnings.append({"code": "EARLIER_SESSION_FAILED",
                         "message": "an earlier session in the file has FAIL rows: "
                                    + ", ".join(f"{x['session']}: {','.join(x['failed_cases'])}" for x in earlier_failed),
                         "count": len(earlier_failed)})
    s = sessions[-1]
    origins = s["origins"]
    session_bound = bool(s.get("needs_nonce")) and s.get("nonce") is not None and not s.get("nonce_rejected")
    runner_named = s.get("runner") == KIT_RUNNER_NAME
    source_authenticated = bool(origins) and origins == {"runner"}
    if s.get("needs_nonce") and not session_bound:
        source_authenticated = False
    if "studio-log" in origins:
        warnings.append({"code": "UNAUTHENTICATED_SOURCE",
                         "message": "the session was read from a Studio log file, which does not say which script "
                                    "printed each line; any script could have printed it. Not a pass: use the "
                                    "Output window copy with its context column"
                                    + (" (the session nonce binds these lines into one session, but a script "
                                       "that reads the Output could copy it: consistency, not identity)"
                                       if session_bound else ""),
                         "count": 1})
    rows = s["rows"]
    cases = [{"case": c, "status": rows[c]["status"], "details": rows[c]["details"],
              "count": rows[c]["count"], "lines": rows[c]["lines"]} for c in s["order"]]
    kit_cases = KIT_CASES.get(s["kit"] or "")
    expected = list(s["announced_cases"])
    if kit_cases is not None:
        unknown = [c for c in s["announced_cases"] if c not in kit_cases]
        if unknown:
            warnings.append({"code": "UNKNOWN_CASE",
                             "message": f"kit {s['kit']} does not run case(s) {', '.join(unknown)}",
                             "count": len(unknown)})
        for c in kit_cases:
            if c not in expected:
                expected.append(c)
    for names in SPEC_END_PATHS.values():
        for n in names:
            if n not in expected:
                expected.append(n)
    missing = [c for c in expected if c not in rows]
    for c in missing:
        cases.append({"case": c, "status": "MISSING", "details": "", "count": 0, "lines": []})
    spec_rows = []
    for path, names in SPEC_END_PATHS.items():
        statuses = [rows[n]["status"] if n in rows else "MISSING" for n in names]
        if any(st == "FAIL" for st in statuses):
            st = "FAIL"
        elif any(st == "MISSING" for st in statuses):
            st = "MISSING"
        else:
            st = "PASS"
        spec_rows.append({"end_path": path, "cases": names, "status": st})
    done = s["done"] is not None
    passed = sum(1 for r in cases if r["status"] == "PASS")
    failed = sum(1 for r in cases if r["status"] == "FAIL")
    done_problem = False
    if done and s["done"].get("session") != s["session"]:
        done_problem = True
        warnings.append({"code": "SESSION_MISMATCH",
                         "message": "the _done line names another session than _start", "count": 1})
    if done:
        try:
            d_pass = int(s["done"].get("passed"))
            d_fail = int(s["done"].get("failed"))
        except (TypeError, ValueError):
            d_pass = d_fail = None
        if d_pass != passed or d_fail != failed:
            done_problem = True
            warnings.append({"code": "DONE_COUNT_MISMATCH",
                             "message": f"_done reports passed={s['done'].get('passed')} failed={s['done'].get('failed')}, "
                                        f"rows show passed={passed} failed={failed}", "count": 1})
    if not done:
        warnings.append({"code": "NO_DONE_LINE",
                         "message": "the session has no _done line (still running, or the output was cut)",
                         "count": 1})
    result = {
        "sessions_found": len(sessions),
        "session": s["session"],
        "kit": s["kit"],
        "announced_cases": s["announced_cases"],
        "cases": cases,
        "spec_end_paths": spec_rows,
        "missing": missing,
        "counts": {"pass": passed, "fail": failed, "missing": len(missing)},
        "done": done,
        "done_reported": s["done"],
        "all_passed": False,
        "source_authenticated": source_authenticated,
        "kit_cases": kit_cases,
        "session_bound": session_bound,
        "nonce_required": bool(s.get("needs_nonce")),
        "runner_named": runner_named,
        "sessions": summaries,
    }
    suspicious = any(w["code"] in ("MALFORMED_LINE", "UNANCHORED_MARKER", "FOREIGN_SOURCE", "MISSING_CONTEXT",
                                   "UNAUTHENTICATED_SOURCE", "EARLIER_SESSION_FAILED", "UNKNOWN_CASE",
                                   "NONCE_MISMATCH", "NONCE_MISSING") for w in warnings)
    if s.get("needs_nonce") and not runner_named:
        warnings.append({"code": "RUNNER_NOT_NAMED",
                         "message": f"the _start line does not say runner={KIT_RUNNER_NAME} (an offline or "
                                    "hand-made run); informational", "count": 1})
    partial = bool(missing) or not done or done_problem or suspicious
    result["all_passed"] = bool(cases) and failed == 0 and not partial
    status = "partial" if partial else "ok"
    return status, result, warnings


def _input_info(path: str) -> tuple[dict[str, Any], list[str]]:
    if not os.path.exists(path):
        raise InputError("INPUT_NOT_FOUND", f"cannot open input: {path}: not found")
    if not os.path.isfile(path):
        raise InputError("INPUT_NOT_A_FILE", f"cannot open input: {path}: not a regular file")
    h = hashlib.sha256()
    size = 0
    lines: list[str] = []
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
                size += len(chunk)
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
            for line in f:
                if _MARK in line:
                    lines.append(line)
    except OSError as e:
        raise InputError("INPUT_UNREADABLE", f"cannot open input: {path}: {e.strerror or e}") from e
    return {"path": path, "size": size, "sha256": h.hexdigest()}, lines


def _check_out(path: str, overwrite: bool) -> None:
    norm = path.replace("\\", "/")
    if "\0" in norm or re.match(r"^[A-Za-z]:", norm) or norm.startswith("/") or ".." in norm.split("/"):
        raise InputError("OUTPUT_UNSAFE", f"refusing output path: {path}")
    if os.path.isdir(path) or os.path.islink(path):
        raise InputError("OUTPUT_UNSAFE", f"refusing output path: {path} is a directory or a link")
    _check_inside_cwd(path)
    if os.path.exists(path) and not overwrite:
        raise InputError("OUTPUT_EXISTS", f"{path} exists; pass --overwrite")


def _check_inside_cwd(path: str) -> None:
    """Security fix F6: a junction or symlink anywhere on the way (out -> C:\\elsewhere) must
    not carry the write outside the working directory. Resolve the real path (links and
    junctions followed for every existing component) and require it under the real cwd."""
    root = os.path.realpath(os.getcwd())
    real = os.path.realpath(os.path.abspath(path))
    try:
        inside = os.path.commonpath([os.path.normcase(root), os.path.normcase(real)]) == os.path.normcase(root)
    except ValueError:  # different drives
        inside = False
    if not inside or os.path.normcase(real) == os.path.normcase(root):
        raise InputError("OUTPUT_UNSAFE", f"refusing output path: {path} resolves outside the working directory "
                                          f"(a link or junction on the way)")


def _human(envelope: dict[str, Any]) -> str:
    r = envelope["result"]
    if not r.get("sessions_found"):
        out = [f"status: {envelope['status']}  no CameraLease kit session found"]
        for w in envelope["warnings"]:
            out.append(f"  warning {w['code']} x{w['count']}: {w['message']}")
        out.append("NOTHING MEASURED (not a pass)")
        return "\n".join(out)
    out = [f"status: {envelope['status']}  session: {r.get('session')}  kit: {r.get('kit')}  done: {r.get('done')}"
           + (f"  session_bound: {r.get('session_bound')}" if r.get("nonce_required") else "")]
    for row in r.get("cases", []):
        out.append(f"  {row['status']:<8} {row['case']:<16} {row['details'][:120]}")
    for row in r.get("spec_end_paths", []):
        out.append(f"  spec end path {row['end_path']:<16} {row['status']}")
    for w in envelope["warnings"]:
        out.append(f"  warning {w['code']} x{w['count']}: {w['message']}")
    out.append("all passed" if r.get("all_passed") else "NOT all passed")
    return "\n".join(out)


def _error(command: str, code: str, exit_code: int, message: str) -> dict[str, Any]:
    return {"schema": "tig.error/v0", "tool": TOOL, "command": command, "code": code,
            "exit_code": exit_code, "message": message, "details": {}}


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
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog=TOOL, description="CameraLease kit output -> JSON matrix")
    ap.add_argument("input", help="saved Studio Output text or Studio log file")
    ap.add_argument("--json", action="store_true", help="print one JSON object to stdout")
    ap.add_argument("--out", help="also write the JSON to this relative path")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--fail-empty", action="store_true")
    want_json = "--json" in (argv if argv is not None else sys.argv[1:])
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        if e.code not in (0, None) and want_json:
            print(json.dumps(_error("parse", "ARGUMENT_INVALID", 2, "invalid arguments")))
        return int(e.code or 0)
    bad = _network_arg(args)
    if bad:
        msg = f"{bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}"
        if want_json:
            print(json.dumps(_error("parse", "ARGUMENT_INVALID", 2, msg)))
        print(f"{TOOL}: {msg}", file=sys.stderr)
        return 2
    try:
        info, lines = _input_info(args.input)
        if args.out:
            _check_out(args.out, args.overwrite)
        status, result, warnings = build_matrix(parse_lines(lines))
        envelope = {
            "schema": SCHEMA, "tool": TOOL, "tool_version": TOOL_VERSION, "command": "parse",
            "status": status, "input": info,
            "params": {"fail_empty": args.fail_empty},
            "warnings": warnings, "result": result,
        }
        text = json.dumps(envelope, indent=2)
        if args.out:
            try:
                parent = os.path.dirname(args.out)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                _check_inside_cwd(args.out)  # again after creating folders: nothing was swapped in
                with open(args.out, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text + "\n")
            except OSError as e:
                raise InputError("OUTPUT_UNSAFE", f"cannot write {args.out}: {e.strerror or e}") from e
        print(text if args.json else _human(envelope))
        if status == "empty":
            return 5 if args.fail_empty else 0
        return 3 if status == "partial" else 0
    except InputError as e:
        if args.json:
            print(json.dumps(_error("parse", e.code, 2, str(e))))
        else:
            print(f"{TOOL}: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # a bug: traceback to stderr and an error object
        traceback.print_exc()
        print(json.dumps(_error("parse", "INTERNAL", 1, f"{type(e).__name__}: {e}")))
        return 1


if __name__ == "__main__":
    sys.exit(main())
