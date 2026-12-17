"""Demo 5: every studio skill's documented dry run, collected on one page.

For each skills/<name>/examples/dry_run.py: runs it with --keep (its outputs are copied before the
dry run cleans up), lists the commands its SKILL.md made the agent run (in order, with exit codes),
finds the evidence records it wrote and runs `tig-evidence verify` on each. The expected result for
every record: identity verified (the artifacts are the hashed files), claim NOT re-measured
(`claim_verified: null`, exit 3), because no independent verifier is registered for these claims.
Exit 0 when every dry run passed and every record verified that way, 1 otherwise, 77 when Lune is
missing.

Usage (from the repository root): python demos/roblox/studio-skills/run.py [--update-preview]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "_shared"))
import demolib as dl  # noqa: E402

COMMAND = "python demos/roblox/studio-skills/run.py"
RUN_RE = re.compile(r"out/(skills-dryrun-[a-z]+-[0-9a-f]+)")
# A dry run that tampers with its own artifact as its last step (to prove verify catches it): the kept
# copy is the tampered one, so verify must fail identity there (exit 7, EVIDENCE_TAMPERED).
TAMPERED_BY_DRY_RUN = {"measure-ui-motion": "the dry run appends one byte to toast.in-conform.json to test tamper detection"}


def skill_commands(skill_md: Path) -> list[str]:
    """The bash lines of SKILL.md's code blocks, in order (continuations joined, comments dropped)."""
    text = skill_md.read_text(encoding="utf-8")
    lines: list[str] = []
    for block in re.findall(r"```(?:bash|sh)?\n(.*?)```", text, re.S):
        buf = ""
        for raw in block.splitlines():
            s = raw.rstrip()
            if s.endswith("\\"):
                buf += s[:-1].strip() + " "
                continue
            s = (buf + s.strip()).strip()
            buf = ""
            if s and not s.startswith("#"):
                lines.append(s)
    return lines


def find_records(root: Path) -> list[Path]:
    recs = []
    for p in sorted(root.rglob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError, OSError):
            continue
        if isinstance(doc, dict) and doc.get("schema") == "tig.evidence-record/v0":
            recs.append(p)
    return recs


def summary_svg(rows: list[dict]) -> str:
    W, RH, TOP = 980, 30, 50
    H = TOP + RH * len(rows) + 56
    VH = H + 14
    cols = [("skill", 16), ("dry run", 300), ("commands", 400), ("records", 490), ("identity", 610),
            ("claim re-measured", 730)]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {VH}" font-family="system-ui,Segoe UI,sans-serif">',
         f'<rect width="{W}" height="{VH}" fill="#fff"/>']
    for name, x in cols:
        o.append(f'<text x="{x}" y="{TOP - 14}" font-size="12" font-weight="700" fill="#1f2430">{name}</text>')

    def pill(x, y, text, col, w=88):
        return (f'<rect x="{x}" y="{y + 6}" width="{w}" height="18" rx="9" fill="{col}"/><text x="{x + w / 2}" '
                f'y="{y + 19}" font-size="11" text-anchor="middle" fill="#fff" font-weight="700">{dl.esc(text)}</text>')
    for i, r in enumerate(rows):
        y = TOP + i * RH
        if i % 2 == 0:
            o.append(f'<rect x="0" y="{y}" width="{W}" height="{RH}" fill="#f7f8fa"/>')
        ids = [v["identity_verified"] for v in r["records"] if (v["artifacts_checked"] or 0) > 0]
        bare = len(r["records"]) - len(ids)
        o.append(f'<text x="16" y="{y + 19}" font-size="12.5" fill="#1f2430">{dl.esc(r["skill"])}</text>')
        o.append(pill(300, y, r["dry_run"], "#1f8a4c" if r["dry_run"] == "PASSED" else "#c23b32"))
        o.append(f'<text x="400" y="{y + 19}" font-size="12" fill="#1f2430">{r["n_commands"]} ran</text>')
        o.append(f'<text x="490" y="{y + 19}" font-size="12" fill="#1f2430">{len(r["records"])}'
                 f'{f" ({bare} no artifacts)" if bare else ""}</text>')
        tampered = any(v.get("note") for v in r["records"])
        ident = "verified" if ids and all(ids) else ("none" if not ids else ("tamper caught" if tampered else "FAILED"))
        o.append(pill(610, y, f"{sum(bool(x) for x in ids)}/{len(ids)} {ident}" if ids else "no records",
                      {"verified": "#1f8a4c", "tamper caught": "#3a6ea5"}.get(ident, "#8a909c"), 116))
        claims = [v["claim_verified"] for v in r["records"]]
        o.append(pill(730, y, "not re-measured" if all(c is None for c in claims) else "re-measured",
                      "#b7791f" if all(c is None for c in claims) else "#3a6ea5", 128))
    o.append(f'<text x="16" y="{H - 14}" font-size="11" fill="#5d6475">Identity verified = every artifact a record '
             f'names exists with its recorded size and SHA-256. It does not prove the claim: no independent verifier '
             f'is registered,</text><text x="16" y="{H + 2}" font-size="11" fill="#5d6475">so tig-evidence leaves '
             f'claim_verified null (exit 3). A record without artifacts (a NOT_TESTED placeholder) has no identity '
             f'to check.</text>')
    o.append(f'<text x="16" y="{H - 32}" font-size="11" fill="#5d6475">"tamper caught": that dry run changes one '
             f'byte of its own artifact on purpose; verify then reports EVIDENCE_TAMPERED (exit 7).</text>')
    o.append("</svg>")
    return "".join(o)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="also rewrite the committed preview.svg")
    a = ap.parse_args()
    demo = dl.Demo("studio-skills", HERE)
    if not dl.find_lune():
        print("SKIP: Lune not found (set TIG_LUNE)")
        return dl.SKIP
    demo.fresh()
    out = demo.out
    rows: list[dict] = []
    for dry in sorted((dl.ROOT / "skills").glob("*/examples/dry_run.py")):
        skill = dry.parent.parent.name
        tmp = out / "kept" / skill
        r = demo.run([sys.executable, str(dry), "--keep", str(tmp)],
                     display=["python", dl.rel(dry, dl.ROOT), "--keep", f"<demo out>/kept/{skill}"], cwd=dl.ROOT)
        (out / f"{skill}.log.txt").write_text(r.stdout + ("\n--- stderr ---\n" + r.stderr if r.stderr else ""),
                                              encoding="utf-8")
        passed = r.code == 0 and "RESULT: PASSED" in r.stdout
        demo.expect(passed, f"{skill}: dry run passed (exit {r.code})")
        # lay the kept files out as the records expect them: <root>/out/<run>/...
        m = RUN_RE.search(r.stdout)
        root = tmp
        if m and tmp.exists() and not (tmp / "out").is_dir():
            root = out / "roots" / skill
            (root / "out").mkdir(parents=True)
            shutil.move(str(tmp), str(root / "out" / m.group(1)))
        log = [ln for ln in r.stdout.splitlines() if re.match(r"^(exit -?\d+|skip )", ln)]
        templates = skill_commands(dry.parent.parent / "SKILL.md")
        cmds = []
        for i, ln in enumerate(log):
            code = ln.split()[1] if ln.startswith("exit") else "not run"
            cmds.append({"exit": code, "template": templates[i] if len(templates) == len(log) else None,
                         "ran": ln[9:].strip() if ln.startswith("exit") else ln[6:].strip()})
        checks = [ln for ln in r.stdout.splitlines() if ln.startswith(("ok   ", "FAIL "))]
        recs = []
        for rec in (find_records(root) if root.exists() else []):
            v = demo.tool("tig-evidence", ["verify", dl.rel(rec, root), "--root", ".", "--json"], cwd=root)
            res = v.json()
            body = res.get("result") or {}
            doc = json.loads(rec.read_text(encoding="utf-8"))
            recs.append({"file": dl.rel(rec, root), "exit": v.code, "status": res.get("status"),
                         "identity_verified": body.get("identity_verified"),
                         "claim_verified": body.get("claim_verified"),
                         "problems": [p.get("code") for p in body.get("problems", [])],
                         "artifacts_checked": body.get("artifacts_checked"),
                         "claim": doc["claim"]["statement"], "label": doc.get("evidence_label"),
                         "status_field": doc.get("status"), "device": (doc.get("device") or {}).get("class")})
        for x in recs:
            with_art = (x["artifacts_checked"] or 0) > 0
            if skill in TAMPERED_BY_DRY_RUN:
                x["note"] = TAMPERED_BY_DRY_RUN[skill]
                demo.expect(x["exit"] == 7 and x["identity_verified"] is False and "EVIDENCE_TAMPERED" in x["problems"],
                            f"{skill}: {x['file']}: verify exit {x['exit']}, EVIDENCE_TAMPERED caught "
                            f"({TAMPERED_BY_DRY_RUN[skill]})")
                continue
            demo.expect(x["exit"] == 3 and x["claim_verified"] is None and (x["identity_verified"] is True or not with_art),
                        f"{skill}: {x['file']}: verify exit {x['exit']}, identity "
                        f"{x['identity_verified']} ({x['artifacts_checked']} artifacts), claim not re-measured")
        demo.expect(bool(recs), f"{skill}: at least one evidence record written ({len(recs)})")
        rows.append({"skill": skill, "dry_run": "PASSED" if passed else "FAILED", "n_commands": len(log),
                     "commands": cmds, "checks": checks, "records": recs})

    svg = summary_svg(rows)
    dl.write_preview(demo, svg, a.update_preview)
    (out / "skills-summary.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    sections = []
    for r in rows:
        crow = [[dl.esc(c["exit"]), f"<code>{dl.esc(c['template'] or c['ran'])}</code>"] for c in r["commands"]]
        rrow = [[f"<code>{dl.esc(x['file'])}</code>", dl.esc(x["claim"]),
                 dl.esc(f"{x['label']} / {x['status_field']} / {x['device']}"),
                 (dl.pill("no artifacts to check", "na") if not x["artifacts_checked"] else
                  dl.pill("identity verified", "ok") if x["identity_verified"] else dl.pill("tamper caught", "info")
                  if x.get("note") else dl.pill("identity FAILED", "bad")),
                 dl.pill("claim not re-measured" if x["claim_verified"] is None else f"claim {x['claim_verified']}",
                         "warn" if x["claim_verified"] is None else "info"),
                 dl.esc(f"exit {x['exit']}; " + ", ".join(x["problems"]) + (f" ({x['note']})" if x.get("note") else ""))]
                for x in r["records"]]
        sections.append(f"""<div class="card"><h3>{dl.esc(r['skill'])} {dl.pill(r['dry_run'], 'ok' if r['dry_run'] == 'PASSED' else 'bad')}</h3>
<p class="small">Commands from <code>skills/{dl.esc(r['skill'])}/SKILL.md</code>, run literally by the dry run with
placeholders filled (exit codes from its log):</p>
{dl.table(['Exit', 'Command (SKILL.md)'], crow, raw=True)}
<p class="small">Evidence records written, and <code>tig-evidence verify --root . --json</code> on each:</p>
{dl.table(['Record', 'Claim', 'Label / status / device', 'Identity', 'Claim', 'verify'], rrow, raw=True)}
<details><summary class="small">{len(r['checks'])} expectations the dry run checked</summary>
<pre>{dl.esc(chr(10).join(r['checks']))}</pre></details></div>""")
    body = f"""<h2>Summary</h2><div class="card">{svg}</div>
<h2>Per skill</h2>{''.join(sections)}
<div class="card small">What this proves: each skill's documented command sequence runs end to end on generated
fixtures, and the records it writes point at exactly the files that were produced. What it does not prove: the claims
themselves. Every dry run is offline (SIMULATED or NOT_TESTED labels): no Studio, no device, no Roblox engine. The
NOT_TESTED record of the asset skill is a placeholder for an import that has not happened.</div>"""
    dl.write_page(demo, "Studio skills: dry runs, commands and evidence",
                  "Every skill in skills/ ships an offline dry run. This page runs them all and checks the evidence "
                  "records they write with tig-evidence.", body, COMMAND)
    return demo.finish()


if __name__ == "__main__":
    sys.exit(main())
