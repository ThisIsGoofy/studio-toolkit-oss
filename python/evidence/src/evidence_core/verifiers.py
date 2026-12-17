"""Verifier registry (spec section 3.4).

Only verifiers registered here, from code, can run. A record names a verifier; it never supplies
code, a module path or a command. Parameters are validated against the verifier's declared
schema before it runs.

Independence levels:
- "independent": re-measures the claim from artifact bytes; can set claim_verified true/false.
- "low": reads a value the claimant wrote (e.g. json.metric); a match leaves claim_verified null
  with an INDEPENDENCE_LOW warning; a contradiction still fails the claim.
- "identity": proves artifact identity only (file.sha256); never sets claim_verified.

The module-level `register`, `unregister` and `get` act on one default registry, as the spec's
API (`evidence_core.verifiers.register`) requires. Library callers can build their own
`Registry` and pass it to `verify_record` to avoid shared state.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .jsonload import JSONLoadError, decode_strict
from .schema import Validator

INDEPENDENCE_LEVELS = ("independent", "low", "identity")
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}\Z")

ResolveArtifact = Callable[[str], str]
VerifierFn = Callable[[Mapping[str, Any], ResolveArtifact], Mapping[str, Any]]


class VerifierError(Exception):
    """A verifier could not measure (bad input, unreadable artifact). Never counts as a pass."""


@dataclass(frozen=True)
class Verifier:
    name: str
    param_schema: dict[str, Any]
    fn: VerifierFn
    independence: str
    validator: Validator


class Registry:
    def __init__(self) -> None:
        self._items: dict[str, Verifier] = {}

    def register(self, name: str, param_schema: dict[str, Any], fn: VerifierFn, *,
                 independence: str = "independent", replace: bool = False) -> Verifier:
        if not isinstance(name, str) or not _NAME.match(name):
            raise ValueError(f"bad verifier name: {name!r}")
        if independence not in INDEPENDENCE_LEVELS:
            raise ValueError(f"independence must be one of {INDEPENDENCE_LEVELS}")
        if not callable(fn):
            raise TypeError("fn must be callable")
        if not isinstance(param_schema, dict) or param_schema.get("type") != "object":
            raise ValueError("param_schema must be an object schema with type 'object'")
        if name in self._items and not replace:
            raise ValueError(f"verifier already registered: {name}")
        v = Verifier(name, param_schema, fn, independence, Validator(param_schema))
        self._items[name] = v
        return v

    def unregister(self, name: str) -> None:
        self._items.pop(name, None)

    def get(self, name: str) -> Verifier | None:
        return self._items.get(name)

    def names(self) -> list[str]:
        return sorted(self._items)


# -- built-in verifiers ------------------------------------------------------------------------

_ARTIFACT_PARAM = {"type": "string", "format": "tig-relpath"}
JSON_METRIC_MAX_BYTES = 64 * 1024 * 1024


def _file_sha256(params: Mapping[str, Any], resolve: ResolveArtifact) -> dict[str, Any]:
    from .hashing import sha256_file
    path = resolve(params["artifact"])
    try:
        d = sha256_file(path)
    except (OSError, ValueError) as exc:
        raise VerifierError(f"cannot read artifact: {exc}") from None
    return {"sha256": d.sha256, "size": d.size}


FILE_SHA256_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["artifact"],
    "properties": {"artifact": _ARTIFACT_PARAM},
}


def parse_json_pointer(pointer: str) -> list[str]:
    """RFC 6901 tokens. Raises VerifierError on malformed pointers."""
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise VerifierError("JSON pointer must be empty or start with '/'")
    tokens = []
    for raw in pointer[1:].split("/"):
        if re.search(r"~(?![01])", raw):
            raise VerifierError(f"bad escape in JSON pointer token {raw!r}")
        tokens.append(raw.replace("~1", "/").replace("~0", "~"))
    return tokens


def resolve_json_pointer(doc: Any, pointer: str) -> Any:
    node = doc
    for tok in parse_json_pointer(pointer):
        if isinstance(node, dict):
            if tok not in node:
                raise VerifierError(f"JSON pointer {pointer!r}: no key {tok!r}")
            node = node[tok]
        elif isinstance(node, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", tok) or int(tok) >= len(node):
                raise VerifierError(f"JSON pointer {pointer!r}: bad array index {tok!r}")
            node = node[int(tok)]
        else:
            raise VerifierError(f"JSON pointer {pointer!r}: cannot descend into a scalar")
    return node


def _json_metric(params: Mapping[str, Any], resolve: ResolveArtifact) -> dict[str, Any]:
    path = resolve(params["artifact"])
    try:
        with open(path, "rb") as fh:
            data = fh.read(JSON_METRIC_MAX_BYTES + 1)
    except OSError as exc:
        raise VerifierError(f"cannot read artifact: {exc}") from None
    if len(data) > JSON_METRIC_MAX_BYTES:
        raise VerifierError(f"artifact larger than {JSON_METRIC_MAX_BYTES} bytes")
    try:
        doc = decode_strict(data)
    except JSONLoadError as exc:
        raise VerifierError(f"artifact is not acceptable JSON: {exc.message}") from None
    value = resolve_json_pointer(doc, params["pointer"])
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VerifierError(f"value at {params['pointer']!r} is not a number")
    return {params["metric"]: value}


JSON_METRIC_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["artifact", "pointer", "metric"],
    "properties": {
        "artifact": _ARTIFACT_PARAM,
        "pointer": {"type": "string", "maxLength": 4096},
        "metric": {"type": "string", "minLength": 1},
    },
}


def register_builtins(registry: Registry) -> None:
    registry.register("file.sha256", FILE_SHA256_SCHEMA, _file_sha256, independence="identity",
                      replace=True)
    registry.register("json.metric", JSON_METRIC_SCHEMA, _json_metric, independence="low",
                      replace=True)


default_registry = Registry()
register_builtins(default_registry)


def register(name: str, param_schema: dict[str, Any], fn: VerifierFn, *,
             independence: str = "independent", replace: bool = False) -> Verifier:
    """Register a verifier in the default registry (`fn(params, resolve_artifact) -> metrics`)."""
    return default_registry.register(name, param_schema, fn, independence=independence,
                                     replace=replace)


def unregister(name: str) -> None:
    default_registry.unregister(name)


def get(name: str) -> Verifier | None:
    return default_registry.get(name)
