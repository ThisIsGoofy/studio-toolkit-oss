# Media Core (`tig-media`): video and audio timing and QC

**Status:** Verified offline. Implemented; offline-tested on Windows 11 with ffmpeg 9.0.2. Not run on macOS or Linux.
Claude-only reviews done; Codex cross-provider review PENDING. Package README:
[`python/media-core/README.md`](../../python/media-core/README.md).

## Problem solved

"The animation starts on time", "the trailer is loud enough", "the sound lines up with the hit":
these are usually judged by eye or ear. Media Core turns them into numbers with stated precision:
times are the decoder's presentation timestamps, never `frame_index / fps`, and every result says
its own time resolution.

## Features (what exists)

- **Video:** `probe` (container and streams), `scan` (frame-timing integrity: VFR, discontinuities,
  decode errors, truncation, resolution changes), `motion-events` (when a screen region starts and
  stops changing), `frames` (PNG grabs at given times), `sheet` (timestamped contact sheets).
- **Audio:** `audio-info`, `first-sound`, `onsets`, `loudness` (BS.1770-4 / EBU R128 integrated,
  momentary and short-term maximum, loudness range), `true-peak` (BS.1770-4 Annex 2), `av-offset`
  (audio onset near each visual time).
- One JSON envelope (`tig.media-result/v0`) for every command, `--out FILE` to save it, UTF-8 or
  UTF-16 JSON inputs, contract exit codes 0-6.

## Quick start (run 2026-12-16 on commit `eb4cd94`, Windows 11, Python 3.12.16, ffmpeg 9.0.2)

Make a 3 s test clip: a white square from 1.0 s to 1.5 s, a 1 kHz beep from 1.04 s (bash; the
same `ffmpeg` arguments work in PowerShell with the quotes kept):

```bash
ffmpeg -f lavfi -i "color=c=black:s=320x240:r=30:d=3,drawbox=x=100:y=80:w=60:h=60:color=white:t=fill:enable='between(t,1,1.5)'" \
  -f lavfi -i "aevalsrc='if(between(t\,1.04\,1.14)\,0.5*sin(2*PI*1000*t)\,0)':s=48000:d=3" \
  -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest clip.mp4
```

Then, from the repository root (`export TIG_FFMPEG=...` / `$env:TIG_FFMPEG = "..."` first if
ffmpeg is not on `PATH`; outputs shortened):

```text
$ python tig.py media probe clip.mp4
format: mov,mp4,m4a,3gp,3g2,mj2  duration: 3.0000 s
  #0 video h264 tb=1/15360 start=0.0 320x240 r=30/1 avg=30/1
  #1 audio aac tb=1/48000 start=0.0
$ python tig.py media motion-events clip.mp4 --region 0,0,1,1
1: 1.0000 .. 1.0000 s  frames 1  peak 127.5 at 1.0000 s  (+/- 33.3 ms)
2: 1.5333 .. 1.5333 s  frames 1  peak 127.5 at 1.5333 s  (+/- 33.3 ms)
2 event(s) in 90 frames, region px [0, 0, 320, 240]
$ python tig.py media av-offset clip.mp4 --visual-times 1.0
visual 1.0000 s -> audio 1.0401 s, offset +40.1 ms
$ python tig.py media loudness clip.mp4
integrated -16.02 LUFS, momentary max -15.05 LUFS, short-term max -23.80 LUFS, LRA 0.00 LU
$ python tig.py media true-peak clip.mp4
true peak -5.90 dBTP, sample peak -5.90 dBFS (8x)
$ python tig.py media sheet clip.mp4 --out sheets --every 0.5 --cols 3 --rows 2
6 cell(s) on 1 sheet(s) in sheets
$ python tig.py media probe clip.mp4 --out events.json        # exit 2: the file exists
error: OUTPUT_EXISTS: output exists (use --overwrite): events.json
```

The two motion events are the square appearing (1.0 s) and disappearing (first frame without it,
1.5333 s). `av-offset --visual-events events.json` (the saved `motion-events --json` output) gives
the same +40.1 ms for the first event and exit 3 (`ONSET_NOT_FOUND`, partial) because the second
event has no sound; the same file re-encoded as UTF-16 was accepted with the same result.

## Architecture

`media_core/cli.py` (frozen dispatcher and contracts helpers in `_contracts.py`) routes to
`video/` (ffmpeg/ffprobe subprocesses, frames streamed one at a time, numpy differences, a small
PNG writer and bitmap font) and `audio/` (a RIFF/WAVE reader or an ffmpeg PCM pipe, block-streamed
K-weighting, gating and an oversampling true-peak interpolator). ffmpeg receives inputs as
`file:<path>`, so `%d`, `concat:` and URLs are never interpreted.

## Compatibility

Python >= 3.10 declared, 3.12.16 tested; numpy 2.5.5 tested; ffmpeg/ffprobe 9.0.2 "essentials"
Windows build tested. Windows 11 only. See [`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- No network access and no telemetry. A URL given as input is refused (exit 2) before ffmpeg runs.
- Inputs must be regular files; outputs go only under the `--out` you give, never overwrite
  without `--overwrite`, and output names are generated, never taken from metadata.
- Resource caps (`--max-frames`, `--max-seconds`, `--max-outputs`, `--max-sheets`) stop with exit 6.
- On Windows a network path given on the command line (`\\host\share\...`, a mapped network
  drive) is refused with `ARGUMENT_INVALID` (exit 2) before any filesystem call (network audit N3).
  A link inside a path you type is not walked (only the string is checked).
- Playlist and other reference formats (HLS, DASH, IMF, ffconcat, SDP, AviSynth, VapourSynth), which
  make ffmpeg open the files they list, are refused before ffmpeg runs (`INPUT_UNSUPPORTED`,
  `reason: reference_format`; detection from the extension and the first 5 MB; network audit N2).

## Known limitations

- Silent corruption that ffmpeg does not log is not detected (three reviewer files stay `ok`).
- A truncated MPEG-TS cut on a packet boundary is not detected.
- Rotation is reported, not applied.
- `av-offset` onset refinement is a few samples late for a sharp sine; AAC results were tried on one
  clip only.
- No JSON Schema file for `tig.media-result/v0`.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `python/media-core`: 266 passed (pytest, 2026-12-16, commit `054bd1b`, Windows 11,
  Python 3.12.16, ffmpeg 9.0.2).
- Measurements (VERIFIED, 2026-12-16): [`docs/measurements/media-core-video.md`](../measurements/media-core-video.md),
  [`docs/measurements/media-core-audio.md`](../measurements/media-core-audio.md).
- Reviews: Claude-only (same provider) interim review, 8 + 1 video defects and 5 audio defects plus
  test weaknesses, all fixed with regression tests. Codex cross-provider review PENDING (tracked in the private review backlog).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
