"""Motion specs: named UI motion tokens (``*.motion.json``), compiled to Luau
data and checked against TweenTrace recordings.

Public API:
    validate_document(doc) -> Report          (spec.py)
    loads_strict(text) -> parsed JSON          (jsonload.py)
    render(spec, source_sha256) -> str         (compile.py, MotionTokens.luau text)
    conform(motion, dump, ease, ...) -> dict   (conform.py)
    diff_specs(a, b) -> dict                   (diff.py)
CLI: ``tig-motion`` (cli.py), also ``python -m motion_specs``.
"""
from __future__ import annotations

__version__ = "0.0.0"
