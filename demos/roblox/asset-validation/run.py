"""Demo 4: asset readiness board (tig-asset check on generated assets at and over the limits).

Generates original GLB, OBJ and PNG files with gen_assets.py (a valid small prop; 20,000 and 20,001
triangle meshes; 4096 and 4097 px textures; 4 and 6 bone influences per vertex), runs
`tig-asset rules` and `tig-asset check`, and draws a readiness board: every rule as a column with its
REPORTED/INFERRED label and source link, every file as a row. Exit 0 when exactly the planted
problems were found, 1 otherwise.

Usage (from the repository root): python demos/roblox/asset-validation/run.py [--update-preview]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_shared"))
import demolib as dl  # noqa: E402

COMMAND = "python demos/roblox/asset-validation/run.py"
# the planted problems: file -> the error rules that must fail (every other file: none)
EXPECTED_FAILS = {"pebble_20001.obj": {"RBX-TRI-PER-MESH"}, "grass_4097.png": {"RBX-TEX-MAX-DIM"},
                  "wiggle_6_bones.glb": {"RBX-SKIN-INFLUENCES"}}
# which manifest fact each limit rule must measure
TRUTH_FOR = {"RBX-TRI-PER-MESH": "triangles", "RBX-TEX-MAX-DIM": "texture_px", "RBX-SKIN-INFLUENCES": "influences"}
CELL = {"pass": ("#1f8a4c", "pass"), "fail": ("#c23b32", "FAIL"), "warn": ("#b7791f", "warn"),
        "not_applicable": ("#e9ecf1", "n/a"), "not_inspected": ("#8a909c", "not inspected")}


def short(v) -> str:
    if isinstance(v, dict):
        return ",".join(f"{k}={short(x)}" for k, x in v.items())
    if isinstance(v, list):
        return "[" + ",".join(short(x) for x in v) + "]"
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, int):
        return f"{v:,}"
    return "" if v is None else str(v)


def board_svg(rules: list[dict], files: list[dict]) -> str:
    LEFT, TOP, CW, RH = 170, 150, 62, 34
    W = LEFT + CW * len(rules) + 110
    H = TOP + RH * len(files) + 44
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="system-ui,Segoe UI,sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#fff"/>']
    for j, r in enumerate(rules):
        x = LEFT + j * CW + CW / 2
        lab_col = {"REPORTED": "#3a6ea5", "INFERRED": "#b7791f", "VERIFIED": "#1f8a4c"}.get(r["label"], "#5d6475")
        o.append(f'<a href="{dl.esc(r["source"]["url"]) if r.get("source") else "#"}"><text transform="translate({x + 4:.1f},'
                 f'{TOP - 26}) rotate(-50)" font-size="11" fill="#1f2430">{dl.esc(r["id"].replace("RBX-", ""))}'
                 f'<title>{dl.esc(r["id"])}: {dl.esc(r["check"])} {dl.esc(r.get("threshold"))} ({dl.esc(r["severity"])}, '
                 f'{dl.esc(r["label"])})</title></text></a>')
        o.append(f'<rect x="{x - 26:.1f}" y="{TOP - 20}" width="52" height="14" rx="7" fill="{lab_col}"/>'
                 f'<text x="{x:.1f}" y="{TOP - 9.5}" font-size="8.5" text-anchor="middle" fill="#fff" font-weight="700">'
                 f'{dl.esc(r["label"])}</text>')
    for i, f in enumerate(files):
        y = TOP + i * RH
        name = f["input"]["path"].split("/")[-1]
        o.append(f'<text x="{LEFT - 8}" y="{y + 21}" font-size="12" text-anchor="end" fill="#1f2430">{dl.esc(name)}</text>')
        by_id = {r["id"]: r for r in f["rules"]}
        fails = 0
        for j, r in enumerate(rules):
            res = by_id.get(r["id"])
            kind = res["result"] if res else "not_applicable"
            col, txt = CELL.get(kind, ("#999", kind))
            fails += kind == "fail"
            x = LEFT + j * CW
            meas = short(res.get("measured")) if res and kind not in ("not_applicable",) else ""
            o.append(f'<rect x="{x + 2}" y="{y + 3}" width="{CW - 4}" height="{RH - 6}" rx="5" fill="{col}">'
                     f'<title>{dl.esc(name)} / {dl.esc(r["id"])}: {dl.esc(kind)} {dl.esc(meas)}</title></rect>')
            tcol = "#5d6475" if kind == "not_applicable" else "#fff"
            o.append(f'<text x="{x + CW / 2}" y="{y + 16}" font-size="9.5" text-anchor="middle" fill="{tcol}" '
                     f'font-weight="600">{dl.esc(txt)}</text>')
            if meas and len(meas) <= 10:
                o.append(f'<text x="{x + CW / 2}" y="{y + 27}" font-size="8.5" text-anchor="middle" fill="{tcol}">'
                         f'{dl.esc(meas)}</text>')
        ready = fails == 0
        xr = LEFT + CW * len(rules) + 8
        o.append(f'<rect x="{xr}" y="{y + 7}" width="96" height="20" rx="10" fill="{"#1f8a4c" if ready else "#c23b32"}"/>'
                 f'<text x="{xr + 48}" y="{y + 21}" font-size="11" text-anchor="middle" fill="#fff" font-weight="700">'
                 f'{"READY" if ready else "NOT READY"}</text>')
    o.append(f'<text x="8" y="{H - 14}" font-size="11" fill="#5d6475">Offline file check with tig-asset (rules v0). '
             f'READY = no error rule failed; it is not an import into Roblox. Column labels link to each rule\'s '
             f'source.</text>')
    o.append("</svg>")
    return "".join(o)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="also rewrite the committed preview.svg")
    a = ap.parse_args()
    demo = dl.Demo("asset-validation", HERE)
    demo.fresh()
    out = demo.out
    g = demo.python(HERE / "gen_assets.py", ["--out", "assets"])
    demo.expect(g.code == 0, "synthetic assets written")
    man = json.loads((out / "assets" / "manifest.json").read_text(encoding="utf-8"))
    rr = demo.tool("tig-asset", ["rules", "--json"], stdout_to=out / "rules.json")
    rules = rr.json()["result"]["rules"]
    demo.expect(rr.code == 0 and all(r["label"] in ("REPORTED", "INFERRED", "VERIFIED") for r in rules),
                f"every one of the {len(rules)} rules carries a REPORTED/INFERRED/VERIFIED label")
    demo.expect(all(r["source"].get("url", "").startswith("https://create.roblox.com/")
                    for r in rules if r["label"] == "REPORTED"),
                "every REPORTED rule links to a create.roblox.com source")
    names = list(man)
    c = demo.tool("tig-asset", ["check", *[f"assets/{n}" for n in names], "--json"], stdout_to=out / "check.json")
    doc = c.json()
    files = doc["result"]["files"]
    demo.expect(c.code == 3, f"tig-asset check exits 3 (complete run, error rules failed): got {c.code}")
    for f in files:
        name = f["input"]["path"].split("/")[-1]
        fails = {r["id"] for r in f["rules"] if r["result"] == "fail"}
        demo.expect(fails == EXPECTED_FAILS.get(name, set()),
                    f"{name} ({man[name]['kind']}): failing rules {sorted(fails) or 'none'}")
        for r in f["rules"]:
            key = TRUTH_FOR.get(r["id"])
            if key and key in man[name] and r["result"] in ("pass", "fail"):
                demo.expect(r["measured"] == man[name][key],
                            f"{name}: {r['id']} measured {r['measured']} = generated {man[name][key]}")
    used = [r for r in rules if any(x["id"] == r["id"] and x["result"] != "not_applicable"
                                    for f in files for x in f["rules"])]
    svg = board_svg(used, files)
    dl.write_preview(demo, svg, a.update_preview)
    rrows = []
    for r in rules:
        src = r.get("source") or {}
        link = (f'<a href="{dl.esc(src["url"])}">{dl.esc(src["url"].replace("https://create.roblox.com/docs/", ""))}</a>'
                f' (read {dl.esc(src.get("read_on"))})' if src.get("url") else dl.esc(r.get("inferred_reason", "")))
        kind = {"REPORTED": "info", "INFERRED": "warn", "VERIFIED": "ok"}.get(r["label"], "na")
        rrows.append([f"<code>{dl.esc(r['id'])}</code>", dl.esc(r["check"]), dl.esc(short(r.get("threshold"))),
                      dl.esc(r["severity"]), dl.pill(r["label"], kind), link])
    rtable = dl.table(["Rule", "Check", "Threshold", "Severity", "Label", "Source"], rrows, raw=True)
    frows = [[f"<code>{dl.esc(n)}</code>", dl.esc(m["kind"]),
              dl.esc(", ".join(f"{k} {v:,}" for k, v in m.items() if k not in ("kind",)))] for n, m in man.items()]
    body = f"""
<h2>Readiness board</h2><div class="card">{svg}</div>
<div class="grid"><div class="card"><h3>Generated files (ground truth from gen_assets.py)</h3>
{dl.table(["File", "Built as", "Built with"], frows, raw=True)}</div>
<div class="card"><h3>What READY means here</h3><p>No <b>error</b>-severity rule failed in an offline read of the
file. Warnings and info notes (for example the 1024 px texture note, or OBJ not being an Open Cloud model format) do not
block. The limits come from Roblox documentation (REPORTED, with the page and the date it was read) or from the
toolkit's reasoning (INFERRED). None is VERIFIED by an import yet: the import experiment kit has not been run in
Studio, so a READY file can still be refused, and a NOT READY one is only predicted to be.</p></div></div>
<h2>Rules (from <code>tig-asset rules --json</code>)</h2><div class="card">{rtable}
<p class="small">Source links point to create.roblox.com; this page itself loads nothing from the network.</p></div>"""
    dl.write_page(demo, "Asset readiness board", "Original synthetic assets at and just over Roblox's documented "
                  "import limits, checked offline with tig-asset.", body, COMMAND)
    return demo.finish()


if __name__ == "__main__":
    sys.exit(main())
