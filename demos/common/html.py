"""Offline HTML report pages: inline CSS, system fonts, no scripts, no network."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Iterable

from .env import Checks, Run, fmt

CSS = """
:root{--fg:#1d2330;--muted:#5b6475;--line:#d9dee8;--bg:#fbfcfe;--ok:#1f7a3a;--bad:#b42318;--warn:#9a6700;
--a:#2563eb;--b:#d9480f;--c:#7c3aed;--card:#ffffff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 20px 60px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
h3{font-size:16px;margin:18px 0 6px}p{margin:6px 0 10px}.muted{color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0}
table{border-collapse:collapse;width:100%;margin:8px 0;font-size:14px}
th,td{border:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:break-word}
.wrap{overflow-wrap:anywhere;min-width:300px}
th{background:#f1f4f9}td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
code,pre{font:13px/1.45 ui-monospace,Consolas,"Cascadia Mono",Menlo,monospace}
pre{background:#f4f6fa;border:1px solid var(--line);border-radius:8px;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-all}
.pill{display:inline-block;padding:1px 9px;border-radius:999px;font-weight:600;font-size:13px}
.pass{background:#e6f4ea;color:var(--ok)}.fail{background:#fde8e7;color:var(--bad)}.part{background:#fff4d6;color:var(--warn)}
.banner{font-size:18px;font-weight:700;padding:10px 14px;border-radius:10px;margin:14px 0}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}@media(max-width:900px){.grid2{grid-template-columns:1fr}}
img{max-width:100%;height:auto;border:1px solid var(--line);border-radius:6px;background:#000}
svg{max-width:100%;height:auto;background:#fff;border:1px solid var(--line);border-radius:8px}
details summary{cursor:pointer;color:var(--muted)}
"""


def esc(v: Any) -> str:
    return html.escape(str(v), quote=True)


def pill(ok: bool | None, yes: str = "PASS", no: str = "FAIL", other: str = "PARTIAL") -> str:
    if ok is None:
        return f'<span class="pill part">{esc(other)}</span>'
    return f'<span class="pill {"pass" if ok else "fail"}">{esc(yes if ok else no)}</span>'


def table(head: list[str], rows: Iterable[Iterable[Any]], raw: bool = False, num_cols: set[int] | None = None) -> str:
    num_cols = num_cols or set()
    out = ["<table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in head) + "</tr>"]
    for row in rows:
        cells = []
        for i, c in enumerate(row):
            text = c if raw else esc(c)
            cls = ' class="num"' if i in num_cols else ""
            cells.append(f"<td{cls}>{text}</td>")
        out.append("<tr>" + "".join(cells) + "</tr>")
    out.append("</table>")
    return "\n".join(out)


def short(text: str, n: int = 28) -> str:
    """Long values (hashes) are shown as their first characters; checks.json keeps them whole."""
    return text if len(text) <= n else text[:16] + "..."


def checks_section(checks: Checks) -> str:
    rows = []
    for r in checks.rows:
        err = "" if r["error"] is None else fmt(r["error"])
        rows.append([esc(r["name"]), esc(short(fmt(r["measured"]))), esc(short(fmt(r["truth"]))), esc(err),
                     esc(fmt(r["tolerance"])), esc(r["unit"]), pill(r["ok"])])
    banner_cls = "pass" if checks.ok else "fail"
    word = "ALL GROUND-TRUTH CHECKS PASSED" if checks.ok else "A GROUND-TRUTH CHECK FAILED"
    return (f'<div class="banner {banner_cls}">{word} ({sum(r["ok"] for r in checks.rows)}/{len(checks.rows)})</div>'
            + table(["check", "measured", "truth", "error", "tolerance", "unit", "result"], rows, raw=True,
                    num_cols={1, 2, 3, 4}))


def runs_section(runs: list[tuple[str, Run]], root: Path) -> str:
    rows = []
    for label, r in runs:
        status = r.data.get("status") if isinstance(r.data, dict) else None
        rows.append([esc(label), f"<code>{esc(r.display_argv(root))}</code>", esc(r.exit_code), esc(status or "-"),
                     esc(f"{r.seconds:.2f}")])
    return table(["step", "command (run inside out/; paths relative to it)", "exit", "status", "seconds"], rows, raw=True,
                 num_cols={2, 4})


def json_details(title: str, obj: Any, limit: int = 20000) -> str:
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    if len(text) > limit:
        text = text[:limit] + "\n... (cut; the full file is in out/)"
    return f"<details><summary>{esc(title)}</summary><pre>{esc(text)}</pre></details>"


def page(title: str, subtitle: str, body: str) -> str:
    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{esc(title)}</title><style>{CSS}</style></head><body><main>"
            f"<h1>{esc(title)}</h1><p class=\"muted\">{subtitle}</p>{body}"
            "<p class=\"muted\" style=\"margin-top:40px\">Built by the demo script from the tools' JSON output at run time. "
            "Opens offline: no scripts, no network, no external fonts.</p></main></body></html>\n")


def write_page(path: Path, title: str, subtitle: str, body: str) -> None:
    path.write_text(page(title, subtitle, body), encoding="utf-8")
