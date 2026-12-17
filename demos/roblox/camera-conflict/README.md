# Camera conflict: cutscene vs boss intro, with and without CameraLease

**Command:** `python demos/roblox/camera-conflict/run.py` (needs `TIG_LUNE`). Report: `out/index.html`.

## What you see

A timeline per run (30 frames per fake second): **holder** (who holds the camera:
`CameraLease.current()`, or without CameraLease every system that believes it drives it),
**camera** (player camera / cutscene shot / boss shot, read from the fake camera after each render
step), **problem** (frames where the two disagree) and **FOV**. A badge says whether the camera was
restored. Below, each run's events (acquires, lease end reasons, hand-backs).

Runs: a treasure-chest cutscene and a giant-snail boss intro overlapping **without** CameraLease
(each system snapshots and puts back on its own: the camera ends stuck), the same schedule **with**
CameraLease (the boss intro preempts), and one run per end path: released, timeout, respawn,
destroyed.

## How it is made

`sim.luau` requires the module (`luau/camera-lease/src/CameraLease.luau`) and the package's offline
fake engine (`luau/camera-lease/tests/_fake.luau`, documented in the CameraLease README), uses only
the documented API (`acquire`, the lease setters, `release`, `Released`, `Changed`, `current`,
`destroy`, `_resetForTests`) and prints one JSON timeline. `run.py` judges every frame itself.

## What it proves, and what not

- Proves, **in the fake engine only**: on release, preemption (then release), timeout, respawn and
  destroy, CameraType, CameraSubject and FieldOfView are back to the original snapshot on the first
  frame after the end (after a respawn, the subject is the new Humanoid); a preempted lease's writes
  are refused; nothing is left connected; and the hand-written version leaves the camera stuck.
- Does not prove: anything about Roblox's own camera scripts, deferred signals, frame timing or the
  real `CharacterAdded` order. This is **offline, not a Roblox engine measurement**. The CFrame is
  only restored when the snapshot was Scriptable (spec rule); the runtime kit has not run in Studio.
