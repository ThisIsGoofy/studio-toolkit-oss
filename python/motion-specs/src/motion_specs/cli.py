"""``tig-motion``: validate, compile, conform and diff motion token files.

Follows docs/contracts/CONTRACTS.md: one JSON object on stdout with
``--json``, exit codes of §3, UTF-8 output, ``--help`` with no optional
dependency (the TweenTrace analyzer and numpy are imported by ``conform`` only).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from . import __version__
from .errors import EXIT_VERIFICATION, EXIT_EMPTY, EXIT_INPUT, EXIT_INTERNAL, EXIT_OK, EXIT_PARTIAL, MotionError
from .jsonload import (
    DEFAULT_MAX_DUMP_BYTES, DEFAULT_MAX_SPEC_BYTES, JsonSyntaxError, check_input_file, decode_text,
    duplicate_key_paths, input_record, loads_strict, read_bytes,
)
from .spec import Report, Spec, validate_document

TOOL = "tig-motion"
RESULT_SCHEMA = "tig.motion-result/v0"
ERROR_SCHEMA = "tig.error/v0"
DIST_NAME = "tig-motion-specs"


def tool_version() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version(DIST_NAME)
        except PackageNotFoundError:
            return __version__
    except ImportError:  # pragma: no cover
        return __version__


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse would exit(2) with usage only
        self.print_usage(sys.stderr)
        raise _ArgError(message)


def _setup_stdio() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog=TOOL, description="Motion specs: named UI motion tokens, compiled to Luau and checked against TweenTrace recordings.")
    p.add_argument("--version", action="version", version=f"{TOOL} {__version__}")
    # DX fix: `tig-motion --json validate x` works too, as in tig-evidence and tig-kb (own dest: the
    # subcommand's default would otherwise overwrite the value parsed here)
    p.add_argument("--json", dest="_json_global", action="store_true",
                   help="machine output (one JSON object); also accepted after the command")
    sub = p.add_subparsers(dest="command", parser_class=_Parser)

    v = sub.add_parser("validate", help="check a .motion.json file and list every error")
    v.add_argument("file")
    v.add_argument("--json", action="store_true", help="machine output (one JSON object)")

    c = sub.add_parser("compile", help="write MotionTokens.luau (plain data tables) into --out DIR")
    c.add_argument("file")
    c.add_argument("--out", required=True, help="output folder (created if missing)")
    c.add_argument("--overwrite", action="store_true", help="replace an existing MotionTokens.luau")
    c.add_argument("--json", action="store_true")

    f = sub.add_parser("conform", help="compare a TweenTrace dump with a motion's expected timeline")
    f.add_argument("file")
    f.add_argument("--motion", required=True, help="motion name, as in the file")
    f.add_argument("--dump", required=True, help="a TweenTrace dump: a dump JSON file, or saved Output / a log with TTRACE lines")
    f.add_argument("--object", help="tracked object name in the dump (needed when several objects have the properties)")
    f.add_argument("--child-index", type=int, help="judge the motion's \"children\" steps for the child at this stagger position (0 = first)")
    f.add_argument("--run", help="run id inside the dump (needed when several runs played the motion)")
    f.add_argument("--occurrence", type=int, default=1, help="which play of the motion in the run (1 = first, default)")
    f.add_argument("--fail-empty", action="store_true", help="exit 5 when the verdict is NO_DATA")
    f.add_argument("--fail-on-fail", action="store_true", help="exit 7 (status \"failed\") when the verdict is FAIL")
    f.add_argument("--offset-rounding", choices=["round", "round_half_away", "round_half_even", "floor", "ceil", "trunc"],
                   help="how the engine rounds UDim offsets (overrides the analyzer criteria and the dump's probe)")
    f.add_argument("--json", action="store_true")

    d = sub.add_parser("diff", help="token-level changes between two versions of a file")
    d.add_argument("a")
    d.add_argument("b")
    d.add_argument("--json", action="store_true")
    return p


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n")


def _error(command: str, exc: MotionError, as_json: bool) -> int:
    if as_json:
        _emit({"schema": ERROR_SCHEMA, "tool": TOOL, "command": command, "code": exc.code,
               "exit_code": exc.exit_code, "message": exc.message, "details": _jsonable(exc.details)})
    sys.stderr.write(f"{TOOL} {command}: error: {exc.message}\n")
    for e in exc.details.get("errors", [])[:200]:
        sys.stderr.write(f"  {e['code']} {e['path'] or '/'}: {e['message']}\n")
    if len(exc.details.get("errors", [])) > 200:
        sys.stderr.write(f"  ... {len(exc.details['errors']) - 200} more (use --json for all)\n")
    return exc.exit_code


def _jsonable(x: Any) -> Any:
    return json.loads(json.dumps(x, ensure_ascii=False, default=str))


def _envelope(command: str, status: str, inp: dict, params: dict, warnings: list, result: dict) -> dict:
    return {
        "schema": RESULT_SCHEMA, "tool": TOOL, "tool_version": tool_version(), "command": command,
        "status": status, "input": inp, "params": params, "warnings": warnings, "result": result,
    }


def _issue_warnings(rep: Report) -> list[dict]:
    return [{"code": w.code, "message": f"{w.path or '/'}: {w.message}", "count": 1} for w in rep.warnings]


def load_spec(path: str) -> tuple[Report, dict]:
    p = check_input_file(path, DEFAULT_MAX_SPEC_BYTES, "spec file")
    data = read_bytes(p, "spec file")
    inp = input_record(path, data)
    rep = Report()
    try:
        text = decode_text(data, p, "spec file")
        doc = loads_strict(text)
    except JsonSyntaxError as exc:
        rep.err(exc.code, [], str(exc))
        return rep, inp
    except MotionError as exc:
        rep.err("NOT_UTF8", [], exc.message)
        return rep, inp
    return validate_document(doc), inp


def _require_spec(path: str) -> tuple[Spec, Report, dict]:
    rep, inp = load_spec(path)
    if rep.errors or rep.spec is None:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"{path}: {len(rep.errors)} error(s) in the motion spec",
                          {"errors": [e.as_dict() for e in rep.errors], "warnings": [w.as_dict() for w in rep.warnings]})
    return rep.spec, rep, inp


# ----------------------------------------------------------------- commands

def cmd_validate(args) -> int:
    rep, inp = load_spec(args.file)
    if rep.errors:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"{args.file}: {len(rep.errors)} error(s) in the motion spec",
                          {"errors": [e.as_dict() for e in rep.errors], "warnings": [w.as_dict() for w in rep.warnings]})
    spec = rep.spec
    assert spec is not None
    result = {"valid": True, "name": spec.name, "motions": sorted(spec.motions), "tokens": len(spec.token_defs), "errors": []}
    status = "ok" if spec.motions else "empty"
    if args.json:
        _emit(_envelope("validate", status, inp, {}, _issue_warnings(rep), result))
    else:
        print(f"OK {args.file}: {len(spec.motions)} motion(s), {len(spec.token_defs)} token(s)")
        for w in rep.warnings:
            print(f"warning {w.code} {w.path or '/'}: {w.message}", file=sys.stderr)
    return EXIT_OK


def cmd_compile(args) -> int:
    from .compile import OUTPUT_NAME, render

    spec, rep, inp = _require_spec(args.file)
    text = render(spec, inp["sha256"])
    out_dir = Path(args.out)
    if out_dir.exists() and not out_dir.is_dir():
        raise MotionError("OUTPUT_UNSAFE", EXIT_INPUT, f"--out is not a folder: {args.out}")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / OUTPUT_NAME
    if target.is_symlink():
        raise MotionError("OUTPUT_UNSAFE", EXIT_INPUT, f"refusing to write through a symbolic link: {target}")
    if target.exists() and not args.overwrite:
        raise MotionError("OUTPUT_EXISTS", EXIT_INPUT, f"{target} exists; pass --overwrite to replace it")
    data = text.encode("utf-8")
    target.write_bytes(data)
    result = {"output": OUTPUT_NAME, "path": str(target), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
              "motions": sorted(spec.motions)}
    if args.json:
        _emit(_envelope("compile", "ok", inp, {"out": args.out, "overwrite": args.overwrite}, _issue_warnings(rep), result))
    else:
        print(f"wrote {target} ({len(data)} bytes, {len(spec.motions)} motion(s))")
    return EXIT_OK


def _load_dumps(path: str, analyzer) -> tuple[dict[str, dict], dict]:
    from .conform import check_dump_shape

    p = check_input_file(path, DEFAULT_MAX_DUMP_BYTES, "dump")
    data = read_bytes(p, "dump")
    rec = input_record(path, data)
    text = decode_text(data, p, "dump")

    def parse(t: str, where: str) -> dict:
        try:
            doc = loads_strict(t)
        except JsonSyntaxError as exc:
            raise MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{where}: {exc}") from exc
        dups = duplicate_key_paths(doc)
        if dups:
            raise MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{where}: duplicate keys in the dump at {dups[:10]}")
        check_dump_shape(doc, where)
        return doc

    if text.lstrip().startswith("{"):
        doc = parse(text, path)
        return {str(doc.get("run")): doc}, rec
    try:
        texts = analyzer.decode_lines(analyzer.split_lines(text))
    except analyzer.TransportError as exc:
        raise MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{path}: {exc}", {"reason": exc.reason, "run": exc.run}) from exc
    if not texts:
        raise MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{path}: no TweenTrace dump (no TTRACE lines and not a dump JSON)")
    return {run: parse(t, f"{path} run {run}") for run, t in sorted(texts.items())}, rec


def cmd_conform(args) -> int:
    from .analyzer_bridge import load_analyzer
    from .conform import conform, marks_of, meta_of
    from .easing import INFERRED_CONSTANT_STYLES, make_ease, source_of

    spec, rep, inp = _require_spec(args.file)
    if args.motion not in spec.motions:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"no motion named {args.motion!r} in {args.file}; motions: {sorted(spec.motions)[:50]}")
    motion = spec.motions[args.motion]
    analyzer = load_analyzer()
    try:
        analyze_dumps, load_criteria, AnalysisError, a_ease = analyzer.analyze_dumps, analyzer.load_criteria, analyzer.AnalysisError, analyzer.ease
    except ImportError as exc:
        raise MotionError("DEPENDENCY_MISSING", 4, f"the TweenTrace analyzer needs a missing module: {exc}") from exc
    runs, dump_rec = _load_dumps(args.dump, analyzer)

    # pick the run
    if args.run is not None:
        if args.run not in runs:
            raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"no run {args.run!r} in the dump; runs: {sorted(runs)[:50]}")
        run_id = args.run
    else:
        with_mark = [r for r, d in runs.items() if marks_of(d, motion.name)]
        classes = {r: meta_of(d).get("device_class") for r, d in runs.items()}
        if len(with_mark) == 1:
            run_id = with_mark[0]
        elif len(runs) == 1:
            run_id = next(iter(runs))
        else:
            pool = with_mark or sorted(runs)
            listing = [{"run": r, "device_class": classes[r]} for r in pool][:50]
            reason = "MIXED_DEVICE_CLASSES" if len({classes[r] for r in pool}) > 1 else "AMBIGUOUS_RUN"
            raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"the dump holds {len(pool)} candidate runs; pass --run", {"reason": reason, "runs": listing})
    dump = runs[run_id]

    # device label checks and frame statistics through the analyzer
    stripped = {k: v for k, v in dump.items() if k not in ("tweens", "expected_frames", "frame_timer")}
    meta = dict(meta_of(dump))
    meta.pop("checks", None)
    stripped["meta"] = meta
    try:
        analysis = analyze_dumps([stripped], load_criteria())
    except AnalysisError as exc:
        raise MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{args.dump}: {exc}", {"reason": exc.reason}) from exc
    median_dt = analysis["scenarios"][0]["frames"]["clock_dt"]["median"] if analysis["scenarios"] else None

    # UDim offset rounding: declared only (CLI, then the analyzer's criteria,
    # then the runner's probe in the dump), never inferred from the data
    from .conform import ROUNDERS
    criteria = load_criteria()
    probe = meta_of(dump).get("offset_probe")
    rounding, rounding_source = None, None
    if args.offset_rounding:
        rounding, rounding_source = args.offset_rounding, "cli"
    elif criteria.get("offset_rounding") in ROUNDERS:
        rounding, rounding_source = criteria["offset_rounding"], "criteria"
    elif isinstance(probe, dict) and probe.get("mode") in ROUNDERS:
        rounding, rounding_source = probe["mode"], "probe"

    result = conform(motion, dump, make_ease(a_ease), object_name=args.object, child_index=args.child_index,
                     occurrence=args.occurrence, median_dt=median_dt, rounding=rounding, rounding_source=rounding_source)
    warnings = _issue_warnings(rep) + result.pop("_warnings") + list(analysis.get("_warnings", []))
    styles = sorted({s.style for s in motion.steps})
    result["easing_source"] = {st: source_of(st) for st in styles}
    inferred = [st for st in styles if st in INFERRED_CONSTANT_STYLES]
    if inferred:
        warnings.append({"code": "EASING_INFERRED", "message": f"expected curves for {inferred} use published constants; Roblox does not document its own", "count": len(inferred)})
    result["dump_input"] = dump_rec
    result["device_class"] = meta_of(dump).get("device_class")  # echoed as recorded, never changed

    status = "ok"
    if result["verdict"] == "NO_DATA":
        status = "empty"
    elif result["verdict"] == "FAIL" and args.fail_on_fail:
        status = "failed"
    if dump.get("overflow") and result["verdict"] not in ("PASS", "INCOMPLETE"):
        last_end = max((s.delay + s.duration for s in motion.steps), default=0.0) + motion.stagger_children * (args.child_index or 0)
        ot = dump.get("overflow_t")
        if result["t0"] is None or ot is None or not isinstance(ot, (int, float)) or ot <= result["t0"] + last_end + motion.tolerance["end_ms"] / 1000.0:
            status = "partial"
    params = {"motion": args.motion, "object": args.object, "child_index": args.child_index, "run": run_id, "occurrence": args.occurrence,
              "offset_rounding": rounding, "offset_rounding_source": rounding_source, "fail_on_fail": args.fail_on_fail}
    if args.json:
        _emit(_envelope("conform", status, inp, params, warnings, result))
    else:
        print(f"{result['verdict']} {motion.name} on {result['object']} (run {run_id}, device_class {result['device_class']})")
        for st in result["steps"]:
            line = f"  step {st['index']} {st['property']}: {st['verdict']}"
            for c in st["checks"]:
                m = c["measured"]
                line += f" | {c['name']}={'-' if m is None else (f'{m * 1000:.1f}ms' if c['name'].endswith('_error') else f'{m:.4f}')} {c['verdict']}"
            if st.get("reason"):
                line += f" ({st['reason']})"
            print(line)
        if result.get("not_judged"):
            print(f"  INCOMPLETE: step(s) {result['not_judged']} not judged in this run (other target); the motion is not a PASS until they are")
        for w in warnings:
            print(f"warning {w['code']}: {w['message']}", file=sys.stderr)
    if status == "partial":
        return EXIT_PARTIAL
    if status == "failed":
        return EXIT_VERIFICATION
    if status == "empty" and args.fail_empty:
        return EXIT_EMPTY
    return EXIT_OK


def cmd_diff(args) -> int:
    from .diff import diff_specs

    a, rep_a, inp_a = _require_spec(args.a)
    b, rep_b, inp_b = _require_spec(args.b)
    result = diff_specs(a, b)
    result["b_input"] = inp_b
    status = "ok" if result["change_count"] else "empty"
    if args.json:
        _emit(_envelope("diff", status, inp_a, {"b": args.b}, _issue_warnings(rep_a) + _issue_warnings(rep_b), result))
    else:
        t, m = result["tokens"], result["motions"]
        if result["name"]:
            print(f"name: {result['name']['from']} -> {result['name']['to']}")
        for x in t["added"]:
            print(f"+ token {x['name']} = {json.dumps(x['value'], ensure_ascii=False)}")
        for x in t["removed"]:
            print(f"- token {x['name']}")
        for x in t["changed"]:
            print(f"~ token {x['name']}: {json.dumps(x['from'], ensure_ascii=False)} -> {json.dumps(x['to'], ensure_ascii=False)} (affects {', '.join(x['affects']) or 'no motion'})")
        for x in m["added"]:
            print(f"+ motion {x}")
        for x in m["removed"]:
            print(f"- motion {x}")
        for x in m["changed"]:
            print(f"~ motion {x['name']}: " + "; ".join(f"{c['path']} {json.dumps(c['from'], ensure_ascii=False)} -> {json.dumps(c['to'], ensure_ascii=False)}" for c in x["changes"][:20]))
        if not result["change_count"]:
            print("no changes")
    return EXIT_OK


COMMANDS = {"validate": cmd_validate, "compile": cmd_compile, "conform": cmd_conform, "diff": cmd_diff}


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    command = next((a for a in argv if a in COMMANDS), "")
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except _ArgError as exc:
        return _error(command, MotionError("ARGUMENT_INVALID", EXIT_INPUT, str(exc)), as_json)
    if not args.command:
        parser.print_help(sys.stderr)
        return _error("", MotionError("ARGUMENT_INVALID", EXIT_INPUT, "a command is required"), as_json)
    args.json = bool(getattr(args, "json", False) or getattr(args, "_json_global", False))
    from ._netpath import network_arg
    bad = network_arg(args)  # before any filesystem call: touching it would contact the host
    if bad is not None:
        return _error(args.command, MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"{bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}"), args.json)
    try:
        return COMMANDS[args.command](args)
    except MotionError as exc:
        return _error(args.command, exc, as_json)
    except Exception as exc:  # a bug: traceback to stderr and an error object
        traceback.print_exc(file=sys.stderr)
        return _error(args.command, MotionError("INTERNAL", EXIT_INTERNAL, f"internal error: {type(exc).__name__}: {exc}"), as_json)


def run() -> None:
    sys.exit(main())
