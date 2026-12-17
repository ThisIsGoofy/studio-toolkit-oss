# Roblox demos (offline)

Five reproducible demonstrations of the toolkit's Roblox tools. Each one regenerates everything
from nothing with **one command**, uses only original synthetic inputs it generates itself, writes
an offline report page (`out/index.html`, inline SVG, no network, no CDN), and checks its own
expected outcome: exit 0 when every check held, 1 when one did not, 77 when Lune is missing.

> **Offline results are not Roblox engine measurements.** Every demo runs on this computer with
> Python and Lune. None opens Roblox Studio, opens an existing place, uploads or publishes
> anything. They show what the tools report on generated inputs, and the pages say so.

| Demo | Command (from the repository root) | What it shows |
|---|---|---|
| [inspection](inspection/README.md) | `python demos/roblox/inspection/run.py` | Roblox Inspector `stats`/`assets`/`bounds` and `place_diff.py` on a place before and after a merge; top-down bounds map and diff table |
| [camera-conflict](camera-conflict/README.md) | `python demos/roblox/camera-conflict/run.py` | A cutscene and a boss intro fighting over the camera, with and without CameraLease, in the fake engine; timeline of holder and camera state for every end path |
| [motion-conformance](motion-conformance/README.md) | `python demos/roblox/motion-conformance/run.py` | A motion spec compiled with `tig-motion`, three synthetic TweenTrace dumps (correct, 60 ms late, wrong easing), `tig-motion conform` verdicts and curves |
| [asset-validation](asset-validation/README.md) | `python demos/roblox/asset-validation/run.py` | Generated GLB/OBJ/PNG at and over the documented limits, `tig-asset check`, readiness board with REPORTED/INFERRED labels and source links |
| [studio-skills](studio-skills/README.md) | `python demos/roblox/studio-skills/run.py` | Every skill's `examples/dry_run.py`: the commands it ran, the evidence records it wrote, and `tig-evidence verify` on each |

## Setup

- Python 3.12 with numpy and pytest. The packages do not need installing: the demos call the
  public command lines as `python -m <package>` with `PYTHONPATH` pointing at `python/*/src`
  (the same entry functions `pip install -e` exposes as `tig-*`).
- `TIG_LUNE` = the Lune 0.10.5 binary (inspection, camera-conflict, studio-skills).
- studio-skills also runs the skills' dry runs, which need bash (Git Bash on Windows; `TIG_BASH`)
  and ffmpeg/ffprobe (`TIG_FFMPEG`, `TIG_FFPROBE`).

Run them all as a test: `python -m pytest demos/tests/test_demos_roblox.py -q`.

## Files

- `<demo>/run.py` the single command; `<demo>/README.md` what it shows, proves and does not prove.
- `<demo>/out/` everything generated (git-ignored, deleted and rebuilt on each run):
  `index.html`, the tool outputs, `demo-status.json` (checks and commands).
- `<demo>/preview.svg` the one committed preview (under 300 KB). It is rewritten only with
  `--update-preview`, so a normal run never changes tracked files. It is SVG because the ffmpeg
  build used here cannot read SVG to make a PNG.
- `_shared/demolib.py` shared helpers (running tools, checks, HTML).
