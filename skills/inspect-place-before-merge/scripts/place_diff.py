"""Diff Roblox Inspector results (stats, assets, bounds) between a base and a head place file.

Each directory holds the `--json` output of the inspector for one file:
  stats.json   (lune run lune/roblox-inspector/inspect.luau stats <file> --json)
  assets.json  (... assets <file> --json)
  bounds.json  (... bounds <file> --json)

Flags (exit 7): an asset id in head that is not in base and not on the allow list; an unparsed
asset URI new in head (built-in `rbxasset://` content is listed, not flagged); an inspector heavy-content flag that triggers in head but not in base; a
count growing by more than its limit; the overall bounds growing by more than --max-bounds-growth
studs on any axis; head having part geometry where base had none (NEW_EXTENT). Exit 3: the comparison is incomplete (a missing or unreadable result, a
non-ok status, read failures, unknown classes, truncated lists). Exit 2: bad arguments,
including a --max-growth name that is not one of the inspector's stats counts.
The default growth limits are this studio's starting points (TARGET), not Roblox limits.

Same place per folder (security fix F9): stats, assets and bounds in one folder must carry the same
`input.sha256` (the place file they were made from). A folder mixing results of different places
(say head's assets.json copied from base, which hides every new asset) is MISMATCHED_INPUTS, exit 2:
nothing is compared, so no flag is silently dropped. A result without a hash (--no-hash) cannot be
matched and makes the comparison INCOMPLETE.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_GROWTH = {"parts_total": 1000, "meshparts": 200, "unions": 50, "particle_emitters": 20,
                  "lights": 10, "sounds": 20, "scripts_total": 20, "unanchored_top_level_parts": 0}
COMMANDS = ("stats", "assets", "bounds")
INCOMPLETE_WARNINGS = {"PROPERTY_READ_FAILED", "UNKNOWN_CLASS", "NON_FINITE_GEOMETRY", "LIMIT_REACHED",
                       "UNEXPECTED_VALUE_TYPE", "AMBIGUOUS_PATH"}


def load(d: Path, cmd: str, problems: list[str]) -> dict | None:
    p = d / f"{cmd}.json"
    try:
        doc = json.loads(p.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        problems.append(f"{p.name} in {d.name}: unreadable ({exc.__class__.__name__})")
        return None
    if not isinstance(doc, dict) or doc.get("schema") != "tig.inspect-result/v0" or doc.get("command") != cmd:
        problems.append(f"{p.name} in {d.name}: not a tig.inspect-result/v0 '{cmd}' result")
        return None
    if doc.get("status") not in ("ok", "empty"):
        problems.append(f"{cmd} in {d.name}: status {doc.get('status')!r}")
    for w in doc.get("warnings") or []:
        if w.get("code") in INCOMPLETE_WARNINGS:
            problems.append(f"{cmd} in {d.name}: warning {w.get('code')} x{w.get('count')}")
    if (doc.get("result") or {}).get("truncated"):
        problems.append(f"{cmd} in {d.name}: truncated (do not pass --limit for a merge check)")
    return doc


def asset_map(doc: dict | None) -> tuple[dict[str, dict], set[str]]:
    ids: dict[str, dict] = {}
    unparsed: set[str] = set()
    for a in ((doc or {}).get("result") or {}).get("assets") or []:
        if a.get("id") is None:
            unparsed.add(str(a.get("uri")))
        else:
            ids[str(a["id"])] = a
    return ids, unparsed


def read_allow(path: str | None) -> set[str]:
    if not path:
        return set()
    out = set()
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.add(line)
    return out


def diff(base: Path, head: Path, allow: set[str], growth: dict[str, int], max_bounds: float) -> dict:
    incomplete: list[str] = []
    b = {c: load(base, c, incomplete) for c in COMMANDS}
    h = {c: load(head, c, incomplete) for c in COMMANDS}
    mismatched: list[str] = []
    for side, docs, d in (("base", b, base), ("head", h, head)):
        shas = {c: (doc.get("input") or {}).get("sha256") for c, doc in docs.items() if doc}
        if any(v is None for v in shas.values()):
            incomplete.append(f"{side} ({d.name}): a result has no input sha256; cannot tell it comes from the same place")
        known = {v for v in shas.values() if v is not None}
        if len(known) > 1:
            mismatched.append(f"{side} ({d.name}): results come from different place files: "
                              + ", ".join(f"{c}.json={str(v)[:12]}" for c, v in shas.items()))
    if mismatched:
        return {"verdict": "MISMATCHED_INPUTS", "same_file": None, "flags": [], "incomplete": incomplete,
                "mismatched": mismatched, "new_asset_ids": [], "removed_asset_ids": [], "allowed_new_asset_ids": [],
                "new_builtin_uris": [], "counts": {}, "bounds": None}
    flags: list[dict] = []
    same = None
    if b["stats"] and h["stats"]:
        bs, hs = b["stats"]["input"].get("sha256"), h["stats"]["input"].get("sha256")
        same = bs is not None and bs == hs
    # assets
    ba, bu = asset_map(b["assets"])
    ha, hu = asset_map(h["assets"])
    new_ids = sorted(set(ha) - set(ba))
    for i in new_ids:
        if i not in allow:
            a = ha[i]
            flags.append({"code": "UNEXPECTED_ASSET", "id": i, "kind": a.get("kind"),
                          "where": a.get("instance_path"), "references": a.get("reference_count")})
    builtin_new = []
    for u in sorted(hu - bu):
        if u.lower().startswith("rbxasset://"):
            builtin_new.append(u)  # content shipped with the Roblox client, not an uploaded asset
        else:
            flags.append({"code": "NEW_UNPARSED_ASSET_URI", "uri": u})
    # stats
    counts: dict[str, dict] = {}
    if b["stats"] and h["stats"]:
        unknown = sorted(set(h["stats"]["result"].get("counts") or {}) - set(STATS_COUNTS))
        if unknown:
            incomplete.append(f"stats has counts this check does not know: {unknown}")
        bc = b["stats"]["result"].get("counts") or {}
        hc = h["stats"]["result"].get("counts") or {}
        for k in sorted(set(bc) | set(hc)):
            d = (hc.get(k) or 0) - (bc.get(k) or 0)
            counts[k] = {"base": bc.get(k), "head": hc.get(k), "delta": d}
            if k in growth and d > growth[k]:
                flags.append({"code": "COUNT_GROWTH", "count": k, "delta": d, "limit": growth[k]})
        btrig = {f["name"] for f in b["stats"]["result"].get("flags") or [] if f.get("triggered")}
        for f in h["stats"]["result"].get("flags") or []:
            if f.get("triggered") and f.get("name") not in btrig:
                flags.append({"code": "NEW_HEAVY_FLAG", "flag": f.get("name"), "value": f.get("value"),
                              "threshold": f.get("threshold")})
    # bounds
    bounds = None
    if b["bounds"] and h["bounds"]:
        bb = b["bounds"]["result"].get("bounds") or {}
        hb = h["bounds"]["result"].get("bounds") or {}
        if bb.get("size") and hb.get("size"):
            grow = [hv - bv for hv, bv in zip(hb["size"], bb["size"])]
            bounds = {"base_size": bb["size"], "head_size": hb["size"], "growth": grow}
            if max(grow) > max_bounds:
                flags.append({"code": "BOUNDS_GROWTH", "growth": grow, "limit": max_bounds})
        elif hb.get("size") and not bb.get("size"):
            # the base had no part geometry: growth from nothing cannot be measured as a delta,
            # so any extent the head has is reported rather than silently passed
            bounds = {"base_size": None, "head_size": hb["size"], "growth": None}
            flags.append({"code": "NEW_EXTENT", "head_size": hb["size"], "head_parts": hb.get("parts")})
    verdict = "FLAGGED" if flags else ("INCOMPLETE" if incomplete else "CLEAN")
    return {"verdict": verdict, "same_file": same, "flags": flags, "incomplete": incomplete,
            "new_asset_ids": new_ids, "removed_asset_ids": sorted(set(ba) - set(ha)),
            "allowed_new_asset_ids": sorted(set(new_ids) & allow), "new_builtin_uris": builtin_new, "counts": counts, "bounds": bounds}


# The inspector's `stats` counts (lune/roblox-inspector README); a --max-growth key must be one.
STATS_COUNTS = ("beams", "folders", "gui_objects", "gui_roots", "instances", "lights", "meshparts", "models",
                "particle_emitters", "parts_total", "scripts_total", "sounds", "terrain", "trails",
                "unanchored_top_level_parts", "unions")


def parse_growth(items: list[str]) -> dict[str, int]:
    g = dict(DEFAULT_GROWTH)
    for it in items:
        k, sep, v = it.partition("=")
        if not sep or not k or not v.lstrip("-").isdigit():
            raise ValueError(f"--max-growth expects NAME=INT, got {it!r}")
        if k not in STATS_COUNTS:
            raise ValueError(f"--max-growth: unknown count {k!r}; valid: {', '.join(STATS_COUNTS)}")
        g[k] = int(v)
    return g


def _network_arg(ns):
    """Network audit (docs/security/network-audit.md): a `\\\\host\\share`, `//host/share`, `\\\\?\\UNC` path or
    a mapped network drive is refused before any filesystem call; on Windows touching it makes the OS
    contact the host (SMB, then WebDAV) and can send the user's credentials hash. Pure string work."""
    if sys.platform != "win32":
        return None
    import ctypes
    for k, v in sorted(vars(ns).items()):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            s = x.replace("/", "\\") if isinstance(x, str) else ""
            if s.startswith("\\\\") or s.upper().startswith("\\??\\") or (
                    len(s) >= 2 and s[1] == ":" and s[0].isalpha()
                    and ctypes.windll.kernel32.GetDriveTypeW(s[0] + ":\\") == 4):  # DRIVE_REMOTE
                return k, x
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Diff Roblox Inspector stats/assets/bounds between two place files.")
    ap.add_argument("--base-dir", required=True, help="folder with the base file's stats.json, assets.json, bounds.json")
    ap.add_argument("--head-dir", required=True, help="the same for the head (changed) file")
    ap.add_argument("--allow-assets", help="text file: asset ids expected to be new, one per line, # comments")
    ap.add_argument("--max-growth", action="append", default=[], metavar="NAME=INT",
                    help="allowed increase of a stats count (repeatable); defaults: "
                    + ", ".join(f"{k}={v}" for k, v in DEFAULT_GROWTH.items()))
    ap.add_argument("--max-bounds-growth", type=float, default=64.0, help="studs per axis (default 64)")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    try:
        growth = parse_growth(a.max_growth)
        allow = read_allow(a.allow_assets)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    r = diff(Path(a.base_dir), Path(a.head_dir), allow, growth, a.max_bounds_growth)
    code = {"CLEAN": 0, "INCOMPLETE": 3, "FLAGGED": 7, "MISMATCHED_INPUTS": 2}[r["verdict"]]
    if r["verdict"] == "FLAGGED" and r["incomplete"]:
        r["note"] = "flagged, and the comparison is also incomplete"
    if a.json:
        print(json.dumps(r))
    else:
        print(f"place diff: {r['verdict']}" + ("  (base and head are the same file)" if r["same_file"] else ""))
        for f in r["flags"]:
            print("  flag: " + ", ".join(f"{k}={v}" for k, v in f.items()))
        for p in r.get("mismatched") or []:
            print("  mismatched: " + p)
        for p in r["incomplete"]:
            print("  incomplete: " + p)
        for k, c in r["counts"].items():
            if c["delta"]:
                print(f"  {k}: {c['base']} -> {c['head']} ({c['delta']:+d})")
        if r["bounds"]:
            print(f"  bounds size {r['bounds']['base_size']} -> {r['bounds']['head_size']}")
    return code


if __name__ == "__main__":
    sys.exit(main())
