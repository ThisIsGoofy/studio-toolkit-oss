# Spec: media-core video (Stream A), v0

**Audience:** the implementer of `python/media-core/src/media_core/video/` and `python/media-core/tests/video/`.

**Read first:** `docs/contracts/CONTRACTS.md` (frozen) and `src/media_core/_contracts.py`, `cli.py` (frozen; do not edit). Public documentation you may use: ffmpeg/ffprobe docs, numpy docs, the PNG spec (RFC 2083).

**Must not use:** any other code that is not in this repository.

## 1. Purpose
Measure **when** things happen in a video, exactly, from a screen recording or game capture:
- probe the streams;
- list frames with true timestamps;
- detect motion events in a screen region;
- make contact sheets;
- report damage honestly.

## 2. Dependencies
- Python ≥ 3.12, numpy, plus the external `ffmpeg` and `ffprobe` binaries, found with `_contracts.find_tool`.
- No OpenCV, Pillow or other packages.
- Decoding must go through ffmpeg/ffprobe subprocesses, with arguments passed as a list (never `shell=True`).

## 3. Commands
Register in `video/commands.py` as `COMMANDS = {...}`, following the contract in `cli.py`.

### 3.1 `probe <file>`
Reports:
- the container format and duration;
- for every stream: index, type, codec, `time_base`, `start_time`, declared frame rate (`r_frame_rate`, `avg_frame_rate`), declared frame count if known, width and height.

Also reports:
- **`vfr_suspected`**: true when `r_frame_rate ≠ avg_frame_rate` or the declared timing is inconsistent. This is a hint only; the authoritative check is `scan`.
- `has_audio`, `has_video`.

| Input | Outcome |
|---|---|
| Not a media file, or ffprobe fails | exit 2, `INPUT_UNSUPPORTED` or `INPUT_UNREADABLE`, with ffprobe's reason in `details` |
| No video stream | Still succeeds: `has_video: false` |

### 3.2 `scan <file> [--max-frames N]`
Decodes every video frame and reports integrity, without rendering anything.

**Result:**
```
{frames, first_t, last_t, duration_decoded, declared_frames, declared_duration,
 frame_interval: {min, median, max}, vfr: bool,
 discontinuities: [{index, t, prev_t}], decode_errors: int, truncated: bool}
```

**Rules:**
- `vfr` is true when frame intervals vary by more than 1 time-base tick plus 0.5 % of the median.
- Any discontinuity, decode error or truncation → `status: partial`, exit 3, with a warning for each kind.
- **Truncation** means fewer frames than declared (allowing 2 frames of tolerance), or the container reports an error at end of file.
- **Decode errors** are counted from ffmpeg's error/warning output, from a parse of the decoder's stderr that is robust to localisation-free English messages. The exact count is advisory; *non-zero vs zero* must be right.

### 3.3 `frames <file> (--every SECONDS | --times t1,t2,...) --out DIR [--width W] [--overwrite]`
- Writes PNG images of the requested frames: the frame **displayed at** each time, meaning the last frame with `t ≤ requested`.
- Returns `[{requested, index, t, file}]`.
- Requests before the first frame or after the last return `t: null` and a warning. They are never silently clamped.
- PNG writing uses the standard library (`zlib`) + numpy. No Pillow.

### 3.4 `sheet <file> --out DIR [--cols C --rows R] [--start S --end E | --every SECONDS] [--width W]`
- One or more contact-sheet PNGs, plus `sheet.json` listing each cell: index, `t`, sheet file, cell row and column.
- Each cell shows its timestamp **inside the image**, drawn with a built-in bitmap font (digits, `.`, `:`, `s`). OS font files are never used.
- The cell count per sheet is `C×R`. Extra cells spill to further sheets.

### 3.5 `motion-events <file> --region x0,y0,x1,y1 [--threshold T] [--gap G] [--grid N] [--min-frames K] [--max-frames N]`
Finds intervals during which the region changes.

**Definitions:**

| Name | Definition |
|---|---|
| Luma | Y′ as decoded by ffmpeg to 8-bit grey (`gray` pixel format) |
| Region | The fractional rectangle, mapped to pixels with floor for x0/y0 and ceil for x1/y1; at least 1×1 |
| Score | `score_k` for frame k (k ≥ 1): split the region into an `N×N` grid of near-equal cells (N default 4, 1 ≤ N ≤ 16). For each cell, take the mean absolute luma difference between frame k and frame k−1 over that cell's pixels. `score_k` is the **maximum over cells**. Frame 0 has no score |
| Active | Frame k is active when `score_k ≥ T` (T default 8.0, on the 0–255 scale) |

**Building events:**
- Consecutive active frames, plus active frames separated by less than `G` seconds of inactive time (G default 0.25, measured in PTS), form one event.
- Each event reports:
  - `start` = t of its first active frame;
  - `end` = t of its last active frame;
  - `frames`, `peak_score`, `peak_t`;
  - `t_resolution` = the max frame interval in the window [start − one interval, end].
- Events with fewer than `K` active frames (default 1) are dropped and counted in `dropped_short`.

**Result:**
```
{events: [...], frames, region_px: [x0,y0,x1,y1], width, height, first_t, last_t,
 decode_errors, discontinuities}
```
- No events → `status: empty`, still exit 0, with frame count and duration present.
- Damaged input → `partial`, exit 3, with events from the readable part.

### 3.6 Public Python API (used by later packages; signature is frozen in this spec)
```python
from media_core.video.api import probe, scan, iter_frames, motion_events
iter_frames(path, region=None, width=None, ffmpeg=None, ffprobe=None)  # yields Frame(index, t, pts, time_base, luma: np.ndarray[h,w] uint8)
motion_events(path, region, threshold=8.0, gap=0.25, grid=4, min_frames=1, ffmpeg=None, ffprobe=None) -> dict  # same dict as the CLI's "result"
```
- `iter_frames` streams: at most a small constant number of frames (≤ 3) is alive at once.
- Errors raise `MediaError`.

## 4. Timing requirements (CONTRACTS §1)
- `t` comes from each decoded frame's own PTS × time_base, as reported by ffmpeg/ffprobe for **that** frame.
- **Frame-rate conversion must not happen.** Every decoded frame is passed through at its own time: no duplication or dropping to reach a constant rate.
- Cropping or scaling may be done inside ffmpeg for speed, as long as each frame's PTS is preserved.
- **Never** compute time as `index / fps`.

## 5. Resource requirements
- Peak RSS for `motion-events` and `scan` on a 60 s 1920×1080 60 fps H.264 file: **< 300 MB**. Measure with `tests/common/measure.py`; ffmpeg's own memory is reported separately or excluded, and stated.
- Memory must not grow with duration. Show this with 10 s vs 60 s.
- `--max-frames` reached → exit 6 `RESOURCE_LIMIT` with partial results.
- Wall time is measured and reported in `docs/measurements/media-core-video.md`. No time target in v0.

## 6. Robustness requirements

| Input | Required behaviour |
|---|---|
| Missing file, directory, zero-byte file, random bytes | exit 2 with a clear one-line message, never a traceback |
| A container whose index (moov) is at the end and was cut off | exit 2 (unreadable) |
| A truncated file that is still partly decodable | exit 3, partial results |
| Corrupted bytes in the middle | exit 3; decode errors > 0 or discontinuities > 0 reported; the run completes |
| 1-, 2- and 3-frame clips | Correct frame counts; no crash; `empty` when there is no motion |
| Video without an audio track | Works (audio is irrelevant here) |
| Audio-only file to `motion-events` or `scan` | exit 2, `INPUT_NO_STREAM` |
| Non-ASCII path with spaces (for example Arabic letters) | Works; output printed correctly when stdout is a pipe |
| ffmpeg missing | exit 4 |
| Odd sizes (e.g. 641×359), rotation metadata | Region maps onto the **decoded** frame size; rotation metadata is reported by `probe` and not applied unless documented |

## 7. Acceptance tests (names are required; generate every fixture yourself in `tests/video/`)

**Fixture method.** Every synthetic video frame must carry its own ground-truth identity. For example, draw a binary code of the frame's master index into a corner block, robust to H.264 compression (large blocks, high contrast). Its true presentation time is then known independently of the container. Generate:
- constant rate at 24, 30, 30000/1001, 60 and 60000/1001 fps;
- a **variable-frame-rate** clip with frame intervals between about 4 ms and 100 ms;
- a moving object entering and leaving a known region at known master times;
- damaged copies: truncated, zero-byte, corrupted middle, cut index;
- very short clips;
- a long 1080p60 clip for memory (generated at test time and marked `slow`).

| Test | Criterion |
|---|---|
| `test_vfr_frame_times_match_identity` | Every decoded frame's `t` within **1 ms** of its encoded identity's true time, on the VFR clip; all frames present |
| `test_cfr_frame_times_all_rates` | Same at 24, 30, 29.97, 60 and 59.94 fps |
| `test_motion_events_vfr` | Events found = events generated; start and end within 1 ms of the true first and last changed-frame times |
| `test_motion_events_cfr_all_rates` | Same, at every rate |
| `test_motion_events_empty` | A static clip → `status empty`, exit 0, frames > 0; with `--fail-empty` → exit 5 |
| `test_bad_inputs_exit_2` | Missing, zero-byte, random bytes, cut index, directory → exit 2, JSON error object, no traceback |
| `test_truncated_partial_exit_3` | Truncated decodable file → exit 3, frames between 0 and the declared count, warning present |
| `test_corrupt_middle_reported` | Exit 3; damage counted; events have end ≥ start; times monotonic |
| `test_short_clips` | 1, 2 and 3 frames: correct counts, no crash |
| `test_non_ascii_path_piped_stdout` | Arabic folder with spaces; run as a subprocess with stdout piped; exit 0; the path round-trips in the JSON |
| `test_no_video_stream` | Audio-only input → exit 2 `INPUT_NO_STREAM` |
| `test_ffmpeg_missing_exit_4` | `TIG_FFMPEG` pointing to a missing file → exit 4 |
| `test_help_without_ffmpeg` | `--help` exits 0 with ffmpeg hidden |
| `test_region_argument_validation` | Bad regions → exit 2 `ARGUMENT_INVALID` |
| `test_frames_exact_selection` | `frames --times` returns the frame displayed at each time (last t ≤ requested), with identity check; out-of-range → null + warning |
| `test_sheet_cells_labeled` | Sheet JSON matches the cells; PNGs decode (validate with your own reader or `zlib`); the timestamp block is non-blank in each cell |
| `test_scan_vfr_flag` | `vfr` true on the VFR clip, false on the CFR clips |
| `test_max_frames_resource_limit` | `--max-frames 10` on a longer clip → exit 6, partial result |
| `test_memory_flat_long_1080p` (slow) | Peak RSS < 300 MB at 60 s 1080p60; 10 s vs 60 s peak within 20 % |
| `test_output_never_overwrites` | An existing output file → exit 2 `OUTPUT_EXISTS` unless `--overwrite` |

Also add adversarial tests of your own: absurd thresholds, a 1-pixel region, grids of 1 and 16, a region on the image edge, and a clip whose PTS jumps backwards (made with ffmpeg `setpts`).

## 8. Deliverables
1. Code in `src/media_core/video/`.
2. Tests and fixture generators in `tests/video/`.
3. `docs/measurements/media-core-video.md`: the runtime and peak memory table, with platform, versions and commands.
4. A `STATUS.md` note in your worktree root covering what passed, what failed, what was not tested, and the known limits.
