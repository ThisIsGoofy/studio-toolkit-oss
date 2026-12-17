# Evidence records: what they prove, and what they do not (v0)

Package: `python/evidence` (`evidence_core`, CLI `tig-evidence`; provisional names).
Spec: `specs/evidence.md`. Schema: `schemas/evidence-record.v0.schema.json`.

## What a record is

A record (`tig.evidence-record/v0`) states a **claim** about a build (a measurement, a test run,
an observation or a decision), labels how the evidence was obtained (`PLAYED`, `SIMULATED`,
`EMULATOR`...), names the device and build, and lists **artifacts** (files with their SHA-256 and
size) and **receipts** (descriptions of command runs). Its `record_id` is the SHA-256 of its own
canonical JSON without `record_id`.

## What each check proves

| Check | Proves | Does not prove |
|---|---|---|
| `record_id` matches (rule R5) | The record has not been changed since its id was computed | Who computed it: anyone who edits a record can recompute the id. There are no signatures yet |
| Schema and rules R1-R6 | The record is well formed and internally consistent (e.g. a production record says it was played on a real device) | That what it says is true |
| Artifact identity (size + SHA-256) | The files under `--root` are byte-for-byte the files the record was made from | That those files show what the claim says. **A hash proves identity, not a claim**, so hash-only verification reports `identity_verified: true` and `claim_verified: null` (exit 3) |
| Build identity (`--check-build`) | The repository at `--root` is at the recorded commit and tree (`git rev-parse` only). A mismatch or an unavailable repository makes the run partial (exit 3); `--strict-build` makes it fail (exit 7) | That the artifacts were produced from it, or that the worktree had no uncommitted changes (not checked, to avoid running repository-configured filters) |
| Re-measurement (`--rerun`) with an **independent** verifier | Our own code, run now, measured the recorded metrics from the identity-checked artifact bytes, within the stated tolerance | That the artifact itself is an honest capture of the build (see "What it does not protect against") |
| `json.metric` (low independence) | The claimant's own report file contains the claimed number | Anything independent: it trusts a file the claimant produced, so a match stays `claim_verified: null` with `INDEPENDENCE_LOW` |
| A receipt (`run-receipt`) | A command ran on this machine, with this exit code, start and end time, and this stdout hash | That the output is correct, or that the receipt was not written by hand. Receipts are data and are never re-run |

Only exit 0 means "verified": it requires valid structure, intact artifacts, and a passing
independent re-measurement of every claimed metric.

## Threat model

| Threat | Defence | Test |
|---|---|---|
| **Tampering with artifacts** (edit, truncate, extend, delete, replace with a directory, FIFO or device) | Size and streaming SHA-256 of every artifact, read through one open handle; any mismatch, a missing file, or something other than a regular file (never opened) is `EVIDENCE_TAMPERED`, exit 7 | `test_artifact_tamper_detected`, `test_artifact_size_and_missing`, `test_artifact_is_directory_or_device` |
| **Tampering with the record** | `record_id` recomputed over canonical JSON (sorted keys, compact separators, UTF-8, Python float repr); duplicate JSON keys are refused so a parser cannot be made to read a different value than the one hashed | `test_record_id_tamper_detected`, `test_duplicate_json_keys_rejected` |
| **Fabricated claims** (honest hashes, false numbers) | Registered verifiers re-measure from artifact bytes and compare with the claim within its tolerance; a mismatch is `CLAIM_FAILED`, exit 7. An unknown verifier is `EVIDENCE_UNVERIFIABLE` (exit 3), never a pass. A tolerance larger than the claimed value's magnitude (any tolerance on a zero claim) gives `TOLERANCE_LARGE` and at most exit 3 | `test_fabricated_claim_rejected`, `test_unknown_verifier_unverifiable`, `test_misbehaving_verifier_never_passes` |
| **Command injection** | Nothing from a record is executed: receipts' `argv` are only validated as strings; a verifier name only looks up a function registered in code; verifier params are validated against that verifier's schema. The only subprocesses are git (fixed argument list, no shell) for build identity and the command the user types after `--` in `run-receipt`. `verify --check-build` runs only `git rev-parse` with `core.fsmonitor=false`, so a checked repository's clean/smudge filter drivers and hooks never run | `test_never_executes_record_commands` (every flag combination, in-process with a subprocess spy and in a fresh interpreter); `test_check_build_never_runs_repo_filters` (hostile filter driver and fsmonitor hook) |
| **Path traversal** | Recorded paths must be relative POSIX paths without `..`, `.`, empty segments, backslashes, `:` (drive letters, NTFS streams), NUL or control characters, Windows device names, trailing dots/spaces, or `~` followed by a digit (8.3 short names, which can alias another file on Windows). Duplicates are detected after NFC normalisation and case folding, so a record means the same files on every OS. The schema's `relpath` pattern encodes the same rules for external validators; the code is the authority. Each path is resolved under the real root and rejected if it resolves outside it (symlinks, junctions) or is not a regular file. Verifiers can only open declared, identity-checked artifacts | `test_unsafe_artifact_paths`, `test_root_case_variants_and_reserved_names` |
| **Resource exhaustion** | Record size cap (16 MiB default, exit 6), nesting depth 64 checked before parsing by a single linear pass (no backtracking regex: escaped-quote floods are rejected in time proportional to their size), 64-bit integer range, no NaN/Infinity; artifacts are hashed in 1 MiB blocks | `test_malformed_json`, `test_huge_record_is_resource_limit`, `test_depth_check_is_linear_on_1mb_input`, `test_verify_memory_does_not_grow_with_artifact_size` |

## What it does **not** protect against

- **A claimant who controls both the artifact and the verifier inputs.** If the person making the
  claim also produced the artifact (a CSV, a capture, a log), re-measurement only proves the
  artifact is consistent with the claim, not that the artifact reflects reality. Independence
  comes from capturing the artifact independently, not from this tool.
- **Forged records.** There are no signatures yet: anyone who can write a record can compute a
  matching `record_id`. The `approver` field is a statement, not an authentication.
- **Forged receipts.** A receipt is a JSON object; nothing stops someone writing one by hand.
- **Races on the machine running verify.** Paths are checked, then opened; a local attacker who can
  swap files or links between the check and the open (or between hashing and a verifier re-reading
  the artifact) is out of scope. The final open uses `O_NOFOLLOW` where the OS has it.
- **Hard links.** A hard link inside the root to a file elsewhere cannot be told apart from a
  normal file.
- **Hostile git repositories in `new`.** `verify --check-build` runs only `git rev-parse`, which
  runs no filters or hooks. `new`, which the user runs in their own repository, also runs
  `git status --porcelain` to compute `dirty` (the spec requires it), and `git status` can run
  clean filters declared in that repository's own config. Run `new` with `--no-git` in a
  repository you do not trust.
- **Unicode look-alikes.** Paths and strings are compared byte-exactly (after NFC and case folding
  only for duplicate detection); NFC and NFD spellings of a string give different `record_id`s.

## Canonical JSON

`json.dumps(record_without_id, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
allow_nan=False)` encoded as UTF-8. This is **not** RFC 8785 (JCS): keys sort by code point,
floats use Python `repr`. Integers and floats differ (`1` vs `1.0`). Lone surrogates are refused.

## Measurements

VERIFIED 2026-12-16, Windows 11 x64, Python 3.12.16, warm file cache;
command `python tests/perf/measure_verify.py` from `python/evidence` (generates the data in a
temporary folder and deletes it):

| Case | Wall time | Peak memory |
|---|---|---|
| `verify` of 1,000 x 1 KiB artifacts + one 200 MiB artifact (210,739,200 bytes hashed), 3 runs | 0.84-0.86 s in-process; 0.99-1.01 s whole process | 41.0-41.3 MB peak working set (GetProcessMemoryInfo); idle interpreter 25.6 MB |
| Same, under tracemalloc | 1.16 s | Python heap peak 22.8 MB (tracemalloc) |

Cold-cache disk throughput and other platforms were not measured (TARGET: CI on Linux and macOS).
