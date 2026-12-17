"""Automatic log pickup for a TweenTrace session.

The runner prints control lines next to its chunk lines (see
kit/RunnerCore.luau):

    TTRACE-START|<session>|<n>|<device_class>|<groups>
    TTRACE-PROGRESS|<session>|<i>/<n>|<scenario>|ok|<run>|<chunks>
    TTRACE-PROGRESS|<session>|<i>/<n>|<scenario>|failed|<run>|0
    TTRACE-DONE|<session>|<n>|<total chunks>

`collect` finds the Studio log, waits for TTRACE-DONE, pulls out that
session's lines, decodes every run separately (one damaged run never hides
the others), analyzes them and writes the report files.

Log folder: the Roblox debugging guide (create.roblox.com/docs/studio/debugging)
names %LOCALAPPDATA%\\Roblox\\logs on Windows and ~/Library/Logs/Roblox on a
Mac. Elsewhere, or when that folder is not where the logs are, pass
--log-dir DIR or --log FILE.

Resource bounds (security fix F4, CONTRACTS §6): a log file larger than
MAX_LOG_BYTES (256 MiB by default; `--max-log-mb` changes it) is not read and
gives RESOURCE_LIMIT (exit 6). Real Studio logs are a few MB; the chunk extract of
a full desktop run was 3 MB. Sessions are found in one pass over the lines, so
the work is O(lines), not O(sessions x lines).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ID = r"[A-Za-z0-9_-]{1,64}"
START_RE = re.compile(rf"TTRACE-START\|({ID})\|([0-9]+)\|([A-Za-z0-9_.,-]*)\|([A-Za-z0-9_.,-]*)")
PROGRESS_RE = re.compile(rf"TTRACE-PROGRESS\|({ID})\|([0-9]+)/([0-9]+)\|([A-Za-z0-9_.,-]+)\|(ok|failed)\|({ID})\|([0-9]+)")
DONE_RE = re.compile(rf"TTRACE-DONE\|({ID})\|([0-9]+)\|([0-9]+)")
LOG_SUFFIXES = (".log", ".txt")
MAX_CANDIDATES = 20
MAX_LOG_BYTES = 256 * 1024 * 1024
_PIPE_TOKEN_RE = re.compile(r"(?<=\|)([A-Za-z0-9_-]{1,64})(?=\|)")
_CHUNK_ID_RE = re.compile(r"TTRACE\|([A-Za-z0-9_-]+)")


class CollectError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def default_log_dir(platform: str | None = None, env: dict | None = None, home: Path | None = None) -> Path | None:
    """The per-user Roblox log folder named by the Roblox debugging guide, or None."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform.startswith("win"):
        base = env.get("LOCALAPPDATA")
        return Path(base) / "Roblox" / "logs" if base else None
    if platform == "darwin":
        return (home or Path.home()) / "Library" / "Logs" / "Roblox"
    return None


def candidate_logs(folder: Path, since: float | None) -> list[Path]:
    """Regular log files in `folder`, newest first, modified at or after `since`."""
    try:
        entries = list(folder.iterdir())
    except FileNotFoundError:
        raise CollectError("INPUT_NOT_FOUND", f"log folder not found: {folder}")
    except OSError as exc:
        raise CollectError("INPUT_UNREADABLE", f"cannot list log folder: {folder}: {exc}")
    files = []
    for p in entries:
        if p.suffix.lower() not in LOG_SUFFIXES:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if not p.is_file():
            continue
        if since is not None and st.st_mtime < since:
            continue
        files.append((st.st_mtime, p.name, p))
    files.sort(reverse=True)
    return [p for _, _, p in files[:MAX_CANDIDATES]]


def read_log(path: Path, max_bytes: int | None = None) -> list[str]:
    """Reads a log that may still be written to. Undecodable bytes become
    U+FFFD; any chunk they touch then fails its CRC instead of passing.
    A file above `max_bytes` (default MAX_LOG_BYTES) raises RESOURCE_LIMIT."""
    cap = MAX_LOG_BYTES if max_bytes is None else max_bytes
    with path.open("rb") as f:
        data = f.read(cap + 1)
    if len(data) > cap:
        raise CollectError("RESOURCE_LIMIT", f"log {path.name} is larger than the {cap} byte limit; "
                                             f"pass --log with a smaller file or raise --max-log-mb",
                           {"limit_bytes": cap, "log_name": path.name})
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    return [l[:-1] if l.endswith("\r") else l for l in text.split("\n")]


@dataclass
class Session:
    session: str
    log: Path
    start_index: int
    n: int | None = None
    device_class: str | None = None
    groups: str | None = None
    progress: dict[int, dict] = field(default_factory=dict)
    done: dict | None = None
    lines: list[str] = field(default_factory=list)
    repeated_chunks: int = 0


def find_sessions(path: Path, lines: list[str]) -> list[Session]:
    """Every session that printed a START line in this log, in order."""
    sessions: dict[str, Session] = {}
    for i, line in enumerate(lines):
        if "TTRACE" not in line:
            continue
        m = START_RE.search(line)
        if m and m.group(1) not in sessions:
            sessions[m.group(1)] = Session(m.group(1), path, i, int(m.group(2)), m.group(3), m.group(4))
            continue
        m = PROGRESS_RE.search(line)
        if m and m.group(1) in sessions:
            sessions[m.group(1)].progress[int(m.group(2))] = {
                "index": int(m.group(2)), "of": int(m.group(3)), "scenario": m.group(4),
                "ok": m.group(5) == "ok", "run": m.group(6), "chunks": int(m.group(7)),
            }
            continue
        m = DONE_RE.search(line)
        if m and m.group(1) in sessions:
            sessions[m.group(1)].done = {"n": int(m.group(2)), "total_chunks": int(m.group(3))}
    if sessions:
        # One pass (security fix F4c): a line belongs to session S when it holds a chunk
        # "TTRACE|S-<n>|" or is a control line "TTRACE-...|S|...". Same lines, same order
        # as checking every line for every session, without the O(sessions x lines) cost.
        for line in lines:
            if "TTRACE" not in line:
                continue
            hit: list[str] = []
            for m in _CHUNK_ID_RE.finditer(line):
                tok = m.group(1)
                for j in range(min(len(tok), 65)):
                    if tok[j] == "-" and tok[:j] in sessions and tok[:j] not in hit:
                        hit.append(tok[:j])
            if "TTRACE-" in line:
                for m in _PIPE_TOKEN_RE.finditer(line):
                    if m.group(1) in sessions and m.group(1) not in hit:
                        hit.append(m.group(1))
            for sid in hit:
                sessions[sid].lines.append(line)
    return sorted(sessions.values(), key=lambda s: s.start_index)


def pick_session(logs: list[Path], session: str | None, max_bytes: int | None = None) -> Session | None:
    """The requested session, or else the newest session that started in the
    newest log that has one."""
    for path in logs:
        try:
            lines = read_log(path, max_bytes)
        except OSError:
            continue
        found = find_sessions(path, lines)
        if session is not None:
            for s in found:
                if s.session == session:
                    return s
        elif found:
            return found[-1]
    return None


def wait_for_session(logs_fn, session: str | None, timeout: float, poll: float, sleep=time.sleep, clock=time.monotonic,
                     max_bytes: int | None = None) -> tuple[Session | None, bool]:
    """Polls until the chosen session has its DONE line. Returns
    (session or None, finished)."""
    deadline = clock() + max(0.0, timeout)
    last = None
    while True:
        last = pick_session(logs_fn(), session, max_bytes) or last
        if last is not None and last.done is not None:
            return last, True
        if clock() >= deadline:
            return last, False
        sleep(max(0.01, poll))


def decode_session(s: Session) -> tuple[dict[str, dict], list[dict]]:
    """Decodes each run of the session separately. Returns ({run: dump},
    problems)."""
    from .transport import TransportError, decode_lines, parse_dump

    from .transport import CHUNK_RE

    # Each chunk is kept once: a log that repeats a line word for word (the
    # same chunk printed into two log streams) is not damage. Two different
    # payloads for one chunk number still fail in decode_lines.
    by_run: dict[str, list[str]] = {}
    seen: set[str] = set()
    repeated = 0
    prefix = s.session + "-"
    for line in s.lines:
        for m in CHUNK_RE.finditer(line):
            if not m.group(1).startswith(prefix):
                continue
            if m.group(0) in seen:
                repeated += 1
                continue
            seen.add(m.group(0))
            by_run.setdefault(m.group(1), []).append(m.group(0))
    dumps: dict[str, dict] = {}
    problems: list[dict] = []
    s.repeated_chunks = repeated
    for run in sorted(by_run):
        try:
            texts = decode_lines(by_run[run])
            for r, t in texts.items():
                if r == run:
                    dumps[r] = parse_dump(r, t)
        except TransportError as exc:
            problems.append({"code": "RUN_UNREADABLE", "run": run, "reason": exc.reason, "message": str(exc)})
    # cross-check against the runner's own account
    expected_ok = [p for p in s.progress.values() if p["ok"]]
    for p in sorted(expected_ok, key=lambda p: p["index"]):
        if p["run"] not in dumps and not any(x.get("run") == p["run"] for x in problems):
            problems.append({"code": "RUN_MISSING", "run": p["run"], "reason": "MISSING_CHUNKS", "message": f"scenario {p['scenario']} reported ok but its chunks are not in the log"})
    for p in sorted(s.progress.values(), key=lambda p: p["index"]):
        if not p["ok"]:
            problems.append({"code": "SCENARIO_FAILED", "run": p["run"], "reason": "RUNNER_ERROR", "message": f"scenario {p['scenario']} failed in the runner (see the warning in Output)"})
    if s.done is not None:
        if s.done["n"] != len(s.progress):
            problems.append({"code": "PROGRESS_INCOMPLETE", "run": None, "reason": "PROGRESS_COUNT", "message": f"runner announced {s.done['n']} scenarios, {len(s.progress)} progress lines found"})
        total = sum(len(by_run.get(p["run"], [])) for p in expected_ok)  # distinct chunks
        claimed = sum(p["chunks"] for p in expected_ok)
        if claimed != s.done["total_chunks"]:
            problems.append({"code": "CHUNK_COUNT_MISMATCH", "run": None, "reason": "DONE_TOTAL", "message": f"DONE says {s.done['total_chunks']} chunks, progress lines add up to {claimed}"})
        elif total < claimed:
            problems.append({"code": "CHUNK_COUNT_MISMATCH", "run": None, "reason": "LINES_MISSING", "message": f"{claimed} chunk lines announced, {total} found"})
    else:
        problems.append({"code": "NOT_FINISHED", "run": None, "reason": "NO_DONE_LINE", "message": f"session {s.session} has no TTRACE-DONE line (Play stopped early, or still running at the timeout)"})
    return dumps, problems


# ------------------------------------------------------------------ outputs

def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _worst(result: dict) -> list[dict]:
    """Worst measured value per check family, with its limit, over all scenarios."""
    fam: dict[str, dict] = {}
    for s in result["scenarios"]:
        for c in s["checks"]:
            name = c["name"].rsplit(".", 1)[-1] if "." in c["name"] else c["name"]
            f = fam.setdefault(name, {"name": name, "worst": None, "limit_at_worst": None, "checks": 0, "pass": 0, "fail": 0, "other": 0})
            f["checks"] += 1
            v = c["verdict"]
            f["pass" if v == "PASS" else "fail" if v == "FAIL" else "other"] += 1
            m = c["measured"]
            if isinstance(m, (int, float)) and m == m:
                if f["worst"] is None or abs(m) > abs(f["worst"]):
                    f["worst"], f["limit_at_worst"] = m, c["limit"]
    return [fam[k] for k in sorted(fam)]


UNITS = {
    "start_error": ("s", 1.0), "end_error": ("s", 1.0),
    "value_error_px": ("px", 1.0), "value_error_unit": ("1", 1.0), "value_error_deg": ("deg", 1.0),
    "stall_frames": ("frames", 1.0), "uiscale_abs_size_px": ("px", 1.0),
    "overhead_callback_p95_ms": ("ms", 1.0), "overhead_frame_p95_delta_ms": ("ms", 1.0),
}


def summary_markdown(report: dict) -> str:
    r = report["result"]
    s = report["session"]
    out = [
        f"# TweenTrace session {s['session']}",
        "",
        f"- Device class: **{r['device_class']}** (groups: {s.get('groups')})",
        f"- Status: **{report['status']}**; scenarios announced {s.get('announced')}, analyzed {r['runs']}",
        f"- Verdicts: " + (", ".join(f"{k} {v}" for k, v in sorted(r["summary"].items())) or "none"),
        f"- Log: {s['log_name']} (extract: {report['files']['chunks']})",
        "",
        "Verdicts compare measured numbers with analyzer/criteria.json; NO_DATA, NOT_SET and INCOMPLETE are never a pass. "
        "Desktop Studio and emulator numbers say nothing about real phones.",
        "",
        "## Worst value per check",
        "",
        "| Check | Worst | Limit there | Pass | Fail | Other |",
        "|---|---|---|---|---|---|",
    ]
    for f in report["worst"]:
        out.append(f"| {f['name']} | {_fmt(f['worst'])} | {_fmt(f['limit_at_worst'])} | {f['pass']} | {f['fail']} | {f['other']} |")
    out += ["", "## Scenarios", "", "| Scenario | Verdict | Frames | Median dt (ms) |", "|---|---|---|---|"]
    for sc in r["scenarios"]:
        md = sc["frames"]["clock_dt"]["median"]
        out.append(f"| {sc['scenario']} | {sc['verdict']} | {sc['frames']['frames']} | {'-' if md is None else f'{md * 1000:.2f}'} |")
    if report["problems"] or report["warnings"]:
        out += ["", "## Problems and warnings", ""]
        for p in report["problems"]:
            out.append(f"- {p['code']}: {p['message']}")
        for w in report["warnings"]:
            out.append(f"- {w['code']}: {w['message']}")
    return "\n".join(out) + "\n"


def _fmt(x) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:.6g}"
    return str(x)


EVIDENCE_DEVICE = {"desktop-studio": ("desktop", "PLAYED"), "emulator": ("emulator", "EMULATOR"), "physical": ("physical", "PLAYED")}


def evidence_draft(report: dict, artifacts: list[dict], receipt: dict) -> dict:
    """A draft tig.evidence-record/v0 with only the fields this tool can fill.
    record_id and build are left to `tig-evidence new`, which hashes the
    record and reads git; the strict schema has no 'draft' field, so the
    draft state is said in `notes` and in the file name."""
    r = report["result"]
    dclass, label = EVIDENCE_DEVICE.get(r["device_class"], ("none", "NOT_TESTED"))
    metrics = []
    for f in report["worst"]:
        if f["worst"] is None:
            continue
        unit = UNITS.get(f["name"], ("1", 1.0))[0]
        m = {"name": f"worst_{f['name']}", "value": f["worst"], "unit": unit}
        if f["limit_at_worst"] is not None:
            m["tolerance"] = f["limit_at_worst"]
        metrics.append(m)
    for k, v in sorted(r["summary"].items()):
        metrics.append({"name": f"scenarios_{k.lower()}", "value": v, "unit": "scenarios"})
    verdicts = ", ".join(f"{k} {v}" for k, v in sorted(r["summary"].items())) or "no scenarios"
    return {
        "schema": "tig.evidence-record/v0",
        "created_at": utc_now(),
        "claim": {
            "statement": f"TweenTrace feasibility, {r['device_class']} pass, session {report['session']['session']}: {r['runs']} scenarios analyzed ({verdicts}); collect status {report['status']}.",
            "kind": "measurement",
            "metrics": metrics,
        },
        "status": "experimental",
        "evidence_label": label,
        "device": {"class": dclass, "notes": f"TweenTrace device_class {r['device_class']}"},
        "artifacts": artifacts,
        "receipts": [receipt],
        "notes": "DRAFT written by tig-tweentrace collect. Not a valid record yet: record_id and build are missing on purpose; "
                 "build it with tig-evidence new (which hashes the artifacts again and reads git). The evidence_label is the "
                 "collector's suggestion (PLAYED for a Studio or phone play session, EMULATOR for the device emulator); the owner confirms it.",
    }
