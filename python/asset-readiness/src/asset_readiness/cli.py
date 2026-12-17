"""tig-asset command line (specs/asset-readiness.md section 3; CONTRACTS sections 2-4).

Exit codes: 0 = no error-severity rule failed; 3 = at least one did (the result is complete);
2 = unreadable/unsupported input or invalid arguments; 1 = internal error.
With --json, exactly one JSON object is printed to stdout.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import traceback
from typing import Any, Sequence

from . import __version__
from .errors import ARGUMENT_INVALID, INTERNAL, AssetError

TOOL = "tig-asset"
RESULT_SCHEMA = "tig.asset-result/v0"
ERROR_SCHEMA = "tig.error/v0"


def tool_version() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("tig-asset-readiness")
        except PackageNotFoundError:
            return __version__
    except Exception:  # pragma: no cover
        return __version__


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        raise _ArgError(f"{self.prog}: {message}")


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False, default=_default)


def _default(o: Any) -> Any:
    return str(o)


def _clean(o: Any) -> Any:
    """Copy with non-finite floats replaced by None. Iterative (review fix 3): no recursion limit."""
    def fix(v: Any) -> Any:
        if isinstance(v, float) and not math.isfinite(v):
            return None
        return v

    if not isinstance(o, (dict, list)):
        return fix(o)
    root: Any = {} if isinstance(o, dict) else []
    stack = [(o, root)]
    while stack:
        src, dst = stack.pop()
        items = src.items() if isinstance(src, dict) else enumerate(src)
        for k, v in items:
            if isinstance(v, (dict, list)):
                nv: Any = {} if isinstance(v, dict) else []
                stack.append((v, nv))
            else:
                nv = fix(v)
            if isinstance(dst, dict):
                dst[k] = nv
            else:
                dst.append(nv)
    return root


def build_parser() -> _Parser:
    p = _Parser(prog=TOOL, description="Offline Roblox import-readiness checks for 3D assets and textures.")
    p.add_argument("--version", action="version", version=f"{TOOL} {__version__}")
    sub = p.add_subparsers(dest="command", parser_class=_Parser)
    c = sub.add_parser("check", help="inspect files and evaluate the rules")
    c.add_argument("files", nargs="+", metavar="FILE")
    c.add_argument("--rules", metavar="FILE", help="rules JSON (default: the built-in roblox-import.v0.json)")
    c.add_argument("--json", action="store_true", help="print one tig.asset-result/v0 JSON object")
    c.add_argument("--no-hash", action="store_true", help="do not compute input SHA-256 (sha256 is null)")
    r = sub.add_parser("rules", help="list the rules with their labels and sources")
    r.add_argument("--rules", metavar="FILE")
    r.add_argument("--json", action="store_true")
    return p


def _emit_error(as_json: bool, command: str, code: str, exit_code: int, message: str,
                details: dict[str, Any] | None = None) -> int:
    obj = {"schema": ERROR_SCHEMA, "tool": TOOL, "command": command, "code": code, "exit_code": exit_code,
           "message": message, "details": _clean(details or {})}
    if as_json:
        sys.stdout.write(_dump(obj) + "\n")
        sys.stdout.flush()
    sys.stderr.write(f"{TOOL} {command}: error {code}: {message}\n")
    return exit_code


def _rules_param(path: str | None) -> str:
    return path if path else "builtin:roblox-import.v0.json"


def cmd_check(args: argparse.Namespace) -> int:
    from .inspect import inspect_file
    from .rules import evaluate, load_rules

    rules = load_rules(args.rules)
    files: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for path in args.files:
        try:
            rec = inspect_file(path, hash_input=not args.no_hash)
        except AssetError as exc:
            failures.append({"path": path, "code": exc.code, "reason": exc.reason, "message": exc.message,
                             **({"details": exc.details} if exc.details else {})})
            continue
        results = evaluate(rec["facts"], rec["format"], rules)
        summary = {k: sum(1 for r in results if r["result"] == k)
                   for k in ("pass", "fail", "warn", "not_applicable", "not_inspected")}
        rec["rules"] = results
        rec["summary"] = summary
        files.append(rec)
    errors = sum(f["summary"]["fail"] for f in files)
    result = {"files": files,
              "summary": {"files": len(files), "errors": errors,
                          "warnings": sum(f["summary"]["warn"] for f in files),
                          "not_inspected": sum(f["summary"]["not_inspected"] for f in files)}}
    warnings = [dict(w, file=f["input"]["path"]) for f in files for w in f["warnings"]]
    params = {"rules": _rules_param(args.rules), "rules_name": rules.get("name"),
              "rules_version": rules.get("version"), "no_hash": bool(args.no_hash)}
    if failures:
        first = failures[0]
        return _emit_error(args.json, "check", first["code"], 2,
                           f"{len(failures)} of {len(args.files)} file(s) could not be inspected: "
                           f"{first['path']}: {first['message']}",
                           {"files": failures, "partial_result": result, "warnings": warnings})
    env = {"schema": RESULT_SCHEMA, "tool": TOOL, "tool_version": tool_version(), "command": "check",
           "status": "ok", "input": {"files": [f["input"] for f in files]}, "params": params,
           "warnings": warnings, "result": result}
    if args.json:
        sys.stdout.write(_dump(_clean(env)) + "\n")
    else:
        sys.stdout.write(_human(files) + "\n")
    sys.stdout.flush()
    return 3 if errors else 0


def _human(files: list[dict[str, Any]]) -> str:
    lines = []
    for f in files:
        facts = f["facts"]
        t = facts.get("totals", {})
        desc = f["format"].upper()
        if "triangles" in t:
            desc += f", {t['triangles']} triangles, {t.get('vertices', 0)} vertices, {t.get('meshes', len(facts.get('meshes', [])))} mesh(es)"
        if f["format"] in ("png", "jpeg"):
            im = facts["image"]
            desc += f", {im['width']}x{im['height']}, alpha={'yes' if im['has_alpha'] else 'no'}"
        if f["format"] == "fbx":
            desc += f" {facts['fbx']['encoding']} v{facts['fbx']['version']} (content NOT inspected)"
        s = f["summary"]
        lines.append(f"{f['input']['path']}: {desc}")
        lines.append(f"  rules: {s['fail']} fail, {s['warn']} warn, {s['pass']} pass, "
                     f"{s['not_inspected']} not inspected, {s['not_applicable']} n/a")
        for r in f["rules"]:
            if r["result"] in ("fail", "warn", "not_inspected"):
                tag = "INFO" if r["result"] == "warn" and r["severity"] == "info" else r["result"].upper()
                lines.append(f"  [{tag}] {r['id']} ({r['severity']}, {r['label']}): {r['message']}")
        for w in f["warnings"]:
            lines.append(f"  warning {w['code']}: {w['message']}")
    return "\n".join(lines)


def cmd_rules(args: argparse.Namespace) -> int:
    from .rules import load_rules

    rules = load_rules(args.rules)
    if args.json:
        env = {"schema": RESULT_SCHEMA, "tool": TOOL, "tool_version": tool_version(), "command": "rules",
               "status": "ok" if rules["rules"] else "empty", "input": None,
               "params": {"rules": _rules_param(args.rules)},
               "warnings": [], "result": {"name": rules.get("name"), "version": rules.get("version"),
                                          "rules": rules["rules"]}}
        sys.stdout.write(_dump(env) + "\n")
    else:
        out = []
        for r in rules["rules"]:
            src = r["source"]
            out.append(f"{r['id']}  [{r['label']}, {r['severity']}]  {r['check']} {json.dumps(r['threshold'])}"
                       f"  applies to {','.join(r['applies_to'])}")
            if src.get("url"):
                out.append(f"    source: {src['url']} (read {src['read_on']})")
            if src.get("inferred_reason"):
                out.append(f"    inferred: {src['inferred_reason']}")
        sys.stdout.write("\n".join(out) + "\n")
    sys.stdout.flush()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    command = next((a for a in argv if a in ("check", "rules")), "")
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except _ArgError as exc:
        return _emit_error(as_json, command, ARGUMENT_INVALID, 2, str(exc))
    except SystemExit as exc:  # --help / --version
        return int(exc.code or 0)
    if not args.command:
        parser.print_help(sys.stderr)
        return _emit_error(as_json, "", ARGUMENT_INVALID, 2, "a command is required (check or rules)")
    from ._netpath import network_arg
    bad = network_arg(args)  # before any filesystem call: touching it would contact the host
    if bad is not None:
        return _emit_error(getattr(args, "json", as_json), args.command, ARGUMENT_INVALID, 2,
                           f"{bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", {"option": bad[0], "path": bad[1], "reason": "network_path"})
    try:
        if args.command == "check":
            return cmd_check(args)
        return cmd_rules(args)
    except AssetError as exc:
        return _emit_error(args.json, args.command, exc.code, 2, exc.message, exc.details)
    except Exception as exc:  # noqa: BLE001 - contract: traceback + error object, exit 1
        traceback.print_exc(file=sys.stderr)
        return _emit_error(getattr(args, "json", as_json), args.command, INTERNAL, 1,
                           f"internal error: {type(exc).__name__}: {exc}")


def run() -> None:
    sys.exit(main())
