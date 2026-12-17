# RUNBOOK: TweenTrace feasibility session

**Status:** run three times in desktop Studio 0.751 on Windows 11 (2026-12-16, Play pressed by the
owner); the final run (session 6b2306929799, v2 tween probe) gave PASS 32, FAIL 10, INCOMPLETE 1,
NO_DATA 1 of 44 with `criteria.json` unchanged. Results and the time-base analysis:
`docs/measurements/tweentrace-timing.md`. The emulator and physical-phone steps below have not
been run.

Click paths come from create.roblox.com/docs pages read on 2026-12-16 (Studio testing modes,
Output window, Device Simulator, Debugging). Studio's UI changes often: every step marked
**(verify in current Studio UI)** must be checked on screen.

## Owner time

| Pass | Your hands-on time | Wall-clock time | What only you can do |
|---|---|---|---|
| Desktop (all 44 scenarios) | **about 2 minutes** | about 5–8 minutes | press Play, then Stop |
| Device emulator (13 scenarios) | about 5 minutes the first time, then 2 | about 5 minutes | turn the emulator on, pick a phone, Play, Stop |
| Physical phone (optional) | 30–45 minutes | 45–60 minutes | decide to publish, play on the phone, save the phone's log |

Scenario time is 70 s (desktop) and 25 s (representative set), computed from the scenario list.
Printing the results, Studio's start-up and the pauses between scenarios come on top; those parts
are estimates, not measurements.

## Before the first session (once)

- **Lune** and **Python 3** (with numpy) must be installed. Tell the launcher where they are with the
  environment variables `TIG_LUNE` and `TIG_PYTHON`, or have `lune` and `python` on PATH.
  The launcher checks first that this Python can import numpy and the analyzer; if it cannot, it
  stops with exit 4 **before** building the place or opening Studio, and names `TIG_PYTHON`.
  Relative `-Log`/`-Out` (`--log`/`--out`) paths are taken from the folder you start it in.
- Run the offline tests once (optional, 1 minute), from `luau/tweentrace/`:
  `lune run tests/run_all.luau` and, in `analyzer/`, `python -m pytest -q`.
- Read `analyzer/criteria.json`. Every pass/fail limit has a value and a `_why_` line. The keys in
  `owner_may_change` are your choice: change them **before** the session, never after seeing results.

## Rules for every session

- The launcher opens **only the newly built place** (`out/tweentrace-<pass>.rbxl`). Never open,
  copy into or test in an existing game or place.
- Nothing is published, except in the optional phone pass, and only with your explicit yes for that
  one action (a private test experience, never public).

## Desktop pass: one command and one key

Windows, from `luau/tweentrace/` in PowerShell:

```
powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1
```

(`-ExecutionPolicy Bypass` lets this one PowerShell process run the unsigned script; it does not
change any setting.)

macOS, from `luau/tweentrace/` in Terminal:

```
sh launch.sh
```

What happens:

1. The launcher builds `out/tweentrace-desktop.rbxl` and prints its full path on the `PLACE:` line.
2. Windows: it starts Roblox Studio itself (`RobloxStudioBeta.exe -task EditFile -localPlaceFile
   "<place>"`), using `TIG_STUDIO` if you set it to the full path of `RobloxStudioBeta.exe`, else
   the newest one under `%LOCALAPPDATA%\Roblox\Versions`. If it finds none, it says so: open the
   printed path in Studio with **File > Open from File…**; the launcher keeps waiting for the run.
   macOS: it opens the file with the program your Mac uses for `.rbxl` files. Sign in to Studio
   if it asks. Path options (`-Out`, `-Log`, `-Lune`, `-Python`) must not end with `\` or
   contain `"` (refused, exit 2: Windows PowerShell 5.1 would split them).
3. **Your one step: press Play (F5)** once the place has loaded. On a Mac, check the key in the
   Test tab. Do not use **Run** (F8): it has no player, so the runner would not start. **(verify in
   current Studio UI: the Test tab's Play button.)**
4. Leave the mouse and keyboard alone. The Output shows `TweenTrace: [i/44] <scenario> running`
   for each scenario and ends with `TweenTrace: session <id> finished, … You can press Stop.`
5. Press **Stop** (Shift+F5). The terminal shows `DONE` and the paths of the files it wrote.

The launcher waits up to 30 minutes for the session to finish (`-Timeout` / `--timeout` seconds to
change this). The Output window does not need to be open: the collector reads Studio's log file.

## Emulator pass

```
powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1 -Pass emulator
sh launch.sh --pass emulator
```

The place is built with `DeviceClass = emulator` and the representative set (13 scenarios), so
you do not change any attribute. What stays manual, and why:

1. **Turn the device emulator on** (the first time only, if its toolbar is missing): File > Beta
   Features > **New Device Simulator**, then restart Studio. **(verify in current Studio UI: the
   docs call it a beta, so its place may have moved.)** No public API can switch the emulator on
   from a script.
2. **Pick a phone** in the toolbar above the 3D view (**Phone**, then the device chip). Write down
   the device name: the report cannot see which model was emulated. **(verify in current Studio UI.)**
3. Press **Play (F5)** and then **Stop**, as on desktop.

Emulator results are always labelled emulator. They say nothing about real phones.

## Physical phone pass (optional, needs your yes)

```
powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1 -Pass physical
sh launch.sh --pass physical
```

This builds `out/tweentrace-physical.rbxl` (labelled physical, representative set) and stops. It
never opens or publishes anything. What stays manual, and why:

1. **Publishing is your decision.** A phone runs the Roblox app, not Studio, so the place must be
   published to a private test experience. Only you can say yes to that, each time. **(verify the
   current publish steps on create.roblox.com/docs.)**
2. **Playing on the phone.** Join the private experience on the phone and wait about a minute.
3. **Getting the phone's log.** The Roblox debugging guide says phone logs come from the
   **Console** app (iOS, with a Mac) or **Logcat** (Android). Save the log to a file on the computer.
   The kit has no way to reach into a phone.
4. Collect it: `launch.ps1 -Pass physical -Log <saved log>` or
   `sh launch.sh --pass physical --log <saved log>`. A run labelled physical that turns out to have
   run in Studio is refused (`DEVICE_LABEL_CONTRADICTED`).
5. Afterwards, make the test experience private again or remove it, as you decide.

## What the results mean

The launcher's last line, and its exit code:

| Last line | Exit | Meaning | What to do |
|---|---|---|---|
| `DONE: all scenarios collected` | 0 | Every scenario's data arrived complete (CRC-checked) and was analyzed | Read the summary |
| `PARTIAL: …` | 3 | Some scenarios failed in the runner, lost lines, or Play stopped before `TTRACE-DONE` | The summary's "Problems" list names them; re-run that pass |
| `COLLECT FAILED (exit 2)` | 2 | No session found before the timeout, a label contradiction, or the report files already exist | Read the message. Re-run, or delete the old results first |

Files in `out/results/`, named after the session id:

- `…-summary.md`: the short report. Start here.
- `…-report.json`: everything measured, per scenario and per tween.
- `…-chunks.txt`: this session's lines cut from the Studio log. `python -m tweentrace_analyzer
  analyze` on it gives the same analysis again, so it is the raw evidence to keep.
- `…-evidence-draft.json`: a draft `tig.evidence-record/v0` (claim, metrics, artifact hashes, the
  collect receipt). It is marked DRAFT: `record_id` and `build` are filled in by `tig-evidence new`.

Verdicts per check: **PASS** and **FAIL** compare a measured number with `criteria.json`.
**NO_DATA** (nothing to measure, e.g. no rounding probe), **NOT_SET** (a limit you set to null)
and **INCOMPLETE** are never a pass.

What to look at first:

1. `start_error` / `end_error`: is the first change one frame after `Play()`, or the same frame?
   The limit is 1 frame at that run's measured median frame time.
2. `value_error_*`: how far the recorded values are from the engine's own `GetValue` curve.
   UDim offsets are whole numbers in the engine, so they are judged against the curve rounded the
   engine's way (`offset_int_aware`, rule from the runner's probe in `meta.offset_probe`).
3. `stall_frames`: a steady one-frame lag in every tween points at when the engine advances tweens
   compared with the render step.
4. `memory_cap`: must overflow at exactly 500 rows (that is its test).
5. `overhead_*`: recorder cost per frame at 10/50/200 tracked properties, against the recorder-off
   baseline.

## Known risks (not yet seen in Studio)

- **Log folder.** The debugging guide names `%LOCALAPPDATA%\Roblox\logs` (Windows) and
  `~/Library/Logs/Roblox` (Mac). If Studio writes elsewhere, the launcher times out; point the
  collector at the right place with `python -m tweentrace_analyzer collect --log-dir <folder>`
  (or `--log <file>`) from `analyzer/`.
- **Does Studio's log hold every printed line?** Not documented. If lines are dropped, the affected
  scenarios show `RUN_UNREADABLE` (missing chunk, CRC mismatch) and the run is PARTIAL, never a
  silent pass. Then lower `ChunkPause` on the runner (more pauses while printing) or run fewer
  groups (`Groups` attribute, e.g. `overhead`).
- **Lines printed twice** (if a log repeats output word for word) are ignored; two different
  payloads for one chunk are refused.
- **Output volume.** `overhead.props_200` prints several thousand lines (estimate). Printing happens
  after each recording stops, so it does not disturb the measured frames.
- **Reading `AbsoluteSize`** inside the render step may force a layout pass; compare the
  `nested_uiscale` callback times with the overhead runs.
- **Tween Conflict on one property (for Motion Specs).** Motion Specs plays every step of a motion at once, so a later step on the same property (for example `button.press` step 2, DelayTime 0.08) is created while step 1 still runs. Roblox's TweenBase docs do not say whether the delayed tween takes over that property at `Play()` or only after its delay. If it takes over at `Play()`, step 1 never runs. To check in the same blank place: play two tweens on one Frame's Size (the second with DelayTime 0.1), record with TweenTrace, and see whether the first tween's motion appears in the trace. Record the result with `tig-evidence` as an observation. Not run yet.
