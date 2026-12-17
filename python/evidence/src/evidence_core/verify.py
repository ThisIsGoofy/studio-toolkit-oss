"""Record verification (spec section 3.3).

Order: validate, artifact identity, optional build check, optional in-process re-measurement.
Nothing taken from the record is ever executed: receipts are data, and a verifier name only
selects a function that was registered in code.
"""
from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass, field
from typing import Any

from . import errors as E
from .buildinfo import compare_build
from .hashing import sha256_file, snapshot_file
from .paths import MissingArtifactError, NotRegularFileError, UnsafePathError, resolve_root, resolve_under_root
from .rules import problem, validate_record
from .verifiers import Registry, VerifierError, default_registry


@dataclass
class VerifyReport:
    exit_code: int
    valid: bool
    identity_verified: bool | None = None
    build_matches: bool | None = None
    claim_verified: bool | None = None
    measured: dict[str, Any] = field(default_factory=dict)
    problems: list[dict[str, Any]] = field(default_factory=list)
    artifacts_checked: int = 0
    bytes_hashed: int = 0
    error_code: str | None = None  # set when the outcome is an error object (exit 2)
    error_message: str | None = None

    def result(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "identity_verified": self.identity_verified,
            "build_matches": self.build_matches,
            "claim_verified": self.claim_verified,
            "measured": self.measured,
            "problems": self.problems,
            "artifacts_checked": self.artifacts_checked,
            "bytes_hashed": self.bytes_hashed,
        }

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return [{"code": p["code"], "message": p["message"]} for p in self.problems
                if p.get("severity") == "warning"]

    @property
    def status(self) -> str:
        return {0: "ok", 3: "partial", 7: "failed"}.get(self.exit_code, "error")


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_finite_number(v: Any) -> bool:
    if isinstance(v, float):
        return math.isfinite(v)
    return _is_number(v) and -(2 ** 63) <= v <= 2 ** 63 - 1


def compare_metric(claimed: dict[str, Any], measured_value: Any) -> tuple[bool, str]:
    """Compare one claimed metric with a measured value. Returns (ok, explanation)."""
    cv = claimed.get("value")
    tol = claimed.get("tolerance", 0)
    if _is_number(cv):
        if not _is_number(measured_value):
            return False, f"measured {measured_value!r} is not a number"
        if isinstance(measured_value, float) and not math.isfinite(measured_value):
            return False, f"measured value {measured_value!r} is not finite"
        try:
            diff = abs(measured_value - cv)
        except OverflowError:
            return False, "difference overflows"
        if diff <= tol:
            return True, f"measured {measured_value!r}, claimed {cv!r}, |diff| {diff!r} <= tolerance {tol!r}"
        return False, f"measured {measured_value!r}, claimed {cv!r}, |diff| {diff!r} > tolerance {tol!r}"
    if type(measured_value) is type(cv) and measured_value == cv:
        return True, f"measured {measured_value!r} equals the claim"
    return False, f"measured {measured_value!r}, claimed {cv!r}"


def verify_record(doc: Any, root: str, *, check_build: bool = False, strict_build: bool = False,
                  rerun: bool = False, registry: Registry | None = None, git: str | None = None
                  ) -> VerifyReport:
    reg = registry if registry is not None else default_registry

    # 1. Validate.
    problems = validate_record(doc, registry=reg)
    if problems:
        return VerifyReport(E.EXIT_INPUT_ERROR, False, problems=problems, error_code=E.EVIDENCE_INVALID,
                            error_message=f"record is invalid: {len(problems)} problem(s)")
    rep = VerifyReport(E.EXIT_OK, True)

    if not isinstance(root, str) or root == "":
        rep.exit_code, rep.error_code = E.EXIT_INPUT_ERROR, E.ARGUMENT_INVALID
        rep.error_message = "root must be a non-empty path"
        return rep
    try:
        root_real = resolve_root(root)
    except FileNotFoundError:
        rep.exit_code, rep.error_code = E.EXIT_INPUT_ERROR, E.INPUT_NOT_FOUND
        rep.error_message = f"root not found: {root}"
        return rep
    except (NotADirectoryError, OSError, ValueError):
        rep.exit_code, rep.error_code = E.EXIT_INPUT_ERROR, E.INPUT_NOT_A_FILE
        rep.error_message = f"root is not a directory: {root}"
        return rep

    # 2. Artifact identity.
    artifacts: list[dict[str, Any]] = doc.get("artifacts", [])
    verified_paths: dict[str, str] = {}
    unsafe = tampered = False
    for i, art in enumerate(artifacts):
        where = f"/artifacts/{i}"
        rel = art["path"]
        try:
            real = resolve_under_root(root_real, rel)
        except UnsafePathError as exc:
            unsafe = True
            rep.problems.append(problem("PATH_UNSAFE", f"{rel!r}: {exc}", where))
            continue
        except MissingArtifactError:
            tampered = True
            rep.problems.append(problem(E.EVIDENCE_TAMPERED, f"{rel!r}: artifact is missing", where))
            continue
        except NotRegularFileError as exc:
            # The recorded file was replaced by a directory (or FIFO, device...): tampering.
            # It is never opened.
            tampered = True
            rep.problems.append(problem(E.EVIDENCE_TAMPERED, f"{rel!r}: {exc}", where))
            continue
        try:
            d = sha256_file(real, expected_size=art["size"])
        except ValueError:  # replaced between the check and the open
            tampered = True
            rep.problems.append(problem(E.EVIDENCE_TAMPERED, f"{rel!r}: not a regular file", where))
            continue
        except OSError as exc:
            tampered = True
            rep.problems.append(problem(E.EVIDENCE_TAMPERED, f"{rel!r}: cannot read artifact: {exc.strerror or exc}", where))
            continue
        rep.artifacts_checked += 1
        if d.sha256 is None or d.size != art["size"]:
            tampered = True
            rep.problems.append(problem(E.EVIDENCE_TAMPERED,
                                        f"{rel!r}: size {d.size} differs from recorded {art['size']}", where))
            continue
        rep.bytes_hashed += d.size
        if d.sha256 != art["sha256"]:
            tampered = True
            rep.problems.append(problem(E.EVIDENCE_TAMPERED,
                                        f"{rel!r}: SHA-256 {d.sha256} differs from recorded {art['sha256']}", where))
            continue
        verified_paths[rel] = real

    if unsafe:
        rep.exit_code, rep.error_code = E.EXIT_INPUT_ERROR, E.EVIDENCE_INVALID
        rep.error_message = "an artifact path is unsafe"
        rep.identity_verified = False
        return rep
    rep.identity_verified = (not tampered) if artifacts else None
    if not artifacts:
        rep.problems.append(problem("NO_ARTIFACTS", "the record lists no artifacts: identity not checked",
                                    severity="warning"))

    # 3. Build identity.
    build_failed = False
    build_unconfirmed = False
    if check_build:
        matches, issues, _current = compare_build(doc["build"], root_real, git)
        rep.build_matches = matches
        for iss in issues:
            is_error = strict_build and iss["code"] in ("BUILD_MISMATCH", "BUILD_UNAVAILABLE")
            build_failed = build_failed or is_error
            build_unconfirmed = build_unconfirmed or iss["code"] in ("BUILD_MISMATCH", "BUILD_UNAVAILABLE")
            rep.problems.append(problem(iss["code"], iss["message"], "/build",
                                        severity="error" if is_error else "warning"))

    # 4. Re-measurement.
    claim_failed = False
    claim = doc["claim"]
    ver = claim.get("verifier")
    if tampered:
        rep.problems.append(problem("RERUN_SKIPPED", "claim not re-measured: artifacts failed identity",
                                    severity="warning"))
    elif ver is None:
        rep.problems.append(problem("NO_VERIFIER", "the claim names no verifier: only identity can be checked",
                                    severity="warning"))
    elif not rerun:
        rep.problems.append(problem("RERUN_NOT_REQUESTED",
                                    f"verifier {ver['name']!r} not run (pass --rerun)", severity="warning"))
    else:
        claim_failed = _rerun(rep, doc, ver, reg, verified_paths)

    # 5. Tolerances so wide that the comparison says little.
    loose_tolerance = _check_tolerances(rep, claim)

    if tampered or claim_failed or build_failed:
        rep.exit_code = E.EXIT_VERIFICATION_FAILED
    elif rep.claim_verified is True and not build_unconfirmed and not loose_tolerance:
        rep.exit_code = E.EXIT_OK
    else:
        # Requested build check could not confirm the build, a tolerance is larger than the
        # claimed value, or the claim was not independently verified: partial.
        rep.exit_code = E.EXIT_PARTIAL
    return rep


def _check_tolerances(rep: VerifyReport, claim: dict[str, Any]) -> bool:
    """Warn TOLERANCE_LARGE when a tolerance exceeds |claimed value| (any tolerance > 0 on a zero
    claim counts). Such a claim can still verify, but the run is only partial (exit 3)."""
    loose = False
    for i, m in enumerate(claim.get("metrics", [])):
        tol, val = m.get("tolerance"), m.get("value")
        if _is_number(tol) and _is_number(val) and tol > abs(val):
            loose = True
            rep.problems.append(problem("TOLERANCE_LARGE",
                                        f"metric {m['name']!r}: tolerance {tol!r} is larger than the claimed "
                                        f"value's magnitude {abs(val)!r}, so the comparison proves little",
                                        f"/claim/metrics/{i}/tolerance", severity="warning"))
    return loose


def _rerun(rep: VerifyReport, doc: dict[str, Any], ver: dict[str, Any], reg: Registry,
           verified_paths: dict[str, str]) -> bool:
    """Run a registered verifier in-process. Returns True when the claim failed."""
    name = ver["name"]
    v = reg.get(name)
    if v is None:
        rep.problems.append(problem(E.EVIDENCE_UNVERIFIABLE,
                                    f"verifier {name!r} is not registered: the claim stays unverified",
                                    "/claim/verifier/name", severity="warning"))
        return False
    params = ver["params"]
    issues = v.validator.errors(params)
    if issues:  # validate_record already refuses these; kept as a second guard
        rep.problems.append(problem(E.EVIDENCE_UNVERIFIABLE, f"verifier {name!r} params invalid: {issues[0].message}",
                                    "/claim/verifier/params", severity="warning"))
        return False

    # The verifier never reads the live artifact: the first time it asks for one, the artifact is copied into a
    # private snapshot directory and hashed AS it is copied. The snapshot is handed out only if those copied
    # bytes match the record, so a claim can only verify against the bytes whose identity was verified, even
    # if the live file changes during or after the identity check (TOCTOU).
    recorded = {a["path"]: a for a in doc.get("artifacts", [])}
    snapshots: dict[str, str] = {}
    changed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="tig-evidence-", ignore_cleanup_errors=True) as snap_dir:
        def resolve_artifact(rel: str) -> str:
            if not isinstance(rel, str) or rel not in verified_paths:
                raise VerifierError(f"artifact {rel!r} is not a declared, identity-verified artifact of this record")
            if rel in snapshots:
                return snapshots[rel]
            if rel in changed:
                raise VerifierError(f"artifact {rel!r} changed after its identity was verified")
            dst = os.path.join(snap_dir, str(len(snapshots) + len(changed)), *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            art = recorded[rel]
            try:
                d = snapshot_file(verified_paths[rel], dst, expected_size=art["size"])
            except ValueError:  # replaced by a non-regular file since the identity check
                changed.append(rel)
                raise VerifierError(f"artifact {rel!r} changed after its identity was verified") from None
            except OSError as exc:  # unreadable, or the snapshot could not be written (disk full): unverifiable
                raise VerifierError(f"artifact {rel!r} could not be snapshotted for re-measurement: "
                                    f"{exc.strerror or exc}") from None
            if d.sha256 != art["sha256"] or d.size != art["size"]:
                changed.append(rel)
                raise VerifierError(f"artifact {rel!r} changed after its identity was verified")
            snapshots[rel] = dst
            return dst

        try:
            measured = v.fn(params, resolve_artifact)
        except VerifierError as exc:
            measured = exc
        except Exception as exc:  # a verifier bug must never look like a pass
            measured = exc
        # The snapshot itself must still be the verified bytes after the verifier ran.
        for rel, dst in snapshots.items():
            try:
                d = sha256_file(dst, expected_size=recorded[rel]["size"])
                same = d.sha256 == recorded[rel]["sha256"]
            except (OSError, ValueError):
                same = False
            if not same:
                changed.append(rel)
    if changed:
        rep.identity_verified = False
        rep.claim_verified = None
        for rel in dict.fromkeys(changed):
            rep.problems.append(problem(E.EVIDENCE_TAMPERED,
                                        f"{rel!r}: artifact changed after its identity was verified; the claim "
                                        "was not measured against the hashed bytes", "/claim/verifier"))
        return True
    if isinstance(measured, VerifierError):
        exc = measured
        rep.problems.append(problem(E.EVIDENCE_UNVERIFIABLE, f"verifier {name!r} could not measure: {exc}",
                                    "/claim/verifier", severity="warning"))
        return False
    if isinstance(measured, Exception):
        exc = measured
        rep.problems.append(problem(E.EVIDENCE_UNVERIFIABLE,
                                    f"verifier {name!r} raised {type(exc).__name__}: {exc}",
                                    "/claim/verifier", severity="warning"))
        return False
    if not isinstance(measured, dict) or not all(
            isinstance(k, str) and (isinstance(val, (str, bool)) or _is_finite_number(val))
            for k, val in measured.items()):
        rep.problems.append(problem(E.EVIDENCE_UNVERIFIABLE,
                                    f"verifier {name!r} returned something other than "
                                    "{name: finite number|string|bool}",
                                    "/claim/verifier", severity="warning"))
        return False
    rep.measured = dict(measured)

    if v.independence == "identity":
        rel = params.get("artifact")
        recorded = next((a for a in doc.get("artifacts", []) if a["path"] == rel), None)
        if recorded is not None and measured.get("sha256") != recorded["sha256"]:
            rep.identity_verified = False
            rep.problems.append(problem(E.EVIDENCE_TAMPERED, f"{rel!r}: re-hash differs from the record",
                                        "/claim/verifier"))
            return True
        rep.problems.append(problem("IDENTITY_ONLY",
                                    f"verifier {name!r} proves artifact identity, not the claim", severity="warning"))
        return False

    failed = False
    missing = False
    metrics = doc["claim"].get("metrics", [])
    for i, m in enumerate(metrics):
        if m["name"] not in measured:
            missing = True
            rep.problems.append(problem("METRIC_NOT_MEASURED",
                                        f"metric {m['name']!r} was not measured by {name!r}",
                                        f"/claim/metrics/{i}", severity="warning"))
            continue
        ok, why = compare_metric(m, measured[m["name"]])
        if not ok:
            failed = True
            rep.problems.append(problem(E.CLAIM_FAILED, f"metric {m['name']!r}: {why}", f"/claim/metrics/{i}"))
    if failed:
        rep.claim_verified = False
        return True
    if not metrics:
        rep.problems.append(problem("NO_METRICS", "the claim states no metrics to compare", "/claim",
                                    severity="warning"))
        return False
    if missing:
        return False
    if v.independence == "low":
        rep.problems.append(problem("INDEPENDENCE_LOW",
                                    f"verifier {name!r} reads a value the claimant produced: it matches, "
                                    "but that is not an independent measurement", severity="warning"))
        return False
    rep.claim_verified = True
    return False
