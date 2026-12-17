"""Demo 3: motion spec -> compile -> synthetic TweenTrace dumps -> tig-motion conform -> plots.

Validates and compiles playground-ui.motion.json with tig-motion, writes three synthetic dumps in
the documented tig.tweentrace-dump/v0 format (correct, 60 ms late, wrong easing) with gen_dumps.py,
runs `tig-motion conform` for every motion in every dump, and plots expected vs recorded curves with
the verdicts. Exit 0 when every expected verdict held, 1 when one did not.

Usage (from the repository root): python demos/roblox/motion-conformance/run.py [--update-preview]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_shared"))
sys.path.insert(0, str(HERE))
import demolib as dl  # noqa: E402
import gen_dumps as gd  # noqa: E402

COMMAND = "python demos/roblox/motion-conformance/run.py"
SPEC = HERE / "playground-ui.motion.json"
EXPECTED = {"correct": "PASS", "late-60ms": "FAIL", "wrong-easing": "FAIL"}
# which value to draw per motion: (property, component index, label)
PLOT = {"button.press": ("Scale", 0, "UIScale.Scale"), "panel.open": ("Size", 0, "Size.X.Scale"),
        "toast.in": ("Position", 2, "Position.Y.Scale")}


def recorded_series(dump: dict, obj: str, prop: str, comp: int, t0: float) -> list[tuple[float, float]]:
    tr = next(t for t in dump["tracks"] if t["name"] == obj)
    tid, pid = tr["id"], tr["props"].index(prop) + 1
    # a frame's value = the last recorded value up to and including that frame's C rows (carry forward)
    cur, ft, pts = None, None, []
    for r in dump["rows"]:
        if r[0] == "F":
            if ft is not None and cur is not None:
                pts.append((ft - t0, float(cur)))
            ft = r[2]
        elif r[0] == "C" and r[3] == tid and r[4] == pid:
            cur = r[5] if isinstance(r[5], (int, float)) else r[5][comp]
    if ft is not None and cur is not None:
        pts.append((ft - t0, float(cur)))
    return pts


def chart(spec: dict, motion: str, dump: dict, res: dict, variant: str, x: float, y: float, w: float, h: float) -> str:
    prop, comp, label = PLOT[motion]
    obj = res["object"]
    t0 = res["t0"]
    rec = [(t, v) for t, v in recorded_series(dump, obj, prop, comp, t0) if -0.05 <= t <= 0.45]
    exp = [(i / 400 * 0.45, gd.value_at(spec, motion, prop, i / 400 * 0.45, gd.INITIAL[prop])[comp]) for i in range(401)]
    vals = [v for _, v in rec + exp]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.12 or 0.1
    lo, hi = lo - pad, hi + pad
    X = lambda t: x + 34 + (t + 0.05) / 0.5 * (w - 44)  # noqa: E731
    Y = lambda v: y + 24 + (hi - v) / (hi - lo) * (h - 46)  # noqa: E731
    verdict = res["verdict"]
    col = {"PASS": "#1f8a4c", "FAIL": "#c23b32"}.get(verdict, "#b7791f")
    o = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#fff" stroke="#d9dde5"/>',
         f'<text x="{x + 10}" y="{y + 16}" font-size="12" font-weight="600" fill="#1f2430">{dl.esc(motion)} / '
         f'{dl.esc(variant)}</text>',
         f'<rect x="{x + w - 58}" y="{y + 5}" width="50" height="16" rx="8" fill="{col}"/>'
         f'<text x="{x + w - 33}" y="{y + 17}" font-size="10.5" text-anchor="middle" fill="#fff" font-weight="700">'
         f'{dl.esc(verdict)}</text>']
    for tt in (0.0, 0.1, 0.2, 0.3, 0.4):
        o.append(f'<line x1="{X(tt):.1f}" y1="{y + 24}" x2="{X(tt):.1f}" y2="{y + h - 22}" stroke="#eef0f4"/>'
                 f'<text x="{X(tt):.1f}" y="{y + h - 9}" font-size="9.5" text-anchor="middle" fill="#5d6475">'
                 f'{int(tt * 1000)} ms</text>')
    for v in (lo + pad, hi - pad):
        o.append(f'<text x="{x + 30}" y="{Y(v) + 3:.1f}" font-size="9.5" text-anchor="end" fill="#5d6475">{v:.2f}</text>')
    o.append(f'<polyline points="{" ".join(f"{X(t):.1f},{Y(v):.1f}" for t, v in exp)}" fill="none" '
             f'stroke="#3a6ea5" stroke-width="2" stroke-dasharray="5 3"/>')
    o.append(f'<polyline points="{" ".join(f"{X(t):.1f},{Y(v):.1f}" for t, v in rec)}" fill="none" '
             f'stroke="{col}" stroke-width="1.6"/>')
    o.extend(f'<circle cx="{X(t):.1f}" cy="{Y(v):.1f}" r="1.6" fill="{col}"/>' for t, v in rec)
    o.append(f'<text x="{x + 40}" y="{y + h - 24}" font-size="9.5" fill="#5d6475">{dl.esc(label)}</text>')
    return "".join(o)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="also rewrite the committed preview.svg")
    a = ap.parse_args()
    demo = dl.Demo("motion-conformance", HERE)
    demo.fresh()
    out = demo.out
    spec_rel = "../playground-ui.motion.json"
    v = demo.tool("tig-motion", ["validate", spec_rel, "--json"], stdout_to=out / "validate.json")
    demo.expect(v.code == 0 and v.json()["result"]["valid"] is True, "the motion spec validates")
    c = demo.tool("tig-motion", ["compile", spec_rel, "--out", "compiled", "--json"], stdout_to=out / "compile.json")
    demo.expect(c.code == 0 and (out / "compiled" / "MotionTokens.luau").is_file(), "the spec compiles to MotionTokens.luau")
    g = demo.python(HERE / "gen_dumps.py", [spec_rel, "--out", "dumps"])
    demo.expect(g.code == 0, "synthetic dumps written")
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    truth = json.loads((out / "dumps" / "truth.json").read_text(encoding="utf-8"))
    (out / "conform").mkdir()
    results: dict[tuple[str, str], dict] = {}
    for variant in gd.VARIANTS:
        for p in truth["plays"]:
            m, obj = p["motion"], p["object"]
            r = demo.tool("tig-motion", ["conform", spec_rel, "--motion", m, "--object", obj,
                                         "--dump", f"dumps/{variant}.json", "--json"],
                          stdout_to=out / "conform" / f"{variant}--{m}.json")
            res = r.json().get("result") or {}
            results[(variant, m)] = res
            demo.expect(r.code == 0 and res.get("verdict") == EXPECTED[variant],
                        f"{m} on the {variant} dump: verdict {res.get('verdict')} (expected {EXPECTED[variant]})")
            if variant == "late-60ms":
                late = truth["variants"][variant]["late_s"]
                errs = [s["start_error"] for s in res.get("steps", []) if s.get("start_error")]
                frame = 1 / truth["fps"]
                demo.expect(bool(errs) and abs(max(errs) - late) <= frame + 1e-9,
                            f"{m}: measured start error {max(errs or [0]) * 1000:.1f} ms is within one frame "
                            f"({frame * 1000:.1f} ms) of the injected {late * 1000:.0f} ms")
            if variant == "wrong-easing":
                failed = {ch["name"] for s in res.get("steps", []) for ch in s.get("checks", []) if ch["verdict"] == "FAIL"}
                demo.expect(failed == {"value_error_unit"},
                            f"{m}: only value checks fail when only the easing is wrong ({sorted(failed)})")

    # ---- page
    dumps = {vname: json.loads((out / "dumps" / f"{vname}.json").read_text(encoding="utf-8")) for vname in gd.VARIANTS}
    CW, CH, G = 320, 190, 12
    motions = [p["motion"] for p in truth["plays"]]
    W, H = 3 * CW + 4 * G, len(motions) * (CH + G) + G + 30
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="system-ui,Segoe UI,sans-serif">',
             f'<rect width="{W}" height="{H}" fill="#f7f8fa"/>']
    for i, m in enumerate(motions):
        for j, vname in enumerate(gd.VARIANTS):
            parts.append(chart(spec, m, dumps[vname], results[(vname, m)], vname, G + j * (CW + G), G + i * (CH + G), CW, CH))
    parts.append(f'<line x1="{G}" y1="{H - 14}" x2="{G + 26}" y2="{H - 14}" stroke="#3a6ea5" stroke-width="2" '
                 f'stroke-dasharray="5 3"/><text x="{G + 32}" y="{H - 10}" font-size="11" fill="#1f2430">expected '
                 f'(from the spec)</text><line x1="{G + 180}" y1="{H - 14}" x2="{G + 206}" y2="{H - 14}" '
                 f'stroke="#5d6475" stroke-width="1.6"/><text x="{G + 212}" y="{H - 10}" font-size="11" fill="#1f2430">'
                 f'recorded frames in the synthetic dump (colour = tig-motion verdict). Time from the motion marker.</text>')
    parts.append("</svg>")
    svg = "".join(parts)
    dl.write_preview(demo, svg, a.update_preview)
    rows = []
    for (vname, m), res in results.items():
        for s in res.get("steps", []):
            checks = ", ".join(f"{ch['name']} {ch['verdict']}" for ch in s.get("checks", []))
            se = s.get("start_error")
            ee = s.get("end_error")
            rows.append([dl.esc(vname), dl.esc(m), dl.esc(f"{s['property']} ({s.get('style')} {s.get('direction')})"),
                         dl.pill(s["verdict"], "ok" if s["verdict"] == "PASS" else "bad"),
                         "-" if se is None else f"{se * 1000:.1f}", "-" if ee is None else f"{ee * 1000:.1f}",
                         dl.esc(checks)])
    table = dl.table(["dump", "motion", "step", "verdict", "start error (ms)", "end error (ms)", "checks"], rows,
                     {4, 5}, raw=True)
    compiled = (out / "compiled" / "MotionTokens.luau").read_text(encoding="utf-8")
    body = f"""
<h2>Expected vs recorded</h2><div class="card">{svg}</div>
<h2>Per-step results from <code>tig-motion conform</code></h2><div class="card">{table}
<p class="small">Each dump is synthetic: it says <code>device_class: desktop-studio</code> only because the dump format
requires one of its device classes; <code>meta.synthetic</code> is true and nothing ran in Studio. Back easing constants
are INFERRED by the toolkit (warning <code>EASING_INFERRED</code>). The late dump starts every step 60 ms late; conform
measures it on the dump's own 60 fps frames, so the measured error is quantised to a frame.</p></div>
<h2>The spec and what it compiles to</h2><div class="grid"><div class="card"><h3>playground-ui.motion.json</h3>
<pre>{dl.esc(SPEC.read_text(encoding='utf-8'))}</pre></div><div class="card"><h3>compiled/MotionTokens.luau</h3>
<pre>{dl.esc(compiled[:6000])}</pre></div></div>"""
    dl.write_page(demo, "Motion conformance: a spec, three recordings, three verdicts",
                  "Three UI motions written as named tokens are compiled with tig-motion and checked against "
                  "synthetic TweenTrace dumps: one correct, one 60 ms late, one with the wrong easing.", body, COMMAND)
    return demo.finish()


if __name__ == "__main__":
    sys.exit(main())
