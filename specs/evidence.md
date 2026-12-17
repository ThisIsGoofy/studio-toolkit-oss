# Spec: evidence foundation (Stream C), v0

**Audience:** the implementer of `python/evidence/` (import name `evidence_core`, CLI `tig-evidence`; both provisional) and `schemas/evidence-record.v0.schema.json`.

**Read first:** `docs/contracts/CONTRACTS.md` (frozen; this package follows its exit codes, JSON envelope style, UTF-8 and path-safety rules; use `tig.evidence-result/v0` as its result schema name).

**Dependencies:** standard library only. JSON Schema validation is implemented by hand for the subset we use; do **not** add `jsonschema`.

## 1. Purpose
A **record** states a claim about a build and points at the evidence for it. The tool must:
- validate records;
- detect tampering with artifacts;
- check build identity;
- **independently re-measure** claims that can be measured.

Ground rules:
- **A hash proves the identity of an artifact, not the truth of a claim.** Hash-only verification therefore reports `identity_verified`, never `claim_verified`.
- **Never execute commands taken from a record.** Records may *describe* how they were produced, as data. Verification only runs **registered verifiers** from the tool's own code, with parameters validated against each verifier's declared schema.

## 2. Record format (`tig.evidence-record/v0`)

Fields marked (R) are required.

| Field | Type / rule |
|---|---|
| `schema` (R) | `"tig.evidence-record/v0"` |
| `record_id` (R) | lowercase hex SHA-256 of the canonical JSON of the record **with `record_id` removed**. Canonical JSON: sorted keys, `(",", ":")` separators, UTF-8, `ensure_ascii=False`, floats as Python `repr` |
| `created_at` (R) | RFC 3339 UTC timestamp |
| `claim` (R) | `{statement: str, kind: "measurement"\|"test-run"\|"observation"\|"decision", metrics?: [{name, value, unit, tolerance?}], verifier?: {name: str, params: object}}` |
| `status` (R) | `experimental` \| `verified` \| `production` \| `outdated` |
| `evidence_label` (R) | `PLAYED` \| `SIMULATED` \| `FORCED` \| `DEV_UNLOCK` \| `EMULATOR` \| `NOT_TESTED` |
| `device` (R) | `{class: "desktop"\|"emulator"\|"physical"\|"ci"\|"none", os?: str, model?: str, notes?: str}` |
| `build` (R) | `{vcs: "git"\|"none", commit?: 40-hex, dirty?: bool, tree?: 40-hex, describe?: str}` |
| `artifacts` | `[{path: relative POSIX path, sha256: 64-hex, size: int, media_type?: str, role?: str}]`. Paths follow CONTRACTS §5 (no absolute paths, no `..`, no drive letters, no NUL, no backslashes) |
| `receipts` | `[{kind: "test-run"\|"tool-run", tool: str, tool_version?: str, argv: [str] (DATA ONLY, never executed), exit_code: int, started: RFC 3339, ended: RFC 3339, stdout_sha256?: 64-hex, result_sha256?: 64-hex, summary?: object}]` |
| `approver` | `{name: str, role?: str, at: RFC 3339}`. **Required** when `claim.kind == "decision"` |
| `live` | `{build_id: str, window_start, window_end, source: str}`. **Required** when `status == "production"` |
| `supersedes` / `superseded_by` | `record_id` strings. `superseded_by` and `outdated_reason` are **required** when `status == "outdated"` |
| `outdated_reason` | str |
| `notes` | str |

**Consistency rules:**

| Rule | When it applies | Requirement |
|---|---|---|
| R1 | `status == "production"` | Requires `live` and `evidence_label ∈ {PLAYED}`, and `device.class ∈ {physical, desktop}`. Never `EMULATOR`, `SIMULATED` or `NOT_TESTED` |
| R2 | `status == "verified"` | Requires at least one artifact or receipt |
| R3 | `evidence_label == "EMULATOR"` | Requires `device.class == "emulator"` (and vice versa) |
| R4 | `evidence_label == "NOT_TESTED"` | Forbids `status ∈ {verified, production}` |
| R5 | — | `record_id` must match the canonical hash. A mismatch means **record tampering** |
| R6 | — | Unknown top-level fields are errors (strict); `notes` is free text |

## 3. Operations (library + CLI)

### 3.1 `tig-evidence new --claim ... [options] --root DIR --artifact REL ... --out FILE`
- Builds a record and hashes the artifacts under `--root`.
- Captures build identity from `git` in `--root` if present: commit, `dirty` (`git status --porcelain` non-empty), tree. Otherwise `vcs: none`.
- Computes `record_id`.
- Refuses to overwrite an existing file (exit 2 `OUTPUT_EXISTS`) without `--overwrite`.

### 3.2 `tig-evidence validate FILE`
- Runs the schema and rules R1–R6.
- Exit 0 when valid. Exit 2 with `EVIDENCE_INVALID` and a list of every violation (not just the first).

### 3.3 `tig-evidence verify FILE --root DIR [--check-build] [--rerun]`
Runs these checks in order:
1. Validate.
2. **Artifact identity:** every artifact exists under `--root` (path-safety enforced, symlinks resolving outside the root rejected), has the same size and the same SHA-256. Any mismatch → `EVIDENCE_TAMPERED`.
3. `--check-build`: compare `build.commit` and `tree` with the repository at `--root`. A mismatch gives a `BUILD_MISMATCH` warning, or an error with `--strict-build`.
4. `--rerun`: when `claim.verifier` is present and `claim.verifier.name` is a **registered verifier**:
   - validate `params` against that verifier's parameter schema;
   - run it **in-process**, with artifact paths resolved safely under `--root`;
   - compare the measured metrics with `claim.metrics`, within the tolerance;
   - a mismatch → `CLAIM_FAILED`.

   An unknown verifier gives an `EVIDENCE_UNVERIFIABLE` warning: the claim stays unverified, and is never treated as passing.

**Output `result`:**
```
{valid, identity_verified, build_matches, claim_verified: true|false|null, measured: {...},
 problems: [{code, message, path?}]}
```
`claim_verified` is `null` when no rerun was possible.

**Exit codes:**

| Exit | Meaning |
|---|---|
| 0 | Everything requested passed |
| 2 | Invalid record or invalid path |
| 3 | Partial: identity OK, but the claim was not verifiable |
| 7 | Tampered, or the claim failed. **New exit code; added to CONTRACTS as v0 extension `VERIFICATION_FAILED = 7`** |

### 3.4 Verifier registry
- `evidence_core.verifiers.register(name, param_schema, fn)`.
- `fn(params, resolve_artifact) -> {metric_name: value}`, where `resolve_artifact(rel_path) -> absolute safe path`.

**Built-in verifiers (v0):**
- `file.sha256`: recomputes a hash. Demonstrates an identity-only verifier; it sets `identity_verified`, not `claim_verified`.
- `json.metric`: reads a numeric value at a JSON pointer inside an artifact. This is **not** independent: it reports `claim_verified` as `null` with an `INDEPENDENCE_LOW` warning, because it trusts a file the claimant produced.
- `test.fake_measure`: **for tests only**, registered by the test suite, never by default. It recomputes a metric from artifact bytes (e.g. byte count, or the mean of numbers in a CSV), to prove independent re-measurement works.

Media verifiers (`media.motion-events`, `media.onset`) are registered later by integration code that calls `media_core`'s public API. **Do not import `media_core` in this stream.**

### 3.5 Receipts helper
`tig-evidence run-receipt --out FILE -- <cmd...>`:
- runs a command **given by the user on the command line**, never taken from a record;
- captures the exit code, start and end times, and the SHA-256 of stdout;
- writes a receipt JSON that can be attached to a record.

Document that a receipt proves that *a command ran with this output hash on this machine*, not that the output is correct.

## 4. Acceptance tests (required names)

| Test | Criterion |
|---|---|
| `test_roundtrip_new_validate_verify` | New → validate → verify, all passing |
| `test_record_id_tamper_detected` | Change any field → R5 failure |
| `test_artifact_tamper_detected` | Change one byte of an artifact → exit 7 `EVIDENCE_TAMPERED` |
| `test_artifact_size_and_missing` | Truncated or missing artifact → exit 7 |
| `test_fabricated_claim_rejected` | Claim metric 100, artifact actually measures 42 (fake verifier) → exit 7 `CLAIM_FAILED` |
| `test_hash_only_not_claim_verified` | Valid hashes, no verifier → `identity_verified: true`, `claim_verified: null`, exit 3 |
| `test_json_metric_low_independence` | Verifier `json.metric` → `claim_verified: null`, warning |
| `test_unknown_verifier_unverifiable` | Unknown verifier → warning, exit 3, never 0 |
| `test_never_executes_record_commands` | A receipt whose `argv` would create a marker file (e.g. `python -c "open('PWNED','w')"`) → verify never creates it, under every flag combination |
| `test_unsafe_artifact_paths` | `../x`, `/etc/passwd`, `C:\x`, `a\b`, NUL, a symlink escaping the root (skip if symlinks are unavailable) → exit 2 |
| `test_rules_r1_to_r4` | Each rule violated in isolation is reported; several violations are all listed |
| `test_strict_unknown_fields` | An unknown top-level field → invalid |
| `test_build_identity_git` | In a temporary git repo: the commit is captured; `dirty` flips after an edit; `--check-build` mismatch warns, and errors with `--strict-build` |
| `test_canonical_json_stable` | The same record built twice (different dict order) gives the same `record_id`; floats and Unicode are stable |
| `test_malformed_json` | Truncated JSON, wrong types, huge numbers, deep nesting (depth > 64) → exit 2, no traceback |
| `test_run_receipt` | Receipt fields correct; the stdout hash matches |
| `test_cli_help_and_json_errors` | `--help` works; every error path prints a `tig.error/v0` object with `--json` |

## 5. Deliverables
1. `python/evidence/` (pyproject, `src/evidence_core/`, tests).
2. `schemas/evidence-record.v0.schema.json`.
3. `docs/evidence.md`, covering:
   - what a record proves;
   - what a hash proves;
   - the threat model: tampering, fabricated claims, command injection, path traversal;
   - what it does **not** protect against: a claimant who controls both the artifact and the verifier inputs; no signatures yet.
4. A `STATUS.md` note.
