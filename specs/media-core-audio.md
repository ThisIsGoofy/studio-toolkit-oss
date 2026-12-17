# Spec: media-core audio (Stream B), v0

**Audience:** the implementer of `python/media-core/src/media_core/audio/` and `python/media-core/tests/audio/`.

**Read first:** `docs/contracts/CONTRACTS.md` (frozen) and `src/media_core/_contracts.py`, `cli.py` (frozen; do not edit).

**Public documentation you may use:**
- the WAVE / RIFF format documentation, including WAVE_FORMAT_EXTENSIBLE;
- ITU-R BS.1770-4 (loudness and true peak) and EBU R 128 / EBU Tech 3341 and 3342;
- the ffmpeg docs (`ebur128` filter);
- numpy docs.

**Must not use:** any other code that is not in this repository.

## 1. Purpose
Measure sound timing and level for game SFX and captures:
- when the sound starts;
- how much leading silence there is;
- how loud it is (BS.1770);
- the true peak;
- the offset between a picture event and a sound onset.

## 2. Dependencies
- Python ≥ 3.10 and numpy, with the WAV reader written on the standard library + numpy.
- **scipy is optional**, only as an accelerator. Every result must be identical within the stated tolerance without it, and the tests must run without scipy.
- ffmpeg is needed only to decode audio from non-WAV containers (MP4, etc.), found with `_contracts.find_tool`.

## 3. Input handling
**WAV reader** (`audio/wav.py`):
- PCM unsigned 8-bit;
- signed 16-, 24- and 32-bit;
- IEEE float 32 and 64;
- WAVE_FORMAT_EXTENSIBLE with those sub-formats;
- 1–8 channels;
- any sample rate from 8 kHz to 384 kHz.

It must also:
- handle chunks of odd size (padding byte), unknown chunks (skipped), and a `data` chunk whose declared size runs past end of file (read what exists, plus a `TRUNCATED` warning → partial);
- read in **blocks** (streaming), with memory O(block × channels).

**Scaling to float64 in [−1, 1]:**

| Sample format | Scaling |
|---|---|
| u8 | `(x − 128) / 128` |
| Signed n-bit | `x / 2^(n−1)` |
| Float | As stored |

**Unsupported formats** must fail with exit 2 `INPUT_UNSUPPORTED` and name the format tag:
- A-law, µ-law, ADPCM, RF64;
- a missing `fmt ` chunk;
- zero channels;
- `bits_per_sample` inconsistent with `block_align`.

**Non-WAV files:** decode through ffmpeg to 32-bit float PCM on a pipe (streaming), keeping the stream's `start_time` for container time (CONTRACTS C-T2). Missing ffmpeg → exit 4.

## 4. Measurements

All times follow CONTRACTS C-T2: `t = start_time + n / sample_rate`.

### 4.1 Mono reduction for detection
Combine channels **by power**:

`p[n] = Σ_c x_c[n]² / C`

so anti-phase channels never cancel. A signed sum is never used for detection.

### 4.2 `first-sound` (leading silence)
- The first sample at which the channel-power envelope reaches **−60 dBFS** (configurable `--floor-db`).
- Result: `first_sound` (seconds) and `leading_silence` (= `first_sound − start_time`).
- An all-silent file returns `null` for both, with `status: empty`.

### 4.3 `onsets`
**Default threshold mode:** the onset is the first 1 ms block whose RMS (from the channel-power signal) is within **`--rel-db` dB (default −20) of the loudest 100 ms window** of the file.
- Files shorter than 100 ms use the whole file as the reference.
- Report `onset`, `reference_db`, `threshold_db` and `resolution` (the block length).

**Optional `--all`:** multiple onsets. A new onset requires the level to fall at least 6 dB below threshold for ≥ 50 ms (hysteresis) and then cross again.

**Accuracy target:** onset within **1 ms** of truth for a step onset at any supported format and rate.

### 4.4 `loudness`
BS.1770-4 integrated loudness:
- K-weighting (pre-filter + RLB high-pass) designed **for the file's own sample rate**. At 48 kHz the coefficients must equal the published BS.1770 table to 1e-9.
- 400 ms blocks with 75 % overlap.
- Absolute gate −70 LUFS; relative gate −10 LU.
- Channel weights 1.0 for L, R and C; 1.41 for Ls and Rs; LFE excluded. The channel order follows WAVE_FORMAT_EXTENSIBLE's channel mask when present; otherwise the standard order, with a `CHANNEL_ORDER_ASSUMED` warning for more than 2 channels.

**Also report:**
- momentary maximum (400 ms);
- short-term maximum (3 s);
- loudness range (LRA, per EBU Tech 3342), if implemented;
- otherwise state `lra: null` with a reason.

**Short files:** below 400 ms of audio, integrated loudness is `null`, with a `TOO_SHORT_FOR_INTEGRATED` warning. Below 3 s, short-term max is `null`.

**Streaming:** IIR filter state must carry across blocks. The result must equal whole-file processing to **1e-9 LU**; test this.

### 4.5 `true-peak`
- Per BS.1770-4 Annex 2: oversample by at least 4× for rates below 96 kHz, and 2× for 96–192 kHz, with a linear-phase low-pass interpolation filter.
- Report:
  - `true_peak_dbtp` (max over channels);
  - per-channel values;
  - `sample_peak_dbfs`.
- Block boundaries must not miss inter-sample peaks: overlap the filter history across blocks.
- **Theory test:** a full-scale sine at fs/4 with a 45° phase offset has sample peak ≈ −3.01 dBFS and true peak ≈ 0.0 dBTP (within 0.1 dB).

### 4.6 `av-offset <media> (--visual-times t1,t2,... | --visual-events FILE.json) [--window S] [--rel-db D]`
- Visual times come from the caller: comma-separated container times, or a JSON file in the media-result format whose `result.events[].start` are used. This is the output of the video `motion-events --json`; **do not import the video package**.
- For each visual time v:
  - search the audio for the first onset within `[v − window, v + window]` (window default 0.3 s), with the 4.3 rule applied *inside the window*;
  - `offset = t_audio − v` (positive = audio late).
- **Resolution:** sample-accurate onset (refine the 1 ms block to the first sample above threshold within that block).
- **Result:** `{pairs: [{visual_t, audio_t, offset}], mean, min, max, resolution}`.
- If no onset is found in a window, that pair gets `audio_t: null`, and the run is `partial` with a warning.

## 5. Commands
Register in `audio/commands.py`:
- `audio-info`: format, rate, channels, sample type, frames, duration, start time;
- `first-sound`;
- `onsets`;
- `loudness`;
- `true-peak`;
- `av-offset`.

Each one supports `--json` per the contracts.

## 6. Resource requirements
- A 10-minute 48 kHz stereo float WAV: peak RSS **< 200 MB** for every command, with time reported in `docs/measurements/media-core-audio.md`.
- Show that memory is flat between 1 min and 10 min.

## 7. Acceptance tests (required names; generate every fixture yourself in `tests/audio/`)

| Test | Criterion |
|---|---|
| `test_wav_matrix_reads` | 44.1 and 48 kHz × {u8, s16, s24, s32, f32, f64} × {mono, stereo}, plus extensible s24 stereo and 6-channel extensible: values within 1 LSB of the generating signal |
| `test_onset_matrix` | Step at a known time with a −35 dBFS pre-roll: onset within 1 ms on every file; first-sound within 0.5 ms |
| `test_antiphase_stereo_not_cancelled` | L = −R: onset found correctly |
| `test_kweighting_48k_table` | Coefficients match the published table to 1e-9 |
| `test_lufs_theory` | 997 Hz or 1 kHz sine at −20 dBFS: stereo −20.0 LUFS ±0.05; mono −23.0 ±0.05 (per BS.1770 channel summation) |
| `test_lufs_vs_ffmpeg` (`needs_ffmpeg`) | ≥ 6 varied signals (tones at 100 Hz / 1 kHz / 10 kHz, noise, gated bursts): within 0.1 LU of ffmpeg `ebur128` integrated |
| `test_streaming_equals_whole` | Block-streamed loudness and true peak equal whole-file results (1e-9 LU; 1e-6 dB) for several block sizes, including prime-sized blocks |
| `test_true_peak_theory` | The fs/4 45° sine: sample peak −3.01 ±0.05 dBFS, true peak 0.0 ±0.1 dBTP |
| `test_true_peak_vs_ffmpeg` (`needs_ffmpeg`) | Within 0.2 dB of ffmpeg `ebur128=peak=true` on the same signals |
| `test_edge_files` | Zero-length (`empty`, no crash), all-silent (`null`s, `empty`), 50 ms tone (onset defined, LUFS `null` + warning), 1-sample file |
| `test_truncated_data_partial` | Declared data size > file: reads what exists, exit 3, warning |
| `test_unsupported_formats_exit_2` | µ-law, A-law, missing fmt, random bytes, RF64 header → exit 2 naming the format |
| `test_av_offset_exact` (`needs_ffmpeg`) | MP4 with flashes (the visual times are passed in) and beeps at +0, +13, +27, +40, −23, −40 ms: each offset within **0.5 ms** |
| `test_av_offset_missing_onset_partial` | No sound near a visual time → `audio_t null`, exit 3 |
| `test_non_ascii_path_piped_stdout` | Arabic folder with spaces, stdout piped → exit 0, correct JSON |
| `test_ffmpeg_missing_exit_4` | MP4 input with ffmpeg unavailable → exit 4; WAV still works |
| `test_help_without_numpy_import` | `--help` works and does not import numpy (check `sys.modules` in a subprocess) |
| `test_memory_flat_10min` (slow) | Peak RSS < 200 MB; 1 min vs 10 min within 20 % |

Also add adversarial tests:
- NaN or Inf in float WAV (reported, not crashing);
- channel counts 3 to 8;
- sample rates 8 kHz and 192 kHz;
- a WAV with a `LIST` chunk before `fmt `;
- odd-sized chunks;
- a corrupt `block_align`.

## 8. Deliverables
1. Code in `src/media_core/audio/`.
2. Tests and generators in `tests/audio/`.
3. `docs/measurements/media-core-audio.md`.
4. A `STATUS.md` note in your worktree root covering what passed, what failed, what was not tested, and the known limits.
