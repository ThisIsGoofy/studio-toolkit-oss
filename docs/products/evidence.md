# Evidence (`tig-evidence`): records, tamper checks, independent re-measurement

**Status:** Verified offline. Implemented; offline-tested on Windows 11. Standard library only. Claude-only reviews
done; Codex cross-provider review PENDING. Package README:
[`python/evidence/README.md`](../../python/evidence/README.md). Threat model: [`docs/evidence.md`](../evidence.md).

## Problem solved

An agent (or a person) says "done, tested". An evidence record states that claim, the build it is
about, the device class and an evidence label (`PLAYED`, `EMULATOR`, `SIMULATED`, `NOT_TESTED`, ...),
and lists the artifacts that back it with their sizes and SHA-256. `tig-evidence verify` then says
whether the artifacts are unchanged, whether the build matches git, and whether the claim was
**re-measured** by a registered verifier. A hash proves which file it is, never that the claim is true.

## Features (what exists)

- `new`: writes a record (refuses one that would not validate; never overwrites without `--overwrite`).
- `validate`: schema (`schemas/evidence-record.v0.schema.json`), rules R1-R6, canonical `record_id`.
- `verify`: artifact identity (exit 7 on any change), `--check-build` / `--strict-build` against
  git (runs only `git rev-parse`), `--rerun` with registered verifiers. Verifiers see private
  snapshots of the artifacts, re-hashed afterwards (security fix for a check-then-use race).
- `run-receipt`: runs a command and records argv, exit code, times and output hashes.
- Library API: `verify_record`, `validate_record`, `compute_record_id`, a verifier registry.
  Built-in verifiers: `file.sha256` (identity only) and `json.metric` (low independence).

## Quick start (run 2026-12-16 on commit `eb4cd94`, Windows 11, Python 3.12.16)

In a folder holding `clip.mp4` and its `scan.json` (made with `python tig.py media scan clip.mp4
--json --out scan.json`); `tig.py` stands for the path to the repository's `tig.py`:

```text
$ python tig.py evidence new --claim "clip.mp4 has 90 frames and no decode errors" --kind measurement \
    --status experimental --label SIMULATED --device-class none --root . \
    --artifact clip.mp4 --artifact scan.json --metric frames 90 count --no-git --out record.json
wrote record.json (record_id 9fc5b8e6..., 2 artifact(s), build vcs none)
$ python tig.py evidence validate record.json
valid: record.json (record_id 9fc5b8e6...)
$ python tig.py evidence verify record.json --root .                      # exit 3
verify record.json: PARTIAL (exit 3)
  identity_verified: True  (2 artifact(s), 9933 bytes)
  claim_verified: None
  - [warning] NO_VERIFIER: the claim names no verifier: only identity can be checked
# flip one bit of clip.mp4, then verify again                             # exit 7
verify record.json: FAILED (exit 7)
  identity_verified: False  (2 artifact(s), 9933 bytes)
  - [error] EVIDENCE_TAMPERED: 'clip.mp4': SHA-256 d8ccbb0b... differs from recorded 1c0cace3...
$ python tig.py evidence run-receipt --out receipt.json -- python -c "print('hello')"
wrote receipt.json: exit_code 0, stdout_sha256 cd2eca35...
```

Exit 3 on the untampered record is the honest answer: no registered verifier re-measured "90
frames", so `claim_verified` stays `null`.

## Artifact integrity vs claim verification

- **Integrity:** the SHA-256 and size of each artifact prove which bytes the record was made from
  and that they have not changed (exit 7 on any change). They do not prove the claim.
- **Claim:** only a registered verifier that re-measures the claim sets `claim_verified: true`.
  Without one the answer is `claim_verified: null`, exit 3. No verifier for media, motion or camera
  claims exists yet.
- **Authorship:** records are **not signed**; nothing proves who made a record or ran a
  measurement. The `approver` field is a statement.
- **Sources:** a record can point at a log or Output capture, but those sources are
  unauthenticated (see [CameraLease](camera-lease.md) and [TweenTrace](tweentrace.md)).

Full statement: [SECURITY.md](../../SECURITY.md#artifact-integrity-vs-claim-verification).

## Architecture

`evidence_core`: strict JSON reader (depth, duplicate keys, number range, linear time),
`paths.py` (relative POSIX paths only, NFC + case-fold duplicate check, Windows device and 8.3
names refused), `hashing.py` (streamed, snapshot copies for verifiers), `buildinfo.py` (git by
`--git`, `TIG_GIT`, then `PATH`), `verify.py`, `verifiers.py` (registry), `receipt.py` (program
resolution from the child `PATH`, batch shims refused), `cli.py`.

## Compatibility

Python >= 3.12, standard library only; tested on 3.12.16, Windows 11. git optional (SHA-1
repositories only). See [`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- No network access. `verify --check-build` runs only `git rev-parse` (no filters or hooks of the
  checked repository); `new` runs `git status` (use `--no-git` in an untrusted repository).
- Receipts' `argv` is data and is never executed by `verify`.
- Records are capped (16 MiB, depth 64); artifact paths cannot leave `--root`.
- On Windows a network path on the command line is refused (`ARGUMENT_INVALID`, exit 2) before any
  filesystem call; a link inside `--root` or an artifact path that points to a network location is
  refused before `realpath` (network audit N3, N4). git runs with `GIT_NO_LAZY_FETCH=1` (N5; needs
  git 2.45 or newer).
- `run-receipt` records the resolved program's **absolute path** (it may contain your user name):
  review receipts before sharing them.

## Known limitations

- No signatures: a record does not prove who wrote it.
- No registered verifiers for media, motion or camera claims yet, so skill records verify with
  `claim_verified: null` (exit 3).
- `verify --check-build` does not report a dirty worktree.
- SHA-256 git repositories are not supported in v0.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `python/evidence`: 176 passed, 1 skipped (a POSIX-only case: ':' in a program name is a drive letter on Windows) (pytest, 2026-12-16, commit `054bd1b`).
- Performance (VERIFIED in the package README): verify of 1,000 small artifacts plus one 200 MiB
  artifact in about 0.85 s, memory flat with artifact size.
- Reviews: Claude-only interim review (8 defects + run-receipt resolution and batch-shim refusal),
  Claude security review A (verify check-then-use race), all fixed with regression tests. Codex
  cross-provider review PENDING (backlog item 3).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
