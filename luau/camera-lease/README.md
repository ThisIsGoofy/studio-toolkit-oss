# CameraLease (Stream G)

One owner of the client camera at a time, by priority, with the camera restored on every end
path: released, skipped, preempted, timeout, respawn, guiClosed, destroyed.

> **Two real runs (desktop Studio 0.751, Windows 11, 2026-12-16):** kit 0.2.0 (session e6286356):
> 10 PASS, 1 FAIL (`respawn`: CameraSubject restored one frame late). Kit 0.3.0 with the fix below
> (session 6f9a87c3): **18 PASS, 0 FAIL** (`respawn` reports `restore=done/current_humanoid`).
> The parser reports that log file as `partial` (unauthenticated by design, `session_bound` true).
> Emulator and physical phone: not run.

Spec: `specs/camera-lease.md` (v0). Status: an internal stream report (not published).

## Layout

| Path | What |
|---|---|
| `src/CameraLease.luau` | the module (client ModuleScript, pure Luau, no yields) |
| `src/RobloxAdapter.luau` | the only engine access: camera, signals, render step, clock |
| `tests/run_all.luau` | offline runner: required tests, adversarial tests, kit core, place builder |
| `tests/_fake.luau`, `tests/_fake_env.luau` | fake engine (camera write log, clock, timers, render steps, connection counts) |
| `kit/RunnerCore.luau` | the end-path cases, engine-free (also run offline) |
| `kit/Runner.client.luau` | LocalScript: runs every case on Play, prints `CLEASE|` lines |
| `kit/Respawn.server.luau` | Script: the respawn helper on the kit's RemoteEvent: `LoadCharacter`, `double`, `slow` (Humanoid withheld), `clear` |
| `kit/build_place.luau` | Lune: writes a **new** place with only the kit |
| `parser/clease_parse.py` | stdlib parser: Output/log → JSON matrix; `parser/tests/` (pytest) |
| `RUNBOOK.md` | what the owner does: open the place, press Play, wait, run the parser |

## Install / run

- Lune 0.10.5 (external, dev only, not bundled). Python ≥ 3.10 (stdlib only), pytest for tests.

From `luau/camera-lease/`:

```
lune run tests/run_all.luau                          # TIG_LUNE=<lune binary> enables the place-builder tests
lune run kit/build_place.luau out/camera-lease-kit.rbxl [--overwrite]
cd parser && python -m pytest -q                     # TIG_LUNE enables the Lune interop test
python parser/clease_parse.py <saved-output.txt> [--json] [--out out/matrix.json]
```

## API

```lua
local CameraLease = require(path.CameraLease)
local lease, err, detail = CameraLease.acquire({
  owner = "IntroCutscene", priority = 50, timeout = 12,
  releaseOn = {"respawn", "guiClosed"}, guiObject = someScreenGui, fov = 60,
})
lease:setCFrame(cf) / :setSubject(inst) / :setType(enum) / :setFov(n)   -- true if written
lease:release(reason?)        -- true the first time, false after (idempotent)
lease:isActive()  lease.endReason  lease.owner  lease.priority
lease.Released:Connect(function(reason, info) end)   -- info also on lease.releaseInfo
CameraLease.current()         -- {owner, priority, since} | nil
CameraLease.Changed:Connect(function(info, reason) end)
CameraLease.RestoreSettled:Connect(function(result) end)  -- a restore job finished
CameraLease.restoreDeadline = 5       -- s, pending restore retries
CameraLease.respawnHumanoidWait = 2   -- s, the respawn trigger's wait for the new Humanoid
CameraLease.destroy()         -- ends the holder with "destroyed", refuses later acquires
CameraLease.setAdapter(a)     -- refused while held
CameraLease._resetForTests(adapter?)
```

`acquire` errors (`lease == nil`): `"busy"` (lower or equal priority), `"invalid"` (+ a detail
string), `"no_camera"`, `"no_adapter"` (outside Roblox with no adapter), `"destroyed"`,
`"adapter_error"` (+ the error text). `acquire` is atomic: every adapter call (camera, snapshot,
clock, trigger connections, timer) happens before any module state changes; an error rolls back
what was connected, leaves the previous holder untouched (no `Released`, still writing) and
returns `nil, "adapter_error", detail` (it does not rethrow). Same
owner while holding: the existing lease and `err = "already_held"`.

### Behaviour and interpretation choices (spec gaps, decided here)

- **Triggers are opt-in.** `respawn` and `guiClosed` end a lease only when listed in
  `releaseOn`. `respawn` covers `CharacterAdded` **and** a replaced `workspace.CurrentCamera`.
  Note `CharacterAdded` also fires on the first spawn: acquire after the character exists.
- **Preemption** ends the old lease without a restore; the first snapshot carries over. Only
  the last lease's end restores.
- **Order on end:** state cleared → camera restored synchronously → `Released(reason)` →
  `Changed(nil, reason)`. On acquire: `Changed(info, "acquired")`; on preemption the old
  `Released("preempted")` fires before the new `Changed(info, "acquired")`. If a `Released`
  handler acquires, the stale `Changed(nil)` is suppressed, so the last `Changed` is always the
  truth. `acquire` can return a lease that a handler already ended (check `isActive()`).
- **Pending restore (review fix 2):** when the last lease ends, a restore job keeps the
  ORIGINAL snapshot until it has really been applied: a synchronous attempt, then render steps
  at `RenderPriority.Camera + 1` (201; enum values checked on create.roblox.com 2026-12-16).
  With no camera it retries every render step; the first render step after a successful apply
  is the one-frame re-assert. Retries stop at `CameraLease.restoreDeadline` (5 s, adapter
  clock) with a warning naming what never applied. An acquire while a job is pending cancels
  it and takes the job's original snapshot, never the (possibly still cutscene) live camera.
- **Restore target:** always the current `workspace.CurrentCamera`. A destroyed snapshot
  subject falls back to `LocalPlayer.Character`'s Humanoid. **If no Humanoid exists yet
  (review fix 4), CameraSubject is not written at all** (never set to nil): the job retries on
  render steps and writes the Humanoid when it appears, up to the deadline; after that it warns
  and leaves the engine's subject alone.
- **Respawn fix (clease-respawn, after the Studio 0.751 FAIL):** measured order on the client:
  at `CharacterAdded` the old Humanoid is already out of the DataModel and the new one is not
  there yet; the default camera scripts adopt the new Humanoid a frame later. Now:
  * a snapshot subject that was the **local character's Humanoid** is restored to the
    **current** local Humanoid, even if the old one is still in the DataModel (never stale);
  * the `respawn` trigger does not end the lease while that Humanoid is missing: it checks on
    each render step (`RenderPriority.Camera + 1`) and ends the lease as soon as it exists, at
    most `respawnHumanoidWait` (2 s) after the trigger; meanwhile the lease is still the holder
    (preempt, timeout or release win with their own reason). On expiry it ends anyway with
    `info.restore = "pending"`, `respawnWaitExpired = true` and a warning;
  * every other end path stays synchronous and **never claims** a subject it could not write:
    `Released(reason, info)` with `info.restore = "done" | "pending" | "carried_over" | "none"`,
    `info.subject = "snapshot" | "current_humanoid" | "pending" | nil`, `info.respawnWait`
    (seconds, 0 when no wait). A pending restore is finished by the restore job (bounded by
    `restoreDeadline`) and announced by `CameraLease.RestoreSettled({complete, why, subject,
    pendingAtRelease, owner, reason, elapsed})`, `why` = `done` | `deadline` | `superseded` |
    `reset`.
  Nothing yields: Released still fires synchronously inside the end path, handlers still run in
  their own coroutine.
- **CFrame limitation (spec behaviour):** the CFrame is snapshotted only when the camera was
  `Scriptable` at the first acquire. From `Custom`/`Follow`/… "restored" means CameraType,
  CameraSubject and FieldOfView; the camera scripts place the camera again, so the cutscene's
  last CFrame can show for the frame of the release (`cframe_only_restored_from_scriptable`).
- **Validation:** `timeout` must be finite and > 0 (NaN, negative, 0, ±inf are `invalid`);
  `priority` finite; `fov` finite in [1, 120] (*INFERRED* from Roblox's FieldOfView range; the
  Camera reference page read on 2026-12-16 does not state the range). `setFov` refuses the
  same values. `release(reason)` accepts nil/`"released"`/`"skipped"`; any other value still
  releases, as `"released"`, with a warning (the reserved reasons cannot be forged).
- **Handlers** (`Released`, `Changed`) run in their own coroutine: an error is reported through
  `adapter.warn`, a yield suspends only that handler. The API itself never yields.
- **Writes** go through the holder token: a released or preempted handle returns false and
  never touches the camera. Restore writes are each wrapped, so one refused property (e.g. a
  bad subject) does not stop the others.

## End-path matrix

| End path | Offline (Lune, fake engine) | Runtime kit case | Runtime |
|---|---|---|---|
| complete (`released`) | PASSED `restore_after_complete` | `complete` | NOT RUN |
| skip (`skipped`) | PASSED `restore_after_skip` | `skip` | NOT RUN |
| preempt (`preempted`) | PASSED `preempt_restores_to_original_snapshot_not_intermediate` | `preempt` | NOT RUN |
| busy (lower/equal priority) | PASSED `lower_priority_busy`, `priority_ties` | `busy` | NOT RUN |
| timeout | PASSED `restore_after_timeout` | `timeout` | NOT RUN |
| respawn (CharacterAdded) | PASSED `respawn_replaced_camera` | `respawn` | NOT RUN |
| respawn (camera replaced) | PASSED `respawn_replaced_camera` | `camera_replaced` | NOT RUN |
| guiClosed (disabled) | PASSED `gui_closed` | `gui_disabled` | NOT RUN |
| guiClosed (removed) | PASSED `gui_closed` | `gui_removed` | NOT RUN |
| double acquire / release | PASSED `double_release_and_double_acquire` | `double_acquire` | NOT RUN |
| destroyed | PASSED `reset_and_destroy_while_held` | `destroyed` | NOT RUN |

Runtime column: kit 0.2.0 ran once in Studio 0.751 (session e6286356): every row PASS except
`respawn` (sync subject was the cutscene focus part). Kit 0.3.0 with the fix ran once in Studio
0.751 (session 6f9a87c3): all 18 cases PASS, including `respawn`.

**Kit 0.3.0 cases** (after the 11 above, same line format; `destroyed` still runs last). They use
"honest" checks: type and FOV must be back inside `Released`; the subject must be right inside
`Released` when `info.restore = "done"`; `"pending"` is accepted only while no local Humanoid
exists, the subject must never be a removed (stale) Humanoid, and a pending restore must
`RestoreSettled` complete before the `f1`/`f10` checks.

| Case | What it does | PASS means |
|---|---|---|
| `queued_interrupt` | lease A (GUI-bound) held; B (lower priority) refused `busy`, waits on `Changed`; A's GUI is removed; B acquires inside `Changed(nil)` | A `guiClosed`, B acquired once with the ORIGINAL snapshot, B's release restores the start |
| `respawn_held_timeout` | lease without `releaseOn respawn`, 4 s timeout; character respawns while held | the lease survives the respawn (type/FOV still held), the timeout restores the NEW Humanoid |
| `respawn_twice` | `releaseOn respawn`; server respawns twice back to back | ended once (`respawn`), subject = the Humanoid current at `Released`, newest Humanoid at f1/f10 |
| `timeout_during_respawn` | 2 s timeout; server withholds the new Humanoid 3 s (`slow`) | `Released` on time with `restore=pending`; settles to the new Humanoid; `gap=no` or a timeout before the respawn is a setup FAIL |
| `competing_writer` | a plain script writes CameraType/CFrame/FOV every frame (RenderPriority.Camera+2) while held and after | release restores synchronously; the module stops writing after its one re-assert (the writer's FOV stays); nothing held; reports `held_seen_fov`/`f1_seen_fov` |
| `preempt_during_respawn` | `releaseOn respawn`, Humanoid withheld 1.5 s, so the lease waits; a higher priority lease preempts during the wait | A `preempted` (never a late `respawn`), B's release restores the new Humanoid |
| `release_no_character` | server sets `Player.Character = nil`; release; then respawn | `Released` says `restore=pending`; settles to the next character's Humanoid |

The kit's case code (`RunnerCore`) also ran offline on the fake engine: all cases PASS (also on
the measured respawn order: `Fake.new({defaultCameraAdopts=true})`, Humanoid one frame late),
and
it reports FAIL when a camera script overrides the restore, when the module is broken, when the
respawn never happens, and (review fix 1) in every case when the setters report success without
writing or acquire ignores `fov`: while the lease is held each case reads CameraType, Subject,
FOV and CFrame back after its setters and again on the next frame (`held` / `held+1` checks,
counted in `held_checks=`). That proves the checks, not the engine.

**Parser** (review fix 5): a `CLEASE|` line counts only when anchored (line start, after an
Output timestamp, or after a Studio log `[FLog::Output]` prefix; these prefix formats are
INFERRED, not verified in Studio) and, when the Output context suffix is shown, only from
`CameraLeaseKitRunner`. Unanchored or foreign lines, a `_done` from another session, or `_done`
counts that differ from the rows make the result `partial` (exit 3) and `all_passed` false.
`--out` naming a directory or link is `OUTPUT_UNSAFE` (exit 2), as is any write error.

**Parser security fixes (F1, F6, 2026-12-16):** with several sessions in one file, a FAIL in any
earlier session makes the result `partial` (exit 3, `EARLIER_SESSION_FAILED`, `all_passed` false);
`result.sessions` summarises every session, and `matrix_check.py` never says COMPLETE for a
`MULTIPLE_SESSIONS` file. Only the Output context suffix proves which script printed a line, so
`result.source_authenticated` is true only when every counted line names `CameraLeaseKitRunner`.
A Studio **log file** (`[FLog::Output]`, or `,Info [FLog::CreatorOutput]` as Studio 0.751 writes
it) has no such suffix: it is parsed but `UNAUTHENTICATED_SOURCE`, `partial`, never a pass. Next
to runner-suffixed lines, a suffix-less `CLEASE|` line is not counted (`MISSING_CONTEXT`). Plain
lines (Lune offline sample, an Output copy without context) parse as before with
`source_authenticated: false`, and `matrix_check.py` refuses them for studio/emulator/device.
CLEASE markers that are all unrecognised are `partial` (exit 3, `NO_COUNTED_LINES`), not `empty`.
`--out` is resolved through links and junctions and must stay inside the working directory.

**Session nonce (kit 0.3.0):** the Runner prints `nonce=<32 hex>` first in every `CLEASE` line
and `runner=CameraLeaseKitRunner` in `_start`. The parser counts a kit-0.3.0 line only when it
carries its session's nonce (`NONCE_MISMATCH` otherwise, partial) and reports
`result.session_bound`. Decision: this proves the lines are one consistent session (no injected
lines from a script that does not read the Output, no replay from another session), **not** which
script printed them: any script in the place, or a plugin, can read the nonce from the Output via
`LogService` and copy it, and `runner=` is self-reported. So a **log file stays
`UNAUTHENTICATED_SOURCE`** (partial, `source_authenticated` false) even when nonce-bound; for kit
0.3.0 `source_authenticated` needs the runner suffix on every line AND `session_bound`.
Case lists are versioned (`KIT_CASES` in the parser, `KIT_REQUIRED` in `matrix_check.py`):
0.2.0 logs still check against their 11 cases.

**Place builder** (review fix 7): refuses (exit 2) when `out/` or the target is a symlink or
junction, wherever it points (stricter than "resolves outside the package"): `fsutil
reparsepoint query` on Windows (tested with a junction), `test -L` elsewhere (not tested: no
Mac/Linux here). If the check cannot run, the build is refused.

## Limits / not done

- **Engine evidence is one run of each kit** (0.2.0: 10/11; 0.3.0: 18/18, desktop Studio only).
  The `slow` fixture (a copy of the
  character without its Humanoid becomes `Player.Character`, the Humanoid is parented back
  later) is a test fixture, not the engine's own respawn; whether the client never sees the
  Humanoid early is reported per run (`gap=yes|no`).
- **One re-assert frame only** (spec rule 5). A camera script writing on later frames wins;
  the kit's `f10` check reports that as FAIL.
- **One singleton per ModuleScript.** Two copies of the module (e.g. a cloned ModuleScript) do
  not coordinate (`module_rerequire` documents this).
- No queue for busy acquirers (v0): a caller that wants to wait listens to `Changed`
  (`queued_interrupt`). CameraLease is cooperative: a plain script writing the camera every
  frame wins while it runs (`competing_writer`). No server side. `guiObject` may be a `LayerCollector`
  (Enabled) or a `GuiObject` (Visible); the spec only names the first.
- The `--!nonstrict` header: type annotations are present but no Luau type checker was run.
