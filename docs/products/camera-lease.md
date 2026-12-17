# CameraLease: one camera owner at a time, restored on every end path

**Status:** Verified in Studio desktop (one run). Module, runtime kit and parser implemented and offline-tested (Lune fake engine,
Python parser). **Desktop Roblox Studio: kit 0.3.0, 18 of 18 cases PASS** (session `6f9a87c3`),
after the first run (kit 0.2.0, 10 of 11) found a respawn defect that is now fixed. The parser
reports that run as `partial`, because a Studio log file is unauthenticated by design. Desktop
only: emulator and physical phone not run. Codex cross-provider review PENDING.
Package README: [`luau/camera-lease/README.md`](../../luau/camera-lease/README.md); session steps:
[`luau/camera-lease/RUNBOOK.md`](../../luau/camera-lease/RUNBOOK.md).

## Problem solved

Cutscenes, boss intros and dialogs fight over `workspace.CurrentCamera` and often leave the camera
stuck (wrong type, wrong subject, wrong field of view) when they end early. CameraLease gives the
camera to one owner at a time by priority and restores it when the lease ends: released, skipped,
preempted, timeout, respawn, GUI closed or destroyed.

## Features (what exists)

- `src/CameraLease.luau`: `acquire` (atomic, priority, timeout, opt-in `respawn` / `guiClosed`
  triggers, FOV), setters that only write while the lease is held, idempotent `release`,
  `Released(reason, info)` / `Changed` signals, `lease.releaseInfo`, `RestoreSettled`, `destroy`,
  a pending-restore job that retries on render steps up to a 5 s deadline. After a respawn the
  subject is restored to the **current** local Humanoid; the `respawn` trigger waits (on render
  steps, at most `respawnHumanoidWait` = 2 s) for the new Humanoid before ending the lease.
- `src/RobloxAdapter.luau`: the only engine access.
- `kit/`: an 18-case runtime kit, version 0.3.0 (blank place builder, client runner, respawn
  server script with `double`, `slow` and `clear` modes) printing `CLEASE|` lines, each carrying a
  per-session nonce.
- `parser/clease_parse.py`: Output/log to a JSON matrix, with source-authentication and
  session-binding checks (versioned case lists: kit 0.2.0 = 11 cases, 0.3.0 = 18).

## Quick start: offline (run 2026-12-16 on commit `054bd1b`, Lune 0.10.5, Python 3.12.16)

From `luau/camera-lease/` (`lune` is `"$TIG_LUNE"` if not on `PATH`):

```text
$ lune run tests/run_all.luau                       # the offline suite
$ lune run tests/emit_kit_sample.luau > sample.txt  # the kit's cases on the fake engine
$ python parser/clease_parse.py sample.txt
status: ok  session: lune-offline  kit: 0.3.0  done: True  session_bound: True
  PASS     complete         ...
  PASS     respawn          ... restore=done/current_humanoid ...
  ... (18 cases PASS, then 7 "spec end path" lines PASS)
  warning RUNNER_NOT_NAMED x1: the _start line does not say runner=CameraLeaseKitRunner (an offline or hand-made run); informational
all passed
```

The fake engine models the respawn order measured in Studio (Humanoid one frame after
`CharacterAdded`). Offline results show the checks work, not that the engine behaves like the fake.

## Runtime evidence (desktop Studio, 2026-12-16)

- **Final run: kit 0.3.0, session `6f9a87c3`:** Roblox Studio 0.751.0.7511587, Windows 11, a
  newly built blank place (sha256 `0e469f30…b765bb966`), Play pressed by the owner. **18 PASS,
  0 FAIL**: the original 11 cases (now including `respawn`) and 7 new ones (`queued_interrupt`,
  `respawn_held_timeout`, `respawn_twice`, `timeout_during_respawn`, `competing_writer`,
  `preempt_during_respawn`, `release_no_character`).
- **Respawn fix confirmed in Studio:** `respawn` reports `restore=done/current_humanoid` (the
  subject is the new character's Humanoid inside `Released`). The `slow` server fixture produced
  the gap it needs (`gap=yes` in `timeout_during_respawn` and `preempt_during_respawn`);
  `respawn_twice` waited 0.028 s for the new Humanoid.
- **Parser result:** `partial`, not a pass, by design: the input was a Studio log file, which is
  unauthenticated (`UNAUTHENTICATED_SOURCE`); `session_bound` is true (every line carried the
  session's nonce). The 18/18 figure is read from the `CLEASE|` lines.
- **First run (kit 0.2.0, session `e6286356`):** 10 PASS, 1 FAIL. `respawn` FAIL: inside the
  `Released` handler the `CameraSubject` was still the cutscene's focus part, because the respawn
  had removed the saved subject and the new character had no Humanoid yet; on the next frame it was
  the new Humanoid. That run also found two parser defects (Studio 0.751's
  `[FLog::CreatorOutput]` log prefix not recognised; an unrecognised log reported `empty` with
  exit 0), both fixed with regression tests.
- One run of kit 0.3.0 only. Emulator and physical phone not run.

## Architecture

The module is pure Luau with no yields; every engine call goes through the adapter. On end:
state cleared, camera restored synchronously, `Released(reason, info)`, then `Changed(nil, reason)`.
`info` (also `lease.releaseInfo`) says what was restored: `restore` = done / pending / carried_over
/ none, `subject` = snapshot / current_humanoid / pending, `respawnWait`, `respawnWaitExpired`.
The kit's runner reads type, subject, FOV and CFrame back while held and on the following frames
(`held`, `f1`, `f10` checks).

## Compatibility

Luau (Roblox client), Lune 0.10.5 for tests and the place builder, Python >= 3.12 standard library
for the parser. Desktop Studio 0.751 on Windows 11 only. See
[`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- Kit: no HTTP requests (`HttpService` is used only for `GenerateGUID`), output only to Output.
- Parser: a Studio **log file** has no script context, so its results are `UNAUTHENTICATED_SOURCE`,
  `partial`, never a pass; only an Output copy showing `CameraLeaseKitRunner` as the source counts
  as authenticated (for kit 0.3.0 also on every line, and `session_bound`).
- **Nonce decision:** every kit-0.3.0 line carries a per-session nonce and lines without it are not
  counted, which binds a session together (no naive injection, replay or splice). It is not
  authentication: any script in the place or a Studio plugin can read the nonce from the Output and
  print matching lines, so log-file results stay unauthenticated. A FAIL in an earlier session in the same file cannot be hidden. `--out` must
  stay inside the working directory (links resolved).
- The place builder refuses an `out/` folder or target that is a symlink or junction.

## Known limitations

- **CFrame:** CameraLease restores CameraType, CameraSubject and FieldOfView; the CFrame is only
  snapshotted when the camera started as `Scriptable`. From `Custom`, "restored" means type,
  subject and FOV only; the camera scripts place the camera again, so the cutscene's last
  CFrame can show for the frame of the release.
- `respawnHumanoidWait` (2 s) and the 5 s restore deadline are choices, not measurements; the `slow`,
  `double` and `clear` respawn modes are test fixtures, not the engine's own respawn.
- One re-assert frame only: a camera script that writes on later frames wins (the kit's `f10`
  check reports it).
- Two copies of the module do not coordinate; no queue for busy acquirers; no server side.
- No Luau type checker was run.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- Lune `luau/camera-lease` `tests/run_all.luau`: 72 passed, 0 failed, 0 skipped (2026-12-16, commit
  `054bd1b`, `TIG_LUNE` set).
- Parser pytest `luau/camera-lease/parser`: 54 passed.
- Reviews: Claude-only interim review (7 defects), Claude security review B (hidden earlier FAIL,
  unauthenticated log lines, `--out` through a junction), all fixed. Codex cross-provider review
  PENDING (backlog item 7).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
