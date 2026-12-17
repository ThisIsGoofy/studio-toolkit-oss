"""tig-tweentrace command line.

    python -m tweentrace_analyzer analyze <output-or-log-file> [--criteria FILE]
                                         [--device-class CLASS] [--json] [--no-hash]
                                         [--time-base BASE] [--eval-mode strict|rounding-aware]
    python -m tweentrace_analyzer collect --out DIR [--log FILE | --log-dir DIR]
                                         [--session ID] [--since EPOCH] [--timeout S]
                                         [--poll S] [--criteria FILE] [--overwrite] [--json]

Follows docs/contracts/CONTRACTS.md: one JSON object on stdout with --json,
exit codes 0/1/2/3/6 (6 = RESOURCE_LIMIT: the log is above --max-log-mb), UTF-8 output, --help without heavy imports.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import traceback
from pathlib import Path

TOOL = "tig-tweentrace"
TOOL_VERSION = "0.0.0"
RESULT_SCHEMA = "tig.tweentrace-result/v0"
ERROR_SCHEMA = "tig.error/v0"

EXIT_OK, EXIT_INTERNAL, EXIT_INPUT, EXIT_PARTIAL = 0, 1, 2, 3
EXIT_DEPENDENCY, EXIT_RESOURCE = 4, 6
# third-party modules the analysis needs; a missing one is DEPENDENCY_MISSING (exit 4), not a bug
OPTIONAL_DEPENDENCIES = ("numpy",)


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse would exit(2) with plain text
        raise _ArgError(message)


def _setup_stdio() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _error(command: str, code: str, exit_code: int, message: str, as_json: bool, details: dict | None = None) -> int:
    if as_json:
        print(json.dumps({"schema": ERROR_SCHEMA, "tool": TOOL, "command": command, "code": code, "exit_code": exit_code, "message": message, "details": details or {}}, ensure_ascii=False))
    print(f"{TOOL}: {message}", file=sys.stderr)
    return exit_code


def _ms(x: float | None) -> str:
    return "-" if x is None else f"{x * 1000.0:.1f}"


def _human(result: dict) -> str:
    mode = result.get("eval_mode", "strict")
    out = [f"device_class: {result['device_class']}  runs: {result['runs']}  eval mode: {mode}  verdicts: {result['summary']}"]
    if mode != "strict":
        ra = result.get("rounding_aware") or {}
        out.append(f"  NOTE: opt-in rounding-aware evaluation, NOT the strict verdicts of record. "
                   f"strict verdicts: {result['summary_by_mode']['strict']}; excused one-step offset frames: {ra.get('excused_value_frames')}")
    for s in result["scenarios"]:
        segs = [g for g in s["segments"] if g.get("tracked")]
        se = max((abs(g["start_error"]) for g in segs if g.get("start_error") is not None), default=None)
        ee = max((abs(g["end_error"]) for g in segs if g.get("end_error") is not None), default=None)
        vbm = s.get("verdict_by_mode")
        tag = f" (strict {vbm['strict']})" if vbm else ""
        out.append(
            f"{s['verdict']:<10} {s['scenario']}{tag}  frames={s['frames']['frames']} median_dt_ms={_ms(s['frames']['clock_dt']['median'])} "
            f"gaps={s['frames']['gap_count']} max|start_err|_ms={_ms(se)} max|end_err|_ms={_ms(ee)} overflow={s['overflow']['overflow']}"
        )
    t = result.get("timing") or {}
    for b in ("play_clock", "frame_step"):
        e = t.get(b) or {}
        if e.get("segments"):
            ci = e.get("alignment_tau_ms_median_ci95")
            out.append(f"timing {b}: alignment tau median {e['alignment_tau_ms_median']:.2f} ms"
                       + (f" (95% CI {ci[0]:.2f}..{ci[1]:.2f})" if ci else "")
                       + f", per-segment max px error median {e.get('value_px_max_median', float('nan')):.2f}, segments {e['segments']}")
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog=TOOL, description="Analyze TweenTrace dumps (TTRACE| lines) from a saved Studio Output text or a Studio log file.")
    sub = p.add_subparsers(dest="command")
    a = sub.add_parser("analyze", help="reassemble dumps and report timing, value and overhead numbers")
    a.error = p.error  # type: ignore[method-assign]
    a.add_argument("path", help="saved Output text or Studio log file")
    a.add_argument("--criteria", help="criteria JSON (default: analyzer/criteria.json)")
    a.add_argument("--device-class", choices=["desktop-studio", "emulator", "physical"], help="analyze only runs of this class")
    a.add_argument("--json", action="store_true", help="machine output: one JSON object on stdout")
    a.add_argument("--no-hash", action="store_true", help="skip hashing the input")
    a.add_argument("--max-log-mb", type=float, default=256.0, help="refuse logs larger than this (default 256; RESOURCE_LIMIT, exit 6)")
    a.add_argument("--time-base", choices=["auto", "frame_step", "play_clock"], default="auto",
                   help="time base of the expected values that the checks use (default auto: the dump's declared base; v0 dumps: play_clock). Both bases are always reported.")
    a.add_argument("--eval-mode", choices=["strict", "rounding-aware"], default="strict",
                   help="strict (default, the verdicts of record) or rounding-aware (opt-in): also excuses an integer offset one step off "
                        "the rounded expected value when the expected value lies within a derived uncertainty band of a rounding boundary; "
                        "both modes' verdicts are reported")

    c = sub.add_parser("collect", help="wait for a runner session in the Studio log, then analyze it and write the report files")
    c.error = p.error  # type: ignore[method-assign]
    src = c.add_mutually_exclusive_group()
    src.add_argument("--log", help="the log file to read (default: newest log in the Roblox log folder)")
    src.add_argument("--log-dir", help="log folder (default: %%LOCALAPPDATA%%\\Roblox\\logs on Windows, ~/Library/Logs/Roblox on macOS)")
    c.add_argument("--out", required=True, help="folder for the report files (created if missing)")
    c.add_argument("--session", help="session id to collect (default: the newest session in the newest log)")
    c.add_argument("--since", type=float, help="only consider log files modified at or after this Unix time")
    c.add_argument("--timeout", type=float, default=1800.0, help="seconds to wait for TTRACE-DONE (default 1800)")
    c.add_argument("--poll", type=float, default=2.0, help="seconds between log checks (default 2)")
    c.add_argument("--criteria", help="criteria JSON (default: analyzer/criteria.json)")
    c.add_argument("--overwrite", action="store_true", help="replace existing report files")
    c.add_argument("--max-log-mb", type=float, default=256.0, help="refuse logs larger than this (default 256; RESOURCE_LIMIT, exit 6)")
    c.add_argument("--json", action="store_true", help="machine output: one JSON object on stdout")
    return p


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    command = next((c for c in argv if c in ("analyze", "collect")), "")
    try:
        args = build_parser().parse_args(argv)
    except _ArgError as exc:
        return _error(command, "ARGUMENT_INVALID", EXIT_INPUT, str(exc), as_json)
    if args.command is None:
        build_parser().print_help()
        return _error("", "ARGUMENT_INVALID", EXIT_INPUT, "a command is required", as_json)
    from ._netpath import network_arg
    bad = network_arg(args)  # before any filesystem call: touching it would contact the host
    if bad is not None:
        return _error(args.command, "ARGUMENT_INVALID", EXIT_INPUT, f"{bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", args.json)
    try:
        if args.command == "collect":
            return _collect(args, argv)
        return _analyze(args)
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] not in OPTIONAL_DEPENDENCIES:
            traceback.print_exc()
            return _error(args.command, "INTERNAL", EXIT_INTERNAL, f"internal error: {exc}", args.json)
        return _error(args.command, "DEPENDENCY_MISSING", EXIT_DEPENDENCY,
                      f"{exc.name} is needed and is not installed in this Python ({sys.executable}): "
                      f"install it (python -m pip install {exc.name}) or run the analyzer with a Python that has it "
                      f"(the launchers take TIG_PYTHON)", args.json, {"module": exc.name})
    except Exception as exc:  # a bug: traceback plus an error object
        traceback.print_exc()
        return _error(args.command, "INTERNAL", EXIT_INTERNAL, f"internal error: {exc}", args.json)


def _analyze(args) -> int:
    from .analyze import AnalysisError, analyze_dumps, load_criteria
    from .transport import TransportError, decode_lines, parse_dump, read_text, split_lines

    path = Path(args.path)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return _error("analyze", "INPUT_NOT_FOUND", EXIT_INPUT, f"cannot open log: {args.path}: not found", args.json)
    except OSError as exc:
        return _error("analyze", "INPUT_UNREADABLE", EXIT_INPUT, f"cannot open log: {args.path}: {exc}", args.json)
    if not stat.S_ISREG(st.st_mode):
        return _error("analyze", "INPUT_NOT_A_FILE", EXIT_INPUT, f"not a regular file: {args.path}", args.json)
    if not args.max_log_mb > 0:
        return _error("analyze", "ARGUMENT_INVALID", EXIT_INPUT, "--max-log-mb must be > 0", args.json)
    cap = int(args.max_log_mb * 1024 * 1024)
    if st.st_size > cap:
        return _error("analyze", "RESOURCE_LIMIT", EXIT_RESOURCE, f"log is {st.st_size} bytes, above the {cap} byte limit (--max-log-mb)",
                      args.json, {"limit_bytes": cap, "size": st.st_size})
    try:
        criteria = load_criteria(args.criteria)
    except AnalysisError as exc:
        return _error("analyze", "ARGUMENT_INVALID", EXIT_INPUT, str(exc), args.json, {"reason": exc.reason})
    try:
        text = read_text(path)
    except (OSError, UnicodeDecodeError) as exc:
        return _error("analyze", "INPUT_UNREADABLE", EXIT_INPUT, f"cannot read log: {args.path}: {exc}", args.json)
    try:
        runs = decode_lines(split_lines(text))
        dumps = {r: parse_dump(r, t) for r, t in runs.items()}
    except TransportError as exc:
        return _error("analyze", "INPUT_UNREADABLE", EXIT_INPUT, str(exc), args.json, {"reason": exc.reason, "run": exc.run})
    try:
        result = analyze_dumps(dumps, criteria, args.device_class, args.time_base, args.eval_mode)
    except AnalysisError as exc:
        code = "ARGUMENT_INVALID" if exc.reason in ("MIXED_DEVICE_CLASSES", "ARGUMENT_INVALID") else "INPUT_UNSUPPORTED"
        return _error("analyze", code, EXIT_INPUT, str(exc), args.json, {"reason": exc.reason})
    warnings = result.pop("_warnings")
    if result["runs"] == 0:
        status = "empty"
    elif any(w["code"] == "OVERFLOW" for w in warnings):
        status = "partial"
    else:
        status = "ok"
    envelope = {
        "schema": RESULT_SCHEMA,
        "tool": TOOL,
        "tool_version": TOOL_VERSION,
        "command": "analyze",
        "status": status,
        "input": {"path": args.path, "size": st.st_size, "sha256": None if args.no_hash else _sha256(path)},
        "params": {"criteria": args.criteria, "device_class": args.device_class, "time_base": args.time_base, "eval_mode": args.eval_mode},
        "warnings": warnings,
        "result": result,
    }
    if args.json:
        print(json.dumps(envelope, ensure_ascii=False))
    else:
        print(_human(result))
        for w in warnings:
            print(f"warning {w['code']}: {w['message']}", file=sys.stderr)
    return EXIT_PARTIAL if status == "partial" else EXIT_OK


PATH_FLAGS = ("--log", "--log-dir", "--out", "--criteria")


def _argv_data(argv: list[str]) -> list[str]:
    """argv for the receipt, with path values cut to their last part so no
    machine path is written into a file."""
    out, prev = [], None
    for a in argv:
        if prev in PATH_FLAGS:
            a = Path(a).name or a
        elif "=" in a and a.split("=", 1)[0] in PATH_FLAGS:
            k, v = a.split("=", 1)
            a = f"{k}={Path(v).name}"
        out.append(a)
        prev = a if a.startswith("--") else None
    return ["tig-tweentrace", *out]


def _collect(args, argv: list[str]) -> int:
    from . import collect as col
    from .analyze import AnalysisError, analyze_dumps, load_criteria

    started = col.utc_now()
    if args.timeout < 0 or args.poll <= 0 or not args.max_log_mb > 0:
        return _error("collect", "ARGUMENT_INVALID", EXIT_INPUT, "--timeout must be >= 0, --poll > 0 and --max-log-mb > 0", args.json)
    cap = int(args.max_log_mb * 1024 * 1024)
    if args.session is not None and not col.re.fullmatch(col.ID, args.session):
        return _error("collect", "ARGUMENT_INVALID", EXIT_INPUT, "--session must be letters, digits, '_' or '-'", args.json)
    try:
        criteria = load_criteria(args.criteria)
    except AnalysisError as exc:
        return _error("collect", "ARGUMENT_INVALID", EXIT_INPUT, str(exc), args.json, {"reason": exc.reason})
    out_dir = Path(args.out)
    if out_dir.exists() and not out_dir.is_dir():
        return _error("collect", "OUTPUT_UNSAFE", EXIT_INPUT, f"--out is not a folder: {args.out}", args.json)

    if args.log:
        log = Path(args.log)
        if not log.exists():  # a named file must be there now: never wait --timeout seconds for a typo
            return _error("collect", "INPUT_NOT_FOUND", EXIT_INPUT, f"cannot open log: {args.log}: not found", args.json)
        if not log.is_file():
            return _error("collect", "INPUT_NOT_A_FILE", EXIT_INPUT, f"not a regular file: {args.log}", args.json)

        def logs_fn():
            return [log] if log.is_file() else []
    else:
        folder = Path(args.log_dir) if args.log_dir else col.default_log_dir()
        if folder is None:
            return _error("collect", "ARGUMENT_INVALID", EXIT_INPUT, "no standard Roblox log folder on this system: pass --log FILE or --log-dir DIR", args.json)

        def logs_fn():
            try:
                return col.candidate_logs(folder, args.since)
            except col.CollectError as exc:
                if exc.code == "INPUT_NOT_FOUND":
                    return []
                raise

        if not folder.is_dir():
            print(f"{TOOL}: waiting for the log folder to appear: {folder}", file=sys.stderr)
    print(f"{TOOL}: waiting up to {args.timeout:.0f} s for TTRACE-DONE" + (f" of session {args.session}" if args.session else "") + " ...", file=sys.stderr)
    try:
        sess, finished = col.wait_for_session(logs_fn, args.session, args.timeout, args.poll, max_bytes=cap)
    except col.CollectError as exc:
        return _error("collect", exc.code, EXIT_RESOURCE if exc.code == "RESOURCE_LIMIT" else EXIT_INPUT, str(exc), args.json, exc.details)
    if sess is None:
        what = f"session {args.session}" if args.session else "a TweenTrace session (no TTRACE-START line)"
        return _error("collect", "INPUT_NO_STREAM", EXIT_INPUT, f"timed out after {args.timeout:.0f} s without finding {what} in the log", args.json, {"reason": "TIMEOUT"})

    dumps, problems = col.decode_session(sess)
    try:
        result = analyze_dumps(dumps, criteria)
    except AnalysisError as exc:
        code = "ARGUMENT_INVALID" if exc.reason in ("MIXED_DEVICE_CLASSES", "ARGUMENT_INVALID") else "INPUT_UNSUPPORTED"
        return _error("collect", code, EXIT_INPUT, str(exc), args.json, {"reason": exc.reason, "session": sess.session})
    warnings = result.pop("_warnings")
    if result["runs"] == 0 and not problems:
        status = "empty"
    elif problems or any(w["code"] == "OVERFLOW" for w in warnings):
        status = "partial"
    else:
        status = "ok"

    base = f"tweentrace-{sess.session}"
    names = {k: f"{base}-{k}" + ext for k, ext in (("chunks", ".txt"), ("report", ".json"), ("summary", ".md"), ("evidence-draft", ".json"))}
    paths = {k: out_dir / n for k, n in names.items()}
    existing = [n for k, n in names.items() if paths[k].exists()]
    if existing and not args.overwrite:
        return _error("collect", "OUTPUT_EXISTS", EXIT_INPUT, f"output exists (use --overwrite): {', '.join(existing)}", args.json, {"files": existing})
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:  # e.g. an invalid name: an input error, not a bug
        return _error("collect", "OUTPUT_UNSAFE", EXIT_INPUT, f"cannot create --out folder {args.out}: {exc}", args.json)

    chunk_bytes = ("\n".join(sess.lines) + "\n").encode("utf-8")
    paths["chunks"].write_bytes(chunk_bytes)
    report = {
        "schema": RESULT_SCHEMA,
        "tool": TOOL,
        "tool_version": TOOL_VERSION,
        "command": "collect",
        "status": status,
        "finished": finished,
        "session": {
            "session": sess.session, "log_name": sess.log.name, "announced": sess.n, "device_class_announced": sess.device_class,
            "groups": sess.groups, "progress_lines": len(sess.progress), "done": sess.done, "repeated_chunk_lines_ignored": sess.repeated_chunks,
        },
        "input": {"path": names["chunks"], "size": len(chunk_bytes), "sha256": col.sha256_bytes(chunk_bytes)},
        "params": {"criteria": Path(args.criteria).name if args.criteria else None, "timeout": args.timeout},
        "files": names,
        "problems": problems,
        "warnings": warnings,
        "worst": [],
        "result": result,
    }
    report["worst"] = col._worst(result)
    report_bytes = (json.dumps(report, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    paths["report"].write_bytes(report_bytes)
    summary_bytes = col.summary_markdown(report).encode("utf-8")
    paths["summary"].write_bytes(summary_bytes)
    exit_code = EXIT_PARTIAL if status == "partial" else EXIT_OK
    artifacts = [
        {"path": names["chunks"], "sha256": col.sha256_bytes(chunk_bytes), "size": len(chunk_bytes), "media_type": "text/plain", "role": "log-extract"},
        {"path": names["report"], "sha256": col.sha256_bytes(report_bytes), "size": len(report_bytes), "media_type": "application/json", "role": "analysis"},
        {"path": names["summary"], "sha256": col.sha256_bytes(summary_bytes), "size": len(summary_bytes), "media_type": "text/markdown", "role": "summary"},
    ]
    receipt = {
        "kind": "tool-run", "tool": TOOL, "tool_version": TOOL_VERSION, "argv": _argv_data(argv), "exit_code": exit_code,
        "started": started, "ended": col.utc_now(), "result_sha256": col.sha256_bytes(report_bytes),
        "summary": {"status": status, "session": sess.session, "runs": result["runs"], "verdicts": result["summary"], "problems": len(problems)},
    }
    draft = col.evidence_draft(report, artifacts, receipt)
    paths["evidence-draft"].write_bytes((json.dumps(draft, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))

    envelope = {k: report[k] for k in ("schema", "tool", "tool_version", "command", "status", "finished", "session", "input", "files", "problems", "warnings")}
    envelope["out"] = str(out_dir)
    envelope["summary"] = result["summary"]
    if args.json:
        print(json.dumps(envelope, ensure_ascii=False))
    else:
        print(f"session {sess.session}: {status}, {result['runs']} scenarios analyzed, verdicts {result['summary']}")
        for k in ("summary", "report", "evidence-draft", "chunks"):
            print(f"  {k}: {paths[k]}")
        for p in problems:
            print(f"problem {p['code']}: {p['message']}", file=sys.stderr)
        for w in warnings:
            print(f"warning {w['code']}: {w['message']}", file=sys.stderr)
    return exit_code
