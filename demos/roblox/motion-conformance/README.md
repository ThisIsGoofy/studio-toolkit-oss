# Motion conformance: a spec, three recordings, three verdicts

**Command:** `python demos/roblox/motion-conformance/run.py` (no Lune needed). Report: `out/index.html`.

## What you see

A 3 x 3 grid: rows are the motions (`button.press`, `panel.open`, `toast.in`), columns the dumps
(correct, 60 ms late, wrong easing). Each chart draws the **expected** curve from the spec (dashed)
and the **recorded** frames from the dump, coloured by the `tig-motion conform` verdict. A table
gives every step's verdict, start and end errors and checks; the spec and the compiled
`MotionTokens.luau` are shown too.

## How it is made

`playground-ui.motion.json` (original, kid-friendly UI) is validated and compiled with
`tig-motion`. `gen_dumps.py` writes three dumps in the documented `tig.tweentrace-dump/v0` format
(`F`/`C`/`M` rows, see `luau/tweentrace/README.md`) with its own easing formulas: correct; every step
60 ms late (marker on time); every step Linear instead of its easing. Then `tig-motion conform`
runs for every motion in every dump.

## What it proves, and what not

- Proves: on these synthetic dumps, conform PASSes the correct recording, FAILs the late one with a
  start error within one 60 fps frame of the injected 60 ms, and FAILs the wrong easing on value
  checks only.
- Does not prove: anything about Roblox's tween engine or frame timing. The dumps say
  `device_class: desktop-studio` only because the format requires a device class; they carry
  `meta.synthetic: true` and were **never recorded in Studio**. These are **offline results, not
  Roblox engine measurements**. Back easing constants are INFERRED by the toolkit.
