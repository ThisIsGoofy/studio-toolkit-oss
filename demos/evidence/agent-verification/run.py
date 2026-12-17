"""Demo: "an AI agent claims X" - evidence records verified, tampered, contradicted and forged.

One command regenerates everything under out/:
    python demos/evidence/agent-verification/run.py

Only the public CLI `python -m evidence_core` is used. No ffmpeg needed.
Exit 0 when every scenario gives the expected verdict, 1 otherwise.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from demos.common.env import Checks, fresh_dir, run_cli, write_json  # noqa: E402
from demos.common.html import checks_section, esc, json_details, pill, runs_section, table, write_page  # noqa: E402

CREATED = "2026-12-16T00:00:00Z"  # fixed so the record bytes are reproducible
CLAIM = "The jump pad's bounce animation lasts 600 ms"
TAMPER_FILE = "artifacts/report.txt"


def redact(obj):
    """Show machine paths in the report by file name only (the files in out/ keep them)."""
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str) and (os.path.isabs(obj) or (len(obj) > 2 and obj[1] == ":")):
        return "<...>/" + Path(obj.replace("\\", "/")).name
    return obj


def new_record(runs, out: Path, root: str, name: str, value, label: str) -> dict:
    params = json.dumps({"artifact": "artifacts/result.json", "pointer": "/result/duration_ms",
                         "metric": "duration_ms"})
    r = run_cli("evidence_core", ["--json", "new", "--claim", CLAIM if value == 600 else
                                  CLAIM.replace("600", str(value)), "--kind", "measurement",
                                  "--label", "SIMULATED", "--device-class", "desktop", "--root", root,
                                  "--artifact", "artifacts/result.json", "--artifact", TAMPER_FILE,
                                  "--metric", "duration_ms", str(value), "ms", "--tolerance", "duration_ms=5",
                                  "--verifier", "json.metric", "--verifier-params", params,
                                  "--receipt", "receipt.json", "--no-git", "--created-at", CREATED,
                                  "--out", name], cwd=out)
    runs.append((label, r))
    if r.exit_code != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit(2)
    return json.loads((out / name).read_text("utf-8"))


def verify(runs, out: Path, record: str, root: str, label: str):
    r = run_cli("evidence_core", ["--json", "verify", record, "--root", root, "--rerun"], cwd=out)
    runs.append((label, r))
    return r


def problems_of(r) -> list[dict]:
    d = r.data or {}
    if d.get("schema") == "tig.error/v0":
        return list((d.get("details") or {}).get("problems") or [{"code": d.get("code"), "message": d.get("message")}])
    return list((d.get("result") or {}).get("problems") or [])


def main() -> int:
    t0 = time.perf_counter()
    out = fresh_dir(HERE / "out")
    runs: list = []
    work = out / "work"
    work.mkdir()
    shutil.copyfile(HERE / "agent_task.py", work / "agent_task.py")

    # 1. The agent runs its task under run-receipt (the receipt records argv, exit code, hashes).
    rr = run_cli("evidence_core", ["--json", "run-receipt", "--out", "../receipt.json", "--kind", "tool-run",
                                   "--result-file", "artifacts/result.json", "--", sys.executable,
                                   "agent_task.py"], cwd=work)
    runs.append(("agent task under run-receipt", rr))
    if rr.exit_code != 0:
        sys.stderr.write(rr.stdout + rr.stderr)
        return 2
    receipt = json.loads((out / "receipt.json").read_text("utf-8"))

    # 2. The honest record.
    honest = new_record(runs, out, "work", "claim-honest.json", 600, "record: honest claim (600 ms)")
    v_validate = run_cli("evidence_core", ["--json", "validate", "claim-honest.json"], cwd=out)
    runs.append(("validate honest record", v_validate))
    v_honest = verify(runs, out, "claim-honest.json", "work", "verify honest record")

    # 3. The same record, one byte of an artifact changed (in a copy of the work folder).
    shutil.copytree(work, out / "work-tampered")
    target = out / "work-tampered" / TAMPER_FILE
    data = bytearray(target.read_bytes())
    pos = data.index(b"safely")
    before = bytes(data[pos:pos + 1])
    data[pos] = ord("S")
    target.write_bytes(bytes(data))
    v_tamper = verify(runs, out, "claim-honest.json", "work-tampered", "verify after a 1-byte change")

    # 4. The agent over-claims: the record says 450 ms but its own result file says 600 ms.
    new_record(runs, out, "work", "claim-overclaim.json", 450, "record: over-claim (450 ms)")
    v_over = verify(runs, out, "claim-overclaim.json", "work", "verify over-claim")

    # 5. Forgery: the honest record edited by hand to claim 450 ms (record_id left as it was).
    forged = json.loads(json.dumps(honest))
    forged["claim"]["statement"] = CLAIM.replace("600", "450")
    forged["claim"]["metrics"][0]["value"] = 450
    (out / "claim-forged.json").write_text(json.dumps(forged, indent=2), encoding="utf-8")
    v_forged = verify(runs, out, "claim-forged.json", "work", "verify hand-edited record")

    # 6. Forgery: a record pointing outside its root.
    escape = json.loads(json.dumps(honest))
    escape["artifacts"][1]["path"] = "../receipt.json"
    (out / "claim-escape.json").write_text(json.dumps(escape, indent=2), encoding="utf-8")
    v_escape = verify(runs, out, "claim-escape.json", "work", "verify record with ../ path")

    scenarios = [
        ("Honest record", "The agent ran its task under run-receipt and recorded its claim with both artifacts.",
         v_honest, 3, ["INDEPENDENCE_LOW"]),
        ("One byte changed", f"Same record; in a copy of the work folder, {TAMPER_FILE} had one byte changed "
         f"({before.decode()!r} → 'S', size unchanged).", v_tamper, 7, ["EVIDENCE_TAMPERED"]),
        ("Over-claim", "A new, well-formed record that claims 450 ms while the agent's own result file says 600 ms.",
         v_over, 7, ["CLAIM_FAILED"]),
        ("Forged record", "The honest record edited by hand to say 450 ms, keeping the old record_id.",
         v_forged, 2, ["R5"]),
        ("Path escape", "The honest record edited so an artifact path points outside the root (../receipt.json).",
         v_escape, 2, ["PATH_UNSAFE"]),
    ]

    ck = Checks()
    ck.equal("validate honest record: exit code", v_validate.exit_code, 0)
    ck.equal("receipt: exit code of the agent's command", receipt["exit_code"], 0)
    art = {a["path"]: a for a in honest["artifacts"]}
    ck.equal("receipt's result_sha256 equals the record's sha256 of result.json",
             receipt.get("result_sha256") == art["artifacts/result.json"]["sha256"], True)
    ck.equal("honest record: identity_verified", (v_honest.data or {}).get("result", {}).get("identity_verified"), True)
    ck.equal("honest record: re-read metric", (v_honest.data or {}).get("result", {}).get("measured", {}).get(
        "duration_ms"), 600)
    rows = []
    for name, what, r, want_exit, want_codes in scenarios:
        codes = [p.get("code") for p in problems_of(r)]
        ck.equal(f"{name}: exit code", r.exit_code, want_exit)
        for c in want_codes:
            ck.equal(f"{name}: problem {c} reported", c in codes, True)
        d = r.data or {}
        res = d.get("result") or {}
        verdict = {0: "VERIFIED", 3: "IDENTITY OK, CLAIM NOT INDEPENDENTLY VERIFIED", 7: "FAILED",
                   2: "REFUSED (invalid record)"}.get(r.exit_code, f"exit {r.exit_code}")
        why = "<br>".join(f"<code>{esc(p.get('code'))}</code> {esc(p.get('message'))}" for p in problems_of(r)[:6])
        ok_exit = r.exit_code == want_exit
        rows.append([f"<b>{esc(name)}</b><br><span class='muted'>{esc(what)}</span>",
                     f"{esc(r.exit_code)} {pill(ok_exit, 'as expected', 'unexpected')}",
                     esc(verdict), esc(json.dumps(res.get("identity_verified")) if res else "-"),
                     esc(json.dumps(res.get("claim_verified")) if res else "-"),
                     esc(json.dumps(res.get("measured")) if res.get("measured") is not None else "-"),
                     f'<div class="wrap">{why}</div>'])

    rec = redact(receipt)
    rec_rows = [[k, json.dumps(v, ensure_ascii=False)] for k, v in rec.items()]
    elapsed = time.perf_counter() - t0
    body = f"""
<div class="card"><b>The story.</b> A pretend AI agent says: <i>"{esc(CLAIM)}."</i> It ran its test under
<code>tig-evidence run-receipt</code>, then wrote an evidence record that points at its two output files.
Below, <code>tig-evidence verify --rerun</code> checks that record as it is, after one byte of an artifact is
changed, when the agent over-claims, and when someone forges the record by hand.</div>
{checks_section(ck)}
<h2>What verify said, and why</h2>
{table(["scenario", "exit", "verdict", "identity verified", "claim verified", "re-measured", "reasons (problem codes)"],
       rows, raw=True)}
<p class="muted">Exit codes (CONTRACTS §3): 0 verified, 3 partial, 7 verification failed, 2 invalid record.
The honest record stops at exit 3 on purpose: the only verifier the CLI ships for numbers, <code>json.metric</code>,
re-reads the agent's own file. A match is reported, but it is not an independent measurement, so
<code>claim_verified</code> stays null. Exit 0 needs a verifier registered in code that measures for itself.</p>
<h2>The one-byte change</h2>
<p>File <code>{esc(TAMPER_FILE)}</code>, byte offset {pos}: <code>{esc(before.hex())}</code> ({esc(before.decode())!s})
→ <code>{ord('S'):02x}</code> (S). The size did not change; only the SHA-256 did.</p>
<h2>The receipt (from run-receipt)</h2>
{table(["field", "value"], rec_rows)}
<p class="muted">A receipt shows that a command ran on this machine with this exit code and these output hashes.
It does not show the output is correct, and a receipt can be written by hand: it is data, never re-run.</p>
<h2>What this proves, and what it does not</h2>
<ul><li>Tampering with any artifact byte, contradicting the agent's own result, editing a record by hand and
pointing outside the root are all caught, with the stated exit codes.</li>
<li>It does not prove who wrote the record (no signatures in v0), nor that the agent's measurement is right:
a hash proves identity, not truth. Someone who rewrites the artifact <i>and</i> builds a fresh record with
<code>new</code> gets a valid record; only an independent verifier or a re-measurement catches that.</li></ul>
<h2>Commands that ran</h2>{runs_section(runs, out)}
<p class="muted">Whole demo: {elapsed:.1f} s.</p>
{json_details('honest record', redact(honest))}
{json_details('verify output, honest record', redact(v_honest.data))}
{json_details('verify output, one byte changed', redact(v_tamper.data))}
{json_details('verify output, forged record', redact(v_forged.data))}
"""
    write_page(out / "index.html", "An AI agent claims X: what verify says",
               "Demo: tig-evidence records, tamper detection, a receipt and a forged record.", body)
    write_json(out / "checks.json", {"ok": ck.ok, "checks": ck.rows, "seconds": elapsed})
    print(f"agent-verification: {'PASS' if ck.ok else 'FAIL'} in {elapsed:.1f} s")
    print(ck.report())
    print(f"report: {(out / 'index.html').relative_to(HERE.parents[2]).as_posix()}")
    return 0 if ck.ok else 1


if __name__ == "__main__":
    sys.exit(main())
