"""Demo 2: two systems compete for the camera, with and without CameraLease (offline fake engine).

Runs sim.luau with Lune: the CameraLease module on the package's fake engine, a treasure-chest
cutscene and a boss intro, plus one scenario per end path (released, preempted, timeout, respawn,
destroyed). Draws a timeline of who held the camera and what the camera's state was, and checks
that every CameraLease end path restored the camera while the hand-written version left it stuck.
Exit 0 when every expected outcome held, 1 when one did not, 77 when Lune is missing.

Usage (from the repository root): python demos/roblox/camera-conflict/run.py [--update-preview]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_shared"))
import demolib as dl  # noqa: E402

COMMAND = "python demos/roblox/camera-conflict/run.py"
# expected Released reasons per scenario (the end path each one demonstrates)
EXPECTED_ENDS = {
    "preempt": ["TreasureCutscene lease ended: preempted", "BossIntro lease ended: released"],
    "released": ["TreasureCutscene lease ended: released"],
    "timeout": ["BossIntro lease ended: timeout"],
    "respawn": ["TreasureCutscene lease ended: respawn"],
    "destroyed": ["TreasureCutscene lease ended: destroyed"],
}
HOLDER_COLORS = {"": "#e9ecf1", "TreasureCutscene": "#e9b949", "BossIntro": "#8e6cc8"}
CAMERA_COLORS = {"player camera": "#53a265", "cutscene shot": "#e9b949", "boss shot": "#8e6cc8", "mixed": "#d9483b"}


def as_list(v) -> list:
    return v if isinstance(v, list) else []  # Lune encodes an empty table as {}


def category(f: dict) -> str:
    if f["type"] == "Custom" and str(f["subject"]).startswith("Humanoid"):
        return "player camera"
    if f["type"] == "Scriptable" and f["view"] == "cutscene-shot":
        return "cutscene shot"
    if f["type"] == "Scriptable" and f["view"] == "boss-shot":
        return "boss shot"
    return "mixed"


def problem(f: dict) -> str | None:
    """What is wrong at this frame, judged only from the frame (who holds vs what is shown)."""
    cat, h = category(f), f["holder"]
    if " + " in h:
        return "two systems drive the camera"
    if h == "" and cat != "player camera":
        return "stuck: nothing runs, camera not handed back"
    if h == "TreasureCutscene" and cat != "cutscene shot":
        return "cutscene lost its shot"
    if h == "BossIntro" and cat != "boss shot":
        return "boss intro lost its shot"
    return None


def restored(s: dict, st: dict) -> bool:
    ini = s["initial"]
    subject_ok = st["subject"] == ini["subject"] or (s["id"] == "respawn" and st["subject"] == s["final_humanoid"])
    view_ok = ini["type"] != "Scriptable" or st["view"] == ini["view"]  # CFrame is restored only from Scriptable
    return st["type"] == ini["type"] and st["fov"] == ini["fov"] and subject_ok and view_ok


def segments(frames: list[dict], key) -> list[tuple[float, float, str]]:
    segs: list[list] = []
    prev_t = 0.0
    for f in frames:
        k = key(f)
        if segs and segs[-1][2] == k:
            segs[-1][1] = f["t"]
        else:
            segs.append([prev_t, f["t"], k])
        prev_t = f["t"]
    return [tuple(s) for s in segs]


def timeline_svg(scen: list[dict], tmax: float) -> str:
    W, LEFT, RIGHT = 1000, 150, 20
    ROW, GAP, BAND = 140, 12, 18
    H = 30 + len(scen) * (ROW + GAP) + 40
    sx = (W - LEFT - RIGHT) / tmax
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="system-ui,Segoe UI,sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#fff"/>',
         '<defs><pattern id="clash" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
         '<rect width="6" height="6" fill="#e9b949"/><line x1="0" y1="0" x2="0" y2="6" stroke="#8e6cc8" '
         'stroke-width="3"/></pattern></defs>']
    y = 24
    for t in range(int(tmax) + 1):
        x = LEFT + t * sx
        o.append(f'<line x1="{x:.1f}" y1="18" x2="{x:.1f}" y2="{H - 34}" stroke="#eef0f4"/>'
                 f'<text x="{x:.1f}" y="14" font-size="11" text-anchor="middle" fill="#5d6475">{t} s</text>')
    for s in scen:
        ok = restored(s, s["final"])
        badge = "camera restored" if ok else "camera NOT restored"
        o.append(f'<text x="8" y="{y + 14}" font-size="13" font-weight="600" fill="#1f2430">'
                 f'{dl.esc(s["title"][:60])}</text>')
        o.append(f'<rect x="{W - RIGHT - 150}" y="{y + 1}" width="150" height="18" rx="9" '
                 f'fill="{"#1f8a4c" if ok else "#c23b32"}"/><text x="{W - RIGHT - 75}" y="{y + 14}" font-size="11.5" '
                 f'text-anchor="middle" fill="#fff" font-weight="600">{dl.esc(badge)}</text>')
        bands = [("holder", lambda f: f["holder"]), ("camera", category), ("problem", lambda f: problem(f) or "")]
        for bi, (label, key) in enumerate(bands):
            by = y + 26 + bi * (BAND + 6)
            o.append(f'<text x="{LEFT - 8}" y="{by + 13}" font-size="11.5" text-anchor="end" fill="#5d6475">'
                     f'{label}</text>')
            for t0, t1, k in segments(s["frames"], key):
                x0, w = LEFT + t0 * sx, max((t1 - t0) * sx, 0.8)
                if label == "holder":
                    fill = "url(#clash)" if " + " in k else HOLDER_COLORS.get(k, "#999")
                elif label == "camera":
                    fill = CAMERA_COLORS[k]
                else:
                    fill = "#c23b32" if k else "#f3f5f8"
                o.append(f'<rect x="{x0:.1f}" y="{by}" width="{w:.1f}" height="{BAND}" fill="{fill}"><title>'
                         f'{dl.esc(label)} {t0:.2f}-{t1:.2f} s: {dl.esc(k or "none")}</title></rect>')
                if w > 70 and k:
                    txt = k if label != "holder" else k.replace("TreasureCutscene", "Cutscene")
                    o.append(f'<text x="{x0 + 4:.1f}" y="{by + 13}" font-size="11" fill="#fff" font-weight="600">'
                             f'{dl.esc(txt[:int(w / 6.3)])}</text>')
        # FOV as a small line chart in its own band (30..75 degrees)
        fy0 = y + 26 + 3 * (BAND + 6)
        o.append(f'<text x="{LEFT - 8}" y="{fy0 + 13}" font-size="11.5" text-anchor="end" fill="#5d6475">FOV</text>'
                 f'<rect x="{LEFT}" y="{fy0}" width="{tmax * sx:.1f}" height="{BAND}" fill="#f8f9fb"/>')
        pts = " ".join(f'{LEFT + f["t"] * sx:.1f},{fy0 + BAND - (f["fov"] - 30) / 45 * BAND:.1f}' for f in s["frames"])
        o.append(f'<polyline points="{pts}" fill="none" stroke="#1f2430" stroke-width="1.4"/>')
        last = None
        for f in s["frames"]:
            if f["fov"] != last:
                o.append(f'<text x="{LEFT + f["t"] * sx + 3:.1f}" y="{fy0 + 8}" font-size="9.5" fill="#1f2430">'
                         f'{f["fov"]:g}</text>')
                last = f["fov"]
        for i, e in enumerate(as_list(s["events"])):
            if e["kind"] not in ("action",):
                continue
            x = LEFT + e["t"] * sx
            o.append(f'<line x1="{x:.1f}" y1="{y + 22}" x2="{x:.1f}" y2="{y + 26 + 4 * (BAND + 6)}" stroke="#1f2430" '
                     f'stroke-width="1" stroke-dasharray="2 2"/>')
        y += ROW + GAP
    lx = LEFT
    for name, col in [("cutscene", "#e9b949"), ("boss intro", "#8e6cc8"), ("both at once", "url(#clash)"),
                      ("player camera", "#53a265"), ("mixed state", "#d9483b"), ("problem", "#c23b32")]:
        o.append(f'<rect x="{lx}" y="{H - 26}" width="14" height="12" fill="{col}"/><text x="{lx + 18}" '
                 f'y="{H - 16}" font-size="11.5" fill="#1f2430">{name}</text>')
        lx += 128
    o.append("</svg>")
    return "".join(o)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="also rewrite the committed preview.svg")
    a = ap.parse_args()
    demo = dl.Demo("camera-conflict", HERE)
    lune = dl.find_lune()
    if not lune:
        print("SKIP: Lune not found (set TIG_LUNE)")
        return dl.SKIP
    demo.fresh()
    r = demo.lune(lune, HERE / "sim.luau", [], stdout_to=demo.out / "timeline.json")
    demo.expect(r.code == 0, f"the Lune simulation exits 0 (got {r.code})")
    data = r.json()
    scen = {s["id"]: s for s in data["scenarios"]}

    naive = scen["without_lease"]
    probs = {problem(f) for f in naive["frames"]} - {None}
    demo.expect(not restored(naive, naive["final"]),
                f"without CameraLease the camera is left stuck (final: {naive['final']['type']}, "
                f"subject {naive['final']['subject']}, FOV {naive['final']['fov']})")
    demo.expect("two systems drive the camera" in probs and "boss intro lost its shot" in probs,
                f"without CameraLease the timeline shows overlap and a lost shot ({sorted(probs)})")
    for sid, ends in EXPECTED_ENDS.items():
        s = scen[sid]
        got = [e["label"] for e in as_list(s["events"]) if e["kind"] == "ended"]
        demo.expect(got == ends, f"{sid}: lease end reasons {got}")
        end_t = max(e["t"] for e in as_list(s["events"]) if e["kind"] == "restore")
        after = [f for f in s["frames"] if f["t"] > end_t + 1e-9]
        demo.expect(bool(after) and restored(s, after[0]) and restored(s, s["final"]),
                    f"{sid}: camera restored on the first frame after the end ({after[0]['t'] - end_t:.3f} s later) "
                    f"and still at the end of the run")
        bad = [f["t"] for f in s["frames"] if problem(f)]
        demo.expect(not bad, f"{sid}: no frame where the holder and the camera disagree ({len(bad)} found)")
        demo.expect(s["live_connections"] == 0 and s["live_bindings"] == 0 and s["live_timers"] == 0
                    and not as_list(s["warnings"]),
                    f"{sid}: no connections, render bindings, timers or warnings left behind")
    demo.expect(scen["preempt"]["refused_writes"] > 0,
                f"preempt: the cutscene's {scen['preempt']['refused_writes']} writes after losing the camera "
                f"were all refused")
    notes = as_list(scen["destroyed"]["notes"])
    demo.expect(any(n.get("acquire_error") == "destroyed" for n in notes),
                "destroyed: a later acquire is refused with 'destroyed'")

    tmax = max(f["t"] for s in data["scenarios"] for f in s["frames"])
    svg = timeline_svg(data["scenarios"], round(tmax))
    dl.write_preview(demo, svg, a.update_preview)
    ev_html = []
    for s in data["scenarios"]:
        rows = [[f"{e['t']:.3f} s", dl.esc(e["kind"]), dl.esc(e["label"])] for e in as_list(s["events"])]
        fin = s["final"]
        ev_html.append(f"<div class=\"card\"><h3>{dl.esc(s['title'])} "
                       f"{dl.pill('restored' if restored(s, fin) else 'NOT restored', 'ok' if restored(s, fin) else 'bad')}"
                       f"</h3>{dl.table(['time (fake clock)', 'kind', 'event'], rows, raw=True)}"
                       f"<p class=\"small\">start: {dl.esc(s['initial'])}<br>end: {dl.esc(fin)}"
                       f"{'<br>refused writes after the lease ended: ' + str(s['refused_writes']) if s['with_lease'] else ''}"
                       f"</p></div>")
    body = f"""
<h2>Timeline: who held the camera, and what the camera showed</h2>
<div class="card">{svg}<p class="small">Each row is one run on the fake engine at 30 frames per fake second.
<b>holder</b>: <code>CameraLease.current()</code> (or, without CameraLease, every system that believes it drives the
camera). <b>camera</b>: CameraType, CameraSubject and the shot read from the fake camera after each render step.
<b>problem</b>: a frame where the two disagree. Restored means CameraType, CameraSubject and FieldOfView are back to the
snapshot taken before the first lease (the CFrame is only restored when the snapshot was Scriptable, as the spec says;
with Custom the player's camera scripts drive it). After a respawn the restored subject is the new Humanoid.</p></div>
<h2>Events per run</h2><div class="grid">{''.join(ev_html)}</div>
<div class="card small">What this proves: in the fake engine, the module hands the camera back on each of these end
paths and refuses writes from a lease that ended. What it does not prove: anything about Roblox's own camera scripts,
deferred signals or frame timing. The runtime kit for Studio (luau/camera-lease/kit) has not been run.</div>"""
    dl.write_page(demo, "Camera conflict: cutscene vs boss intro, with and without CameraLease",
                  "Two kid-friendly game systems (a treasure-chest cutscene and a giant snail boss intro) want the "
                  "camera at overlapping times. The CameraLease module runs offline in its fake engine.",
                  body, COMMAND)
    return demo.finish()


if __name__ == "__main__":
    sys.exit(main())
