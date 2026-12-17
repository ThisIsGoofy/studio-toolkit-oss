"""A small JSON Schema (2020-12 subset) validator for tool arguments.

Supported keywords: type, properties, required, additionalProperties (false), enum, minimum,
maximum, exclusiveMinimum, exclusiveMaximum, minItems, maxItems, items, minLength, maxLength,
description, default, title. Anything else in a schema is a programming error
(`check_schema` rejects it), so the published schemas only use what is enforced.
"""
from __future__ import annotations

import math
from typing import Any

KNOWN = {"type", "properties", "required", "additionalProperties", "enum", "minimum", "maximum",
         "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems", "items", "minLength",
         "maxLength", "description", "default", "title", "$schema"}
TYPES = {"object", "array", "number", "integer", "string", "boolean", "null"}


class SchemaError(ValueError):
    pass


def check_schema(s: Any, where: str = "$") -> None:
    """Raise SchemaError if `s` uses anything this validator does not enforce."""
    if not isinstance(s, dict):
        raise SchemaError(f"{where}: schema must be an object")
    unknown = set(s) - KNOWN
    if unknown:
        raise SchemaError(f"{where}: unsupported keywords {sorted(unknown)}")
    t = s.get("type")
    types = t if isinstance(t, list) else [t]
    for ty in types:
        if ty not in TYPES:
            raise SchemaError(f"{where}: bad type {ty!r}")
    if "properties" in s:
        if not isinstance(s["properties"], dict):
            raise SchemaError(f"{where}: properties must be an object")
        for k, sub in s["properties"].items():
            check_schema(sub, f"{where}.{k}")
    if "required" in s:
        req = s["required"]
        if not isinstance(req, list) or not all(isinstance(r, str) for r in req):
            raise SchemaError(f"{where}: required must be a list of names")
        missing = [r for r in req if r not in s.get("properties", {})]
        if missing:
            raise SchemaError(f"{where}: required names not in properties: {missing}")
    if "additionalProperties" in s and s["additionalProperties"] is not False:
        raise SchemaError(f"{where}: only additionalProperties: false is supported")
    if "items" in s:
        check_schema(s["items"], f"{where}[]")
    if "enum" in s and not isinstance(s["enum"], list):
        raise SchemaError(f"{where}: enum must be a list")


def _type_ok(v: Any, ty: str) -> bool:
    if ty == "object":
        return isinstance(v, dict)
    if ty == "array":
        return isinstance(v, list)
    if ty == "string":
        return isinstance(v, str)
    if ty == "boolean":
        return isinstance(v, bool)
    if ty == "null":
        return v is None
    if isinstance(v, bool):
        return False
    if ty == "integer":
        return isinstance(v, int) or (isinstance(v, float) and math.isfinite(v) and v.is_integer())
    if ty == "number":
        return isinstance(v, (int, float)) and math.isfinite(float(v))
    return False


def validate(v: Any, s: dict, where: str = "arguments") -> list[str]:
    """Return a list of human-readable problems (empty when valid)."""
    errs: list[str] = []
    t = s.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_type_ok(v, ty) for ty in types):
            return [f"{where}: expected {' or '.join(types)}"]
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{where}: must be one of {s['enum']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]:
            errs.append(f"{where}: must be >= {s['minimum']}")
        if "maximum" in s and v > s["maximum"]:
            errs.append(f"{where}: must be <= {s['maximum']}")
        if "exclusiveMinimum" in s and v <= s["exclusiveMinimum"]:
            errs.append(f"{where}: must be > {s['exclusiveMinimum']}")
        if "exclusiveMaximum" in s and v >= s["exclusiveMaximum"]:
            errs.append(f"{where}: must be < {s['exclusiveMaximum']}")
    if isinstance(v, str):
        if "minLength" in s and len(v) < s["minLength"]:
            errs.append(f"{where}: shorter than {s['minLength']}")
        if "maxLength" in s and len(v) > s["maxLength"]:
            errs.append(f"{where}: longer than {s['maxLength']}")
    if isinstance(v, list):
        if "minItems" in s and len(v) < s["minItems"]:
            errs.append(f"{where}: needs at least {s['minItems']} items")
        if "maxItems" in s and len(v) > s["maxItems"]:
            errs.append(f"{where}: at most {s['maxItems']} items")
        if "items" in s:
            for i, item in enumerate(v):
                errs.extend(validate(item, s["items"], f"{where}[{i}]"))
                if len(errs) > 20:
                    break
    if isinstance(v, dict):
        props = s.get("properties", {})
        for r in s.get("required", []):
            if r not in v:
                errs.append(f"{where}.{r}: required")
        if s.get("additionalProperties") is False:
            extra = [k for k in v if k not in props]
            if extra:
                errs.append(f"{where}: unknown properties {sorted(extra)[:10]}")
        for k, sub in props.items():
            if k in v:
                errs.extend(validate(v[k], sub, f"{where}.{k}"))
    return errs


def apply_defaults(v: dict, s: dict) -> dict:
    """Shallow copy of `v` with top-level `default` values filled in; integral floats become int."""
    out = dict(v)
    for k, sub in s.get("properties", {}).items():
        if k not in out and "default" in sub:
            out[k] = sub["default"]
        if k in out and sub.get("type") == "integer" and isinstance(out[k], float):
            out[k] = int(out[k])
    return out
