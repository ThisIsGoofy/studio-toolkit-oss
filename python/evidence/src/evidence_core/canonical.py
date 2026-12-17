"""Canonical JSON and record ids.

Canonical JSON (spec section 2): sorted keys, (",", ":") separators, UTF-8, ensure_ascii=False,
floats written as Python repr (what the json module does). NaN and infinities are refused.
This is NOT RFC 8785 (JCS): keys are sorted by code point, not by UTF-16 code unit, and floats
use Python repr rather than the ECMAScript number format.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping


class CanonicalError(ValueError):
    """The object cannot be written as canonical JSON (NaN, lone surrogate, unsupported type)."""


def canonical_bytes(obj: Any) -> bytes:
    try:
        text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise CanonicalError(f"not canonicalizable: {exc}") from None
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CanonicalError(f"not valid Unicode (lone surrogate?): {exc.reason}") from None


def compute_record_id(record: Mapping[str, Any]) -> str:
    """Lowercase hex SHA-256 of the canonical JSON of `record` without its `record_id`."""
    body = {k: v for k, v in record.items() if k != "record_id"}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def with_record_id(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of `record` with a freshly computed `record_id`."""
    out = {k: v for k, v in record.items() if k != "record_id"}
    out["record_id"] = compute_record_id(out)
    return out
