# tig-media (`media_core`), v0, private pre-release

Deterministic timing and quality measurements for video and audio files: container and stream
facts, frame-timing integrity, when a screen region starts and stops changing, frame grabs and
contact sheets, BS.1770-4 loudness and true peak, audio onsets and the audio/video offset.
Every time is the decoder's presentation timestamp (never `frame_index / fps`). Python >= 3.10,
numpy, and ffmpeg/ffprobe found at run time (never bundled). All names are provisional.

Specs: `specs/media-core-video.md`, `specs/media-core-audio.md`. Contracts:
`docs/contracts/CONTRACTS.md`. Measurements: `docs/measurements/media-core-video.md`,
`docs/measurements/media-core-audio.md`. Product page: `docs/products/media-core.md`.

## Install

| Way | Command | Needs |
|---|---|---|
| No install, from the repository root | `python tig.py media <command> ...` | a Python >= 3.10 that already has numpy; ffmpeg/ffprobe |
| Editable install | `python -m pip install -e python/media-core` (gives `tig-media`) | network access for the build backend (setuptools >= 78.1.1) and numpy, unless both are already cached |
| From this folder, no install | `PYTHONPATH=src python -m media_core <command> ...` | as the first row |

ffmpeg and ffprobe are found in this order: `--ffmpeg` / `--ffprobe`, then the `TIG_FFMPEG` /
`TIG_FFPROBE` environment variables, then `PATH`. Only ffmpeg 9.0.2 has been tested; the video
pipeline needs `-fps_mode`, the `setts` bitstream filter and `showinfo=checksum=0` (ffmpeg 6 or
newer is INFERRED to work, not tested). A missing ffmpeg or ffprobe is exit 4
`DEPENDENCY_MISSING`; `--help` works without them.

## Commands

| Command | What it reports |
|---|---|
| `probe FILE` | container format, streams, codecs, time bases, frame rates, sizes, rotation (reported, never applied), `duration_source`, MPEG-TS packet size |
| `scan FILE` | decodes every video frame: frame count, interval min/median/max, VFR flag, PTS discontinuities, decode errors (decoder + demuxer), truncation, resolution changes |
| `motion-events FILE --region x0,y0,x1,y1` | intervals during which a region of the frame changes, with PTS-exact `start`/`end` (first and last active frame) and `t_resolution` |
| `frames FILE --out DIR (--every S \| --times T1,T2)` | PNGs of the frame displayed at each time (the last frame with `t <= requested`) |
| `sheet FILE --out DIR` | contact-sheet PNGs with the timestamp drawn in every cell, plus `sheet.json` |
| `audio-info FILE` | audio format, rate, channels, sample type, frames, duration, start time |
| `first-sound FILE` | time of the first sample whose channel power reaches `--floor-db` |
| `onsets FILE` | the first 1 ms block within `--rel-db` of the loudest 100 ms window (`--all`: every onset) |
| `loudness FILE` | BS.1770-4 integrated loudness, momentary and short-term maximum, loudness range (EBU R128) |
| `true-peak FILE` | BS.1770-4 Annex 2 true peak (oversampled) and sample peak |
| `av-offset FILE (--visual-times T,... \| --visual-events FILE)` | for each visual time, the audio onset near it; `offset = t_audio - t_video` (positive = audio late) |

WAV files are read directly; any other audio input is decoded by ffmpeg, keeping container time so
audio and video times are on one clock (CONTRACTS C-T2).

## Common options

- `--json` prints exactly one JSON object on stdout: a `tig.media-result/v0` envelope
  (`schema, tool, tool_version, command, status, input, params, warnings, result`) or, on exit 1, 2,
  4 and 6, a `tig.error/v0` object. `--json` is accepted before or after the command
  (`tig-media --json probe x.mp4` and `tig-media probe x.mp4 --json` are the same).
- `--out FILE` (every command except `frames` and `sheet`, whose `--out` is a folder): also writes
  the JSON result object to FILE, UTF-8 without a BOM. It is refused if FILE exists
  (`OUTPUT_EXISTS`, exit 2) unless `--overwrite` is given, refused if FILE is a folder
  (`OUTPUT_UNSAFE`), and never written when the command fails.
- `--no-hash` skips the streamed SHA-256 of the input (`input.sha256` is then `null`).
- `--fail-empty` makes an `empty` result exit 5 instead of 0.
- Resource caps: `--max-frames` (video), `--max-seconds` (audio), `--max-outputs` (`frames`),
  `--max-sheets` (`sheet`). Reaching one is exit 6 `RESOURCE_LIMIT` with the partial result in
  `details.partial_result`.
- Without `--json`, output is short human text and errors read `error: <CODE>: <message>` on
  stderr.

**JSON inputs** (`av-offset --visual-events`, typically the saved output of `motion-events`) are
read as UTF-8 with or without a BOM, or as UTF-16 LE/BE (with a BOM, or detected without one). So
a file written by Windows PowerShell 5.1's `>` or `Out-File` (UTF-16) is accepted.

## Exit codes

0 ok (also `empty` unless `--fail-empty`), 1 internal error (traceback on stderr plus an error
object), 2 input or argument error, 3 partial (damaged or incomplete input, or not every requested
measurement found), 4 ffmpeg/ffprobe missing, 5 empty with `--fail-empty`, 6 resource cap reached.
See CONTRACTS §3.

## Example (run 2026-12-16, Windows 11, ffmpeg 9.0.2)

A 3 s, 320x240, 30 fps clip with a white square shown from 1.0 s to 1.5 s and a 1 kHz beep
starting at 1.04 s (generated with ffmpeg's lavfi sources; the command is in
`docs/products/media-core.md`):

```text
$ python tig.py media scan clip.mp4
frames: 90  t: 0.0000 .. 2.9667 s  interval min/median/max: 0.0333/0.0333/0.0333 s  vfr: False  decode errors: 0  discontinuities: 0  truncated: False

$ python tig.py media motion-events clip.mp4 --region 0,0,1,1 --json --out events.json
$ python tig.py media av-offset clip.mp4 --visual-times 1.0
visual 1.0000 s -> audio 1.0401 s, offset +40.1 ms
mean offset +40.1 ms
```

The planted offset was +40 ms; the measured +40.1 ms includes the onset refinement's documented
lateness (a few samples for a phase-0 sine, see Limits).

## Limits and accuracy

Measured numbers (VERIFIED, one Windows 11 machine, 2026-12-16): `docs/measurements/`.

- Video memory does not grow with clip length: 1080p60 `scan` and `motion-events` stayed under
  about 185 MB tree peak (ffmpeg included) for 10 s and 60 s clips.
- Loudness agrees with ffmpeg's `ebur128` within 0.007 LU, true peak within 0.187 dB, on the
  test signals; onsets within 1 ms and first sound within 0.5 ms on 24 synthetic WAV formats;
  `av-offset` reads +0.0625 ms (3 samples) late on a phase-0 beep.
- `decode_errors` counts what ffmpeg reports. Some damage decodes silently (three reviewer files:
  two QuickTime RLE, one VP9) and stays `ok`.
- A truncated MPEG-TS is detected only when the cut falls inside a transport packet; a cut on a
  packet boundary looks like a shorter, intact file.
- Rotation metadata is reported, never applied: regions map onto the decoded, unrotated frame.
- `frames --times` compares requested times exactly with frame times (no epsilon).
- Only H.264 (plus a few codecs in tests) and ffmpeg 9.0.2 were tested; not macOS or Linux; not 4K
  or hour-long files.
- No JSON Schema file for `tig.media-result/v0` is in `schemas/` yet; the envelope is produced by
  `_contracts.py` and described in CONTRACTS §2.

## What it does not do

No network access, no telemetry, no uploads, no taste judgements. It never writes outside the
`--out` you give, never overwrites without `--overwrite`, and never takes output file names from
input metadata.

## Tests

```bash
cd python/media-core
TIG_FFMPEG=<ffmpeg> TIG_FFPROBE=<ffprobe> python -m pytest -q        # all (slow tests included)
python -m pytest -q -m "not slow"                                    # quicker
```

Tests marked `needs_ffmpeg` skip when ffmpeg is missing. Generated media goes to a
`tig-media-core-tests-<pid>` folder in the system temp directory and is removed at the end of the
session; set `TIG_MEDIA_TEST_DIR` to keep it somewhere else (that folder is not removed).

Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
