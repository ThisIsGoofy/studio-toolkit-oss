---
name: media-qc-before-publish
description: Run technical QC on a game trailer, promo or clip before anyone publishes it - loudness and true-peak against targets, integrity (damage, timestamp gaps), A/V offset of hits and their sound effects, and black, frozen and silent segments - with media-core, or the video-mcp qc tool when video-mcp is installed. Use when a video is about to be uploaded or shared and when someone says "the trailer is ready". Taste is left to a human.
---

# Media QC before publish

Numbers a machine can check, so a person's review is spent on taste. Each check is `pass`,
`fail` or `not_measured`, always with the measured value and the target.

## What counts as proof

| Proof | Not proof |
|---|---|
| `qc.json` from `qc_media_core.py` (or the video-mcp `qc` result) with every check and its number | "Sounds fine on my headphones", a player's volume slider |
| `not_measured` stated as such | A missing check read as a pass (no audio is never a loudness pass) |
| A/V offsets measured at visual hits (`motion-events` then `av-offset`) | A/V "looks in sync" |

**Taste is never passed by a tool**: pacing, framing, whether it is fun. A person decides, and
the record says so. Kid-friendly content rule: sound effects only, no music.

## Steps

Run in bash (e.g. Git Bash on Windows) from your project's root; Windows PowerShell 5.1 is not
supported for these command sequences. `${CLAUDE_SKILL_DIR}` is this skill's folder, `$TIG_TOOLKIT`
the toolkit checkout (see the toolkit's skills/README.md). ffmpeg and ffprobe: `TIG_FFMPEG` / `TIG_FFPROBE`, then
`PATH`. `<run>` names this run's folder. Install once: `pip install -e "$TIG_TOOLKIT/python/media-core" -e "$TIG_TOOLKIT/python/evidence"`.
Quote every path placeholder you fill in (`"out/<run>/a b.json"`): a path with a space or a
shell character must stay one argument.

1. One-shot QC (loudness -14 LUFS +-1 and true peak <= -1 dBTP by default). It first checks
   the meter on a 997 Hz reference whose loudness is known from BS.1770 (-23.01 LUFS):
   ```bash
   mkdir -p out/<run>
   python "${CLAUDE_SKILL_DIR}/scripts/qc_media_core.py" <clip.mp4> --out out/<run>/qc --av-region <x0,y0,x1,y1>
   ```
   `--av-region` is the screen area where hits flash (fractions); without it A/V is
   `not_measured`. Other targets: `--target-lufs`, `--lufs-tolerance`, `--max-true-peak`,
   `--av-max-ms` (default 45, a studio TARGET), `--max-leading-silence`. Exit 0 all measured
   and passed, 3 nothing failed but something not measured, 7 a check failed (a failed
   `meter_reference` voids every loudness number), 2 bad input, 4 no ffmpeg.
2. The same measurements by hand, when you need one of them:
   ```bash
   python -m media_core loudness <clip.mp4> --json > out/<run>/loudness.json
   python -m media_core true-peak <clip.mp4> --json > out/<run>/true-peak.json
   python -m media_core scan <clip.mp4> --json > out/<run>/scan.json
   python -m media_core motion-events <clip.mp4> --region <x0,y0,x1,y1> --json > out/<run>/motion-events.json
   python -m media_core av-offset <clip.mp4> --visual-events out/<run>/motion-events.json --json > out/<run>/av-offset.json
   ```
   Offset sign: `t_audio - t_video`, positive = audio late.
3. Black, frozen and silent segments, **when video-mcp is installed** (specs/video-mcp.md):
   start the server with `python -m video_mcp --root <media-folder>` and call its `qc` tool on
   the clip. Until then these three are `not_measured`; say so, or check them by eye on a
   contact sheet and record that as a human observation:
   ```bash
   python -m media_core sheet <clip.mp4> --out out/<run>/sheet --every 1
   ```
4. Record the result. The clip is measured as a file, not played in a game: `SIMULATED`, with
   the device class of the machine that ran it:
   ```bash
   tig-evidence new --claim "<clip> technical QC: <verdict>; loudness <lufs> LUFS; true peak <dbtp> dBTP; not measured: <list>; taste not judged" --kind measurement --status verified --label SIMULATED --device-class <desktop|ci> --metric integrated_lufs <lufs> LUFS --root . --artifact out/<run>/qc/qc.json --artifact out/<run>/qc/loudness.json --artifact out/<run>/qc/ref-loudness.json --artifact <clip.mp4> --out out/<run>/qc-record.json
   ```

## Evidence labels

If a person watched it on a phone, that is a separate `--kind observation` record with
`--label PLAYED --device-class physical` naming the person. Nothing measured yet:
`--label NOT_TESTED --status experimental --device-class none`.

## Failure modes, reported honestly

- No audio stream: loudness and true peak are `not_measured`, never pass.
- Silent or very short audio: integrated loudness may not be computed (`not_measured`).
- Damaged file: probe or scan fails (exit 2) or scan reports discontinuities (integrity fail).
- `--out` already has results: refused (exit 2); choose a new folder.
- No onset near a visual event: listed as missing and the A/V check fails.
- A/V needs a visible hit inside the region; motion elsewhere is not seen.
- Platform loudness normalisation varies; -14 LUFS is a target you may change, say which.

## Out of scope

Taste, story, captions and spelling, copyright and licensing, music (never used), and
uploading or publishing (the owner does that, with a clear yes). Dry run on generated clips
(needs ffmpeg): `python "$TIG_TOOLKIT/skills/media-qc-before-publish/examples/dry_run.py"`.
