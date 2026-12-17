# tig-evidence (`evidence_core`), v0, private pre-release

Evidence records state a claim about a build and point at the evidence for it. This package
validates records, detects tampering with their artifacts, checks build identity against git, and
**independently re-measures** claims with verifiers registered in code. Standard library only.
All names are provisional.

Spec: `specs/evidence.md`. Contracts: `docs/contracts/CONTRACTS.md`. Threat model and what a
record proves: `docs/evidence.md`. Schema: `schemas/evidence-record.v0.schema.json`.

## What it measures, and what it does not

| It checks | It does not |
|---|---|
| The record's shape (schema), rules R1-R6, and that `record_id` is the canonical hash | Prove who wrote the record (no signatures yet) |
| Every artifact exists under `--root`, inside it, with the recorded size and SHA-256 | Prove a claim from a hash: a hash proves identity only |
| `build.commit` / `build.tree` against git at `--root` (`--check-build`) | Execute anything taken from a record (receipts' `argv` are data) |
| The claim, by re-measuring it in-process with a **registered** verifier (`--rerun`) | Trust a claimant's own report as independent (`json.metric` is "low independence") |

## Install

Python >= 3.10, no third-party runtime dependencies. From this folder: `python -m pip install -e .`
(gives the `tig-evidence` command), or run without installing: `PYTHONPATH=src python -m evidence_core`,
or from the repository root: `python tig.py evidence ...` (no PYTHONPATH either).
git is optional; it is found through `--git`, then `TIG_GIT`, then `PATH`.

## CLI

```
tig-evidence new --claim TEXT --root DIR --artifact REL [--artifact REL ...] --out FILE [options]
tig-evidence validate FILE
tig-evidence verify FILE --root DIR [--check-build | --strict-build] [--rerun]
tig-evidence run-receipt --out FILE [--kind tool-run|test-run] [--result-file F] -- <your command...>
```

Add `--json` to any command for exactly one JSON object on stdout: a `tig.evidence-result/v0`
envelope (`schema, tool, tool_version, command, status, input, params, warnings, result`), or a
`tig.error/v0` object on exit codes 1, 2, 4 and 6. `--help` works on every command.

`new` options: `--kind`, `--status`, `--label` (evidence_label), `--device-class`, `--os`, `--model`,
`--metric NAME VALUE UNIT` (repeatable), `--tolerance NAME=TOL`, `--verifier NAME`,
`--verifier-params JSON`, `--approver`, `--approver-role`, `--approved-at`, `--live-build-id`,
`--live-source`, `--live-window-start`, `--live-window-end`, `--supersedes`, `--superseded-by`,
`--outdated-reason`, `--notes`, `--artifact-role REL=ROLE`, `--receipt FILE`, `--created-at`,
`--no-git`, `--overwrite`. `new` refuses to write a record that would not validate, and never
overwrites without `--overwrite`.

### `verify` result and exit codes

`result = {valid, identity_verified, build_matches, claim_verified, measured, problems,
artifacts_checked, bytes_hashed}`. Each problem is `{code, message, severity, path?}`; warnings
are also listed in the envelope's `warnings`. `claim_verified` is `null` whenever no independent
re-measurement happened.

| Exit | `status` | Meaning |
|---|---|---|
| 0 | `ok` | Everything passed, **including** an independent re-measurement of the claim |
| 2 | (error object) | Invalid record (every violation is listed in `details.problems`) or an unsafe path |
| 3 | `partial` | Identity OK, but the claim was not verified (no verifier, `--rerun` not given, unknown verifier, identity-only or low-independence verifier, verifier could not measure), or it verified but `--check-build` could not confirm the build (`BUILD_MISMATCH`, `BUILD_UNAVAILABLE`) or a tolerance is larger than the claimed value (`TOLERANCE_LARGE`) |
| 6 | (error object) | The record file is over `--max-record-bytes` (default 16 MiB) |
| 7 | `failed` | An artifact is missing, changed or replaced by a directory/FIFO/device, the re-measured claim failed, or `--strict-build` found a mismatch |

Problem codes: `SCHEMA`, `R1`-`R6`, `UNKNOWN_FIELD`, `PATH_UNSAFE`, `DUPLICATE_ARTIFACT_PATH`,
`TIME_ORDER`, `APPROVER_REQUIRED`, `OUTDATED_FIELDS_REQUIRED`, `BUILD_INCONSISTENT`,
`VERIFIER_PARAMS_INVALID`, `NOT_CANONICAL`, JSON-level `JSON_SYNTAX`, `JSON_TOO_DEEP`,
`DUPLICATE_KEY`, `NUMBER_OUT_OF_RANGE`, `NOT_UTF8`; and from verify `EVIDENCE_TAMPERED`,
`CLAIM_FAILED`, `EVIDENCE_UNVERIFIABLE`, `BUILD_MISMATCH`, `BUILD_UNAVAILABLE`, `TOLERANCE_LARGE`,
`NO_VERIFIER`, `RERUN_NOT_REQUESTED`, `RERUN_SKIPPED`, `IDENTITY_ONLY`, `INDEPENDENCE_LOW`,
`METRIC_NOT_MEASURED`, `NO_METRICS`, `NO_ARTIFACTS`.

## Library

```python
from evidence_core import verifiers, verify_record, validate_record, compute_record_id

def count_bytes(params, resolve_artifact):
    with open(resolve_artifact(params["artifact"]), "rb") as fh:
        return {"bytes": len(fh.read())}

verifiers.register("my.byte_count",
                   {"type": "object", "required": ["artifact"], "additionalProperties": False,
                    "properties": {"artifact": {"type": "string", "format": "tig-relpath"}}},
                   count_bytes)                       # independence="independent" by default
report = verify_record(record_dict, "path/to/root", rerun=True)
report.exit_code, report.result()
```

`resolve_artifact` only returns paths that the record declares and that already passed the
identity check. Built-in verifiers: `file.sha256` (identity only), `json.metric` (low
independence: a match leaves `claim_verified` null with `INDEPENDENCE_LOW`; a contradiction fails).
A verifier that raises, returns non-finite numbers or the wrong shape is reported as
`EVIDENCE_UNVERIFIABLE` (exit 3), never as a pass.

## Limits and accuracy

- Records: at most 16 MiB (configurable), nesting depth 64, integers in the signed 64-bit range,
  no NaN/Infinity, no duplicate keys.
- Artifact paths: relative POSIX only; no `..`, `.`, empty segments, backslashes, `:`, control
  characters, Windows device names, segments ending in `.` or space, or `~` followed by a digit
  (Windows 8.3 short-name form); duplicates are compared after NFC normalisation and case folding,
  so a record names the same files on case-sensitive and case-insensitive file systems.
- `--check-build` runs only `git rev-parse` (no filters or hooks from the checked repository) and
  compares commit and tree; it does not report whether the worktree is dirty. `new` does run
  `git status` for `dirty`: use `--no-git` in a repository you do not trust.
- Git object ids are 40-hex (SHA-1 repositories). SHA-256 repositories are not supported in v0.
- Performance (VERIFIED, 2026-12-16, Windows 11 x64, Python 3.12.16, warm file cache, command
  `python tests/perf/measure_verify.py` from this folder): `verify` of a record with 1,000 1-KiB
  artifacts plus one 200 MiB artifact took 0.84-0.86 s in-process (about 1.0 s for the whole
  process); peak working set 41 MB against 25.6 MB for an idle interpreter; Python-heap peak
  (tracemalloc) 22.8 MB. Memory does not grow with artifact size (hashing streams 1 MiB blocks;
  `tests/test_perf.py`). Cold-cache disk speed was not measured.

## Tests

`python -m pytest -q` from this folder. Fixtures are generated in temporary directories by the
tests themselves. `tests/test_acceptance.py` holds the spec's required tests by name;
`tests/test_adversarial.py` the extra adversarial cases; `tests/test_perf.py` (marked `slow`) the
memory bound. Tests that need git skip when it is missing.
