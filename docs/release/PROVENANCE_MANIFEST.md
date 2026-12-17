# Provenance manifest (0.1.0-beta)

## How provenance is tracked

- [`PROVENANCE.md`](../../PROVENANCE.md) has one row per source file or folder glob: path, origin
  (NEW = written for this repository; EDIT = a change to an existing file), author type, source
  (the spec or public documentation it was written from), reviewer, date.
- `python tools/check_provenance.py` fails when a tracked or staged file under `python/`, `luau/`,
  `lune/`, `skills/`, `schemas/`, `tools/`, `specs/`, `docs/` or `.github/` has no row. It reads only
  the **first backticked path** in each row, so each row names one path or one glob (`dir/**`).
- `python tools/scan_staged.py` checks staged blobs (or `--all` tracked blobs) for secret shapes,
  private paths and denylisted terms, and flags imports outside the standard library and the
  dependency list. Both run before every commit (CONTRIBUTING.md) and in the CI hygiene job (without
  the private denylist).
- Who wrote the code and the limits of its isolation: [`docs/CLEAN_ROOM.md`](../CLEAN_ROOM.md).
  All product and fix code was written by fresh Claude subagents from `specs/` and public
  documentation (procedural isolation only; **not a clean room**); Codex wrote no code. The Lead
  session, which had read restricted material during research, wrote the specs, contracts, the
  media-core scaffold, the repository tools and the CI workflow. A similarity scan against
  restricted material was run outside the repository at merge (summary in the private review notes).
  Open rights questions: [OWNERSHIP_QUESTIONS.md](OWNERSHIP_QUESTIONS.md).

## Counts by origin (PROVENANCE.md before this release-candidate step)

| Origin | Rows |
|---|---|
| NEW | 69 |
| EDIT | 19 |
| EDIT/NEW (one combined row for security fixes and their regression tests) | 1 |
| **Total** | **89** |

| Author type | Rows |
|---|---|
| Claude subagents (one per stream) | 65 |
| Lead (specs, contracts, scaffolding, review reports) | 24 |

This step adds rows for the documentation it wrote (README, product pages, release files, the
media-core README and this stream's status file); all are NEW documentation by a Claude subagent.

No row records code copied from earlier internal tools, audit prototypes or third-party projects.

## Audio constants history

During the media-core audio work, a reviewer found that six K-weighting filter constants had been
written from memory and matched values used in an existing third-party loudness library, rather than
being derived. They were replaced by a derivation from the published ITU-R BS.1770-4 48 kHz
coefficient table (inverse bilinear transform), and a test now forbids the old literals. The
earlier values remain in the private development history only; the proposed public snapshot is to
be built from a new root commit that does not contain them (see
[RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md)). The Codex cross-provider review is asked first to
confirm that no other recalled third-party constants or code remain (backlog priority 1).

Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
