# Studio Skills: agent skills that end in evidence, not adjectives

**Status:** Verified offline (dry runs); Studio steps inherit the kits' status. Six skills implemented; each has an offline dry run that executes its SKILL.md's
commands literally on generated fixtures. The skills' Studio steps depend on the kits above
(TweenTrace, CameraLease) and inherit their runtime status. Codex cross-provider review PENDING.
Package README: [`skills/README.md`](../../skills/README.md).

## Problem solved

Agents say "the panel opens smoothly", "the camera comes back", "the trailer is ready". Each skill
turns one such claim into steps that call this toolkit's tools, states what counts as proof and
what does not, names the evidence label to use, and ends with a `tig-evidence new` record (or says
why one cannot be made).

## Features (what exists)

| Skill | Use when | Tools it calls |
|---|---|---|
| `measure-ui-motion` | a UI motion is claimed correct or smooth | TweenTrace, `tig-motion conform`, `tig-media motion-events` |
| `verify-camera-restoration` | camera code changes; a cutscene is called done | CameraLease offline suite, runtime kit, `clease_parse.py`, `matrix_check.py` |
| `inspect-place-before-merge` | a branch changes a place or model | Roblox Inspector `stats`/`assets`/`bounds`, `place_diff.py` |
| `media-qc-before-publish` | a trailer or clip is about to be shared | Media Core; video-mcp `qc` when installed |
| `asset-import-preflight` | a model or texture is about to be imported | `tig-asset check`/`rules` through `tig.py` (no install needed), `preflight_summary.py` |
| `independent-review` | a change needs review before merge | spec-and-diff packet, allowlisted repro commands under `tig-evidence run-receipt` |

Each folder: `SKILL.md` (Agent Skills format, at most 6 KB), `scripts/` (standard-library helpers),
`examples/dry_run.py`. Commands are portable: skill files through `${CLAUDE_SKILL_DIR}`, toolkit
files through `$TIG_TOOLKIT`, Lune through `"${TIG_LUNE:-lune}"`.

## Quick start (run 2026-12-16 on commit `eb4cd94`, bash from Git for Windows, Python 3.12.16)

```text
$ python skills/tests/skillcheck.py               # every command reference, resolved and flag-checked
...
ok      verify-camera-restoration    entry-point tig-evidence   --root --check-build
ok      verify-camera-restoration    script      $TIG_TOOLKIT/skills/verify-camera-restoration/examples/dry_run.py
$ python skills/asset-import-preflight/examples/dry_run.py
...
ok   a clean file alone is READY_FOR_IMPORT_TEST
ok   status-partial: never READY (exit 3, want 3)
ok   NOT_TESTED + verified refused (rule R4): exit 2
RESULT: PASSED
```

To use a skill in a project: copy its folder to `.claude/skills/<name>/` (Claude Code) or
`.agents/skills/<name>/` (Codex, plus the `AGENTS.md` snippet in the skills README), and set
`TIG_TOOLKIT` to this checkout. Run the command sequences in bash; Windows PowerShell 5.1 is not a
supported shell for them.

## Architecture

Plain Markdown plus small Python helpers. `skills/tests/skillcheck.py` parses every code block and
checks each command, script and flag against the real tools; `skills/tests/skillrun.py` runs a
SKILL.md's bash blocks line by line with placeholders filled (`TIG_BASH` names bash if it is not on
`PATH`).

## Compatibility

bash (Git Bash on Windows tested; macOS/Linux shells untested), Python >= 3.12, and whatever each
skill's tools need (numpy, ffmpeg/ffprobe, Lune). See
[`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- Skills run commands in your shell; they contain no network calls of their own.
- `independent-review`: outside review and repro runs need the owner's approval; repro commands are
  plain only in an allowlisted form (pytest with simple flags, `python <repo-relative>.py`);
  anything else (interpreter `-c`, encoded PowerShell, package managers, git) is
  `REQUIRES_REVIEW`.
- `asset-import-preflight` refuses to call custom rules READY without `--accept-custom-rules`;
  `inspect-place-before-merge` refuses results from mismatched places; `verify-camera-restoration`
  never calls an unauthenticated or multi-session log COMPLETE.
- Every SKILL.md says to quote path placeholders.

## Known limitations

- No registered evidence verifier re-measures media, motion or camera claims yet, so the records
  the skills write verify with `claim_verified: null` (exit 3).
- Taste (feel, framing, fun) is left to a person. `FORCED` / `DEV_UNLOCK` labels are read, not
  defined, by the evidence spec.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `skills/tests`: 364 passed, 1 skipped (an obsolete pending-dependency check) (pytest including the dry runs, 2026-12-16, commit `054bd1b`,
  `TIG_LUNE`, `TIG_FFMPEG`, `TIG_FFPROBE` set).
- `demos/roblox/studio-skills/run.py` runs every dry run and verifies each record it wrote.
- Reviews: Claude-only interim review (16 defects), Claude security review B (dangerous repro
  commands labelled plain, custom rules called READY, mismatched place results), all fixed. Codex
  cross-provider review PENDING (backlog item 12).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
