"""Token files (``*.motion.json``, schema ``tig.motion-spec/v0``): checks and resolution.

``validate_document`` lists **every** problem it can find in one pass (it never
stops at the first) and, when there are none, returns the resolved spec: every
token reference followed, every ``duration``/``ease``/value turned into plain
data that ``compile`` and ``conform`` use.

References: wherever a step expects a value, a string is the name of a token.
A token may itself be a string, an alias of another token; chains of any
length are followed iteratively (no recursion), each token is resolved once,
and every cycle is reported once.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .jsonload import duplicate_key_paths, pointer
from .properties import PROPERTIES, UNIT_TOLERANCE_KEY

SCHEMA = "tig.motion-spec/v0"
EASING_STYLES = ("Linear", "Sine", "Back", "Quad", "Quart", "Quint", "Bounce", "Elastic", "Exponential", "Circular", "Cubic")
EASING_DIRECTIONS = ("In", "Out", "InOut")
ARITY = {"udim2": 4, "udim": 2, "color3": 3, "vector2": 2}
TARGETS = ("self", "children")

TOP_KEYS = ("schema", "name", "description", "tokens", "motions")
MOTION_KEYS = ("steps", "stagger", "tolerance", "description")
STEP_KEYS = ("property", "from", "to", "duration", "ease", "delay", "target")
STAGGER_KEYS = ("children",)
TOLERANCE_KEYS = ("start_ms", "end_ms", "value_px", "value_unit", "value_deg", "stall_frames")
CYCLE_LIST_LIMIT = 20


# ----------------------------------------------------------------- data model

@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

    def as_dict(self) -> dict:
        return {"code": self.code, "path": self.path, "message": self.message}


@dataclass(frozen=True)
class Value:
    kind: str                     # number | udim2 | udim | color3 | vector2
    comps: tuple[float, ...]


@dataclass(frozen=True)
class Ease:
    style: str
    direction: str


@dataclass(frozen=True)
class Step:
    index: int
    property: str
    kind: str
    units: tuple[str, ...]
    from_value: tuple[float, ...] | None    # None: start from the current value
    to_value: tuple[float, ...]             # absolute target, or the offset when ``by``
    by: bool
    duration: float
    delay: float
    style: str
    direction: str
    target: str                             # self | children


@dataclass(frozen=True)
class Motion:
    name: str
    steps: tuple[Step, ...]
    stagger_children: float
    tolerance: dict | None
    uses: tuple[str, ...]                   # every token the motion depends on


@dataclass
class Spec:
    name: str
    description: str | None
    tokens: dict[str, Any]                  # token name -> plain resolved value
    token_defs: dict[str, Any]              # token name -> definition as written
    motions: dict[str, Motion]


@dataclass
class Report:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    spec: Spec | None = None

    def err(self, code: str, path: list | tuple, message: str) -> None:
        self.errors.append(Issue(code, pointer(path), message))

    def warn(self, code: str, path: list | tuple, message: str) -> None:
        self.warnings.append(Issue(code, pointer(path), message))


# A typed literal: ("number", float) | ("ease", Ease) | ("value", Value)
#                 | ("ref", str) | ("by", typed)


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _kind_name(x: Any) -> str:
    if isinstance(x, bool):
        return "boolean"
    if x is None:
        return "null"
    return {int: "number", float: "number", str: "string", list: "array"}.get(type(x), "object")


def _literal(raw: Any, path: list, rep: Report, allow_by: bool = True) -> tuple | None:
    """Classifies a value as written. Problems are reported at ``path``."""
    if _is_num(raw):
        if not math.isfinite(raw):
            rep.err("NON_FINITE_NUMBER", path, "numbers must be finite")
            return None
        return ("number", float(raw))
    if isinstance(raw, str):
        if raw == "":
            rep.err("BAD_REFERENCE", path, "an empty string is not a token name")
            return None
        return ("ref", raw)
    if isinstance(raw, dict):
        keys = list(raw.keys())
        if "style" in raw or "direction" in raw:
            extra = [k for k in keys if k not in ("style", "direction")]
            if extra:
                rep.err("UNKNOWN_FIELD", path, f"unknown field(s) in easing: {sorted(extra)}")
            ok = True
            style, direction = raw.get("style"), raw.get("direction")
            if style not in EASING_STYLES:
                rep.err("INVALID_ENUM", path + ["style"], f"{style!r} is not an Enum.EasingStyle name; expected one of {list(EASING_STYLES)}")
                ok = False
            if direction not in EASING_DIRECTIONS:
                rep.err("INVALID_ENUM", path + ["direction"], f"{direction!r} is not an Enum.EasingDirection name; expected one of {list(EASING_DIRECTIONS)}")
                ok = False
            return ("ease", Ease(style, direction)) if ok and not extra else None
        if len(keys) == 1 and keys[0] in ARITY:
            kind = keys[0]
            comps = raw[kind]
            if not isinstance(comps, list) or len(comps) != ARITY[kind]:
                rep.err("BAD_VALUE", path + [kind], f"{kind} needs a list of {ARITY[kind]} numbers")
                return None
            out = []
            for i, c in enumerate(comps):
                if not _is_num(c):
                    rep.err("BAD_VALUE", path + [kind, i], f"{kind} component must be a number, got {_kind_name(c)}")
                    return None
                if not math.isfinite(c):
                    rep.err("NON_FINITE_NUMBER", path + [kind, i], "numbers must be finite")
                    return None
                out.append(float(c))
            return ("value", Value(kind, tuple(out)))
        if len(keys) == 1 and keys[0] == "by":
            if not allow_by:
                rep.err("BY_NOT_ALLOWED", path, "a relative {\"by\": ...} value is only allowed in 'to' (and in tokens used there)")
                return None
            inner = raw["by"]
            if isinstance(inner, dict) and list(inner.keys()) == ["by"]:
                rep.err("BY_NESTED", path + ["by"], "{\"by\": {\"by\": ...}} is not allowed")
                return None
            t = _literal(inner, path + ["by"], rep, allow_by=False)
            if t is None:
                return None
            if t[0] == "ease":
                rep.err("TYPE_MISMATCH", path + ["by"], "a relative value must be a number or a typed value, not an easing")
                return None
            return ("by", t)
        rep.err("BAD_VALUE", path, f"unknown value object with keys {sorted(keys)}; expected udim2, udim, color3, vector2, by or an easing")
        return None
    rep.err("BAD_VALUE", path, f"unexpected {_kind_name(raw)}")
    return None


class _Tokens:
    """Token table: classifies each definition once, resolves alias chains
    iteratively with memoisation, reports unknown targets and cycles once."""

    def __init__(self, defs: dict, rep: Report):
        self.defs = defs
        self.rep = rep
        self.lit: dict[str, tuple | None] = {}
        for name, raw in defs.items():
            if name == "":
                rep.err("BAD_NAME", ["tokens", name], "token names must not be empty")
            self.lit[name] = _literal(raw, ["tokens", name], rep)
        self.memo: dict[str, tuple | None] = {}
        for name in defs:
            self._resolve(name)
        self._check_relative_tokens()

    def _edge(self, name: str) -> str | None:
        lit = self.lit.get(name)
        if lit is None:
            return None
        if lit[0] == "ref":
            return lit[1]
        if lit[0] == "by" and lit[1][0] == "ref":
            return lit[1][1]
        return None

    def _check_relative_tokens(self) -> None:
        """Every token is checked, used or not: references inside {"by": ...}
        must exist, must not loop back (cycles through a "by" are reported
        here; plain alias cycles were reported by _resolve) and must name a
        plain value."""
        state: dict[str, int] = {}  # 1 on the current path, 2 done
        in_cycle: set[str] = set()
        for start in self.defs:
            if start in state:
                continue
            path: list[str] = []
            cur: str | None = start
            while cur is not None and cur in self.defs and cur not in state:
                state[cur] = 1
                path.append(cur)
                cur = self._edge(cur)
            if cur is not None and state.get(cur) == 1:
                cycle = path[path.index(cur):]
                in_cycle.update(cycle)
                if any(self.lit.get(c) is not None and self.lit[c][0] == "by" for c in cycle):
                    first = min(cycle)
                    shown = " -> ".join(cycle[:CYCLE_LIST_LIMIT]) + (f" -> ... ({len(cycle)} tokens)" if len(cycle) > CYCLE_LIST_LIMIT else "") + f" -> {cycle[0]}"
                    self.rep.err("TOKEN_CYCLE", ["tokens", first], f"token references form a cycle (through a relative value): {shown}")
            for p in path:
                state[p] = 2
        for name, lit in self.lit.items():
            if lit is None or lit[0] != "by" or lit[1][0] != "ref" or name in in_cycle:
                continue
            target = lit[1][1]
            if target not in self.defs:
                self.rep.err("UNKNOWN_TOKEN", ["tokens", name, "by"], f"token {name!r} refers to unknown token {target!r}")
                continue
            r = self.memo.get(target)
            if r is None:
                continue  # reported where that token is defined
            if r[0] == "by":
                self.rep.err("BY_NESTED", ["tokens", name, "by"], f"{{\"by\": {target!r}}} refers to another relative value")
            elif r[0] == "ease":
                self.rep.err("TYPE_MISMATCH", ["tokens", name, "by"], f"a relative value must be a number or a typed value; {target!r} is an easing")

    def _resolve(self, name: str) -> tuple | None:
        if name in self.memo:
            return self.memo[name]
        path: list[str] = []
        onpath: dict[str, int] = {}
        cur = name
        res: tuple | None = None
        while True:
            if cur in self.memo:
                res = self.memo[cur]
                break
            if cur not in self.defs:
                src = path[-1]
                self.rep.err("UNKNOWN_TOKEN", ["tokens", src], f"token {src!r} refers to unknown token {cur!r}")
                res = None
                break
            if cur in onpath:
                cycle = path[onpath[cur]:]
                first = min(cycle)
                shown = " -> ".join(cycle[:CYCLE_LIST_LIMIT]) + (f" -> ... ({len(cycle)} tokens)" if len(cycle) > CYCLE_LIST_LIMIT else "") + f" -> {cycle[0]}"
                self.rep.err("TOKEN_CYCLE", ["tokens", first], f"token references form a cycle: {shown}")
                for c in cycle:
                    self.memo[c] = None
                res = None
                break
            lit = self.lit.get(cur)
            if lit is None or lit[0] != "ref":
                res = lit
                self.memo[cur] = lit
                break
            onpath[cur] = len(path)
            path.append(cur)
            cur = lit[1]
        for p in path:
            self.memo.setdefault(p, res)
        return res

    def chain(self, name: str) -> list[str]:
        """Every token visited when following ``name`` (bounded by the table size)."""
        out, seen, cur = [], set(), name
        while cur in self.defs and cur not in seen:
            seen.add(cur)
            out.append(cur)
            lit = self.lit.get(cur)
            if lit is None:
                break
            if lit[0] == "ref":
                cur = lit[1]
            elif lit[0] == "by" and lit[1][0] == "ref":
                cur = lit[1][1]
            else:
                break
        return out

    def use(self, typed: tuple | None, path: list, uses: set) -> tuple | None:
        """Resolves a literal used at ``path``; reports an unknown token there."""
        if typed is None:
            return None
        if typed[0] != "ref":
            return typed
        name = typed[1]
        if name not in self.defs:
            self.rep.err("UNKNOWN_TOKEN", path, f"unknown token {name!r}")
            return None
        uses.update(self.chain(name))
        return self.memo.get(name)


def _number(t: tuple | None, path: list, rep: Report, what: str) -> float | None:
    if t is None:
        return None
    if t[0] != "number":
        rep.err("TYPE_MISMATCH", path, f"{what} must be a number, got {t[0]}")
        return None
    return t[1]


def _plain(t: tuple | None) -> Any:
    """Typed literal to plain JSON-like data (for diff and output)."""
    if t is None:
        return None
    if t[0] == "number":
        return t[1]
    if t[0] == "ease":
        return {"style": t[1].style, "direction": t[1].direction}
    if t[0] == "value":
        return {t[1].kind: list(t[1].comps)}
    if t[0] == "by":
        return {"by": _plain(t[1])}
    return {"ref": t[1]}


def _value_of(t: tuple, toks: _Tokens, path: list, uses: set) -> tuple[str, tuple[float, ...]] | None:
    if t[0] == "number":
        return "number", (t[1],)
    if t[0] == "value":
        return t[1].kind, t[1].comps
    toks.rep.err("TYPE_MISMATCH", path, f"expected a value, got {'an easing' if t[0] == 'ease' else t[0]}")
    return None


def _check_keys(obj: dict, allowed: tuple, path: list, rep: Report, what: str) -> None:
    for k in obj:
        if k not in allowed:
            rep.err("UNKNOWN_FIELD", path + [k], f"unknown field {k!r} in {what}; allowed: {list(allowed)}")


def _step(raw: Any, path: list, toks: _Tokens, rep: Report, uses: set, index: int) -> Step | None:
    if not isinstance(raw, dict):
        rep.err("BAD_STEP", path, f"a step must be an object, got {_kind_name(raw)}")
        return None
    _check_keys(raw, STEP_KEYS, path, rep, "a step")
    ok = True
    for req in ("property", "to", "duration", "ease"):
        if req not in raw:
            rep.err("MISSING_FIELD", path + [req], f"step needs '{req}'")
            ok = False

    prop = raw.get("property")
    info = None
    if "property" in raw:
        if not isinstance(prop, str):
            rep.err("BAD_PROPERTY", path + ["property"], "property must be a string")
            ok = False
        elif prop not in PROPERTIES:
            rep.err("UNKNOWN_PROPERTY", path + ["property"], f"{prop!r} is not a supported tweenable property; supported: {sorted(PROPERTIES)}")
            ok = False
        else:
            info = PROPERTIES[prop]

    duration = None
    if "duration" in raw:
        duration = _number(toks.use(_literal(raw["duration"], path + ["duration"], rep), path + ["duration"], uses), path + ["duration"], rep, "duration")
        if duration is not None and duration <= 0:
            rep.err("BAD_DURATION", path + ["duration"], f"duration must be greater than 0 seconds, got {duration}")
            duration = None
        if duration is None:
            ok = False
    delay = 0.0
    if "delay" in raw:
        d = _number(toks.use(_literal(raw["delay"], path + ["delay"], rep), path + ["delay"], uses), path + ["delay"], rep, "delay")
        if d is not None and d < 0:
            rep.err("BAD_DELAY", path + ["delay"], f"delay must not be negative, got {d}")
            d = None
        if d is None:
            ok = False
        else:
            delay = d
    ease = None
    if "ease" in raw:
        e = toks.use(_literal(raw["ease"], path + ["ease"], rep, allow_by=False), path + ["ease"], uses)
        if e is not None and e[0] != "ease":
            rep.err("TYPE_MISMATCH", path + ["ease"], f"ease must be an easing ({{\"style\", \"direction\"}}), got {e[0]}")
            e = None
        if e is None:
            ok = False
        else:
            ease = e[1]
    target = raw.get("target", "self")
    if target not in TARGETS:
        rep.err("BAD_TARGET", path + ["target"], f"target must be one of {list(TARGETS)}, got {target!r}")
        ok = False

    from_kind = from_comps = None
    if "from" in raw:
        f = toks.use(_literal(raw["from"], path + ["from"], rep, allow_by=False), path + ["from"], uses)
        if f is not None and f[0] == "by":
            rep.err("BY_NOT_ALLOWED", path + ["from"], "'from' must be an absolute value; use {\"by\": ...} in 'to'")
            f = None
        v = _value_of(f, toks, path + ["from"], uses) if f is not None else None
        if v is None:
            ok = False
        else:
            from_kind, from_comps = v
    to_kind = to_comps = None
    by = False
    if "to" in raw:
        t = toks.use(_literal(raw["to"], path + ["to"], rep), path + ["to"], uses)
        if t is not None and t[0] == "by":
            by = True
            t = toks.use(t[1], path + ["to", "by"], uses)
            if t is not None and t[0] == "by":
                rep.err("BY_NESTED", path + ["to", "by"], "a relative value refers to another relative value")
                t = None
        v = _value_of(t, toks, path + ["to"], uses) if t is not None else None
        if v is None:
            ok = False
        else:
            to_kind, to_comps = v

    if from_kind is not None and to_kind is not None and from_kind != to_kind:
        rep.err("VALUE_TYPE_MISMATCH", path + ["to"], f"'from' is {from_kind} but 'to' is {to_kind}")
        ok = False
    if info is not None:
        for name, kind in (("from", from_kind), ("to", to_kind)):
            if kind is not None and kind != info.kind:
                rep.err("PROPERTY_TYPE_MISMATCH", path + [name], f"{prop} takes {info.kind} values ({info.classes}), got {kind}")
                ok = False
    for name, kind, comps, relative in (("from", from_kind, from_comps, False), ("to", to_kind, to_comps, by)):
        if kind == "color3" and comps is not None:
            lo = -1.0 if relative else 0.0
            if any(c < lo or c > 1.0 for c in comps):
                rep.err("VALUE_OUT_OF_RANGE", path + [name], f"color3 components must be within {lo:g}..1, got {list(comps)}")
                ok = False
    if not ok or info is None or ease is None or duration is None or to_comps is None:
        return None
    if (by and all(c == 0 for c in to_comps)) or (not by and from_comps is not None and from_comps == to_comps):
        rep.warn("STEP_NO_CHANGE", path, "this step does not change the value")
    return Step(index, prop, info.kind, info.units, from_comps, to_comps, by, duration, delay, ease.style, ease.direction, target)


def _motion(name: str, raw: Any, toks: _Tokens, rep: Report) -> Motion | None:
    path = ["motions", name]
    if name == "":
        rep.err("BAD_NAME", path, "motion names must not be empty")
    if not isinstance(raw, dict):
        rep.err("BAD_MOTION", path, f"a motion must be an object, got {_kind_name(raw)}")
        return None
    _check_keys(raw, MOTION_KEYS, path, rep, "a motion")
    uses: set[str] = set()
    steps_raw = raw.get("steps")
    ok = True
    steps: list[Step] = []
    if not isinstance(steps_raw, list) or not steps_raw:
        rep.err("BAD_STEPS", path + ["steps"], "a motion needs a non-empty 'steps' list")
        ok = False
    else:
        for i, s in enumerate(steps_raw):
            st = _step(s, path + ["steps", i], toks, rep, uses, i)
            if st is None:
                ok = False
            else:
                steps.append(st)

    stagger = 0.0
    if "stagger" in raw:
        sg = raw["stagger"]
        if not isinstance(sg, dict):
            rep.err("BAD_STAGGER", path + ["stagger"], "stagger must be an object like {\"children\": 0.03}")
            ok = False
        else:
            _check_keys(sg, STAGGER_KEYS, path + ["stagger"], rep, "stagger")
            if "children" in sg:
                c = _number(toks.use(_literal(sg["children"], path + ["stagger", "children"], rep), path + ["stagger", "children"], uses), path + ["stagger", "children"], rep, "stagger.children")
                if c is not None and c < 0:
                    rep.err("BAD_STAGGER", path + ["stagger", "children"], f"stagger must not be negative, got {c}")
                    c = None
                if c is None:
                    ok = False
                else:
                    stagger = c

    tolerance = None
    if "tolerance" in raw:
        tl = raw["tolerance"]
        if not isinstance(tl, dict):
            rep.err("BAD_TOLERANCE", path + ["tolerance"], "tolerance must be an object")
            ok = False
        else:
            _check_keys(tl, TOLERANCE_KEYS, path + ["tolerance"], rep, "tolerance")
            tolerance = {}
            for k in TOLERANCE_KEYS:
                if k in tl:
                    v = tl[k]
                    if not _is_num(v) or not math.isfinite(v) or v < 0:
                        rep.err("BAD_TOLERANCE", path + ["tolerance", k], f"{k} must be a finite number >= 0, got {v!r}")
                        ok = False
                    else:
                        tolerance[k] = float(v)
            # units of every named property, also of steps with other errors,
            # so a missing tolerance is reported in the same pass
            props = {s.get("property") for s in (steps_raw if isinstance(steps_raw, list) else []) if isinstance(s, dict)}
            units = {u for p in props if isinstance(p, str) and p in PROPERTIES for u in PROPERTIES[p].units}
            needed = ["start_ms", "end_ms"] + sorted({UNIT_TOLERANCE_KEY[u] for u in units})
            for k in needed:
                if k not in tl:
                    rep.err("MISSING_TOLERANCE", path + ["tolerance", k], f"tolerance needs {k} for this motion's properties")
                    ok = False
    else:
        rep.warn("NO_TOLERANCE", path, "no tolerance: conform cannot judge this motion")

    # steps on the same property and target: no overlap, 'from' only on the first
    if ok:
        groups: dict[tuple[str, str], list[Step]] = {}
        for s in steps:
            groups.setdefault((s.target, s.property), []).append(s)
        for (_target, prop), group in groups.items():
            group = sorted(group, key=lambda s: (s.delay, s.index))
            for a, b in zip(group, group[1:]):
                if b.delay < a.delay + a.duration - 1e-9:
                    rep.err("STEP_OVERLAP", path + ["steps", b.index], f"step {b.index} on {prop} starts at {b.delay}s, before step {a.index} ends at {a.delay + a.duration}s")
                    ok = False
            for s in group[1:]:
                if s.from_value is not None:
                    rep.err("FROM_NOT_FIRST", path + ["steps", s.index, "from"], f"only the first step on {prop} may set 'from'; later steps start where the previous one ended")
                    ok = False
        if stagger > 0 and not any(s.target == "children" for s in steps):
            rep.warn("STAGGER_UNUSED", path + ["stagger"], "stagger.children is set but no step has target \"children\"")
    if not ok:
        return None
    return Motion(name, tuple(steps), stagger, tolerance, tuple(sorted(uses)))


def validate_document(doc: Any) -> Report:
    """Checks a parsed document (from :func:`jsonload.loads_strict`)."""
    rep = Report()
    for p in duplicate_key_paths(doc):
        rep.errors.append(Issue("DUPLICATE_KEY", p, "this key appears more than once in its object (JSON would silently keep the last one)"))
    if not isinstance(doc, dict):
        rep.err("SCHEMA", [], f"the document must be a JSON object, got {_kind_name(doc)}")
        return rep
    _check_keys(doc, TOP_KEYS, [], rep, "the document")
    if doc.get("schema") != SCHEMA:
        rep.err("SCHEMA", ["schema"], f"schema must be {SCHEMA!r}, got {doc.get('schema')!r}")
    name = doc.get("name")
    if not isinstance(name, str) or not name:
        rep.err("BAD_NAME", ["name"], "name must be a non-empty string")
    desc = doc.get("description")
    if desc is not None and not isinstance(desc, str):
        rep.err("BAD_FIELD", ["description"], "description must be a string")
    tokens = doc.get("tokens", {})
    if not isinstance(tokens, dict):
        rep.err("BAD_TOKENS", ["tokens"], "tokens must be an object")
        tokens = {}
    motions = doc.get("motions")
    if not isinstance(motions, dict):
        rep.err("BAD_MOTIONS", ["motions"], "motions must be an object")
        motions = {}
    elif not motions:
        rep.warn("NO_MOTIONS", ["motions"], "the file defines no motions")

    toks = _Tokens(tokens, rep)
    out: dict[str, Motion] = {}
    for mname, mraw in motions.items():
        m = _motion(mname, mraw, toks, rep)
        if m is not None:
            out[mname] = m
    if not rep.errors:
        rep.spec = Spec(
            name=name,
            description=desc,
            tokens={k: _plain(toks.memo.get(k)) for k in tokens},
            token_defs=dict(tokens),
            motions=out,
        )
    return rep
