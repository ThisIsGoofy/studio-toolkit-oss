"""evidence_core: evidence records, tamper checks, build identity and independent re-measurement.

Public API (v0, provisional): canonical_bytes, compute_record_id, validate_record, verify_record,
build_record, hash_artifacts, run_receipt, and the `verifiers` module (register, unregister, get,
Registry, VerifierError). Standard library only.
"""
from __future__ import annotations

__version__ = "0.0.0"

from .canonical import canonical_bytes, compute_record_id, with_record_id  # noqa: E402
from .rules import validate_record  # noqa: E402
from . import verifiers  # noqa: E402
from .verify import VerifyReport, verify_record  # noqa: E402
from .newrecord import build_record, hash_artifacts  # noqa: E402
from .receipt import run_receipt  # noqa: E402

__all__ = [
    "__version__", "canonical_bytes", "compute_record_id", "with_record_id", "validate_record",
    "verifiers", "VerifyReport", "verify_record", "build_record", "hash_artifacts", "run_receipt",
]
