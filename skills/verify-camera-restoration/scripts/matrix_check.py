"""Check a CameraLease end-path matrix (the JSON of `clease_parse.py --json`) for completeness.

The parser reports what the kit printed. This check decides whether that is enough to say "the
camera is restored after every end path": every required case present and PASS, the session's
`_done` line seen, nothing missing, `all_passed` true, and the run's origin matching the source
and label you intend to use.

Origin guard (--source, required):
  studio   -> label PLAYED;   emulator -> label EMULATOR;   device -> label PLAYED;
  offline  -> label SIMULATED (the Lune fake engine, emit_kit_sample.luau, anything replayed).
For studio, emulator and device the session must be the 8-hex-digit id the Studio Runner makes,
and --log (the very file the matrix was parsed from: same SHA-256) must hold the Runner's line
"CameraLeaseKit: session <id> starting (studio)" (studio, emulator) or "(client)" (device).
The offline session `lune-offline` is refused for any non-offline source. Residual risk: a log
can be edited or forged; this guard catches mislabelling, not deliberate forgery.

Several sessions in one log (security fix F1): a MULTIPLE_SESSIONS warning (or sessions_found > 1)
is never COMPLETE. It is FAILED (7) when any session in the file failed (EARLIER_SESSION_FAILED or a
FAIL in result.sessions), otherwise INCOMPLETE (3): re-run into a clean Output and parse that.
Source identity (F1): for studio, emulator and device the matrix must say source_authenticated true,
i.e. every counted line carried the Output context suffix naming CameraLeaseKitRunner. A Studio log
file or an Output copy without the context column is INCOMPLETE (3).

Kit versions: the required cases follow the matrix's `kit` (KIT_REQUIRED, the same lists as the
parser's KIT_CASES): kit 0.2.0 -> the 11 original cases; kit 0.3.0 -> those 11 plus 7 (queued
interrupt, respawn held over a timeout, respawn twice, timeout during respawn, competing writer,
preempt during respawn, release with no character). A matrix without `kit` is checked against the
11 original cases; a `kit` this script does not know is INCOMPLETE (3). For kit 0.3.0 the parser's
`session_bound` must be true (every line carried the session nonce), for every source. The nonce
proves the lines are one consistent session, not which script printed them: it never replaces
source_authenticated (see clease_parse.py, "Session nonce").

Exit codes: 0 complete and all PASS; 2 unreadable input or mismatched --log; 3 incomplete
(missing case, no `_done`, partial parse); 7 a case FAILED or the origin contradicts
--source/--label.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

# The runtime kit's cases (luau/camera-lease/README.md, "End-path matrix"), by kit version.
REQUIRED_CASES = ("complete", "skip", "preempt", "busy", "timeout", "respawn", "camera_replaced",
                  "gui_disabled", "gui_removed", "double_acquire", "destroyed")
KIT_REQUIRED = {
    "0.2.0": REQUIRED_CASES,
    "0.3.0": REQUIRED_CASES + ("queued_interrupt", "respawn_held_timeout", "respawn_twice", "timeout_during_respawn",
                               "competing_writer", "preempt_during_respawn", "release_no_character"),
}
NONCE_KITS = frozenset({"0.3.0"})
OFFLINE_SESSIONS = ("lune-offline",)
SESSION_RE = re.compile(r"^[0-9A-Fa-f]{8}$")
SOURCES = {"studio": ("PLAYED", "studio"), "emulator": ("EMULATOR", "studio"), "device": ("PLAYED", "client"),
           "offline": ("SIMULATED", None)}


def origin_problems(session: str, source: str, label: str, log_text: str | None) -> list[str]:
    want_label, mode = SOURCES[source]
    probs = []
    if source == "offline":
        if label != "SIMULATED":
            probs.append(f"an offline run is SIMULATED, not {label}")
        return probs
    if label not in (want_label, "SIMULATED"):
        probs.append(f"source {source} supports label {want_label}, not {label}")
    if session in OFFLINE_SESSIONS:
        probs.append(f"session {session!r} is an offline fake-engine run: it cannot back source {source}")
    elif not SESSION_RE.match(session):
        probs.append(f"session {session!r} is not a Studio Runner session id (8 hex digits)")
    if log_text is None:
        probs.append(f"source {source} needs --log, the Output text the matrix came from")
    elif not re.search(rf"CameraLeaseKit: session {re.escape(session)} starting \({mode}\)", log_text):
        probs.append(f"the log has no 'CameraLeaseKit: session {session} starting ({mode})' line")
    return probs


def check(doc: dict, source: str, label: str, log_text: str | None = None) -> tuple[int, list[str], list[dict]]:
    problems: list[str] = []
    if not isinstance(doc, dict) or doc.get("schema") != "tig.cameralease-matrix/v0":
        return 2, ["not a tig.cameralease-matrix/v0 result"], []
    r = doc.get("result") or {}
    rows = []
    cases = {c.get("case"): c for c in r.get("cases") or [] if isinstance(c, dict)}
    code = 0
    kit = r.get("kit")
    required = KIT_REQUIRED.get(kit, REQUIRED_CASES) if kit is not None else REQUIRED_CASES
    if kit is not None and kit not in KIT_REQUIRED:
        problems.append(f"kit {kit!r} is not a kit version this check knows ({', '.join(KIT_REQUIRED)})")
        code = max(code, 3)
    if kit in NONCE_KITS and r.get("session_bound") is not True:
        problems.append(f"kit {kit} lines are not all bound to the session nonce (session_bound is not true)")
        code = max(code, 3)
    for name in required:
        c = cases.get(name)
        status = c.get("status") if c else "MISSING"
        rows.append({"case": name, "status": status, "count": c.get("count") if c else 0})
        if status == "MISSING":
            problems.append(f"case {name}: missing")
            code = max(code, 3)
        elif status != "PASS":
            problems.append(f"case {name}: {status}")
            code = 7
        elif c.get("count", 1) != 1:
            problems.append(f"case {name}: reported {c.get('count')} times")
            code = max(code, 3)
    codes = {w.get("code") for w in doc.get("warnings") or [] if isinstance(w, dict)}
    sessions = [x for x in r.get("sessions") or [] if isinstance(x, dict)]
    if "MULTIPLE_SESSIONS" in codes or (r.get("sessions_found") or 0) > 1 or len(sessions) > 1:
        if "EARLIER_SESSION_FAILED" in codes or any(x.get("fail") for x in sessions):
            problems.append("several sessions in the log and one of them FAILED")
            code = 7
        else:
            problems.append("several sessions in the log: parse a log that holds exactly one run")
            code = max(code, 3)
    if source != "offline" and r.get("source_authenticated") is not True:
        problems.append("the matrix lines are not proven to come from CameraLeaseKitRunner "
                        "(source_authenticated is not true: Studio log file or Output without its context column)")
        code = max(code, 3)
    if doc.get("status") != "ok":
        problems.append(f"parser status {doc.get('status')!r}")
        code = max(code, 3)
    if not r.get("done"):
        problems.append("no _done line: the run did not finish or the log was cut")
        code = max(code, 3)
    if r.get("missing"):
        problems.append(f"parser lists missing cases: {r.get('missing')}")
        code = max(code, 3)
    if r.get("all_passed") is not True and code == 0:
        problems.append("parser all_passed is not true")
        code = 3
    origin = origin_problems(str(r.get("session") or ""), source, label, log_text)
    if origin:
        problems += origin
        code = 7
    return code, problems, rows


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
    ap = argparse.ArgumentParser(description="Check a CameraLease end-path matrix for completeness.")
    ap.add_argument("matrix_json", help="output of `python luau/camera-lease/parser/clease_parse.py <log> --json`")
    ap.add_argument("--source", required=True, choices=list(SOURCES), help="where the run happened")
    ap.add_argument("--label", required=True, choices=["PLAYED", "EMULATOR", "SIMULATED"],
                    help="the evidence label you intend to use; refused if the run's origin contradicts it")
    ap.add_argument("--log", help="the Output text the matrix was parsed from (required unless --source offline)")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    try:
        doc = json.loads(Path(a.matrix_json).read_bytes().decode("utf-8-sig"))
        log_text = None
        if a.log:
            raw = Path(a.log).read_bytes()
            want = (doc.get("input") or {}).get("sha256") if isinstance(doc, dict) else None
            if want and hashlib.sha256(raw).hexdigest() != want:
                raise ValueError("--log is not the file this matrix was parsed from (sha256 differs)")
            log_text = raw.decode("utf-8-sig", errors="replace")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    code, problems, rows = check(doc, a.source, a.label, log_text)
    session = (doc.get("result") or {}).get("session") if isinstance(doc, dict) else None
    verdict = {0: "COMPLETE", 2: "UNREADABLE", 3: "INCOMPLETE", 7: "FAILED"}[code]
    if a.json:
        print(json.dumps({"verdict": verdict, "exit_code": code, "session": session, "source": a.source,
                          "label": a.label, "cases": rows, "problems": problems}))
    else:
        print(f"session {session} ({a.source}, {a.label}): {verdict}")
        for row in rows:
            print(f"  {row['case']:<16} {row['status']}")
        for p in problems:
            print(f"  problem: {p}")
    return code


if __name__ == "__main__":
    sys.exit(main())
