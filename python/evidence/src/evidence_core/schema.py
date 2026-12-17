"""A small JSON Schema validator for the subset this package uses (no third-party dependency).

Supported keywords: type, enum, const, properties, required, additionalProperties, items,
minItems, maxItems, minLength, maxLength, pattern, minimum, maximum, format, $ref (local
"#/$defs/..." only), $defs, allOf, anyOf, not, if/then/else, and the annotations $schema, $id,
$comment, title, description. Any other keyword makes the schema itself invalid (SchemaError),
so a schema can never silently rely on something this validator ignores.

Differences from the JSON Schema specification, all in the stricter direction:
- "integer" does not accept floats such as 1.0;
- patterns are Python regular expressions, and a trailing "$" means end of string (\\Z), so a
  trailing newline never matches;
- unknown formats are errors in the schema rather than annotations.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from importlib import resources
from typing import Any, Callable, Iterator

from .paths import path_problem
from .timeutil import parse_rfc3339

ANNOTATIONS = {"$schema", "$id", "$comment", "title", "description", "$defs", "examples"}
SUPPORTED = ANNOTATIONS | {
    "type", "enum", "const", "properties", "required", "additionalProperties", "items",
    "minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum", "format",
    "$ref", "allOf", "anyOf", "not", "if", "then", "else",
}
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


class SchemaError(ValueError):
    """The schema uses something this validator does not support, or is malformed."""


@dataclass(frozen=True)
class SchemaIssue:
    path: str          # JSON pointer into the instance
    keyword: str       # the failing keyword
    message: str
    schema_path: str   # where in the schema


def _ptr_escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _is_type(value: Any, t: str) -> bool:
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and (not isinstance(value, float) or math.isfinite(value)))
    if t == "boolean":
        return isinstance(value, bool)
    if t == "null":
        return value is None
    return False


def _json_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def _fmt_date_time(v: str) -> str | None:
    return None if parse_rfc3339(v) is not None else "is not an RFC 3339 date-time"


def _fmt_relpath(v: str) -> str | None:
    p = path_problem(v)
    return None if p is None else p


DEFAULT_FORMATS: dict[str, Callable[[str], str | None]] = {
    "date-time": _fmt_date_time,
    "tig-relpath": _fmt_relpath,
}


class Validator:
    def __init__(self, schema: dict[str, Any],
                 formats: dict[str, Callable[[str], str | None]] | None = None) -> None:
        self.root = schema
        self.formats = dict(DEFAULT_FORMATS if formats is None else formats)
        self._patterns: dict[str, re.Pattern[str]] = {}
        self.check_schema(schema, "#")

    # -- schema checking -------------------------------------------------------------------
    def check_schema(self, s: Any, where: str) -> None:
        if isinstance(s, bool):
            return
        if not isinstance(s, dict):
            raise SchemaError(f"{where}: a schema must be an object or a boolean")
        for k in s:
            if k not in SUPPORTED:
                raise SchemaError(f"{where}: unsupported keyword {k!r}")
        t = s.get("type")
        if t is not None:
            ts = t if isinstance(t, list) else [t]
            if not ts or any(x not in TYPES for x in ts):
                raise SchemaError(f"{where}: bad type {t!r}")
        if "pattern" in s:
            self._compile(s["pattern"], where)
        if "format" in s and s["format"] not in self.formats:
            raise SchemaError(f"{where}: unknown format {s['format']!r}")
        if "required" in s and not (isinstance(s["required"], list)
                                    and all(isinstance(x, str) for x in s["required"])):
            raise SchemaError(f"{where}: required must be a list of strings")
        if "enum" in s and not isinstance(s["enum"], list):
            raise SchemaError(f"{where}: enum must be a list")
        for key in ("minItems", "maxItems", "minLength", "maxLength"):
            if key in s and not (isinstance(s[key], int) and not isinstance(s[key], bool) and s[key] >= 0):
                raise SchemaError(f"{where}: {key} must be a non-negative integer")
        for key in ("minimum", "maximum"):
            if key in s and not _is_type(s[key], "number"):
                raise SchemaError(f"{where}: {key} must be a number")
        if "$ref" in s:
            self._resolve_ref(s["$ref"], where)
        for key in ("properties", "$defs"):
            if key in s:
                if not isinstance(s[key], dict):
                    raise SchemaError(f"{where}: {key} must be an object")
                for name, sub in s[key].items():
                    self.check_schema(sub, f"{where}/{key}/{_ptr_escape(name)}")
        for key in ("additionalProperties", "items", "not", "if", "then", "else"):
            if key in s:
                self.check_schema(s[key], f"{where}/{key}")
        for key in ("allOf", "anyOf"):
            if key in s:
                if not isinstance(s[key], list) or not s[key]:
                    raise SchemaError(f"{where}: {key} must be a non-empty list")
                for i, sub in enumerate(s[key]):
                    self.check_schema(sub, f"{where}/{key}/{i}")

    def _compile(self, pattern: Any, where: str) -> re.Pattern[str]:
        if not isinstance(pattern, str):
            raise SchemaError(f"{where}: pattern must be a string")
        cached = self._patterns.get(pattern)
        if cached is not None:
            return cached
        py = pattern
        if py.endswith("$") and not py.endswith("\\$"):
            py = py[:-1] + r"\Z"
        try:
            compiled = re.compile(py)
        except re.error as exc:
            raise SchemaError(f"{where}: bad pattern {pattern!r}: {exc}") from None
        self._patterns[pattern] = compiled
        return compiled

    def _resolve_ref(self, ref: Any, where: str = "#") -> Any:
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise SchemaError(f"{where}: only local '#/...' references are supported: {ref!r}")
        node: Any = self.root
        for raw in ref[2:].split("/"):
            token = raw.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or token not in node:
                raise SchemaError(f"{where}: unresolvable reference {ref!r}")
            node = node[token]
        return node

    def subschema(self, ref: str) -> Any:
        return self._resolve_ref(ref)

    # -- instance validation ---------------------------------------------------------------
    def errors(self, instance: Any, schema: Any = None, *, skip_root: frozenset[str] = frozenset()
               ) -> list[SchemaIssue]:
        s = self.root if schema is None else schema
        return list(self._iter(instance, s, "", "#", skip_root))

    def is_valid(self, instance: Any, schema: Any) -> bool:
        for _ in self._iter(instance, schema, "", "#", frozenset()):
            return False
        return True

    def _iter(self, inst: Any, s: Any, path: str, spath: str, skip: frozenset[str]
              ) -> Iterator[SchemaIssue]:
        if s is True:
            return
        if s is False:
            yield SchemaIssue(path, "false", "no value is allowed here", spath)
            return
        if "$ref" in s:
            yield from self._iter(inst, self._resolve_ref(s["$ref"]), path, s["$ref"], frozenset())
        if "type" in s:
            ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
            if not any(_is_type(inst, t) for t in ts):
                yield SchemaIssue(path, "type", f"expected {' or '.join(ts)}, got {_describe(inst)}", spath)
                return  # other keywords would only repeat the type error
        if "const" in s and not _json_equal(inst, s["const"]):
            yield SchemaIssue(path, "const", f"must be {json.dumps(s['const'], ensure_ascii=False)}", spath)
        if "enum" in s and not any(_json_equal(inst, e) for e in s["enum"]):
            yield SchemaIssue(path, "enum", "must be one of " + ", ".join(
                json.dumps(e, ensure_ascii=False) for e in s["enum"]), spath)
        if isinstance(inst, str):
            if "minLength" in s and len(inst) < s["minLength"]:
                yield SchemaIssue(path, "minLength", f"shorter than {s['minLength']} characters", spath)
            if "maxLength" in s and len(inst) > s["maxLength"]:
                yield SchemaIssue(path, "maxLength", f"longer than {s['maxLength']} characters", spath)
            if "pattern" in s and not self._compile(s["pattern"], spath).search(inst):
                yield SchemaIssue(path, "pattern", f"does not match {s['pattern']}", spath)
            if "format" in s:
                problem = self.formats[s["format"]](inst)
                if problem:
                    yield SchemaIssue(path, "format", problem, spath)
        if _is_type(inst, "number"):
            if "minimum" in s and inst < s["minimum"]:
                yield SchemaIssue(path, "minimum", f"must be >= {s['minimum']}", spath)
            if "maximum" in s and inst > s["maximum"]:
                yield SchemaIssue(path, "maximum", f"must be <= {s['maximum']}", spath)
        if isinstance(inst, list):
            if "minItems" in s and len(inst) < s["minItems"]:
                yield SchemaIssue(path, "minItems", f"needs at least {s['minItems']} item(s)", spath)
            if "maxItems" in s and len(inst) > s["maxItems"]:
                yield SchemaIssue(path, "maxItems", f"allows at most {s['maxItems']} item(s)", spath)
            if "items" in s:
                for i, item in enumerate(inst):
                    yield from self._iter(item, s["items"], f"{path}/{i}", f"{spath}/items", frozenset())
        if isinstance(inst, dict):
            for req in s.get("required", []):
                if req not in inst:
                    yield SchemaIssue(path, "required", f"missing required field {req!r}", spath)
            props = s.get("properties", {})
            for k, v in inst.items():
                kp = f"{path}/{_ptr_escape(k)}"
                if k in props:
                    yield from self._iter(v, props[k], kp, f"{spath}/properties/{_ptr_escape(k)}", frozenset())
                elif "additionalProperties" in s:
                    ap = s["additionalProperties"]
                    if ap is False:
                        yield SchemaIssue(kp, "additionalProperties", f"unknown field {k!r}", spath)
                    else:
                        yield from self._iter(v, ap, kp, f"{spath}/additionalProperties", frozenset())
        if "allOf" in s and "allOf" not in skip:
            for i, sub in enumerate(s["allOf"]):
                yield from self._iter(inst, sub, path, f"{spath}/allOf/{i}", frozenset())
        if "anyOf" in s and "anyOf" not in skip:
            if not any(self.is_valid(inst, sub) for sub in s["anyOf"]):
                yield SchemaIssue(path, "anyOf", "does not match any allowed alternative", spath)
        if "not" in s and self.is_valid(inst, s["not"]):
            yield SchemaIssue(path, "not", "matches a forbidden form", spath)
        if "if" in s and "if" not in skip:
            if self.is_valid(inst, s["if"]):
                if "then" in s:
                    yield from self._iter(inst, s["then"], path, f"{spath}/then", frozenset())
            elif "else" in s:
                yield from self._iter(inst, s["else"], path, f"{spath}/else", frozenset())


def _describe(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return type(v).__name__


RECORD_SCHEMA_RESOURCE = "evidence-record.v0.schema.json"


def load_record_schema() -> dict[str, Any]:
    text = resources.files(__package__).joinpath(RECORD_SCHEMA_RESOURCE).read_text(encoding="utf-8")
    return json.loads(text)


def record_validator() -> Validator:
    return Validator(load_record_schema())
