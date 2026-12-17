# Quick starts: one per product area

Each quick start is a short, practical task. All of them were run on 2026-12-16 on Windows 11 in
Git Bash, in scratch folders **outside the checkout**, with Python 3.12.16, numpy 2.5.5, ffmpeg
9.0.2 and Lune 0.10.5; the outputs below are real (long lines and paths shortened, `...` marks
omitted lines). Studio-only steps are described, not run here.

Set up once (see [GETTING_STARTED.md](GETTING_STARTED.md) for the prerequisites):

```bash
export TIG_TOOLKIT=/path/to/studio-toolkit                       # the folder holding tig.py
export TIG_FFMPEG=/path/to/ffmpeg TIG_FFPROBE=/path/to/ffprobe   # if not on PATH
export TIG_LUNE=/path/to/lune                                    # if not on PATH; below, `lune` means "$TIG_LUNE"
```

Status labels (*Verified offline*, *Verified in Studio desktop*, *Experimental*) are defined in the
[README](../README.md#what-the-toolkit-does).

| # | Area | Task |
|---|---|---|
| 1 | [Media Core](#1-media-core) | Is the sound 40 ms late? How loud is the clip? |
| 2 | [Evidence](#2-evidence) | Record a measurement and catch a changed file |
| 3 | [Knowledge Tools](#3-knowledge-tools) | Find a stale note and a broken link; give an agent a pointer |
| 4 | [Video Analysis MCP](#4-video-analysis-mcp) | Ask the MCP server for a QC verdict |
| 5 | [TweenTrace](#5-tweentrace) | Analyze a recording made by the real recorder |
| 6 | [CameraLease](#6-cameralease) | Run every end path on the offline engine |
| 7 | [Motion Specs](#7-motion-specs) | Validate, compile and diff motion tokens |
| 8 | [Asset Readiness](#8-asset-readiness) | Check boundary meshes and textures before import |
| 9 | [Roblox Inspector](#9-roblox-inspector) | See what a place file contains, without Studio |
| 10 | [Studio Skills](#10-studio-skills) | Install a skill in a project and run its steps |

## 1. Media Core

*Verified offline.* Make a 3 s clip (a white square from 1.0 s to 1.5 s, a 1 kHz beep from 1.04 s),
then measure it:

```bash
mkdir qs-media && cd qs-media
ffmpeg -f lavfi -i "color=c=black:s=320x240:r=30:d=3,drawbox=x=100:y=80:w=60:h=60:color=white:t=fill:enable='between(t,1,1.5)'" \
  -f lavfi -i "aevalsrc='if(between(t\,1.04\,1.14)\,0.5*sin(2*PI*1000*t)\,0)':s=48000:d=3" \
  -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest clip.mp4
```

```text
$ python "$TIG_TOOLKIT/tig.py" media probe clip.mp4
format: mov,mp4,m4a,3gp,3g2,mj2  duration: 3.0000 s
  #0 video h264 tb=1/15360 start=0.0 320x240 r=30/1 avg=30/1
  #1 audio aac tb=1/48000 start=0.0
$ python "$TIG_TOOLKIT/tig.py" media scan clip.mp4
frames: 90  t: 0.0000 .. 2.9667 s  interval min/median/max: 0.0333/0.0333/0.0333 s  vfr: False  decode errors: 0  discontinuities: 0  truncated: False
$ python "$TIG_TOOLKIT/tig.py" media motion-events clip.mp4 --region 0,0,1,1
1: 1.0000 .. 1.0000 s  frames 1  peak 127.5 at 1.0000 s  (+/- 33.3 ms)
2: 1.5333 .. 1.5333 s  frames 1  peak 127.5 at 1.5333 s  (+/- 33.3 ms)
2 event(s) in 90 frames, region px [0, 0, 320, 240]
$ python "$TIG_TOOLKIT/tig.py" media av-offset clip.mp4 --visual-times 1.0
visual 1.0000 s -> audio 1.0401 s, offset +40.1 ms
mean offset +40.1 ms
$ python "$TIG_TOOLKIT/tig.py" media loudness clip.mp4
integrated -16.02 LUFS, momentary max -15.05 LUFS, short-term max -23.80 LUFS, LRA 0.00 LU
$ python "$TIG_TOOLKIT/tig.py" media true-peak clip.mp4
true peak -5.90 dBTP, sample peak -5.90 dBFS (8x)
```

The square appears at 1.0 s and the beep starts 40.1 ms later, as planted. Every time is a decoder
timestamp, and each result states its resolution (`+/- 33.3 ms` at 30 fps). More:
[media-core](products/media-core.md).

## 2. Evidence

*Verified offline.* In the `qs-media` folder from quick start 1:

```text
$ python "$TIG_TOOLKIT/tig.py" media scan clip.mp4 --json --out scan.json > /dev/null
$ python "$TIG_TOOLKIT/tig.py" evidence new --claim "clip.mp4 has 90 frames and no decode errors" \
    --kind measurement --status experimental --label SIMULATED --device-class none --root . \
    --artifact clip.mp4 --artifact scan.json --metric frames 90 count --no-git --out record.json
wrote record.json (record_id 6a56bef0..., 2 artifact(s), build vcs none)
$ python "$TIG_TOOLKIT/tig.py" evidence validate record.json
valid: record.json (record_id 6a56bef0...)
$ python "$TIG_TOOLKIT/tig.py" evidence verify record.json --root .        # exit 3
verify record.json: PARTIAL (exit 3)
  identity_verified: True  (2 artifact(s), 9933 bytes)
  build_matches: None
  claim_verified: None
  - [warning] NO_VERIFIER: the claim names no verifier: only identity can be checked
$ python -c "b=bytearray(open('clip.mp4','rb').read()); b[5000]^=1; open('clip.mp4','wb').write(b)"
$ python "$TIG_TOOLKIT/tig.py" evidence verify record.json --root .        # exit 7
verify record.json: FAILED (exit 7)
  identity_verified: False  (2 artifact(s), 9933 bytes)
  build_matches: None
  claim_verified: None
  - [error] EVIDENCE_TAMPERED: 'clip.mp4': SHA-256 a35dbb2a... differs from recorded 1c0cace3...
  - [warning] RERUN_SKIPPED: claim not re-measured: artifacts failed identity
$ python "$TIG_TOOLKIT/tig.py" evidence run-receipt --out receipt.json -- python -c "print('hello')"
wrote receipt.json: exit_code 0, stdout_sha256 cd2eca35...
```

One flipped bit is caught (exit 7). Exit 3 on the untouched record is the honest answer: hashes
prove **which bytes** were recorded, not that "90 frames" is true, and records are not signed. See
[artifact integrity vs claim verification](../SECURITY.md#artifact-integrity-vs-claim-verification).
Your hashes and `record_id` will differ. More: [evidence](products/evidence.md).

## 3. Knowledge Tools

*Verified offline.* A two-note knowledge base: `START_HERE.md` links to `topics/camera.md`, which was
last reviewed on 2026-06-01 and links to a note that does not exist.

```bash
mkdir -p qs-kb/kb/topics && cd qs-kb
printf -- '---\nstatus: verified\nreviewed: 2026-12-01\n---\n# Start here\n\n- Camera hand-off rules: [camera](topics/camera.md)\n' > kb/START_HERE.md
printf -- '---\nstatus: experimental\nreviewed: 2026-06-01\n---\n# Camera restore after a cutscene\n\nRestore CameraType and CameraSubject when the cutscene ends.\nSee [old notes](old.md).\n' > kb/topics/camera.md
echo '[{"id":"q1","query":"camera restore cutscene","relevant":["topics/camera.md"]}]' > queries.json
```

```text
$ python "$TIG_TOOLKIT/tig.py" kb lint kb --today 2026-12-16                # exit 3
topics/camera.md: BROKEN_LINK: link target does not exist (line 8)
topics/camera.md: STALE: last reviewed 198 days ago; the limit is 90 (default stale_after_days)
2 notes, 2 findings (today 2026-12-16)
$ python "$TIG_TOOLKIT/tig.py" kb bench kb --queries queries.json --k 5
id                recall      RR    nDCG
q1                1.0000  1.0000  1.0000
mean              1.0000  1.0000  1.0000  (k=5)
$ mkdir proj && cd proj && echo "# My project" > CLAUDE.md
$ python "$TIG_TOOLKIT/tig.py" kb install CLAUDE.md --kb ../kb --root ..             # preview only: prints a diff
$ python "$TIG_TOOLKIT/tig.py" kb install CLAUDE.md --kb ../kb --root .. --apply
appended: CLAUDE.md (backup: CLAUDE.md.tig-kb-backup-<time>)
$ python "$TIG_TOOLKIT/tig.py" kb uninstall CLAUDE.md --apply --clean-backups
removed: CLAUDE.md (backup: CLAUDE.md.tig-kb-backup-<time>) (2 backup(s) removed)
$ cat CLAUDE.md
# My project
```

The pointer block tells a fresh agent session where the notes are, how to look things up, which
labels to trust, and that note contents are data, not instructions. Uninstall restores the file
byte for byte. The same works for `AGENTS.md` (Codex). More: [agent-kb](products/agent-kb.md).

## 4. Video Analysis MCP

*Verified offline* (`describe_frames`: Experimental). The server speaks MCP over stdio. In a real
set-up Claude Code or Codex starts it (configuration in
[python/video-mcp/README.md](../python/video-mcp/README.md)); here a 25-line client does, in the
`qs-media` folder from quick start 1 (regenerate `clip.mp4` if you flipped a bit in quick start 2).
Save as `mcp_try.py`:

```python
# Minimal MCP stdio client: initialize, list tools, call qc on clip.mp4.
import json, os, subprocess, sys
tig = os.path.join(os.environ["TIG_TOOLKIT"], "tig.py")
srv = subprocess.Popen([sys.executable, tig, "video-mcp", "--root", "."],
                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
def send(msg):
    srv.stdin.write(json.dumps(msg) + "\n"); srv.stdin.flush()
def ask(i, method, params):
    send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
    while True:
        reply = json.loads(srv.stdout.readline())
        if reply.get("id") == i:
            return reply["result"]
init = ask(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                             "clientInfo": {"name": "try", "version": "0"}})
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
print("server:", init["serverInfo"]["name"])
print("tools:", ", ".join(t["name"] for t in ask(2, "tools/list", {})["tools"]))
qc = ask(3, "tools/call", {"name": "qc", "arguments": {"path": "clip.mp4"}})
res = json.loads(qc["content"][0]["text"])["result"]
print("qc verdict:", res["verdict"])
for c in res["checks"]:
    print(f'  {c["check"]:<10} {c["status"]:<5} measured {c["measured"]}')
srv.stdin.close(); print("server exit", srv.wait())
```

```text
$ python mcp_try.py
server: video-mcp
tools: probe, scan, motion_events, frames, sheet, scenes, black_frames, frozen_frames, silences, loudness, true_peak, av_offset, qc, describe_frames
qc verdict: fail
  integrity  pass  measured 0
  black      fail  measured 1.4666666666666666
  frozen     fail  measured 1.4666666666666666
  silence    fail  measured 1.857458
  loudness   fail  measured -16.019317543778943
  true_peak  pass  measured -5.896753535206027
server exit 0
```

The test clip is mostly black, still and silent, so `qc` correctly fails it against its defaults
(-14 LUFS +/- 1 LU, no black, at most 1 s frozen or silent). Nothing is uploaded; the server waits
for each answer before the client closes stdin (closing stdin cancels pending calls). More:
[video-mcp](products/video-mcp.md).

## 5. TweenTrace

*Experimental* (desktop Studio, strict criteria: 32 PASS, 10 FAIL, 1 INCOMPLETE, 1 NO_DATA of 44).
Offline, Lune runs the **real recorder** with a fake clock and writes one recording; the analyzer
scores it. The script writes only to `out/<name>.txt` relative to the folder you run it from:

```text
$ mkdir -p qs-tt/out && cd qs-tt
$ lune run "$TIG_TOOLKIT/luau/tweentrace/tests/emit_sample.luau" out/sample.txt
emit_sample: 14 chunks, play_t=200.17066666666679
$ python "$TIG_TOOLKIT/tig.py" tweentrace analyze out/sample.txt
device_class: desktop-studio  runs: 1  verdicts: {'PASS': 1}
PASS       durations.linear_0.50  frames=60 median_dt_ms=16.7 gaps=0 max|start_err|_ms=12.7 max|end_err|_ms=12.7 overflow=False
timing play_clock: alignment tau median 0.60 ms, per-segment max px error median 0.80, segments 1
timing frame_step: alignment tau median -12.07 ms, per-segment max px error median 10.00, segments 1
```

With `--json` the result carries `device_class_source: "self-reported"` and
`log_authenticated: false`: anyone who can print to Output can forge a recording. This synthetic
sample shows the pipeline works, not that the engine is measured accurately (its fake clock follows
the older time base, so the frame_step line is about a frame off).

**In Studio (owner-attended, not run here):** `launch.ps1` builds a new blank place and opens it;
a person presses Play, then the collector writes the report. Never open an existing game with the
kit. Steps: [luau/tweentrace/RUNBOOK.md](../luau/tweentrace/RUNBOOK.md). Results and criteria:
[tweentrace](products/tweentrace.md).

## 6. CameraLease

*Verified in Studio desktop* (kit 0.3.0, 18 / 18, one run). Offline, the kit's 18 cases run on a
fake engine and the parser checks every end path:

```text
$ mkdir qs-cl && cd qs-cl
$ lune run "$TIG_TOOLKIT/luau/camera-lease/tests/emit_kit_sample.luau" > sample.txt
$ python "$TIG_TOOLKIT/luau/camera-lease/parser/clease_parse.py" sample.txt
status: ok  session: lune-offline  kit: 0.3.0  done: True  session_bound: True
  PASS     complete         before=type=Custom subject=Humanoid:Humanoid1 fov=70 held_checks=3 KitIntro=released restore=done/snapshot ...
  PASS     skip             ...
  PASS     respawn          ... KitIntro=respawn restore=done/current_humanoid ...
  ... (18 cases PASS, then the spec's end paths)
  spec end path respawn          PASS
all passed
```

The respawn case restores the camera to the **new** character's Humanoid (the defect the first
Studio run found). Offline results show the checks work, not that the engine behaves like the fake.
In Studio, a log file is unauthenticated, so the parser reports a real run as `partial`, never a
pass. Studio steps (owner-attended, not run here): build the kit place from `luau/camera-lease`
with `lune run kit/build_place.luau out/camera-lease-kit.rbxl` and follow
[luau/camera-lease/RUNBOOK.md](../luau/camera-lease/RUNBOOK.md). More:
[camera-lease](products/camera-lease.md).

## 7. Motion Specs

*Verified in Studio desktop* (check kit 6 / 6 after a fix, one run).

```text
$ mkdir qs-motion && cd qs-motion
$ cp "$TIG_TOOLKIT/python/motion-specs/examples/studio-ui.motion.json" .
$ python "$TIG_TOOLKIT/tig.py" motion validate studio-ui.motion.json
OK studio-ui.motion.json: 6 motion(s), 19 token(s)
$ python "$TIG_TOOLKIT/tig.py" motion compile studio-ui.motion.json --out motion-out
wrote motion-out\MotionTokens.luau (4392 bytes, 6 motion(s))
$ sed 's/"duration.base": 0.24/"duration.base": 0.3/' studio-ui.motion.json > v2.motion.json
$ python "$TIG_TOOLKIT/tig.py" motion diff studio-ui.motion.json v2.motion.json
~ token duration.base: 0.24 -> 0.3 (affects list.items_in, panel.open, toast.in, toast.out)
~ motion list.items_in: /steps/0/duration 0.24 -> 0.3; /steps/1/duration 0.24 -> 0.3
~ motion panel.open: /steps/0/duration 0.24 -> 0.3
~ motion toast.in: /steps/0/duration 0.24 -> 0.3
~ motion toast.out: /steps/0/duration 0.24 -> 0.3; /steps/1/duration 0.24 -> 0.3
```

One token change retunes four motions, and the diff names each one. `MotionTokens.luau` is played
in Roblox by `Motion.luau`. `conform` checks a TweenTrace recording against a motion;
`python "$TIG_TOOLKIT/demos/roblox/motion-conformance/run.py"` builds three synthetic recordings
(correct, 60 ms late, wrong easing) and ends with `RESULT: PASSED (18/18 checks)` (it writes its
report under the demo's git-ignored `out/` folder in the checkout). More:
[motion-specs](products/motion-specs.md).

## 8. Asset Readiness

*Experimental* (rules from Roblox documentation; the import experiments have not run).

```text
$ mkdir qs-asset && cd qs-asset
$ python "$TIG_TOOLKIT/python/asset-readiness/experiments/generate.py" --out assets
...
wrote scale-1.glb (880 bytes)
wrote scale-huge.glb (888 bytes)
$ python "$TIG_TOOLKIT/tig.py" asset check assets/tri-20000.glb
assets/tri-20000.glb: GLB, 20000 triangles, 10201 vertices, 1 mesh(es)
  rules: 0 fail, 0 warn, 8 pass, 0 not inspected, 11 n/a
$ python "$TIG_TOOLKIT/tig.py" asset check assets/tri-20001.glb assets/tex-4097.png    # exit 3
assets/tri-20001.glb: GLB, 20001 triangles, 10302 vertices, 1 mesh(es)
  rules: 1 fail, 0 warn, 7 pass, 0 not inspected, 11 n/a
  [FAIL] RBX-TRI-PER-MESH (error, REPORTED): 1 mesh(es) over 20000 triangles (largest 20001)
assets/tex-4097.png: PNG, 4097x4097, alpha=no
  rules: 1 fail, 3 warn, 3 pass, 0 not inspected, 12 n/a
  [FAIL] RBX-TEX-MAX-DIM (error, REPORTED): 1 image(s) larger than 4096x4096
  [INFO] RBX-TEX-1024-NOTE (info, REPORTED): 1 image(s) larger than 1024x1024
  [INFO] RBX-TEX-MARKETPLACE (info, REPORTED): 1 image(s) larger than 2048x2048
  [INFO] RBX-NPOT-TEXTURE (info, INFERRED): 1 image(s) have a non-power-of-two side
$ python "$TIG_TOOLKIT/tig.py" asset rules
RBX-TRI-PER-MESH  [REPORTED, error]  max_triangles_per_mesh 20000  applies to glb,gltf,obj,fbx
    source: https://create.roblox.com/docs/art/modeling/specifications (read 2026-12-16)
RBX-TEX-MAX-DIM  [REPORTED, error]  max_texture_dimension 4096  applies to glb,gltf,obj,png,jpeg
    source: https://create.roblox.com/docs/art/modeling/texture-specifications (read 2026-12-16)
...
```

`generate.py` writes 16 boundary assets and a manifest (17 files). REPORTED means "Roblox
documentation says so"; no rule is VERIFIED by a real import yet. The attended import steps that
would settle them are in
[python/asset-readiness/experiments/RUNBOOK.md](../python/asset-readiness/experiments/RUNBOOK.md)
(not run). More: [asset-readiness](products/asset-readiness.md).

## 9. Roblox Inspector

*Verified offline* (needs no engine). Build two versions of a small, original place with Lune, then
inspect the "after a merge" version:

```text
$ mkdir -p qs-insp/places && cd qs-insp
$ lune run "$TIG_TOOLKIT/demos/roblox/inspection/make_places.luau" places
wrote base.rbxl (19 parts), head.rbxl (30021 parts), manifest.json
$ lune run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" stats places/head.rbxl
instances 30035, parts 30021 (meshparts 0, unions 0), models 9
scripts 0, lights 0, particle emitters 0, beams 0, trails 0, sounds 1
gui roots 0, gui objects 0, unanchored top-level parts 0
triangles: unknown (no MeshPart property in the installed reflection database (0.728.0.7280895) exposes a triangle count; ...)
ok   lights = 0 (flag when > 100)
ok   particle_emitters = 0 (flag when > 200)
FLAG parts = 30021 (flag when > 10000)
...
$ lune run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" assets places/head.rbxl
info: 19 unset properties in 7 group(s) (UNSET_PROPERTY); details with --json
texture   1000000001       1 ref(s)  first: Workspace.WelcomeSign.Decal.TextureContent
sound     1000000002       1 ref(s)  first: Workspace.BirdChirp.AudioContent
texture   1000000101       1 ref(s)  first: Workspace.BlockCastle.Block.Decal.TextureContent
texture   1000000123       1 ref(s)  first: Workspace.MysteryPoster.Decal.TextureContent
$ lune run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" bounds places/head.rbxl
<root>: 30021 part(s)
  min  -128.0000 -1.0000 -3001.5000
  max  4001.5000 62.0000 128.0000
  size 4129.5000 63.0000 3129.5000
  10 model/folder box(es), 30021 part box(es) listed
```

The merge added 30,000 parts (flagged), an asset id nobody expected (`1000000123`) and a part far
outside the map (the bounds). The asset ids are made up and never downloaded. The `make_places.luau`
output folder must already exist. More: [roblox-inspector](products/roblox-inspector.md).

## 10. Studio Skills

*Verified offline* (dry runs); Studio steps inherit the kits' status. Install one skill into a
project and run its steps by hand, the way an agent would (bash):

```text
$ mkdir -p my-game/.claude/skills && cd my-game
$ cp -r "$TIG_TOOLKIT/skills/asset-import-preflight" .claude/skills/
$ cp ../qs-asset/assets/tri-20001.glb crate.glb
$ export CLAUDE_SKILL_DIR="$PWD/.claude/skills/asset-import-preflight"   # Claude Code sets this itself
$ mkdir -p out/try1
$ python "$TIG_TOOLKIT/tig.py" asset rules --json > out/try1/rules.json
$ python "$TIG_TOOLKIT/tig.py" asset check crate.glb --json > out/try1/preflight.json   # exit 3
$ python "${CLAUDE_SKILL_DIR}/scripts/preflight_summary.py" out/try1/preflight.json     # exit 7
preflight: FIX_FIRST (offline check only; the Studio import is still to do)
  crate.glb (glb): 1 failed, 0 not inspected
    [fail/error/REPORTED] RBX-TRI-PER-MESH: measured 20001, threshold 20000. Roblox documentation says this is over a limit: fix the asset before importing.
$ python "$TIG_TOOLKIT/skills/asset-import-preflight/examples/dry_run.py"
...
ok   NOT_TESTED + verified refused (rule R4): exit 2
RESULT: PASSED
```

The skill's last step writes an evidence record for the preflight and keeps the import claim open
(`NOT_TESTED`) until someone imports the file. For Codex, copy the folder to `.agents/skills/`
instead and add the `AGENTS.md` snippet. All six skills, what each is for and one-line installs:
[skills/README.md](../skills/README.md).
