# Trailer clip: video and audio analysis (media-core + video-mcp)

![Frames every 0.5 s of the synthetic clip](preview.png)

## What you are looking at
A 9-second synthetic clip built like a tiny trailer (640x360, 30 fps, FFV1 + 48 kHz PCM):
two moving `testsrc2` patterns with a **hard cut** at 2.0 s, a **black gap** 4.0-5.0 s, a **frozen picture**
5.0-7.0 s that then moves again, and a small corner light that **flashes** six times. Each flash has a **beep sound
effect** (1 kHz, 120 ms) planted **60 ms late**; the first four beeps are **24 dB quieter** than the last two.
No music. The report (`out/index.html`) has a timeline SVG with the ground truth (grey) above each measurement
(colour), the contact sheet, the A/V offset per flash and the loudness numbers.

Tools used (public interfaces only): media-core `scan`, `motion-events` (flash light region), `av-offset`
(visual times from that `motion-events` JSON), `onsets --all`, `loudness` (whole clip and two sample-exact
sections), `true-peak`, `sheet`; video-mcp over MCP stdio for `scenes`, `black_frames`, `frozen_frames`.

## Command
From the repository root, with Python 3.10+ and numpy, and ffmpeg/ffprobe on `PATH` or in `TIG_FFMPEG` / `TIG_FFPROBE`:

```
python demos/media/video-audio-analysis/run.py                   # exit 0 = all checks pass
python demos/media/video-audio-analysis/run.py --update-preview  # also refreshes preview.png
```

About 6-8 s. Open `demos/media/video-audio-analysis/out/index.html` (works offline).

## What the numbers prove (tolerances in the report)
- Frame count, constant frame rate and no timestamp discontinuities (`scan`).
- The three hard cuts (2.0, 4.0, 5.0 s), the black segment and both frozen segments (the black gap is also a frozen
  picture) are found on the right frames, within one frame (34.3 ms); the "picture resumes" moment is not a cut.
- The six flashes are found PTS-exactly (1 ms); the six beep onsets within 2 ms; the A/V offset at every flash is
  +60 ms within 2 ms (sign: audio late), at both loudness levels.
- The loud section measures 24.0 LU above the quiet one (within 0.1 LU); true peak and sample peak are the
  sine's -6.02 dB (within 0.1 dB).

## What they do not prove
- Lossless, synthetic input only: no compression noise, fades, dissolves, noisy blacks, near-frozen pictures,
  music or speech under the effects.
- The whole-clip integrated loudness and LRA are shown but have no planted truth.
- av-offset searches ±0.3 s around each visual time; larger offsets are not covered.
- The 2 ms onset tolerance covers the 1 ms analysis blocks plus the beeps' 2 ms fade-in (measured: +60.7 ms).
