# Asset readiness board

**Command:** `python demos/roblox/asset-validation/run.py` (no Lune needed). Report: `out/index.html`.

## What you see

A board with one row per generated file and one column per rule that applied: pass / FAIL / warn /
n/a with the measured value, each column marked REPORTED (from Roblox docs) or INFERRED (the
toolkit's reasoning), and READY / NOT READY per file. Column names link to the rule's source. A
rules table lists every rule with threshold, severity, label and source (page and date read).

## How it is made

`gen_assets.py` writes original files byte by byte: a small textured crate GLB (valid prop),
OBJ meshes with exactly 20,000 and 20,001 triangles, PNG textures of 4096 and 4097 px, and skinned
GLBs with 4 and 6 bone influences per vertex, plus a manifest. Then `tig-asset rules --json` and
`tig-asset check ... --json`.

## What it proves, and what not

- Proves: the offline check flags exactly the over-limit files (`RBX-TRI-PER-MESH`,
  `RBX-TEX-MAX-DIM`, `RBX-SKIN-INFLUENCES`), passes the at-limit ones, measures what the generator
  built, and exits 3 (complete run, error rules failed).
- Does not prove: that Roblox would import or refuse these files. No rule is VERIFIED by an import
  yet; READY means "no error rule failed in an offline read". **Offline results are not Roblox
  engine measurements.** Pixel data, FBX content and animation data are not read by the tool.
