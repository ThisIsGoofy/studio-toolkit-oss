# Asset readiness experiment kit: RUNBOOK (prepared, NOT run)

Purpose: turn rules in `src/asset_readiness/rules/roblox-import.v0.json` from `REPORTED` or
`INFERRED` into `VERIFIED`, by importing boundary-case files into Roblox Studio and recording what
happened as an evidence record. Nothing here has been run yet. The owner runs it, attended.

**Never upload or publish.** The kit only writes files on disk. The import happens in a new,
blank, local place that is never published. If, at any step, Studio says the import needs an
upload to Roblox (or turns the "Upload to Roblox" setting on and will not let you turn it off),
**stop** and record the case as `blocked: needs upload`. Uploading is the owner's decision, made
separately.

## 0. Generate the files

From `python/asset-readiness`:

```
python experiments/generate.py --out out/asset-experiments
```

(`out/` is git-ignored.) This writes the cases below plus `manifest.json`. The thresholds are read
from the rules file at generation time, so the names follow the current limits. Check the files
with the tool before importing:

```
tig-asset check out/asset-experiments/*.glb out/asset-experiments/*.png
```

(or `python -m asset_readiness check ...` with `PYTHONPATH=src`). Each case's
`expected_tool_result` in `manifest.json` is what the tool says; the experiment finds out what
**Roblox** says.

| Case | File (default limits) | Rule probed | Tool says |
|---|---|---|---|
| tri-limit-minus1 / tri-limit / tri-limit-plus1 | `tri-19999.glb`, `tri-20000.glb`, `tri-20001.glb` | RBX-TRI-PER-MESH | pass / pass / fail |
| tex-max / tex-over | `tex-4096.png`, `tex-4097.png` | RBX-TEX-MAX-DIM | pass / fail |
| tex-max-embedded / tex-over-embedded | `tex-4096-embedded.glb`, `tex-4097-embedded.glb` | RBX-TEX-MAX-DIM | pass / fail |
| tex-1024 / tex-1025 | `tex-1024.png`, `tex-1025.png` | RBX-TEX-1024-NOTE (the docs page states both 1024 and 4096) | pass / warn |
| skin-joints-limit / skin-joints-plus1 | `skin-joints-52.glb`, `skin-joints-53.glb` | RBX-SKIN-JOINTS (INFERRED placeholder) | pass / warn |
| skin-influences-limit / -plus1 | `skin-influences-4.glb`, `skin-influences-5.glb` | RBX-SKIN-INFLUENCES | pass / fail |
| scale-tiny / scale-reference / scale-huge | `scale-tiny.glb` (0.01), `scale-1.glb` (1.0), `scale-huge.glb` (10240) | RBX-SCALE-RANGE (INFERRED) | warn / pass / warn |

## 1. Import steps (for each file)

Verify every click path in the Studio you have: menus move between releases. As read on
2026-12-16 from https://create.roblox.com/docs/art/modeling/3d-importer the path is
**File > Import** (meshes and models); for images, use the image import route the current docs
give (Asset Manager or the Importer).

1. Open Roblox Studio and create a **new Baseplate place** (File > New, or the start page). Do not
   open any existing game. Do not publish it. Note the Studio version (Help > About, or the
   start page).
2. **File > Import**, choose the file.
3. In the import window, before clicking Import:
   - File General: **Upload to Roblox: off** (if the option is shown; if it cannot be off, stop: see above).
   - File Geometry: **Scale Unit: Studs** (the default). For the scale cases, import twice: once with
     Studs, once with Meters.
   - Rig General (skin cases): **Rig Type: Custom**.
   - Leave everything else at its default; write down any setting you changed.
4. Before importing, take a screenshot of the import window, with any warning or error icon in the
   hierarchy or settings panel visible; hover each icon and screenshot its tooltip.
5. Click **Import**. Screenshot the result and the **Output** window (View > Output).
6. Close the place **without saving or publishing** (or save it only as a local .rbxl in the
   experiment folder).

## 2. What to observe and write down

For every file:
- Did the import succeed? (yes / no / partly)
- Every warning and error, copied **exactly** (text and where it appeared).
- What was created in the Explorer (MeshPart count, Bone count for skins).

Plus, per case:
- **tri-***: the triangle or polygon count Studio shows (File Geometry shows a polycount), and
  whether the 20,001-triangle mesh is refused, split, or decimated.
- **tex-***: whether the texture is accepted, and its resolution after import (is a 4097 image
  refused or downscaled? is a 4096 one downscaled to 1024?).
- **skin-joints-***: the number of Bone instances created; any "too many bones" message.
- **skin-influences-***: any influence warning; whether the 5-influence mesh is refused or the extra
  influence silently dropped.
- **scale-***: the imported MeshPart's Size (Properties) with Scale Unit = Studs and = Meters; any
  warning about size; whether a very small or very large mesh is clamped.

## 3. Record the outcome as evidence

Put the screenshots, an export of the Output text (`output.txt`), a `notes.txt` with the
observations above, and the generated file itself in one folder per case, for example
`evidence/asset-readiness/tri-limit-plus1/`. Then create a record with `tig-evidence` (see
`python/evidence/README.md`):

```
tig-evidence new \
  --claim "Studio 3D Importer refuses a single mesh of 20001 triangles (rule RBX-TRI-PER-MESH)" \
  --root evidence/asset-readiness/tri-limit-plus1 \
  --artifact tri-20001.glb --artifact import-window.png --artifact output.txt --artifact notes.txt \
  --kind observation --status verified --label PLAYED \
  --device-class desktop --os "<OS and version>" \
  --notes "Studio version <x>; settings changed: none; result: <what happened>" \
  --out evidence/asset-readiness/tri-limit-plus1/record.json
```

Lead decision (2026-12-16): import experiments use status `verified`, evidence label `PLAYED`
and claim kind `observation` (the record vocabulary has no import-specific label; that gap is on
the backlog). The claim
must say what was actually seen, including "accepted" outcomes (a limit that is **not** enforced
is a result too). Run `tig-evidence validate` on the record.

## 4. Upgrading a rule

Only after the owner has reviewed the evidence: in a reviewed change to the rules file, set the
rule's `label` to `VERIFIED`, add `source.evidence_record` (the record id), keep the documentation
`url` and `read_on`, and adjust `threshold` / `severity` to what was observed (for example, if 4097
textures are downscaled rather than refused, RBX-TEX-MAX-DIM may become `warn`). The rules
validator refuses a `VERIFIED` rule without `evidence_record`. Re-run the tests: the boundary tests
read thresholds from the rules file, so they follow the change.
