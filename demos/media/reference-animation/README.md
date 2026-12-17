# Reference vs candidate UI animation (media-core `motion-events`)

![Reference (blue frame) and candidate (orange frame) contact sheets, every frame from 0.46 s to 1.24 s](preview.png)

## What you are looking at
Two 2-second clips (640x360, 50 fps, lossless FFV1) of the same yellow UI card sliding 400 px to the right.
The **reference** starts at 0.50 s with an ease-out cubic curve. The **candidate** has a planted **40 ms late
start** (0.54 s) and a different, overshooting ease-out-back curve. Every frame is drawn with numpy, so the card's
true position in each frame is known exactly. media-core's `motion-events` measures both clips without being told
any of this; the report (`out/index.html`) shows the two contact sheets side by side and a hand-written SVG timing
chart: the drawn positions (ground truth), the measured motion intervals, and the measured start difference.

## Command
From the repository root, with Python 3.12+ and numpy, and ffmpeg/ffprobe on `PATH` or in `TIG_FFMPEG` / `TIG_FFPROBE`:

```
python demos/media/reference-animation/run.py              # writes out/ (git-ignored), exit 0 = all checks pass
python demos/media/reference-animation/run.py --update-preview   # also refreshes preview.png
```

About 3-5 s. Open `demos/media/reference-animation/out/index.html` in any browser (works offline).

## What the numbers prove
- For each clip, the number of motion events and the start and end of each one equal the first and last frame in
  which the drawn card really moved, within 1 ms (times are frame PTS, so they are exact here).
- The measured start difference equals the planted 40 ms within 1 ms; the difference in visible-motion length
  equals the ground truth within 2 ms. The script exits 1 if any check is off by more than its tolerance.

## What they do not prove
- `motion-events` reports intervals, not positions: the curves in the chart are the generator's data, not a
  measurement of the easing.
- The clips are lossless and noise-free, so a 1-pixel step is detectable with `--threshold 2 --grid 16`. On
  compressed or real footage the threshold must be higher and small tail movements can be missed.
- A late start shows up as a late *first visible change* only when the animation moves about a pixel or more in its
  first frame; a slow ease-in would be measured later than it was scheduled.
