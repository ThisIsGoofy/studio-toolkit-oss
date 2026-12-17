"""Turn a `tig-asset check --json` result into a per-file action list, by rule label.

Every finding keeps the rule id, its label (REPORTED from Roblox docs, INFERRED by us, VERIFIED
by our own import experiment), the measured value and the threshold, plus what to do about it.
A rule that could not be inspected is never counted as passing.

Rule set (security fix F8): the result's `params.rules` names the rule set the tool used. Only the
built-in set (`builtin:...`) can give READY_FOR_IMPORT_TEST. A custom `--rules` file is marked
(`rules.builtin: false`) and gives CUSTOM_RULES (exit 3): a permissive file must not turn into a
READY. `--accept-custom-rules` is the documented override: then a clean result is
READY_WITH_CUSTOM_RULES (exit 0) and the summary still names the custom file.

Exit codes: 0 every file inspected and no error-severity rule failed; 3 nothing failed but some
rule was not inspected, or the result itself is not whole (status not "ok", no `result`, no
files, a file with no rules, a rule result this summary does not know): never READY; 7 an
error-severity rule failed; 2 unreadable input.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ADVICE = {
    ("fail", "REPORTED"): "Roblox documentation says this is over a limit: fix the asset before importing.",
    ("fail", "INFERRED"): "Our reasoning, not a documented limit: fix it, or run the import experiment and record the outcome.",
    ("fail", "VERIFIED"): "Our own import experiment showed this fails: fix the asset.",
    ("warn", "REPORTED"): "Documented guidance, not a hard limit: fix it or write down why it is acceptable.",
    ("warn", "INFERRED"): "Our reasoning only: check it in an import (Studio), then decide.",
    ("warn", "VERIFIED"): "Seen in our own import experiment: decide with that evidence.",
    ("not_inspected", None): "Not checked by the tool (for example FBX content, a missing image): check it in a Studio import; it is NOT a pass.",
}


def advice(result: str, label: str) -> str:
    return ADVICE.get((result, label)) or ADVICE.get((result, None)) or ""


BUILTIN_PREFIX = "builtin:"
KNOWN_RESULTS = {"pass", "fail", "warn", "not_applicable", "not_inspected"}


def summarise(doc: dict) -> dict:
    if not isinstance(doc, dict) or doc.get("schema") != "tig.asset-result/v0":
        raise ValueError("not a tig.asset-result/v0 result (an error object? check the tool's exit code)")
    incomplete: list[str] = []
    if doc.get("status") != "ok":
        incomplete.append(f"tool status {doc.get('status')!r}, not 'ok'")
    result = doc.get("result")
    if not isinstance(result, dict):
        incomplete.append("no result object")
        result = {}
    if not result.get("files"):
        incomplete.append("no files in the result")
    files = []
    for f in result.get("files") or []:
        path = (f.get("input") or {}).get("path") if isinstance(f, dict) else None
        rules = f.get("rules") if isinstance(f, dict) else None
        if not rules:
            incomplete.append(f"{path}: no rules were applied")
        items = []
        for r in rules or []:
            res = r.get("result")
            if res not in KNOWN_RESULTS:
                incomplete.append(f"{path}: rule {r.get('id')} has unknown result {res!r}")
                continue
            if res in ("fail", "warn", "not_inspected"):
                items.append({"id": r.get("id"), "result": res, "severity": r.get("severity"),
                              "label": r.get("label"), "measured": r.get("measured"),
                              "threshold": r.get("threshold"), "message": r.get("message"),
                              "do": advice(res, r.get("label"))})
        files.append({"path": path, "format": f.get("format") if isinstance(f, dict) else None,
                      "failed": [i["id"] for i in items if i["result"] == "fail"],
                      "not_inspected": [i["id"] for i in items if i["result"] == "not_inspected"],
                      "findings": items})
    params = doc.get("params") if isinstance(doc.get("params"), dict) else {}
    rp = params.get("rules")
    builtin = isinstance(rp, str) and rp.startswith(BUILTIN_PREFIX)
    rules = {"param": rp, "builtin": builtin, "name": params.get("rules_name"), "version": params.get("rules_version")}
    return {"files": files, "incomplete": incomplete, "rules": rules,
            "rules_source": ("tig-asset rules (labels as published by the tool)" if builtin
                             else f"CUSTOM rules file {rp!r}: not the built-in rule set; labels are the file's own")}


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
    ap = argparse.ArgumentParser(description="Per-file action list from a tig-asset check JSON result.")
    ap.add_argument("check_json", help="the stdout of `tig-asset check <files...> --json`")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    ap.add_argument("--accept-custom-rules", action="store_true",
                    help="allow a READY verdict (READY_WITH_CUSTOM_RULES) for a result made with a custom --rules file")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    try:
        s = summarise(json.loads(Path(a.check_json).read_bytes().decode("utf-8-sig")))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"error: {a.check_json}: {exc}", file=sys.stderr)
        return 2
    failed = any(f["failed"] for f in s["files"])
    uninspected = any(f["not_inspected"] for f in s["files"]) or bool(s["incomplete"])
    code = 7 if failed else (3 if uninspected else 0)
    s["verdict"] = {0: "READY_FOR_IMPORT_TEST", 3: "NOT_FULLY_INSPECTED", 7: "FIX_FIRST"}[code]
    if code == 0 and not s["rules"]["builtin"]:
        if a.accept_custom_rules:
            s["verdict"] = "READY_WITH_CUSTOM_RULES"
        else:
            code, s["verdict"] = 3, "CUSTOM_RULES"
    if a.json:
        print(json.dumps(s))
    else:
        print(f"preflight: {s['verdict']} (offline check only; the Studio import is still to do)")
        for f in s["files"]:
            print(f"  {f['path']} ({f['format']}): "
                  + ("clean" if not f["findings"] else f"{len(f['failed'])} failed, {len(f['not_inspected'])} not inspected"))
            for i in f["findings"]:
                print(f"    [{i['result']}/{i['severity']}/{i['label']}] {i['id']}: measured {i['measured']}, "
                      f"threshold {i['threshold']}. {i['do']}")
        for p in s["incomplete"]:
            print(f"  incomplete: {p}")
        if not s["rules"]["builtin"]:
            print(f"  rules: {s['rules_source']}"
                  + ("" if a.accept_custom_rules else " (pass --accept-custom-rules to allow a READY with them)"))
    return code


if __name__ == "__main__":
    sys.exit(main())
