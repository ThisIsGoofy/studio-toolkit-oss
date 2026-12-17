# Spec: CameraLease (Stream G), v0

**Audience:** the implementer of `luau/camera-lease/`.

**Public docs you may use:**
- create.roblox.com/docs: Camera, CameraType, CameraSubject, FieldOfView, CFrame, Humanoid.Died, Player.CharacterAdded, RunService, BindToRenderStep, GuiService;
- Lune docs, for the offline tests.

## 1. Problem
Several scripts write `Camera.CameraType`, `CFrame`, `CameraSubject` and `FieldOfView`. Cutscenes leave the camera stuck after a skip, a respawn, a timeout or an overlap with another cutscene.

**CameraLease** gives one owner at a time, by priority, and is required to restore the camera on every end path. (This is the design requirement; what was actually measured is on `docs/products/camera-lease.md`.)

## 2. API (client-side ModuleScript, pure Luau, strict types where practical)
```lua
local CameraLease = require(path.CameraLease)
local lease, err = CameraLease.acquire({
  owner = "IntroCutscene",          -- string, required
  priority = 50,                     -- number, higher wins; ties: the current holder keeps it
  timeout = 12,                      -- seconds, optional; auto-release with reason "timeout"
  releaseOn = {"respawn", "guiClosed"}, -- optional triggers
  guiObject = someScreenGui,         -- needed when "guiClosed" is used (Enabled=false or removed)
  fov = 60,                          -- optional; the FieldOfView set while held
})
-- lease:setCFrame(cf), lease:setSubject(inst), lease:setType(enum), lease:setFov(n)
-- lease:release(reason?)            -- idempotent
-- lease.Released: signal(reason: string)
-- CameraLease.current(): {owner, priority, since} | nil
-- CameraLease.Changed: signal(info)
```

**Rules:**
1. **Snapshot.** The first lease to acquire while nothing is held snapshots `CameraType`, `CameraSubject`, `FieldOfView` and, when the CameraType is Scriptable, the `CFrame`. Restoring returns to this snapshot when the **last** lease ends.
2. **Preemption.**
   - A higher priority preempts: the old holder gets `Released("preempted")`, and its writes become no-ops that return false.
   - A lower or equal priority gets `nil, "busy"` (no queue in v0).
3. **Single writer.** Only the current holder's setters write. Every write is checked against the holder token, so a released handle can never write.
4. **End reasons:**

| Reason | When |
|---|---|
| `released` | The holder called `release` |
| `skipped` | The holder called `release("skipped")` |
| `preempted` | A higher priority acquired |
| `timeout` | The lease timed out |
| `respawn` | `CharacterAdded` fired, or the camera instance was replaced |
| `guiClosed` | The GUI was disabled or removed |
| `destroyed` | The module was torn down |

5. **Restore timing.**
   - Restoration happens synchronously in `release`, and is re-asserted on the next render step for one frame, in case the default camera scripts write in the same frame.
   - If `workspace.CurrentCamera` was replaced, the restore applies to the new camera, with `CameraSubject` defaulting to the current Humanoid when the snapshot's subject has been destroyed.
6. **Double release / double acquire by the same owner:**
   - Releasing twice is a no-op.
   - An owner acquiring again while it holds the lease gets the existing lease back (`err = "already_held"`). It never takes a second snapshot.
7. **No yields inside the API.** No global state other than the module's own singleton, which has `CameraLease._resetForTests()`.

## 3. Engine adapter
All engine access goes through a small adapter interface (camera getter, signals, render step and clock). The tests use a fake engine. The real adapter wraps Roblox services.

## 4. Tests

**Offline: Lune with a fake engine, `luau/camera-lease/tests/run_all.luau`.** Required:

| Test | Criterion |
|---|---|
| `restore_after_complete` | Camera state restored |
| `restore_after_skip` | Camera state restored |
| `restore_after_timeout` | Fake clock advanced → restored |
| `preempt_restores_to_original_snapshot_not_intermediate` | Restore goes to the first snapshot, not to an intermediate state |
| `lower_priority_busy` | A lower priority gets `busy` |
| `released_handle_cannot_write` | Setters on a released handle do nothing |
| `respawn_replaced_camera` | A new camera instance gets the restore; a destroyed subject falls back to the Humanoid |
| `gui_closed` | Both disabled and removed |
| `double_release_and_double_acquire` | Rule 6 holds |
| `fov_single_writer` | Only the holder writes the FOV |
| `events_order` | `Released` fires before `Changed`, with the right reasons |
| `no_leaked_connections_after_release` | Count connections in the fake |

**Runtime kit (prepared, not run): `luau/camera-lease/kit/`.**
- A Lune `build_place.luau` writes a **new** blank place with a test LocalScript.
- The script runs every end path automatically on Play: complete, skip, preempt, respawn (it calls `LoadCharacter` server-side through a test RemoteEvent in the kit), timeout, double acquire, GUI close.
- After each one, it checks CameraType, Subject and FOV on the next frame and prints `CLEASE|<case>|PASS/FAIL|details`.
- A Python parser (stdlib) turns the Output or Studio log into a JSON matrix.
- A `RUNBOOK.md` says what the owner does: open the place, press Play, wait, run the parser.

## 5. Deliverables
- `luau/camera-lease/`: `src/CameraLease.luau`, `src/RobloxAdapter.luau`, tests, kit and README.
- an internal stream report (not published).
- The README includes the end-path matrix with each path's status: offline-tested, or runtime NOT RUN.
