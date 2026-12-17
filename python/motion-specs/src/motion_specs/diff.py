"""``diff``: token-level changes between two versions of a spec.

Tokens are compared by definition (as written) and by resolved value; a
motion is compared by its resolved steps, so a changed token shows on every
motion that uses it (``affects``), and a motion whose resolved data changed
lists each changed field.
"""
from __future__ import annotations

import json
from typing import Any

from .spec import Motion, Spec


def _canon(x: Any) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def motion_plain(m: Motion) -> dict:
    return {
        "steps": [
            {
                "property": s.property, "kind": s.kind,
                "from": list(s.from_value) if s.from_value is not None else None,
                "to": list(s.to_value), "by": s.by, "duration": s.duration, "delay": s.delay,
                "style": s.style, "direction": s.direction, "target": s.target,
            }
            for s in m.steps
        ],
        "stagger": {"children": m.stagger_children},
        "tolerance": m.tolerance,
    }


def _field_changes(a: Any, b: Any, path: str, out: list[dict]) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            _field_changes(a.get(k), b.get(k), f"{path}/{k}", out)
        return
    if isinstance(a, list) and isinstance(b, list) and path.endswith("/steps"):
        for i in range(max(len(a), len(b))):
            _field_changes(a[i] if i < len(a) else None, b[i] if i < len(b) else None, f"{path}/{i}", out)
        return
    if _canon(a) != _canon(b):
        out.append({"path": path, "from": a, "to": b})


def diff_specs(a: Spec, b: Spec) -> dict:
    ta, tb = set(a.token_defs), set(b.token_defs)
    changed_tokens = []
    for name in sorted(ta & tb):
        da, db = a.token_defs[name], b.token_defs[name]
        ra, rb = a.tokens.get(name), b.tokens.get(name)
        if _canon(da) != _canon(db) or _canon(ra) != _canon(rb):
            affects = sorted({m.name for m in b.motions.values() if name in m.uses} | {m.name for m in a.motions.values() if name in m.uses})
            changed_tokens.append({
                "name": name, "from": da, "to": db,
                "resolved_from": ra, "resolved_to": rb,
                "value_changed": _canon(ra) != _canon(rb),
                "affects": affects,
            })
    ma, mb = set(a.motions), set(b.motions)
    changed_motions = []
    for name in sorted(ma & mb):
        changes: list[dict] = []
        _field_changes(motion_plain(a.motions[name]), motion_plain(b.motions[name]), "", changes)
        if changes:
            changed_motions.append({"name": name, "changes": changes})
    tokens = {
        "added": [{"name": n, "value": b.token_defs[n]} for n in sorted(tb - ta)],
        "removed": [{"name": n, "value": a.token_defs[n]} for n in sorted(ta - tb)],
        "changed": changed_tokens,
    }
    motions = {
        "added": sorted(mb - ma),
        "removed": sorted(ma - mb),
        "changed": changed_motions,
    }
    n = sum(len(v) for v in tokens.values()) + sum(len(v) for v in motions.values()) + (a.name != b.name)
    return {
        "name": {"from": a.name, "to": b.name} if a.name != b.name else None,
        "tokens": tokens,
        "motions": motions,
        "change_count": n,
    }
