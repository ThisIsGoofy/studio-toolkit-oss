---
name: measure-ui-motion
description: Measure a Roblox UI motion (panel open, button press, toast, unlock pop) against its motion spec with TweenTrace and tig-motion conform, and report the numbers with the device class. Use when someone claims a UI animation is correct, smooth, fixed or matches the spec, before calling a motion done, and when a motion token changes. Never says "smooth" without numbers.
---

# Measure UI motion

Turn "the panel opens nicely" into measured start/end/value errors, per step, on a named device
class, judged against the tolerances in a `*.motion.json` spec.

## What counts as proof

| Proof | Not proof |
|---|---|
| `tig-motion conform` verdict `PASS` on a TweenTrace recording whose `device_class` is recorded, with the per-step numbers | "Looks smooth", a screenshot, a GIF, the code calling `TweenService:Create` |
| A `FAIL` with numbers (it is a result; report it) | A recording from one device class reported as another |
| `tig-media motion-events` start/end on a captured video, for timing only | Video timing presented as an easing check |

`NO_DATA`, `INCOMPLETE` and `END_NOT_RESOLVED` are **not** passes.

## Steps

Run in bash (e.g. Git Bash on Windows) from your project's root; Windows PowerShell 5.1 is not
supported for these command sequences. `${CLAUDE_SKILL_DIR}` is this skill's folder, `$TIG_TOOLKIT`
the toolkit checkout (see the toolkit's skills/README.md). `<run>` names this run's folder under the ignored `out/`.
Install once:
Quote every path placeholder you fill in (`"out/<run>/a b.json"`): a path with a space or a
shell character must stay one argument.

```bash
pip install -e "$TIG_TOOLKIT/python/motion-specs" -e "$TIG_TOOLKIT/python/evidence" -e "$TIG_TOOLKIT/python/media-core" -e "$TIG_TOOLKIT/luau/tweentrace/analyzer"
```

1. Make the run folder and check the spec (every error is listed in one pass):
   ```bash
   mkdir -p out/<run>
   tig-motion validate <spec.motion.json> --json
   ```
2. Record. In Studio, play the motion through `Motion.luau` with a TweenTrace recorder
   (`motion:play(name, frame, { trace = recorder })` writes the `motion:<name>` marker) and save
   the Output text as `out/<run>/<motion>-output.txt` (full sessions: toolkit `luau/tweentrace/RUNBOOK.md`).
   Check the recorder itself:
   ```bash
   python -m tweentrace_analyzer analyze out/<run>/<motion>-output.txt --json > out/<run>/<motion>-recorder.json
   ```
3. Judge it (exit 7 on FAIL; `--child-index K` for `children` steps, `--run ID` when several
   runs played it):
   ```bash
   tig-motion conform <spec.motion.json> --motion <motion> --dump out/<run>/<motion>-output.txt --json --fail-on-fail > out/<run>/<motion>-conform.json
   ```
4. Report the numbers and check the label against the recording (exit 7 when they disagree,
   e.g. a synthetic or Lune recording offered as `PLAYED`). Pick source and label for THIS run:
   ```bash
   python "${CLAUDE_SKILL_DIR}/scripts/motion_summary.py" out/<run>/<motion>-conform.json --dump out/<run>/<motion>-output.txt --source <studio|emulator|device|offline> --label <PLAYED|EMULATOR|SIMULATED>
   ```
   Quote: motion, device class, verdict, start/end error in ms, value error, frame resolution.
5. Video only (no TweenTrace): timing of the visible change, PTS-exact:
   ```bash
   tig-media motion-events <capture.mp4> --region <x0,y0,x1,y1> --json > out/<run>/<motion>-video-events.json
   ```
6. Record the evidence: a receipt of the same conform command (its `stdout_sha256` equals the
   conform file's hash), then the record:
   ```bash
   tig-evidence run-receipt --out out/<run>/<motion>-receipt.json -- python -m motion_specs conform <spec.motion.json> --motion <motion> --dump out/<run>/<motion>-output.txt --json --fail-on-fail
   tig-evidence new --claim "<motion> <PASS|FAIL> vs <spec>, <device class>: end error <n> ms" --kind measurement --status <verified|experimental> --label <PLAYED|EMULATOR|SIMULATED> --device-class <desktop|emulator|physical|ci> --metric end_error_ms <n> ms --tolerance end_error_ms=<tol> --root . --artifact out/<run>/<motion>-conform.json --artifact out/<run>/<motion>-output.txt --artifact <spec.motion.json> --receipt out/<run>/<motion>-receipt.json --out out/<run>/<motion>-record.json
   tig-evidence verify out/<run>/<motion>-record.json --root . --check-build
   ```

## Evidence labels (the operator picks per run)

| Recording | `--source` | `--label` | `--device-class` |
|---|---|---|---|
| Studio Play on the PC (`desktop-studio`) | `studio` | `PLAYED` | `desktop` |
| Studio device emulator (`emulator`) | `emulator` | `EMULATOR` | `emulator` |
| A real phone or tablet (`physical`) | `device` | `PLAYED` | `physical` |
| Synthetic or Lune recording | `offline` | `SIMULATED` | `ci` or `desktop` |

Not recorded yet: `--status experimental --label NOT_TESTED --device-class none`. `verify` exits
3 with `claim_verified: null` (no media verifier is registered): the record proves the files'
identity, not the claim. Logs can be edited: the label guard catches mislabelling, not forgery.

## Failure modes, reported honestly

- Analyzer missing: conform exits 4. Report "not measured", not "passed".
- Several candidate runs or device classes in one file: refused. Pick one with `--run`.
- Recorder overflow: exit 3, `partial`. Re-record with a larger `maxRows`.
- `EASING_INFERRED` warning (Back, Elastic, Exponential): constants are inferred; quote it.
- `OFFSET_ROUNDING_UNDECLARED`: pass `--offset-rounding` only if you measured the rule.

## Out of scope

Taste (whether it feels good), 3D or character animation, VFX, frame-rate performance, and
choosing tolerances (the spec owns them). Dry run of these exact steps on generated recordings:
`python "$TIG_TOOLKIT/skills/measure-ui-motion/examples/dry_run.py"`.
