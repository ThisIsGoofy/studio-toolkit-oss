"""Building new records (spec section 3.1)."""
from __future__ import annotations

import os
import tempfile
from typing import Any, Iterable, Mapping

from . import errors as E
from .buildinfo import GitUnavailable, capture_build
from .canonical import with_record_id
from .hashing import sha256_file
from .paths import MissingArtifactError, NotRegularFileError, UnsafePathError, resolve_root, resolve_under_root
from .rules import RECORD_SCHEMA_NAME
from .timeutil import utc_now


def hash_artifacts(root: str, rel_paths: Iterable[str], roles: Mapping[str, str] | None = None
                   ) -> list[dict[str, Any]]:
    """Describe each artifact (path, sha256, size, role) under `root`."""
    if not isinstance(root, str) or root == "":
        raise E.EvidenceError(E.ARGUMENT_INVALID, "root must be a non-empty path")
    try:
        root_real = resolve_root(root)
    except FileNotFoundError:
        raise E.EvidenceError(E.INPUT_NOT_FOUND, f"root not found: {root}") from None
    except (NotADirectoryError, OSError, ValueError):
        raise E.EvidenceError(E.INPUT_NOT_A_FILE, f"root is not a directory: {root}") from None
    roles = roles or {}
    out = []
    for rel in rel_paths:
        try:
            real = resolve_under_root(root_real, rel)
        except UnsafePathError as exc:
            # an --artifact argument is an INPUT: ARGUMENT_INVALID (DX fix; was OUTPUT_UNSAFE). validate/verify
            # still report unsafe paths inside a record as EVIDENCE_INVALID (CONTRACTS §5)
            raise E.EvidenceError(E.ARGUMENT_INVALID, f"unsafe artifact path {rel!r}: {exc}",
                                  {"path": rel, "reason": "unsafe_path"}) from None
        except MissingArtifactError:
            raise E.EvidenceError(E.INPUT_NOT_FOUND, f"artifact not found under root: {rel}", {"path": rel}) from None
        except NotRegularFileError:
            raise E.EvidenceError(E.INPUT_NOT_A_FILE, f"artifact is not a regular file: {rel}", {"path": rel}) from None
        try:
            d = sha256_file(real)
        except (OSError, ValueError) as exc:
            raise E.EvidenceError(E.INPUT_UNREADABLE, f"cannot read artifact {rel!r}: {exc}") from None
        art: dict[str, Any] = {"path": rel, "sha256": d.sha256, "size": d.size}
        # media_type is not guessed: mimetypes reads OS registries, so the same file would give
        # different records on different machines.
        if rel in roles:
            art["role"] = roles[rel]
        out.append(art)
    return out


def build_record(*, statement: str, kind: str, status: str = "experimental",
                 evidence_label: str = "NOT_TESTED", device: Mapping[str, Any] | None = None,
                 build: Mapping[str, Any] | None = None, artifacts: list[dict[str, Any]] | None = None,
                 receipts: list[dict[str, Any]] | None = None, metrics: list[dict[str, Any]] | None = None,
                 verifier: Mapping[str, Any] | None = None, created_at: str | None = None,
                 extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Assemble a record and compute its record_id. It is not validated here."""
    claim: dict[str, Any] = {"statement": statement, "kind": kind}
    if metrics:
        claim["metrics"] = list(metrics)
    if verifier is not None:
        claim["verifier"] = dict(verifier)
    rec: dict[str, Any] = {
        "schema": RECORD_SCHEMA_NAME,
        "created_at": created_at or utc_now(),
        "claim": claim,
        "status": status,
        "evidence_label": evidence_label,
        "device": dict(device or {"class": "none"}),
        "build": dict(build or {"vcs": "none"}),
    }
    if artifacts:
        rec["artifacts"] = artifacts
    if receipts:
        rec["receipts"] = receipts
    for k, v in (extra or {}).items():
        rec[k] = v
    return with_record_id(rec)


def capture_build_or_error(root: str, git: str | None) -> dict[str, Any]:
    try:
        return capture_build(root, git)
    except GitUnavailable as exc:
        raise E.EvidenceError(E.DEPENDENCY_MISSING, f"cannot read build identity: {exc}") from None


def write_json_file(path: str, text: str, overwrite: bool) -> None:
    """Write text to `path`; never replaces an existing file unless `overwrite`."""
    if os.path.isdir(path):
        raise E.EvidenceError(E.OUTPUT_UNSAFE, f"output is a directory: {path}")
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    data = text.encode("utf-8")
    if not overwrite:
        try:
            with open(path, "xb") as fh:
                fh.write(data)
        except FileExistsError:
            raise E.EvidenceError(E.OUTPUT_EXISTS, f"output exists (use --overwrite): {path}") from None
        return
    if os.path.lexists(path) and not os.path.isfile(path):
        raise E.EvidenceError(E.OUTPUT_UNSAFE, f"output exists and is not a regular file: {path}")
    fd, tmp = tempfile.mkstemp(prefix=".tig-evidence-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
