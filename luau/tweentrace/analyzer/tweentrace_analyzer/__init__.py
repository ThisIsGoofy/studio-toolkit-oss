"""TweenTrace analyzer: parse TTRACE dumps, report timing, value and overhead numbers.

Public API (imported lazily, so ``--help`` needs no numpy):
    read_runs(path) -> dict[run_id, dump]
    decode_lines(lines) -> dict[run_id, json_text]
    analyze_dumps(dumps, criteria, device_class=None) -> dict
    load_criteria(path=None) -> dict
    ease(alpha, style, direction) -> float      (cross-check easing)
"""
from __future__ import annotations

__version__ = "0.0.0"

_EXPORTS = {
    "TransportError": "transport",
    "decode_lines": "transport",
    "read_runs": "transport",
    "split_lines": "transport",
    "AnalysisError": "analyze",
    "analyze_dumps": "analyze",
    "load_criteria": "analyze",
    "ease": "easing",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    if name in _EXPORTS:
        import importlib

        return getattr(importlib.import_module(f".{_EXPORTS[name]}", __name__), name)
    raise AttributeError(name)
