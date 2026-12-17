"""Record validation: the schema plus consistency rules R1-R6 (spec section 2).

Every violation is collected; validation never stops at the first one.
"""
from __future__ import annotations

from typing import Any, TYPE_CHECKING

from .canonical import CanonicalError, compute_record_id
from .paths import path_key
from .schema import Validator, record_validator
from .timeutil import parse_rfc3339

if TYPE_CHECKING:
    from .verifiers import Registry

RECORD_SCHEMA_NAME = "tig.evidence-record/v0"


def problem(code: str, message: str, path: str | None = None, severity: str = "error"
            ) -> dict[str, Any]:
    p: dict[str, Any] = {"code": code, "message": message, "severity": severity}
    if path is not None:
        p["path"] = path
    return p


def _schema_code(issue_path: str, keyword: str, schema_path: str) -> str:
    if keyword == "additionalProperties":
        return "R6" if issue_path.count("/") == 1 else "UNKNOWN_FIELD"
    if keyword in ("format", "pattern") and schema_path.endswith("/relpath"):
        return "PATH_UNSAFE"
    return "SCHEMA"


def _get(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def check_rules(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Rules R1-R4 and the conditional requirements, with precise messages."""
    out: list[dict[str, Any]] = []
    status = doc.get("status")
    label = doc.get("evidence_label")
    dclass = _get(doc, "device", "class")

    if status == "production":
        if "live" not in doc:
            out.append(problem("R1", "status 'production' requires 'live'", "/live"))
        if label != "PLAYED":
            out.append(problem("R1", f"status 'production' requires evidence_label PLAYED, not {label!r}",
                               "/evidence_label"))
        if dclass not in ("physical", "desktop"):
            out.append(problem("R1", f"status 'production' requires device.class physical or desktop, not {dclass!r}",
                               "/device/class"))
    if status == "verified":
        arts = doc.get("artifacts")
        recs = doc.get("receipts")
        n = (len(arts) if isinstance(arts, list) else 0) + (len(recs) if isinstance(recs, list) else 0)
        if n == 0:
            out.append(problem("R2", "status 'verified' requires at least one artifact or receipt", "/status"))
    if label == "EMULATOR" and dclass != "emulator":
        out.append(problem("R3", f"evidence_label EMULATOR requires device.class 'emulator', not {dclass!r}",
                           "/device/class"))
    if dclass == "emulator" and label != "EMULATOR":
        out.append(problem("R3", f"device.class 'emulator' requires evidence_label EMULATOR, not {label!r}",
                           "/evidence_label"))
    if label == "NOT_TESTED" and status in ("verified", "production"):
        out.append(problem("R4", f"evidence_label NOT_TESTED forbids status {status!r}", "/status"))
    if _get(doc, "claim", "kind") == "decision" and "approver" not in doc:
        out.append(problem("APPROVER_REQUIRED", "claim.kind 'decision' requires 'approver'", "/approver"))
    if status == "outdated":
        for f in ("superseded_by", "outdated_reason"):
            if f not in doc:
                out.append(problem("OUTDATED_FIELDS_REQUIRED", f"status 'outdated' requires {f!r}", f"/{f}"))
    build = doc.get("build")
    if isinstance(build, dict) and build.get("vcs") == "none":
        for f in ("commit", "tree", "dirty"):
            if f in build:
                out.append(problem("BUILD_INCONSISTENT", f"build.vcs 'none' cannot carry {f!r}", f"/build/{f}"))
    return out


def check_extras(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Duplicate artifact paths and timestamp order."""
    out: list[dict[str, Any]] = []
    arts = doc.get("artifacts")
    if isinstance(arts, list):
        seen: dict[str, int] = {}
        for i, a in enumerate(arts):
            p = _get(a, "path")
            if not isinstance(p, str):
                continue
            key = path_key(p)
            if key in seen:
                out.append(problem("DUPLICATE_ARTIFACT_PATH",
                                   f"artifact path {p!r} names the same file as artifact {seen[key]}"
                                   " (exactly, or after case folding / Unicode normalisation)",
                                   f"/artifacts/{i}/path"))
            else:
                seen[key] = i
    recs = doc.get("receipts")
    if isinstance(recs, list):
        for i, r in enumerate(recs):
            s, e = parse_rfc3339(_get(r, "started")), parse_rfc3339(_get(r, "ended"))
            if s and e and e < s:
                out.append(problem("TIME_ORDER", "receipt ended before it started", f"/receipts/{i}/ended"))
    live = doc.get("live")
    s, e = parse_rfc3339(_get(live, "window_start")), parse_rfc3339(_get(live, "window_end"))
    if s and e and e < s:
        out.append(problem("TIME_ORDER", "live.window_end is before live.window_start", "/live/window_end"))
    return out


def check_verifier_params(doc: dict[str, Any], registry: "Registry | None") -> list[dict[str, Any]]:
    if registry is None:
        return []
    ver = _get(doc, "claim", "verifier")
    name = _get(ver, "name")
    params = _get(ver, "params")
    if not isinstance(name, str) or not isinstance(params, dict):
        return []
    v = registry.get(name)
    if v is None:
        return []
    return [problem("VERIFIER_PARAMS_INVALID", f"verifier {name!r}: {iss.message}",
                    "/claim/verifier/params" + iss.path)
            for iss in v.validator.errors(params)]


def validate_record(doc: Any, registry: "Registry | None" = None,
                    validator: Validator | None = None) -> list[dict[str, Any]]:
    """Return every problem with `doc` (an empty list means the record is valid)."""
    if not isinstance(doc, dict):
        return [problem("SCHEMA", "a record must be a JSON object", "")]
    v = validator or record_validator()
    out: list[dict[str, Any]] = []
    issues = v.errors(doc, skip_root=frozenset({"allOf"}))
    unsafe_paths = {i.path for i in issues if i.keyword == "format" and i.schema_path.endswith("/relpath")}
    for iss in issues:
        if iss.keyword == "pattern" and iss.path in unsafe_paths:
            continue  # the format check already explains this path more precisely
        out.append(problem(_schema_code(iss.path, iss.keyword, iss.schema_path), iss.message, iss.path))
    out.extend(check_rules(doc))
    out.extend(check_extras(doc))
    out.extend(check_verifier_params(doc, registry))
    rid = doc.get("record_id")
    try:
        expected = compute_record_id(doc)
    except CanonicalError as exc:
        out.append(problem("NOT_CANONICAL", str(exc), ""))
    else:
        if isinstance(rid, str) and rid != expected:
            out.append(problem("R5", "record_id does not match the canonical hash of the record: "
                                     "the record was changed after it was made", "/record_id"))
    return out
