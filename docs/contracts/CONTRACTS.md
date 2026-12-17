# Shared contracts, v0 (FROZEN for Phase 1)

These contracts are frozen before parallel work begins. A stream that needs a change stops and asks the Lead. The Lead changes the contract in a reviewed commit, and every stream then rebases. Status: **v0**, provisional names.

## 1. Time and timebase

**C-T1. Video time** for a decoded frame is its **presentation timestamp in seconds**:

`t = pts × time_base`, exactly as the demuxer reports it.

- It is never computed as `frame_index / nominal_fps`.
- Times are **not** re-zeroed. The stream's `start_time` is reported separately, so callers can re-zero.

**C-T2. Audio time** for sample index `n` (0-based, per channel) is:

`t = audio_start_time + n / sample_rate`

- `audio_start_time` is the container's start time for that audio stream (0.0 for a bare WAV file).
- Audio decoded from a container must keep container time, so audio times and video times are on one clock.

**C-T3. Records.** Every reported time carries enough information to judge it.

| Item | Required fields |
|---|---|
| Frame | `index` (decode order after filtering), `t` (seconds, float), `pts` (integer or null), `time_base` (string `"num/den"` or null) |
| Interval or event | `start`, `end`. These are the times of the **first** and **last** frames or samples that belong to the event |

**C-T4. Resolution.** Results state their quantisation:

- video events: `t_resolution` = the largest frame gap inside the event window, or the time base, whichever is larger;
- audio: `1 / sample_rate`, or the block size used.

**C-T5. Rounding.**
- JSON carries full float precision. Never round there.
- Human-readable output prints milliseconds with 1 decimal place, or seconds with 4.

**C-T6. Non-monotonic timestamps.** A PTS that is ≤ the previous kept PTS is a **discontinuity**. The frame is excluded from timing results, counted in `warnings`, and makes the run `partial`.

**C-T7. Sign convention for A/V offset:** `offset = t_audio − t_video`. Positive means the audio is late.

## 2. Result envelope (`schemas/media-result.v0.schema.json`)

Every command run with `--json` prints **exactly one** JSON object to stdout:

```json
{
  "schema": "tig.media-result/v0",
  "tool": "tig-media",
  "tool_version": "0.0.0",
  "command": "motion-events",
  "status": "ok | partial | empty",
  "input": {"path": "<as given>", "size": 123, "sha256": "<hex>"},
  "params": {},
  "warnings": [{"code": "DECODE_ERRORS", "message": "...", "count": 3}],
  "result": {}
}
```

- `status = "empty"` means the run succeeded and found nothing. The result always says what was examined, for example `{"frames": 120, "duration": 4.0, "events": []}`.
- `status = "partial"` means the input was damaged or incomplete. The result holds what *was* measured.
- Hashing large inputs must stream. `sha256` may be `null` only when `--no-hash` is given.

## 3. Errors and exit codes

| Exit | Name | When |
|---|---|---|
| 0 | OK | Success. This includes `empty` unless `--fail-empty` was given |
| 1 | INTERNAL | A bug: an unexpected exception. It prints a traceback to stderr *and* an error object |
| 2 | INPUT_ERROR | Missing, unreadable, not a regular file, unsupported format, invalid arguments, or no stream of the needed kind |
| 3 | PARTIAL | Damaged or incomplete input. The result is still printed |
| 4 | DEPENDENCY_MISSING | ffmpeg, ffprobe or an optional module is needed and not found |
| 5 | EMPTY | Nothing found, and `--fail-empty` was given |
| 6 | RESOURCE_LIMIT | A configured memory, frame or duration cap was reached. Partial results are printed |
| 7 | VERIFICATION_FAILED | Evidence only: an artifact was tampered with, or a re-measured claim failed |

On exit codes 1, 2, 4 and 6, `--json` prints an error object to stdout:

```json
{"schema": "tig.error/v0", "tool": "tig-media", "command": "...", "code": "INPUT_UNREADABLE",
 "exit_code": 2, "message": "cannot open video: <path>: <reason>", "details": {}}
```

**Error codes (v0):**

| Group | Codes |
|---|---|
| Input | `INPUT_NOT_FOUND`, `INPUT_NOT_A_FILE`, `INPUT_UNREADABLE`, `INPUT_UNSUPPORTED`, `INPUT_NO_STREAM`, `ARGUMENT_INVALID` |
| Dependency and output | `DEPENDENCY_MISSING`, `OUTPUT_EXISTS`, `OUTPUT_UNSAFE` |
| Limits and bugs | `RESOURCE_LIMIT`, `INTERNAL` |
| Evidence (stream C) | `EVIDENCE_INVALID`, `EVIDENCE_TAMPERED`, `EVIDENCE_UNVERIFIABLE`, `CLAIM_FAILED` |

**Never:**
- exit 0 with no output;
- exit 0 after an exception;
- print a traceback as the only error report.

## 4. CLI conventions

- **Entry points** (provisional names): `tig-media <command>` and `tig-evidence <command>`.
- **`--help`** and argument errors work with no ffmpeg present and no optional modules installed. Heavy imports are lazy.
- **Output:** `--json` gives machine output. Without it, output is short human text. Diagnostics go to stderr.
- **UTF-8:** stdout and stderr are reconfigured to UTF-8 with `errors="replace"` at start-up, so non-ASCII paths survive piped output on every OS.
- **External tools:** ffmpeg and ffprobe are found by:
  1. `--ffmpeg` / `--ffprobe`;
  2. then `TIG_FFMPEG` / `TIG_FFPROBE`;
  3. then `PATH`.

  Nothing is hard-coded.
- **Output files** go only under an explicit `--out DIR`:
  - `DIR` is created if missing;
  - an existing file is never overwritten without `--overwrite`;
  - names are generated by the tool, never taken raw from input metadata.
- **No network access.** No telemetry.
- **Regions** are fractional, as `x0,y0,x1,y1` in [0,1] with x0 < x1 and y0 < y1. Anything else is an `ARGUMENT_INVALID`.

## 5. Path safety

- **Inputs** must resolve to regular files (or a directory, for commands that document it). Device files, FIFOs and unreadable paths fail with exit 2.
- **Paths recorded inside evidence** are relative POSIX paths under a declared root. These are rejected as `OUTPUT_UNSAFE` / `EVIDENCE_INVALID`:
  - absolute paths and drive letters;
  - `..` segments;
  - NUL bytes;
  - symlinks that resolve outside the root.

## 6. Resource bounds

- Video processing streams frames. **Peak memory must not grow with clip length.**
  - Target: < 300 MB peak RSS for 1080p of any duration, measured by `tests/common/measure.py`.
- Audio processing streams in blocks; memory is O(block).
- Commands accept `--max-frames`, `--max-seconds` and similar caps where relevant. Reaching a cap is `RESOURCE_LIMIT` (exit 6) with partial results.

## 7. Versioning

- Schemas carry `schema: "<name>/v<major>"`. Adding an optional field is allowed within v0; removing or renaming a field needs a new major.
- Tools report `tool_version` from their package metadata.

## 8. Clarifications v0.1 (2026-12-16, from Phase 1 stream reports; additive, no field removed)
- **Evidence status `failed`:** `tig.evidence-result/v0` may carry `status: "failed"`, only together with exit 7 (VERIFICATION_FAILED). Media results never use it.
- **Partial results on exit 6:** the dispatcher prints an error object for exit 6. The partial result goes in `details.partial_result` and its warnings in `details.warnings`. A later dispatcher revision may print a result envelope instead (tracked in ROADMAP).
- **Argument errors:** argparse prints its usage text to **stderr**. With `--json`, stdout still holds exactly one `tig.error/v0` object.
- **Evidence input records are strict:** unknown fields are rejected at every level. The additive rule of §7 applies to tool **output** envelopes, not to input records. A record that needs new fields needs a new record schema version.
- **Evidence exit codes:** a `record_id` mismatch (R5) is exit 2 (the record itself is invalid). A missing, resized or altered artifact is exit 7 (identity failure). §5's "missing input = exit 2" applies to the record file named on the command line, not to the artifacts it lists.
- **Verifier registry:** module-level by design, as the spec's API defines; `verify_record` also accepts an explicit registry, for tests and embedding. This is the one documented exception to STANDARDS' "no global state".

## 9. Clarifications v0.2 (2026-12-16, from Phase 2 stream reports and reviews; additive)
- **Output caps vs resource caps:** a user-chosen output cap such as `--limit N` (inspector) truncates listed items and sets `truncated: true` with a `LIMIT_REACHED` warning; it is exit 0. Only resource caps (§6: time, frames, memory, input size) give `RESOURCE_LIMIT` exit 6.
- **Check tools (asset-readiness, lint):** a complete run whose rules found error-severity problems is `status: "ok"` with exit 3 in asset-readiness, or `status: "partial"` with exit 3 in `tig-kb lint`; info-severity findings never change the exit code unless `--strict`. When several inputs are given and any is unreadable, the run is exit 2 and the other inputs' results go in `details.partial_result`.
- **Verification verdicts:** exit 7 (VERIFICATION_FAILED) and `status: "failed"` also cover verdict tools (`tig-motion conform`, TweenTrace analysis) when the user passes `--fail-on-fail`. Without that flag a FAIL verdict is reported in the result with exit 0.
- **Directory inputs:** where a command takes a directory (knowledge base), `input` is `{kind: "directory", size: null, sha256: null}`.
- **Explicit nulls:** a field a schema documents is always present; an unknown value is `null`, never an omitted key.
- **Multi-file input:** a command taking several files reports `input: {"files": [ ...per-file input objects... ]}`.
- **Memory targets:** the 300 MB target of §6 is for media-core video; tools that must load a whole file (Lune place files) document how memory scales with file size instead.
- **Evidence for import experiments:** until record schema v1 adds an observation label, a Studio import observation is recorded with `status: verified`, `evidence_label: PLAYED`, `claim.kind: observation` (backlog item).
