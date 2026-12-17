# RUNBOOK: CameraLease runtime check (owner-attended)

**Status:** kit 0.2.0 ran once (Studio 0.751, session e6286356, 2026-12-16: 10 PASS, 1 FAIL
`respawn`). Kit 0.3.0 (18 cases, the respawn fix) ran once (session 6f9a87c3): 18 PASS, 0 FAIL;
parser status `partial` (log file, unauthenticated by design). Steps
marked *(verify)* are Studio UI details to check against the current Studio.

**Time:** about 10 minutes. The run itself takes about 30–60 s after Play.

## Rules

- Open **only the newly generated place** `out/camera-lease-kit.rbxl`. Never open or copy the
  kit into an existing game.
- Do not publish anything.

## 1. Build the place (a helper or the owner, 1 min)

From `luau/camera-lease/` in a terminal:

```
lune run tests/run_all.luau                                   # expect "N passed, 0 failed"
lune run kit/build_place.luau out/camera-lease-kit.rbxl --overwrite
```

## 2. What the owner does (5 min)

1. Open Roblox Studio, then **File > Open from File…** *(verify)* and pick
   `luau/camera-lease/out/camera-lease-kit.rbxl`.
2. Open the **Output** window (View/Window menu *(verify)*) and clear it.
3. Press **Play** (F5). Do not touch the mouse or keyboard. The camera will move around, a
   small "Camera test dialog" box appears and disappears (twice), and the character respawns
   about seven times; twice it stands without moving for a few seconds (its Humanoid is held
   back on purpose) and once it disappears briefly. That is the kit, not a bug.
4. Wait for the Output line `CameraLeaseKit: session … finished: N passed, M failed`
   (about 30–60 s).
5. Copy all the Output text into a file, for example `luau/camera-lease/out/run1.txt`
   (UTF-8), **with the context column shown**: each kit line must end with
   `- Client - CameraLeaseKitRunner:<line>` *(verify where Studio's Output shows the source)*.
   Only that suffix proves the line came from the kit's runner. *(If select-all + copy does not
   work, the newest Studio log file — `%LOCALAPPDATA%\Roblox\logs` on Windows,
   `~/Library/Logs/Roblox` on Mac — still shows what happened, but a log file does not say which
   script printed a line: the parser marks it `UNAUTHENTICATED_SOURCE`, exit 3, and it never
   counts as a pass.)* Clear the Output before Play: a copy with two sessions is never COMPLETE.
6. Press **Stop**.

## 3. Run the parser

From `luau/camera-lease/`:

```
python parser/clease_parse.py out/run1.txt                       # short summary
python parser/clease_parse.py out/run1.txt --json --out out/run1.matrix.json
```

- Exit 0: every case present. Read `all passed` / `result.all_passed` for the verdict.
- Exit 3 (`partial`): a case or the `_done` line is missing (the copy was cut, or the run was
  stopped early). Re-run or use the log file; never edit the log.
- Exit 2: the file path is wrong.

Keep together as evidence: the place file's SHA-256, the raw output file, the matrix JSON,
the Studio version. Logs print the character as `LocalCharacter.…`, not the username.

## What each line means

Kit 0.3.0 lines start with `nonce=<32 hex>` (the same in every line of one run). The first 11
cases are the kit 0.2.0 cases, unchanged, so their rows compare 1:1 with the 2026-12-16 run;
then 7 new ones; `destroyed` always runs last.

| Case | Meaning (PASS) |
|---|---|
| `complete`, `skip` | cutscene released / skipped: camera back inside `Released` and after |
| `preempt` | a higher priority lease takes over; its release restores the ORIGINAL camera |
| `busy` | lower and equal priority acquires are refused; the holder keeps writing |
| `timeout` | the lease's timeout ends it and restores |
| `double_acquire` | same owner twice returns the same lease; a second release is a no-op |
| `gui_disabled`, `gui_removed` | the bound dialog closing ends the lease and restores |
| `respawn` | the character respawns during a `releaseOn respawn` lease; inside `Released` the subject is already the NEW Humanoid (the 2026-12-16 FAIL) |
| `camera_replaced` | `workspace.CurrentCamera` is swapped; the restore lands on the new camera |
| `queued_interrupt` | a waiting lower-priority lease acquires when the holder's dialog closes, and restores the original camera |
| `respawn_held_timeout` | a lease without `releaseOn respawn` survives a respawn; its timeout restores the new Humanoid |
| `respawn_twice` | two respawns back to back: one `respawn` end, newest Humanoid afterwards |
| `timeout_during_respawn` | the timeout fires while the new character has no Humanoid: `restore=pending/pending`, then `settled=done`; needs `gap=yes` |
| `competing_writer` | another script writes the camera every frame: the release still restores at once, the module does not keep fighting afterwards (`held_seen_fov`, `f1_seen_fov` are what the writer showed) |
| `preempt_during_respawn` | while a lease waits for the new Humanoid, a higher priority lease preempts it: `preempted`, never a late `respawn`; needs `gap=yes` |
| `release_no_character` | released while the player has no character: `restore=pending/pending`, then the next Humanoid is set (`settled=done`) |

`CLEASE|<case>|PASS|…` or `FAIL|problems=…`: while the lease is held, each case first reads
the camera back after its setters and on the next frame (`held`, `held+1`) to prove the cutscene
state really reached the camera. Then the kit compared CameraType,
CameraSubject and FieldOfView with the values before the case, inside the `Released` handler
(`sync`), on the next frame (`f1`) and ten frames later (`f10`). A FAIL names which check and
which property differed.

## Known risks (unverified)

- The default camera scripts may write on frames after the one re-assert frame; that shows as
  an `f1`/`f10` FAIL and is a real finding, not a kit bug.
- In `respawn` the new Humanoid arrived after `CharacterAdded` (measured 2026-12-16). Since the
  fix the lease waits for it (at most 2 s) before ending; the detail shows `respawn_wait=<s>`.
- `timeout_during_respawn` / `preempt_during_respawn` FAIL with `setup:` and `gap=no` when the
  kit's `slow` fixture did not keep the Humanoid away (or the respawn came after the timeout):
  that is a kit-fixture finding, not a CameraLease result. Report it as such.
- The `slow` fixture parents a copy of the character without its Humanoid; if Studio reacts
  oddly (character falls apart, an error from the Animate script) note it: it lasts 3 s.
- Parser for kit 0.3.0: a line without the run's nonce is not counted (`NONCE_MISMATCH`). A log
  file is still never a pass, nonce or not (see README, "Session nonce").
- `camera_replaced` swaps `workspace.CurrentCamera` on the client; the default camera scripts
  are expected to adopt the new camera.
