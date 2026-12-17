# Measurements: video-mcp (Stream E)

**Date:** 2026-12-16. **Label:** VERIFIED (we ran it), one machine, three runs of each clip (the
table shows the range). No time or memory target is set for `qc` in v0; CONTRACTS §6 sets < 300 MB
peak RSS for 1080p video processing, used here as the bound.

## Platform and versions

| Item | Value |
|---|---|
| OS | Windows 11 (`Windows-11-10.0.26300-SP0`), AMD64, 24 logical CPUs |
| Python | 3.12.16 (project venv, `<venv python>`) |
| numpy | 2.5.5 (used only by media-core) |
| pytest | 9.2.0 |
| ffmpeg / ffprobe | 9.0.2 "essentials" Windows build, via `TIG_FFMPEG` / `TIG_FFPROBE` (`<ffmpeg>`, `<ffprobe>`) |
| media-core | this branch's `python/media-core/src` (CLI subprocess) |

## Command

From `python/video-mcp`, with `TIG_FFMPEG=<ffmpeg>` and `TIG_FFPROBE=<ffprobe>`:

```
<venv python> tests/perf/measure_qc.py 10 60      # table below; JSON in tests/_generated/perf/measure_qc.json
<venv python> -m pytest tests -q -m slow          # test_qc_measurement_60s_1080p (asserts < 300 MB, 10 s vs 60 s within 20 %)
```

Clips (`tests/gen.py::long_clip`): `testsrc2=size=1920x1080:rate=60` + a 440 Hz sine, H.264
`-preset ultrafast -crf 28`, AAC 128 kb/s, MP4 (10 s = 23.1 MB, 60 s = 138.7 MB).

What runs: `tests/perf/qc_driver.py` starts the real server (`python -m video_mcp`, stdio), sends
`initialize` and one `tools/call qc` with default targets, and times that call. During it the
server runs in parallel: one ffmpeg pass (`showinfo,blackdetect,freezedetect` on video +
`silencedetect` on audio), `media_core scan`, `media_core loudness` and `media_core true-peak`,
plus ffprobe and one streamed SHA-256 of the input.

## How memory was measured

- **Tree peak**: media-core's frozen harness `tests/common/measure.py::run_measured`, loaded by file
  path. On Windows it puts the driver in a Job Object and reports the largest
  `PeakWorkingSetSize` of any process in the tree, **ffmpeg and the media-core children included**.
  The largest process is a decoder (ffmpeg); this column is effectively ffmpeg's 1080p decode memory.
- **Server peak**: the server process's own `PeakWorkingSetSize`, read by the driver just before
  the server exits (the driver starts the base interpreter directly, because a venv `python.exe`
  on Windows is a launcher process). Excludes every child.

## Results

| Clip | qc wall time (s) | Tree peak, incl. ffmpeg (MB) | Server process peak (MB) | Verdict |
|---|---|---|---|---|
| 10 s 1080p60 + AAC | 0.97 – 0.98 | 140.1 – 143.0 | 30.1 – 30.5 | fail (loudness only) |
| 60 s 1080p60 + AAC | 3.96 – 4.13 | 156.6 – 157.2 | 30.3 – 31.1 | fail (loudness only) |

- Every check was measured on both clips: integrity pass (0 problems), black / frozen / silence pass
  (0 s), true peak pass (−16.32 dBTP), loudness **fail** at −21.76 LUFS against the default
  −14 ± 1 target. The fail is correct: the generated tone is quieter than the target.
- 60 s vs 10 s: tree peak +10 % (within the 20 % flatness bound), server peak flat (~30 MB). The
  server never holds frames; it keeps one 8-byte PTS per frame (about 29 KB for 3 600 frames).

## Observation from the measurement (not a defect, documented)

Running the server under an interpreter **without numpy** makes every media-core measurement fail
(media-core needs numpy). `qc` then reports `integrity`, `loudness` and `true_peak` as
`not_measured` and the verdict `incomplete` (never `pass`). Start the server with
`--media-core-python <python with numpy>` in that case (README, "Locating media-core").
