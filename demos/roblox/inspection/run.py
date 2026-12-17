"""Demo 1: inspect a place before a merge (Roblox Inspector + the inspect-place-before-merge skill).

Generates two versions of an original place with Lune (base, and head "after a merge": a 30,000-part
heavy model, an unexpected asset id and a part far outside the map), runs the Roblox Inspector
`stats`, `assets` and `bounds` on both and the skill's `place_diff.py`, then draws a top-down bounds
map and a diff table into out/index.html. Exit 0 when every expected outcome held, 1 when one did
not, 77 when Lune is missing.

Usage (from the repository root): python demos/roblox/inspection/run.py [--update-preview]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_shared"))
import demolib as dl  # noqa: E402

INSPECT = dl.ROOT / "lune" / "roblox-inspector" / "inspect.luau"
PLACE_DIFF = dl.ROOT / "skills" / "inspect-place-before-merge" / "scripts" / "place_diff.py"
COMMAND = "python demos/roblox/inspection/run.py"
EXPECTED_FLAGS = {"COUNT_GROWTH", "NEW_HEAVY_FLAG", "UNEXPECTED_ASSET", "BOUNDS_GROWTH"}


# ---------------------------------------------------------------------- drawing

def _xz(box: dict) -> tuple[float, float, float, float]:
    (x0, _, z0), (x1, _, z1) = box["min"], box["max"]
    return x0, z0, x1, z1


def bounds_map_svg(base_b: dict, head_b: dict, man: dict) -> str:
    """Two panels: the map area (base vs head), and the whole head world (the stray part)."""
    W, H, PAD = 980, 470, 36
    pw = (W - 3 * PAD) / 2
    ph = H - 2 * PAD - 56
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="system-ui,Segoe UI,sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
           '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
           '<line x1="0" y1="0" x2="0" y2="6" stroke="#e07a1f" stroke-width="2.4"/></pattern></defs>']

    def panel(px: float, title: str, extent: tuple[float, float, float, float]):
        x0, z0, x1, z1 = extent
        s = min(pw / (x1 - x0), ph / (z1 - z0))
        ox = px + (pw - (x1 - x0) * s) / 2
        oy = PAD + 30 + (ph - (z1 - z0) * s) / 2

        def tr(x, z):
            return ox + (x - x0) * s, oy + (z - z0) * s
        out.append(f'<text x="{px}" y="{PAD + 12}" font-size="15" font-weight="600" fill="#1f2430">{dl.esc(title)}</text>')
        out.append(f'<rect x="{ox:.1f}" y="{oy:.1f}" width="{(x1 - x0) * s:.1f}" height="{(z1 - z0) * s:.1f}" '
                   f'fill="#f4f6f9" stroke="#c9ced8"/>')
        return tr, s

    def rect(tr, s, box, fill, stroke, sw=0.8, extra=""):
        a, b, c, d = _xz(box)
        x, y = tr(a, b)
        w, h = max((c - a) * s, 1.2), max((d - b) * s, 1.2)
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{fill}" stroke="{stroke}" '
                   f'stroke-width="{sw}" {extra}/>')
        return x, y, w, h

    base_paths = {p["path"] for p in base_b["part_boxes"]}
    heavy = [c for c in head_b["containers"] if c["class"] != "Workspace" and c["parts"] >= 1000]
    heavy_paths = {c["path"] for c in heavy}

    # panel 1: the map area
    m = man["map_half_size"] + 12
    tr, s = panel(PAD, "Map area, seen from above (X right, Z down)", (-m, -m, m, m))
    for p in base_b["part_boxes"]:
        green = "Grass" in p["path"]
        rect(tr, s, p, "#cfe8c2" if green else "#8fa3b8", "#6f8f62" if green else "#55657a", 0.6)
    for c in heavy:
        x, y, w, h = rect(tr, s, c, "url(#hatch)", "#e07a1f", 2)
        out.append(f'<text x="{x + w / 2:.1f}" y="{y - 5:.1f}" font-size="12" text-anchor="middle" fill="#a3520b" '
                   f'font-weight="600">{dl.esc(c["path"].split(".")[-1])}: {c["parts"]:,} parts (new)</text>')
    stray = []
    for p in head_b["part_boxes"]:
        if p["path"] in base_paths or any(p["path"].startswith(h + ".") for h in heavy_paths):
            continue
        a, b, c2, d = _xz(p)
        if max(abs(a), abs(b), abs(c2), abs(d)) > m:
            stray.append(p)
            continue
        x, y, w, h = rect(tr, s, p, "#d9483b", "#8f241b", 1.2)
        out.append(f'<text x="{x + w + 4:.1f}" y="{y + h:.1f}" font-size="12" fill="#8f241b">'
                   f'{dl.esc(p["path"].split(".")[-1])} (new)</text>')
    for p in stray:
        cx = (p["min"][0] + p["max"][0]) / 2
        cz = (p["min"][2] + p["max"][2]) / 2
        # arrow from the map centre towards the stray part, clipped to the panel
        import math
        ang = math.atan2(cz, cx)
        ex, ez = math.cos(ang) * (m - 6), math.sin(ang) * (m - 6)
        (sx, sy), (tx, ty) = tr(0, 0), tr(ex, ez)
        out.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{tx:.1f}" y2="{ty:.1f}" stroke="#c23b32" stroke-width="2" '
                   f'stroke-dasharray="5 4"/><circle cx="{tx:.1f}" cy="{ty:.1f}" r="5" fill="#c23b32"/>')
        dist = math.hypot(cx, cz)
        out.append(f'<text x="{tx - 8:.1f}" y="{ty + 18:.1f}" font-size="12" text-anchor="end" fill="#c23b32" '
                   f'font-weight="600">{dl.esc(p["path"].split(".")[-1])}: {dist:,.0f} studs away, off the map</text>')

    # panel 2: the whole head world
    hb = head_b["bounds"]
    x0, _, z0 = hb["min"]
    x1, _, z1 = hb["max"]
    padw = 0.06 * max(x1 - x0, z1 - z0)
    tr2, s2 = panel(2 * PAD + pw, "Whole world in head (overall bounds from the inspector)",
                    (x0 - padw, z0 - padw, x1 + padw, z1 + padw))
    rect(tr2, s2, hb, "none", "#1f2430", 1.5, 'stroke-dasharray="6 4"')
    bb = base_b["bounds"]
    x, y, w, h = rect(tr2, s2, bb, "#cfe8c2", "#3d7a37", 1.5)
    out.append(f'<text x="{x + w + 6:.1f}" y="{y + h / 2 + 4:.1f}" font-size="12" fill="#3d7a37">base world '
               f'({bb["size"][0]:,.0f} x {bb["size"][2]:,.0f} studs)</text>')
    for p in stray:
        x, y, w, h = rect(tr2, s2, p, "#d9483b", "#8f241b", 1.5)
        cxp, cyp = x + w / 2, y + h / 2
        out.append(f'<circle cx="{cxp:.1f}" cy="{cyp:.1f}" r="9" fill="none" stroke="#c23b32" stroke-width="2"/>'
                   f'<text x="{cxp - 12:.1f}" y="{cyp + 4:.1f}" font-size="12" text-anchor="end" fill="#c23b32" '
                   f'font-weight="600">{dl.esc(p["path"].split(".")[-1])}</text>')
    out.append(f'<text x="{PAD}" y="{H - 12}" font-size="12" fill="#5d6475">head world size '
               f'{hb["size"][0]:,.0f} x {hb["size"][2]:,.0f} studs (X x Z) vs base {bb["size"][0]:,.0f} x '
               f'{bb["size"][2]:,.0f}</text>')
    out.append(f'<text x="{PAD}" y="{H - 30}" font-size="12" fill="#5d6475">grey/green: base parts; hatched: '
               f'new heavy model; red: new parts. Offline, from Lune-generated files.</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="also rewrite the committed preview.svg")
    a = ap.parse_args()
    demo = dl.Demo("inspection", HERE)
    lune = dl.find_lune()
    if not lune:
        print("SKIP: Lune not found (set TIG_LUNE)")
        return dl.SKIP
    demo.fresh()
    out = demo.out

    demo.lune(lune, HERE / "make_places.luau", ["."])
    man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    res: dict[str, dict[str, dict]] = {}
    for side in ("base", "head"):
        (out / side).mkdir()
        res[side] = {}
        for cmd in ("stats", "assets", "bounds"):
            r = demo.lune(lune, INSPECT, [cmd, f"{side}.rbxl", "--json"], stdout_to=out / side / f"{cmd}.json")
            demo.expect(r.code == 0, f"inspector {cmd} on {side}.rbxl exits 0 (got {r.code})")
            res[side][cmd] = r.json()
    allow = out / "allow.txt"
    allow.write_text("# the castle flag texture this change is meant to add\n"
                     + "\n".join(man["allowed_new_ids"]) + "\n", encoding="utf-8")
    d = demo.python(PLACE_DIFF, ["--base-dir", "base", "--head-dir", "head", "--allow-assets", "allow.txt", "--json"],
                    stdout_to=out / "place-diff.json")
    diff = d.json()

    # ---- expected outcomes (ground truth: manifest.json written by the generator)
    sb, sh = res["base"]["stats"]["result"], res["head"]["stats"]["result"]
    demo.expect(sb["counts"]["parts_total"] == man["base_parts"],
                f"stats counts every base part ({sb['counts']['parts_total']} vs generated {man['base_parts']})")
    demo.expect(sh["counts"]["parts_total"] == man["head_parts"],
                f"stats counts every head part ({sh['counts']['parts_total']} vs generated {man['head_parts']})")
    trig = {f["name"] for f in sh["flags"] if f["triggered"]}
    demo.expect("parts_over_threshold" in trig and not any(f["triggered"] for f in sb["flags"]),
                f"the parts threshold triggers in head only (head flags: {sorted(trig)})")
    ids = {side: {str(x["id"]) for x in res[side]["assets"]["result"]["assets"] if x["id"] is not None}
           for side in ("base", "head")}
    demo.expect(ids["base"] == set(man["base_asset_ids"]) and ids["head"] == set(man["head_asset_ids"]),
                "assets finds exactly the generated asset ids in both files")
    hb = res["head"]["bounds"]["result"]
    bx = man["balloon_position"]
    demo.expect(hb["bounds"]["max"][0] >= bx[0] and hb["bounds"]["min"][2] <= bx[2],
                "head bounds reach the far-away part")
    castle = [c for c in hb["containers"] if c["path"] == man["castle_path"]]
    demo.expect(bool(castle) and castle[0]["parts"] == man["castle_parts"],
                f"bounds groups the {man['castle_parts']:,} castle parts under {man['castle_path']}")
    got = {f["code"] for f in diff["flags"]}
    demo.expect(d.code == 7 and diff["verdict"] == "FLAGGED",
                f"place_diff verdict FLAGGED, exit 7 (got {diff['verdict']}, exit {d.code})")
    demo.expect(got == EXPECTED_FLAGS, f"place_diff flags exactly {sorted(EXPECTED_FLAGS)} (got {sorted(got)})")
    unexpected = sorted({f.get("id") for f in diff["flags"] if f["code"] == "UNEXPECTED_ASSET"})
    demo.expect(unexpected == man["unexpected_ids"] and diff["allowed_new_asset_ids"] == man["allowed_new_ids"],
                f"the unexpected id is flagged ({unexpected}) and the allowed one is not "
                f"({diff['allowed_new_asset_ids']})")
    demo.expect(diff["counts"]["parts_total"]["delta"] == man["head_parts"] - man["base_parts"],
                f"part growth {diff['counts']['parts_total']['delta']:,} = generated difference")

    # ---- page
    svg = bounds_map_svg(res["base"]["bounds"]["result"], hb, man)
    dl.write_preview(demo, svg, a.update_preview)
    rows = [[k, dl.fmt(v["base"]), dl.fmt(v["head"]), ("+" if v["delta"] > 0 else "") + dl.fmt(v["delta"])]
            for k, v in diff["counts"].items() if v["base"] or v["head"]]
    counts = dl.table(["Count (inspector stats)", "base", "head", "change"], rows, {1, 2, 3})
    frows = []
    for f in diff["flags"]:
        detail = ", ".join(f"{k}={v}" for k, v in f.items() if k != "code")
        frows.append([dl.pill(f["code"], "bad"), dl.esc(detail)])
    flags = dl.table(["Flag", "Details (from place-diff.json)"], frows, raw=True)
    arows = []
    for i in sorted(ids["base"] | ids["head"]):
        if i in ids["base"]:
            st = dl.pill("in base", "na")
        elif i in diff["allowed_new_asset_ids"]:
            st = dl.pill("new, on allow list", "ok")
        else:
            st = dl.pill("new, UNEXPECTED", "bad")
        a_ = next(x for x in res["head"]["assets"]["result"]["assets"] if str(x["id"]) == i)
        where = ", ".join(r["instance_path"] for r in a_["references"])
        arows.append([f"<code>{dl.esc(i)}</code>", dl.esc(a_["kind"]), dl.esc(where), st])
    assets = dl.table(["Asset id (made up)", "Kind", "Used at", "Status"], arows, raw=True)
    hdr = [["file", "bytes", "sha256 (first 16)", "parts", "instances"]]
    frows2 = []
    for side in ("base", "head"):
        inp = res[side]["stats"]["input"]
        c = res[side]["stats"]["result"]["counts"]
        frows2.append([f"{side}.rbxl", dl.fmt(inp["size"]), inp["sha256"][:16], dl.fmt(c["parts_total"]),
                       dl.fmt(c["instances"])])
    files = dl.table(hdr[0], frows2, {1, 3, 4})
    body = f"""
<h2>Top-down bounds map</h2><div class="card">{svg}</div>
<h2>Verdict from <code>place_diff.py</code>: {dl.pill(diff['verdict'], 'bad' if diff['verdict'] != 'CLEAN' else 'ok')}</h2>
<div class="card">{flags}<p class="small">Default growth limits are the studio's starting points (TARGET), not
Roblox limits. Triangle counts are not measured by the inspector (stats.triangle_hint is null in Lune 0.10.5).</p></div>
<div class="grid"><div class="card"><h3>Counts</h3>{counts}</div>
<div class="card"><h3>Asset ids</h3>{assets}<p class="small">Ids are only read, never downloaded: the tool cannot tell
what an id contains or who owns it.</p></div></div>
<h2>Files compared</h2><div class="card">{files}</div>"""
    dl.write_page(demo, "Inspect a place before merge",
                  "A small original park place and the same place after a merge, both generated with Lune, "
                  "compared offline with the Roblox Inspector and the inspect-place-before-merge skill.",
                  body, COMMAND)
    return demo.finish()


if __name__ == "__main__":
    sys.exit(main())
