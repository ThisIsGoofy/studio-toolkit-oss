# The 22 prototype acceptance cases, restated as behaviour for the product

The feasibility review ran 22 cases against throwaway prototypes. Those prototypes are review artifacts only: they are not in this repository and implementers never see them. This file restates each case as **behaviour**, maps it to the required product test, and notes where the product deliberately differs.

All fixtures are generated anew by the product test suites.

| # | Behaviour required | Product test (spec) | Note |
|---|---|---|---|
| 1 | VFR clip: every decoded frame's time within 1 ms of its encoded identity time; all frames present | `test_vfr_frame_times_match_identity` (video) | Tolerance tightened from the review's to 1 ms, the frame-identity resolution |
| 2 | Same, through a second decoding route | — | **Dropped:** the product has one decoding route (ffmpeg); the OpenCV route is excluded by the dependency policy. Covered instead by #1 and #3 against the frame identities |
| 3 | VFR motion events: count exact; start and end within tolerance of the truth | `test_motion_events_vfr` (video) | |
| 4 | Same, second route | — | Dropped; see #2 |
| 5 | CFR events at 24 / 30 / 59.94 / 60 fps | `test_motion_events_cfr_all_rates` (video) | 29.97 is added |
| 6 | Zero-byte, index-less MP4 and missing file → exit 2 with a reason | `test_bad_inputs_exit_2` (video) | Random bytes and a directory are added |
| 7 | Truncated faststart MP4 → decodes a prefix, times monotonic | `test_truncated_partial_exit_3` (video) | The product must also exit 3 (partial) |
| 8 | Corruption in the middle → no crash, damage reported, exit 3 | `test_corrupt_middle_reported` (video) | |
| 9 | 1-, 2- and 3-frame clips | `test_short_clips` (video) | |
| 10 | Non-ASCII path with spaces | `test_non_ascii_path_piped_stdout` (video and audio) | Output must also survive a piped stdout |
| 11 | WAV matrix: onset within 1 ms; first sound within 0.5 ms; anti-phase stereo | `test_wav_matrix_reads`, `test_onset_matrix`, `test_antiphase_stereo_not_cancelled` (audio) | 6-channel extensible is added |
| 12 | WAV reader equals a reference reader | `test_wav_matrix_reads` (audio) | The reference is now the generating signal (within 1 LSB), not a third-party reader |
| 13 | K-weighting at 48 kHz equals the published table | `test_kweighting_48k_table` (audio) | |
| 14 | Two filter implementations agree | `test_streaming_equals_whole` (audio) | Now checks block-streamed vs whole-file processing (the product streams) |
| 15 | LUFS within 0.1 LU of ffmpeg `ebur128` | `test_lufs_vs_ffmpeg` (audio) | |
| 16 | LUFS theory values (stereo −20, mono −23) | `test_lufs_theory` (audio) | |
| 17 | Zero-length, silent and 50 ms files give defined values | `test_edge_files` (audio) | A 1-sample file is added |
| 18 | Truncated WAV reads what is present | `test_truncated_data_partial` (audio) | The product must also exit 3 |
| 19 | Not a WAV → clean error | `test_unsupported_formats_exit_2` (audio) | µ-law, A-law, RF64 and a missing fmt chunk are added |
| 20 | A/V offset measured within tolerance, positive and negative | `test_av_offset_exact` (audio) | Tolerance 0.5 ms; off-grid offsets are required |
| 21 | Rotation-aware model bounds (Lune) | — | **Not in Phase 1.** It belongs to Roblox Inspector (roadmap); its spec must restate it |
| 22 | Bounds tool bad inputs (Lune) | — | **Not in Phase 1.** Same as #21 |

**Status of the 22 in the product:**
- 18 are mapped to required tests: #1, 3, 5–20.
- 2 are dropped by design, with replacement coverage: #2 and #4.
- 2 are deferred to a later product area: #21 and #22.
