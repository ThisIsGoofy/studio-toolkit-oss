# Measurements: Roblox Inspector (Stream F)

**Date:** 2026-12-16.

**Platform:**
- Windows 11 Home (10.0.26300);
- Intel Core Ultra 9 275HX (24 logical CPUs);
- 23 GB RAM;
- Lune 0.10.5 (reflection database 0.728.0.7280895).

**Label:** VERIFIED (we ran it). Every timing is one cold process run: Lune start-up, file read and parse, inspection and JSON output.

## Method

1. **Fixture.** `lune run lune/roblox-inspector/tests/perf/gen_perf.luau` writes `tests/_generated/perf_50k.rbxl` (binary, 1,917,948 bytes) and `perf_50k.rbxlx` (XML, 38,720,615 bytes). Both files hold the same content:
   - **50,000 BaseParts** in 500 Models of 100 parts each:
     - every part is rotated;
     - every 10th part is a MeshPart with MeshId and TextureID;
     - every 97th part (when not already a MeshPart) is a UnionOperation;
   - **every 500th part** carries a Decal, a Sound, a PointLight, a ParticleEmitter and a Script;
   - **a ScreenGui** with 50 Frames.

   With `gen_perf.luau <N>`, the generator writes `perf_<N>.rbxl` instead.
2. **Measurement.** Each measured command was run through `python lune/roblox-inspector/tests/perf/measure_win.py <lune> run lune/roblox-inspector/inspect.luau <command> <file> --json`.
   - **Wall time:** Python `time.perf_counter()` around `subprocess.Popen(...).communicate()`.
   - **Peak memory:** the child process's `PeakWorkingSetSize`, read with Win32 `GetProcessMemoryInfo` on the child's handle after it exits. This is peak working set, which is Windows' closest equivalent to peak RSS.
   - **Output:** stdout was captured and counted, not printed.
3. **Repeats.** Each command ran 3 times. The tables give the median time and the median peak. MB = 10^6 bytes.

## 50,000 parts, every command

| Command | Binary `.rbxl`: time (s) | Peak (MB) | XML `.rbxlx`: time (s) | Peak (MB) | JSON stdout (bytes) |
|---|---|---|---|---|---|
| `tree` (default depth 6) | 0.86 | 282.2 | 2.30 | 193.6 | 4,663,484 |
| `assets` | 1.40 | 282.1 | 2.86 | 144.4 | 1,671,043 |
| `bounds` | 2.32 | 330.7 | 3.41 | 333.3 | 12,496,720 |
| `gui` | 0.43 | 282.2 | 1.86 | 144.4 | 14,476 |
| `stats` | 0.55 | 282.2 | 2.00 | 144.3 | 1,792 |
| `scripts` | 0.47 | 282.1 | 1.92 | 144.3 | 14,030 |

Raw runs (s):
- binary: tree 0.86 / 0.81 / 0.90; assets 1.46 / 1.40 / 1.38; bounds 2.32 / 2.31 / 2.39; gui 0.45 / 0.42 / 0.43; stats 0.56 / 0.54 / 0.55; scripts 0.46 / 0.48 / 0.47;
- XML: tree 2.34 / 2.30 / 2.26; assets 2.79 / 2.86 / 2.89; bounds 3.36 / 3.41 / 3.50; gui 1.83 / 1.86 / 1.90; stats 2.00 / 2.06 / 1.96; scripts 1.92 / 1.95 / 1.91.

The peaks varied by less than 1 MB between runs.

## Baselines and scaling

| Run | Time (s) | Peak (MB) |
|---|---|---|
| `--help` (Lune start-up only) | 0.12 | 23.9 |
| `stats` on a 5-instance place | 0.08 | 31.2 |
| `bounds --limit 10` on the 50k binary place | 0.76 | 282.3 |
| `stats`, binary, 10,000 parts | 0.16 | 81.1 |
| `bounds`, binary, 10,000 parts | 0.40 | 96.2 |
| `stats`, binary, 25,000 parts | 0.28 | 156.8 |
| `bounds`, binary, 25,000 parts | 0.99 | 187.4 |
| `stats`, binary, 100,000 parts | 1.03 | 533.9 |
| `bounds`, binary, 100,000 parts | 4.25 | 628.5 |

## Findings

- **Memory comes from the loaded file.** Peak memory grows linearly with instance count, about 5 KB per part for binary files (INFERRED from the 10k, 25k, 50k and 100k runs). Most of it is the loaded file: Lune's `deserializePlace` builds the whole tree in memory, and a binary 50k place peaks at about 282 MB for every command, even `gui` and `stats`. The XML file of the same place peaks lower (about 144 MB) but parses about 1.4 s slower.
- **Large output costs extra.** `bounds` prints one box per part (12.5 MB of JSON at 50k parts). That accounts for the extra time and the extra ~50 MB. With `--limit 10`, `bounds` takes 0.76 s and peaks at 282.3 MB.
- **There is no streaming mode.** Lune's API takes the whole file as one string. CONTRACTS section 6's 300 MB target is written for video. If it were applied here, a binary place of about 50k parts or more would exceed it.

## Reproduce

```
lune run lune/roblox-inspector/tests/perf/gen_perf.luau
python lune/roblox-inspector/tests/perf/measure_win.py <lune> run lune/roblox-inspector/inspect.luau bounds lune/roblox-inspector/tests/_generated/perf_50k.rbxl --json
```

## After the review fixes (2026-12-16, same machine, method and fixture)

Re-measured after the review fixes (explicit nulls, allowlisted numeric asset properties, capped paths with the walk keeping path state per node, `path_elided` in `tree`). Median of 3 runs. VERIFIED.

| Command | Binary `.rbxl`: time (s) | Peak (MB) | XML `.rbxlx`: time (s) | Peak (MB) | JSON stdout (bytes) |
|---|---|---|---|---|---|
| `tree` (default depth 6) | 0.80 | 282.4 | 2.22 | 212.3 | 5,684,592 |
| `assets` | 1.34 | 282.5 | 2.77 | 183.3 | 1,674,607 |
| `bounds` | 2.02 | 355.9 | 3.55 | 393.8 | 12,496,866 |
| `gui` | 0.44 | 282.4 | 1.93 | 183.2 | 14,540 |
| `stats` | 0.53 | 282.4 | 2.05 | 183.3 | 1,869 |
| `scripts` | 0.46 | 282.3 | 1.97 | 183.3 | 14,099 |

Raw runs (s):
- binary: tree 0.81 / 0.79 / 0.80; assets 1.39 / 1.33 / 1.34; bounds 1.97 / 2.02 / 2.06; gui 0.45 / 0.44 / 0.43; stats 0.54 / 0.53 / 0.53; scripts 0.46 / 0.46 / 0.47;
- XML: tree 2.22 / 2.27 / 2.22; assets 2.77 / 2.77 / 2.86; bounds 3.49 / 3.57 / 3.55; gui 1.95 / 1.93 / 1.91; stats 2.04 / 2.07 / 2.05; scripts 1.96 / 1.97 / 2.12.

Changes against the first run:
- **Binary peaks are unchanged** (about 282 MB), except `bounds` (331 → 356 MB; one run 377 MB). The binary load still dominates.
- **XML peaks rose** from about 144 MB to about 183 MB. Each walk node now keeps its path state (escaped name, prefix, parent link) for path capping. INFERRED from the change; not profiled.
- **`tree` output grew** from 4.66 MB to 5.68 MB with the added `path_elided` field.

**Memory and the contract:** the Lead decided on 2026-12-16 that CONTRACTS §6's 300 MB target is for video only. The inspector's memory scales with the input file, because Lune loads the whole file.

**Output size on adversarial shapes** (test `review5_limits_and_output_size`, VERIFIED):
- **Wide** (3,000 models, each holding a part and a decal with the same asset id): with `--limit 10`, every command's JSON is under 40 KB.
- **Deep** (a chain of 4,001 nested folders): `tree --max-depth 100000` lists every level, and each path stays within 1,024 + 64 bytes. With full paths, the total would be about 16 MB, quadratic in depth.

