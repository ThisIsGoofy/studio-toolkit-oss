"""`tig-kb lint`: staleness, evidence and link checks (specs/knowledge-tools.md section 3.1)."""
from __future__ import annotations

import datetime as _dt
import posixpath
import re
from collections import deque
from typing import Any

from .kb import Kb, link_to_relpath, safe_relpath

STATUSES = ("experimental", "verified", "production", "outdated")
EVIDENCE_LABELS = ("PLAYED", "SIMULATED", "FORCED", "DEV_UNLOCK", "EMULATOR", "NOT_TESTED")
EVIDENCE_ID_RE = re.compile(r"^[0-9a-f]{64}$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")  # ASCII digits only

# Every finding code lint can emit, for docs and tests.
FINDING_CODES = (
    "KB_CONFIG_INVALID", "KB_CONFIG_UNKNOWN_KEY",
    "ENTRY_MISSING",
    "NOTE_TOO_LARGE", "NOTE_BINARY", "NOTE_NOT_UTF8", "NOTE_UNREADABLE",
    "FRONT_MATTER_MISSING", "FRONT_MATTER_INVALID",
    "STATUS_INVALID", "EVIDENCE_INVALID",
    "REVIEWED_INVALID", "REVIEW_PERIOD_INVALID", "REVIEWED_MISSING", "REVIEWED_IN_FUTURE", "STALE",
    "OUTDATED_WITHOUT_SUPERSEDED_BY", "SUPERSEDED_BY_MISSING", "SUPERSEDED_BY_SELF",
    "BROKEN_LINK", "LINK_CASE_MISMATCH", "PATH_CASE_COLLISION",
    "ORPHAN",
)


# INFO-level findings are reported but do not fail the run (exit 0) unless --strict is given.
INFO_CODES = frozenset({"LINK_CASE_MISMATCH", "REVIEWED_MISSING", "KB_CONFIG_UNKNOWN_KEY"})


def parse_date(value: str) -> _dt.date | None:
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    try:
        return _dt.date.fromisoformat(value)
    except ValueError:
        return None


def _positive_int(value: Any) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value):
        n = int(value)
        return n if n > 0 else None
    return None


def _evidence_ok(value: Any) -> bool:
    items = value if isinstance(value, list) else [value]
    if not items:
        return False
    return all(isinstance(v, str) and (v in EVIDENCE_LABELS or bool(EVIDENCE_ID_RE.match(v))) for v in items)


def _resolve_superseded(kb: Kb, note_rel: str, value: str) -> str | None:
    rel = safe_relpath(value)
    candidates = []
    if rel is not None:
        candidates.append(rel)
    base = posixpath.dirname(note_rel)
    if base:
        joined = safe_relpath(posixpath.join(base, value.replace("\\", "/")))
        if joined is not None:
            candidates.insert(0, joined)
    for c in candidates:
        hit, _exact = kb.resolve(c)
        if hit is not None:
            return hit
    return None


def run(kb: Kb, today: _dt.date) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []

    def add(note: str, code: str, message: str, **extra: Any) -> None:
        f = {"note": note, "code": code, "severity": "info" if code in INFO_CODES else "error",
             "message": message}
        f.update(extra)
        findings.append(f)

    cfg = kb.config
    for fld, p in cfg.errors:
        add("kb.json", "KB_CONFIG_INVALID", p, field=fld)
    for p in cfg.notes:
        add("kb.json", "KB_CONFIG_UNKNOWN_KEY", p)

    for group in kb.case_collisions:
        for rel in group:
            add(rel, "PATH_CASE_COLLISION",
                "paths differ only by letter case: " + ", ".join(group) + " (they collide on Windows and macOS)")

    graph: dict[str, set[str]] = {k: set() for k in kb.notes}
    for rel in sorted(kb.notes):
        note = kb.notes[rel]
        if note.text is None:
            code, msg = note.problem or ("NOTE_UNREADABLE", "not parsed")
            add(rel, code, msg)
            continue
        fm = note.fm
        assert fm is not None
        if not fm.present:
            add(rel, "FRONT_MATTER_MISSING", "no front matter block ('---' on the first line)")
        else:
            for p in fm.problems:
                add(rel, "FRONT_MATTER_INVALID", p)
        data = fm.data if fm.terminated else {}

        status = data.get("status")
        if status is not None and status not in STATUSES:
            add(rel, "STATUS_INVALID", "status must be one of " + ", ".join(STATUSES), value=_short(status))
        evidence = data.get("evidence")
        if evidence is not None and not _evidence_ok(evidence):
            add(rel, "EVIDENCE_INVALID",
                "evidence must be one of " + ", ".join(EVIDENCE_LABELS) + " or a 64-hex evidence record id",
                value=_short(evidence))

        period = cfg.stale_after_days
        period_source = "kb.json stale_after_days" if cfg.present else "default stale_after_days"
        if "review_every_days" in data:
            n = _positive_int(data["review_every_days"])
            if n is None:
                add(rel, "REVIEW_PERIOD_INVALID", "review_every_days must be a positive integer",
                    value=_short(data["review_every_days"]))
            else:
                period, period_source = n, "review_every_days"
        reviewed_raw = data.get("reviewed")
        if reviewed_raw is None:
            if "review_every_days" in data:
                add(rel, "REVIEWED_MISSING", "review_every_days is set but there is no reviewed date")
        else:
            reviewed = parse_date(reviewed_raw) if isinstance(reviewed_raw, str) else None
            if reviewed is None:
                add(rel, "REVIEWED_INVALID", "reviewed must be a real date written YYYY-MM-DD",
                    value=_short(reviewed_raw))
            else:
                age = (today - reviewed).days
                if age < 0:
                    add(rel, "REVIEWED_IN_FUTURE", f"reviewed {reviewed.isoformat()} is after today {today.isoformat()}")
                elif age > period:
                    add(rel, "STALE", f"last reviewed {age} days ago; the limit is {period} ({period_source})",
                        age_days=age, limit_days=period)

        sup = data.get("superseded_by")
        if status == "outdated" and not sup:
            add(rel, "OUTDATED_WITHOUT_SUPERSEDED_BY", "status is outdated but superseded_by is not set")
        if sup:
            hit = _resolve_superseded(kb, rel, sup) if isinstance(sup, str) else None
            if hit is None:
                add(rel, "SUPERSEDED_BY_MISSING", "superseded_by does not name a note in this knowledge base",
                    value=_short(sup))
            elif hit == rel:
                add(rel, "SUPERSEDED_BY_SELF", "superseded_by names the note itself", value=_short(sup))

        for raw, line in note.links:
            kind, target = link_to_relpath(rel, raw)
            if kind == "skip":
                continue
            if kind == "outside":
                add(rel, "BROKEN_LINK", "link points outside the knowledge base", line=line, target=_short(raw))
                continue
            assert target is not None
            hit, exact = kb.resolve(target)
            if hit is None:
                add(rel, "BROKEN_LINK", "link target does not exist", line=line, target=_short(raw))
                continue
            if not exact:
                add(rel, "LINK_CASE_MISMATCH",
                    f"link letter case differs from the file '{hit}' (works on Windows and macOS only)",
                    line=line, target=_short(raw))
            if hit != rel:
                graph[rel].add(hit)

    # Entry and orphans.
    entry_rel = cfg.entry
    entry_hit, _ = kb.resolve(entry_rel)
    reachable_checked = False
    if entry_hit is None:
        if cfg.entry_declared or kb.notes:
            if cfg.entry_declared or cfg.present:
                add(entry_rel, "ENTRY_MISSING", "the entry note named by kb.json does not exist")
            else:
                add(entry_rel, "ENTRY_MISSING", f"no kb.json and no default entry note {entry_rel}")
    else:
        reachable_checked = True
        seen = {entry_hit}
        queue = deque([entry_hit])
        while queue:
            cur = queue.popleft()
            for nxt in sorted(graph.get(cur, ())):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        for rel in sorted(kb.notes):
            if rel not in seen:
                add(rel, "ORPHAN", f"not reachable by links from the entry note {entry_hit}")

    findings.sort(key=lambda f: (f["note"], f["code"], f.get("line", 0), f["message"], str(f.get("target", ""))))
    counts: dict[str, int] = {}
    for f in findings:
        counts[f["code"]] = counts.get(f["code"], 0) + 1
    return {
        "today": today.isoformat(),
        "entry": entry_rel,
        "entry_found": entry_hit is not None,
        "orphan_check": reachable_checked,
        "notes": len(kb.notes),
        "findings": findings,
        "counts": dict(sorted(counts.items())),
        "failing": sum(1 for f in findings if f["severity"] == "error"),
        "info": sum(1 for f in findings if f["severity"] == "info"),
    }


def _short(v: Any, limit: int = 200) -> Any:
    if isinstance(v, str):
        return v if len(v) <= limit else v[:limit] + "..."
    if isinstance(v, list):
        return [_short(x, limit) for x in v[:20]]
    return v
