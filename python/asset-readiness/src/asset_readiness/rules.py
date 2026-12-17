"""Rule loading and evaluation. Rules are data (rules/*.json); this module only knows check kinds.

Per-rule result: ``pass``, ``fail`` (an ``error`` rule breached), ``warn`` (a ``warn`` or
``info`` rule breached), ``not_applicable`` (format not covered, or nothing to check: no skins,
no textures) or ``not_inspected`` (the data was not read: FBX content, a missing or unreadable
image).
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
from typing import Any, Callable

from .errors import ARGUMENT_INVALID, AssetError

FORMATS = {"glb", "gltf", "obj", "fbx", "png", "jpeg"}
SEVERITIES = {"error", "warn", "info"}
LABELS = {"REPORTED", "VERIFIED", "INFERRED"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_SUBJECTS = 100


def default_rules_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules", "roblox-import.v0.json")


def _rules_error(msg: str) -> AssetError:
    return AssetError("RULES_INVALID", msg, code=ARGUMENT_INVALID)


TOP_KEYS = {"schema", "name", "version", "read_on", "notes", "rules"}
RULE_KEYS = ("id", "applies_to", "check", "threshold", "severity", "label", "source", "notes")
SOURCE_KEYS = {"url", "read_on", "quote_summary", "inferred_reason", "evidence_record"}
REPORTED_URL_PREFIX = "https://create.roblox.com/"
MAX_TEXT = 4096


def _text(v: Any, what: str, probs: list[str], allow_none: bool = False, allow_empty: bool = True) -> bool:
    if v is None and allow_none:
        return True
    if not isinstance(v, str) or len(v) > MAX_TEXT or (not allow_empty and not v.strip()):
        probs.append(f"{what} must be a string{' or null' if allow_none else ''}"
                     f"{'' if allow_empty else ' (non-empty)'} of at most {MAX_TEXT} characters")
        return False
    return True


def _date_ok(v: Any) -> bool:
    if not isinstance(v, str) or not _DATE.match(v):
        return False
    try:
        _dt.date.fromisoformat(v)
        return True
    except ValueError:
        return False


def validate_rules(doc: Any) -> list[str]:
    """Return a list of problems (empty when the rules document is valid). Never raises."""
    probs: list[str] = []
    if not isinstance(doc, dict) or not isinstance(doc.get("rules"), list):
        return ["rules document must be an object with a 'rules' array"]
    for k, v in doc.items():
        if k not in TOP_KEYS:
            probs.append(f"unknown top-level field {k[:60]!r}")
        elif k != "rules":
            _text(v, k, probs)
    seen: set[str] = set()
    for i, r in enumerate(doc["rules"]):
        w = f"rules[{i}]"
        try:
            _validate_rule(r, w, seen, probs)
        except Exception as exc:  # noqa: BLE001 - a hostile rules file must never become INTERNAL
            probs.append(f"{w} could not be validated: {type(exc).__name__}")
    return probs


def _validate_rule(r: Any, w: str, seen: set[str], probs: list[str]) -> None:
    if not isinstance(r, dict):
        probs.append(f"{w} is not an object")
        return
    for k in RULE_KEYS:
        if k not in r:
            probs.append(f"{w} missing '{k}'")
    for k in r:
        if k not in RULE_KEYS:
            probs.append(f"{w} has unknown field {str(k)[:60]!r}")
    rid = r.get("id")
    if not isinstance(rid, str) or not rid or len(rid) > 128:
        probs.append(f"{w}.id must be a non-empty string (at most 128 characters)")
    elif rid in seen:
        probs.append(f"duplicate rule id {rid}")
    else:
        seen.add(rid)
    if "notes" in r:
        _text(r["notes"], f"{w}.notes", probs)
    at = r.get("applies_to")
    if (not isinstance(at, list) or not at or not all(isinstance(x, str) for x in at)
            or not set(at) <= FORMATS or len(set(at)) != len(at)):
        probs.append(f"{w}.applies_to must be a non-empty list of distinct strings from {sorted(FORMATS)}")
    check = r.get("check")
    if not isinstance(check, str) or check not in CHECKS:
        probs.append(f"{w}.check {str(check)[:60]!r} is not a known check ({sorted(CHECKS)})")
    sev = r.get("severity")
    if not isinstance(sev, str) or sev not in SEVERITIES:
        probs.append(f"{w}.severity must be one of {sorted(SEVERITIES)}")
    label = r.get("label")
    if not isinstance(label, str) or label not in LABELS:
        probs.append(f"{w}.label must be one of {sorted(LABELS)}")
        label = None
    src = r.get("source")
    if not isinstance(src, dict):
        probs.append(f"{w}.source must be an object")
    else:
        for k in src:
            if k not in SOURCE_KEYS:
                probs.append(f"{w}.source has unknown field {str(k)[:60]!r}")
        if not _date_ok(src.get("read_on")):
            probs.append(f"{w}.source.read_on must be a real YYYY-MM-DD date")
        url = src.get("url")
        _text(url, f"{w}.source.url", probs, allow_none=True)
        for k in ("quote_summary", "inferred_reason", "evidence_record"):
            if k in src:
                _text(src[k], f"{w}.source.{k}", probs)
        if label == "REPORTED":
            if not isinstance(url, str) or not url.startswith(REPORTED_URL_PREFIX):
                probs.append(f"{w}: a REPORTED rule needs source.url on {REPORTED_URL_PREFIX} (Roblox documentation)")
            if not isinstance(src.get("quote_summary"), str) or not src["quote_summary"].strip():
                probs.append(f"{w}: a REPORTED rule needs source.quote_summary")
        elif label == "INFERRED":
            reason = src.get("inferred_reason")
            if not isinstance(reason, str) or len(reason.strip()) < 20:
                probs.append(f"{w}: an INFERRED rule needs source.inferred_reason")
            if url is not None and (not isinstance(url, str) or not url.startswith("https://")):
                probs.append(f"{w}.source.url must be null or https")
        elif label == "VERIFIED":
            if not isinstance(src.get("evidence_record"), str) or not src["evidence_record"]:
                probs.append(f"{w}: a VERIFIED rule needs source.evidence_record (an evidence record id)")
    chk = CHECKS.get(check) if isinstance(check, str) else None
    if chk is not None:
        try:
            chk[1](r.get("threshold"))
        except (TypeError, ValueError) as exc:
            probs.append(f"{w}.threshold invalid for {check}: {exc}")


def _no_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name} (NaN/Infinity are not allowed)")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    d: dict[str, Any] = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"duplicate key {k[:60]!r}")
        d[k] = v
    return d


def load_rules(path: str | None = None) -> dict[str, Any]:
    p = path or default_rules_path()
    try:
        with open(p, "rb") as fh:
            raw = fh.read((4 << 20) + 1)
    except OSError as exc:
        raise AssetError("RULES_UNREADABLE", f"cannot read rules file {p}: {exc.strerror or exc}",
                         code=ARGUMENT_INVALID) from exc
    if len(raw) > 4 << 20:
        raise _rules_error(f"rules file {p} is over 4 MiB")
    try:
        doc = json.loads(raw.decode("utf-8"), parse_constant=_no_constant, object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _rules_error(f"rules file {p} is not valid JSON: {str(exc)[:200]}") from exc
    probs = validate_rules(doc)
    if probs:
        raise AssetError("RULES_INVALID", f"rules file {p} is invalid ({len(probs)} problems)",
                         code=ARGUMENT_INVALID, details={"problems": probs[:200]})
    return doc


# ---------------------------------------------------------------- threshold validators
def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _v_int(t: Any) -> None:
    if isinstance(t, bool) or not isinstance(t, int) or not 0 <= t < 2**63:
        raise ValueError("needs a non-negative integer")


def _v_list(t: Any) -> None:
    if not isinstance(t, list) or not all(isinstance(x, str) and len(x) <= 128 for x in t) or len(t) > 256:
        raise ValueError("needs a list of strings")


def _v_none(t: Any) -> None:
    if t is not None:
        raise ValueError("needs null")


def _v_range(t: Any) -> None:
    if not isinstance(t, dict) or set(t) - {"min", "max", "tolerance"}:
        raise ValueError("needs an object with min, max and optional tolerance only")
    if not (_finite(t.get("min")) and _finite(t.get("max"))) or t["min"] >= t["max"]:
        raise ValueError("needs finite numbers min < max")
    if "tolerance" in t and (not _finite(t["tolerance"]) or t["tolerance"] < 0):
        raise ValueError("tolerance must be a finite number >= 0")


# ---------------------------------------------------------------- checks
# Each check returns (state, measured, message, subjects); state in pass|breach|na|uninspected.
Check = Callable[[dict[str, Any], str, Any], tuple[str, Any, str, list]]


def _uninspected_fbx(fmt: str) -> tuple[str, Any, str, list] | None:
    if fmt == "fbx":
        return "uninspected", None, "FBX content is not parsed in v0", []
    return None


def c_max_triangles(facts: dict, fmt: str, t: int):
    u = _uninspected_fbx(fmt)
    if u:
        return u
    meshes = facts.get("meshes", [])
    if not meshes:
        return "na", 0, "no meshes", []
    worst = max(m["triangles"] for m in meshes)
    bad = [{"mesh": m["index"], "name": m.get("name"), "triangles": m["triangles"]} for m in meshes if m["triangles"] > t]
    if bad:
        return "breach", worst, f"{len(bad)} mesh(es) over {t} triangles (largest {worst})", bad
    return "pass", worst, f"largest mesh has {worst} triangles (limit {t})", []


def _images(facts: dict) -> list[dict]:
    return facts.get("images", [])


def _img_ok(im: dict) -> bool:
    return "error" not in im and isinstance(im.get("width"), int) and isinstance(im.get("height"), int)


def _image_check(facts: dict, fmt: str, pred: Callable[[dict], bool], what: str):
    ims = _images(facts)
    if not ims:
        return "na", None, "no images", []
    bad, unread = [], []
    for im in ims:
        if not _img_ok(im):
            unread.append({"image": im.get("index"), "uri": im.get("uri"), "error": im.get("error", "NO_SIZE")})
            continue
        if pred(im):
            bad.append({"image": im.get("index"), "uri": im.get("uri"), "width": im["width"], "height": im["height"]})
    dims = [max(im["width"], im["height"]) for im in ims if _img_ok(im)]
    measured = max(dims) if dims else None
    if bad:
        return "breach", measured, f"{len(bad)} image(s) {what}", bad
    if unread:
        return "uninspected", measured, f"{len(unread)} image(s) could not be read", unread
    return "pass", measured, f"{len(ims)} image(s) checked (largest side {measured})", []


def c_max_texture_dimension(facts: dict, fmt: str, t: int):
    return _image_check(facts, fmt, lambda im: im["width"] > t or im["height"] > t, f"larger than {t}x{t}")


def c_image_dimension_below(facts: dict, fmt: str, t: int):
    return _image_check(facts, fmt, lambda im: im["width"] >= t or im["height"] >= t, f"not smaller than {t}x{t}")


def c_power_of_two(facts: dict, fmt: str, t: None):
    def npot(im: dict) -> bool:
        return any(v & (v - 1) for v in (im["width"], im["height"]))
    return _image_check(facts, fmt, npot, "have a non-power-of-two side")


def c_texture_image_formats(facts: dict, fmt: str, t: list):
    ims = _images(facts)
    if not ims:
        return "na", None, "no images", []
    bad = []
    unread = []
    for im in ims:
        if im.get("error") in ("REFERENCE_MISSING", "IMAGE_EMPTY"):
            unread.append({"image": im.get("index"), "uri": im.get("uri"), "error": im.get("error")})
        elif im.get("format") not in t:
            bad.append({"image": im.get("index"), "uri": im.get("uri"), "mime_type": im.get("mime_type"),
                        "error": im.get("error")})
    if bad:
        return "breach", None, f"{len(bad)} image(s) are not {'/'.join(t)} (or are unreadable)", bad
    if unread:
        return "uninspected", None, f"{len(unread)} image(s) missing", unread
    return "pass", None, f"all {len(ims)} image(s) are {'/'.join(t)}", []


def c_max_file_bytes(facts: dict, fmt: str, t: int):
    n = facts.get("file_bytes", 0)
    if n > t:
        return "breach", n, f"file is {n} bytes, over {t}", []
    return "pass", n, f"file is {n} bytes (limit {t})", []


def c_allowed_formats(facts: dict, fmt: str, t: list):
    if fmt in t:
        return "pass", fmt, f"format {fmt} is accepted", []
    return "breach", fmt, f"format {fmt} is not in {t}", []


def c_max_influences(facts: dict, fmt: str, t: int):
    u = _uninspected_fbx(fmt)
    if u:
        return u
    vals = [(m["index"], p["index"], p["max_influences"]) for m in facts.get("meshes", [])
            for p in m.get("primitives", []) if p.get("max_influences") is not None]
    if not vals:
        return "na", None, "no skin weights", []
    worst = max(v[2] for v in vals)
    bad = [{"mesh": a, "primitive": b, "max_influences": c} for a, b, c in vals if c > t]
    if bad:
        return "breach", worst, f"a vertex has {worst} non-zero weights (limit {t})", bad
    return "pass", worst, f"at most {worst} non-zero weights per vertex (limit {t})", []


def c_max_joints(facts: dict, fmt: str, t: int):
    u = _uninspected_fbx(fmt)
    if u:
        return u
    skins = facts.get("skins", [])
    if not skins:
        return "na", 0, "no skins", []
    worst = max(s["joints"] for s in skins)
    bad = [{"skin": s["index"], "name": s.get("name"), "joints": s["joints"]} for s in skins if s["joints"] > t]
    if bad:
        return "breach", worst, f"{len(bad)} skin(s) over {t} joints (largest {worst})", bad
    return "pass", worst, f"largest skin has {worst} joints (limit {t})", []


def c_bounds(facts: dict, fmt: str, t: dict):
    b = (facts.get("scene") or {}).get("bounds")
    if not b:
        return "na", None, "no geometry in the scene", []
    e = b["max_extent"]
    if not math.isfinite(e):
        return "uninspected", None, "bounds not finite", []
    if e < t["min"]:
        return "breach", e, f"largest extent {e:.6g} units is under {t['min']} (wrong units?)", []
    if e > t["max"]:
        return "breach", e, f"largest extent {e:.6g} units is over {t['max']} (wrong units?)", []
    return "pass", e, f"largest extent {e:.6g} units", []


def c_max_uv_sets(facts: dict, fmt: str, t: int):
    u = _uninspected_fbx(fmt)
    if u:
        return u
    if fmt == "obj":
        n = facts.get("uv_sets", 0)
        return ("breach" if n > t else "pass"), n, f"OBJ has {n} UV set(s)", []
    meshes = facts.get("meshes", [])
    if not meshes:
        return "na", 0, "no meshes", []
    worst = max(m["uv_sets_max"] for m in meshes)
    bad = [{"mesh": m["index"], "uv_sets": m["uv_sets_max"]} for m in meshes if m["uv_sets_max"] > t]
    if bad:
        return "breach", worst, f"{len(bad)} mesh(es) have {worst} UV sets (limit {t})", bad
    return "pass", worst, f"at most {worst} UV set(s)", []


def c_uv_range(facts: dict, fmt: str, t: dict):
    tol = float(t.get("tolerance", 0.0))
    vals = [(m["index"], p["index"], p["uv0_range"]) for m in facts.get("meshes", [])
            for p in m.get("primitives", []) if p.get("uv0_range")]
    if not vals:
        return "na", None, "no TEXCOORD_0", []
    bad = []
    lo = min(min(r["min"]) for _, _, r in vals)
    hi = max(max(r["max"]) for _, _, r in vals)
    for a, b, r in vals:
        if min(r["min"]) < t["min"] - tol or max(r["max"]) > t["max"] + tol:
            bad.append({"mesh": a, "primitive": b, "min": r["min"], "max": r["max"]})
    measured = {"min": lo, "max": hi}
    if bad:
        return "breach", measured, f"{len(bad)} primitive(s) have UVs outside [{t['min']}, {t['max']}]", bad
    return "pass", measured, "UVs inside the unit square", []


def c_ext_required(facts: dict, fmt: str, t: list):
    req = facts.get("extensions_required", [])
    bad = [e for e in req if e not in t]
    if bad:
        return "breach", req, f"requires extensions not known to be supported: {', '.join(bad)}", [{"extension": e} for e in bad]
    return "pass", req, "no unsupported required extensions", []


def c_max_materials(facts: dict, fmt: str, t: int):
    u = _uninspected_fbx(fmt)
    if u:
        return u
    meshes = facts.get("meshes", [])
    if not meshes:
        return "na", 0, "no meshes", []
    worst = max(len(m["materials"]) for m in meshes)
    bad = [{"mesh": m["index"], "materials": m["materials"]} for m in meshes if len(m["materials"]) > t]
    if bad:
        return "breach", worst, f"{len(bad)} mesh(es) use {worst} materials (limit {t})", bad
    return "pass", worst, f"at most {worst} material(s) per mesh", []


def c_max_animations(facts: dict, fmt: str, t: int):
    u = _uninspected_fbx(fmt)
    if u:
        return u
    n = len(facts.get("animations", []))
    if n == 0:
        return "na", 0, "no animations", []
    return ("breach" if n > t else "pass"), n, f"{n} animation(s) (limit {t})", []


CHECKS: dict[str, tuple[Check, Callable[[Any], None]]] = {
    "max_triangles_per_mesh": (c_max_triangles, _v_int),
    "max_texture_dimension": (c_max_texture_dimension, _v_int),
    "image_dimension_below": (c_image_dimension_below, _v_int),
    "power_of_two_textures": (c_power_of_two, _v_none),
    "texture_image_formats": (c_texture_image_formats, _v_list),
    "max_file_bytes": (c_max_file_bytes, _v_int),
    "allowed_formats": (c_allowed_formats, _v_list),
    "max_influences_per_vertex": (c_max_influences, _v_int),
    "max_joints_per_skin": (c_max_joints, _v_int),
    "bounds_extent_range": (c_bounds, _v_range),
    "max_uv_sets": (c_max_uv_sets, _v_int),
    "uv_within_unit_square": (c_uv_range, _v_range),
    "extensions_required_supported": (c_ext_required, _v_list),
    "max_materials_per_mesh": (c_max_materials, _v_int),
    "max_animations": (c_max_animations, _v_int),
}


def evaluate(facts: dict[str, Any], fmt: str, rules_doc: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for r in rules_doc["rules"]:
        base = {"id": r["id"], "severity": r["severity"], "label": r["label"], "check": r["check"],
                "threshold": r["threshold"], "source": r["source"]}
        if fmt not in r["applies_to"]:
            out.append({**base, "result": "not_applicable", "measured": None,
                        "message": f"rule does not apply to {fmt}", "subjects": []})
            continue
        state, measured, msg, subjects = CHECKS[r["check"]][0](facts, fmt, r["threshold"])
        if state == "breach":
            result = "fail" if r["severity"] == "error" else "warn"
        else:
            result = {"pass": "pass", "na": "not_applicable", "uninspected": "not_inspected"}[state]
        out.append({**base, "result": result, "measured": measured, "message": msg,
                    "subjects": subjects[:MAX_SUBJECTS], "subjects_total": len(subjects)})
    return out
