"""`tig-kb` command line: lint, install, uninstall, doctor, bench."""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import os
import sys
import traceback
from typing import Any, Sequence

from ._contracts import (EXIT_INTERNAL, EXIT_OK, EXIT_PARTIAL, KbError, add_warning,
                         dir_identity, envelope, error_object, file_identity, input_error)

COST_NOTE = ("doctor starts the agent command once per question; a real agent CLI uses your plan or "
             "API usage for every run.")


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401 - argparse hook
        self.print_usage(sys.stderr)
        raise _ArgError(message)


def _today(value: str | None) -> _dt.date:
    if value is None:
        return _dt.datetime.now(_dt.timezone.utc).date()
    from .lint import parse_date

    d = parse_date(value)
    if d is None:
        raise input_error("ARGUMENT_INVALID", f"--today must be a real date written YYYY-MM-DD: {value!r}")
    return d


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="tig-kb", description="Knowledge-base tools for agent teams: lint, install, doctor, bench.")
    p.add_argument("--json", action="store_true", help="print one JSON object to stdout")
    sub = p.add_subparsers(dest="command", parser_class=_Parser)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print one JSON object")

    sp = sub.add_parser("lint", help="check notes for staleness, evidence labels, links and orphans")
    sp.add_argument("kb_dir")
    sp.add_argument("--today", help="YYYY-MM-DD; makes the output deterministic (default: today, UTC)")
    sp.add_argument("--strict", action="store_true",
                    help="INFO-level findings (letter-case links, missing review date, unknown kb.json keys) "
                         "also fail the run")
    sp.add_argument("--max-note-bytes", type=int, default=None, help="notes larger than this are not parsed")
    sp.add_argument("--max-notes", type=int, default=None, help="stop with exit 6 above this many notes")
    common(sp)

    sp = sub.add_parser("install", help="add or update the pointer block in an agent instruction file")
    sp.add_argument("target_file")
    sp.add_argument("--kb", required=True, dest="kb_dir")
    mode = sp.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="print the diff only (default)")
    mode.add_argument("--apply", action="store_true", help="write the change, with a backup and a read-back check")
    sp.add_argument("--marker", default="kb")
    sp.add_argument("--root", default=None, help="the folder the target must be inside (default: current folder)")
    sp.add_argument("--create", action="store_true", help="create the target if it does not exist")
    sp.add_argument("--include-search-command", action="store_true",
                    help="also copy kb.json search_command into the block (off by default)")
    sp.add_argument("--absolute-path", action="store_true", help="write the KB path as an absolute path")
    common(sp)

    sp = sub.add_parser("uninstall", help="remove the pointer block")
    sp.add_argument("target_file")
    sp.add_argument("--marker", default="kb", help="the block's marker name (default: kb, as for install)")
    sp.add_argument("--clean-backups", action="store_true",
                    help="also remove this tool's own <target>.tig-kb-backup-* files next to the target "
                         "(with --apply; the preview lists them)")
    umode = sp.add_mutually_exclusive_group()
    umode.add_argument("--apply", action="store_true", help="write the change (default: preview)")
    umode.add_argument("--preview", action="store_true", help="print the diff only (default)")
    sp.add_argument("--root", default=None)
    common(sp)

    sp = sub.add_parser("doctor", help="fresh-session discovery test with an agent command",
                        description="Fresh-session discovery test. " + COST_NOTE)
    sp.add_argument("kb_dir")
    sp.add_argument("--agent-cmd", required=True,
                    help="command template with {prompt}, {prompt_file} and {cwd}, run without a shell; "
                         "without {prompt} or {prompt_file} the prompt goes to stdin")
    sp.add_argument("--allow-batch-shim", action="store_true",
                    help="Windows: allow a .cmd/.bat program (arguments with cmd.exe metacharacters are still refused)")
    sp.add_argument("--questions", required=True, help="JSON list of {id, question, expect}")
    sp.add_argument("--timeout", type=float, default=300.0, help="seconds per question (default 300)")
    sp.add_argument("--instructions", default=None, help="instruction file to copy (default: generate one)")
    sp.add_argument("--instructions-name", default="AGENTS.md", help="file name in the temporary folder")
    sp.add_argument("--marker", default="kb")
    sp.add_argument("--yes", action="store_true", help="really run the agent command (uses your plan or usage)")
    sp.add_argument("--dry-run", action="store_true", help="show what would run; run nothing")
    sp.add_argument("--keep", action="store_true", help="keep the temporary folder")
    common(sp)

    sp = sub.add_parser("bench", help="retrieval benchmark: recall@k, MRR, nDCG@k")
    sp.add_argument("kb_dir")
    sp.add_argument("--queries", required=True)
    sp.add_argument("--engine", choices=["builtin", "command"], default="builtin")
    sp.add_argument("--engine-cmd", default=None, help="template with {query} and {k}, run without a shell")
    sp.add_argument("--allow-batch-shim", action="store_true",
                    help="Windows: allow a .cmd/.bat engine (arguments with cmd.exe metacharacters are still refused)")
    sp.add_argument("--k", type=int, default=5)
    sp.add_argument("--timeout", type=float, default=60.0, help="seconds per engine call (command engine)")
    sp.add_argument("--max-note-bytes", type=int, default=None)
    sp.add_argument("--max-notes", type=int, default=None)
    common(sp)
    return p


def _check_timeout(value: float) -> None:
    if not math.isfinite(value) or value <= 0 or value > 7 * 24 * 3600:
        raise input_error("ARGUMENT_INVALID", f"--timeout must be a finite number of seconds above 0: {value!r}")


def _kb_limits(args: argparse.Namespace) -> dict[str, int]:
    from . import kb as kbmod

    out = {"max_note_bytes": kbmod.DEFAULT_MAX_NOTE_BYTES, "max_notes": kbmod.DEFAULT_MAX_NOTES}
    if getattr(args, "max_note_bytes", None) is not None:
        if args.max_note_bytes < 1:
            raise input_error("ARGUMENT_INVALID", "--max-note-bytes must be positive")
        out["max_note_bytes"] = args.max_note_bytes
    if getattr(args, "max_notes", None) is not None:
        if args.max_notes < 1:
            raise input_error("ARGUMENT_INVALID", "--max-notes must be positive")
        out["max_notes"] = args.max_notes
    return out


# --- commands ------------------------------------------------------------------------------------

def cmd_lint(args: argparse.Namespace) -> tuple[dict[str, Any], int, str]:
    from . import kb as kbmod
    from . import lint

    today = _today(args.today)
    limits = _kb_limits(args)
    kb = kbmod.load(args.kb_dir, **limits)
    res = lint.run(kb, today)
    warnings = list(kb.warnings)
    if not res["orphan_check"] and kb.notes:
        add_warning(warnings, "ORPHAN_CHECK_SKIPPED", "the entry note is missing, so orphans were not checked")
    failing = res["failing"] + (res["info"] if args.strict else 0)
    if failing:
        status, code = "partial", EXIT_PARTIAL
    else:
        status, code = ("empty" if not kb.notes else "ok"), EXIT_OK
    res["failed_findings"] = failing
    env = envelope("lint", status, dir_identity(args.kb_dir),
                   {"today": res["today"], "strict": bool(args.strict), **limits}, warnings, res)
    lines = [f"{f['note']}: {f['code']}{' (info)' if f['severity'] == 'info' else ''}: {f['message']}" + (f" (line {f['line']})" if "line" in f else "")
             for f in res["findings"]]
    lines.append(f"{res['notes']} notes, {len(res['findings'])} findings (today {res['today']})")
    return env, code, "\n".join(lines)


def cmd_install(args: argparse.Namespace, uninstall: bool = False) -> tuple[dict[str, Any], int, str]:
    from . import install

    root = args.root if args.root is not None else os.getcwd()
    if not os.path.isdir(root):
        raise input_error("INPUT_NOT_FOUND", f"--root folder not found: {root}")
    if uninstall:
        res = install.run_uninstall(args.target_file, marker=args.marker, apply=args.apply, root=root,
                                    clean_backups=args.clean_backups)
        notes: list[str] = []
    else:
        res, notes = install.run_install(args.target_file, args.kb_dir, marker=args.marker, apply=args.apply,
                                         root=root, create=args.create,
                                         include_search_command=args.include_search_command,
                                         absolute_path=args.absolute_path)
    warnings: list[dict[str, Any]] = []
    for n in notes:
        add_warning(warnings, "MARKERS_IN_CODE_IGNORED" if "inside code" in n else "KB_CONFIG_UNKNOWN_KEY", n)
    inp = file_identity(args.target_file) if os.path.isfile(args.target_file) else \
        {"path": args.target_file, "size": None, "sha256": None}
    status = "empty" if res["action"] in ("absent",) else "ok"
    params = {"marker": args.marker, "mode": res["mode"]}
    if not uninstall:
        params.update(kb=args.kb_dir, include_search_command=bool(args.include_search_command))
    else:
        params.update(clean_backups=bool(args.clean_backups))
    env = envelope("uninstall" if uninstall else "install", status, inp, params, warnings, res)
    if res["mode"] == "preview":
        human = res["diff"] or f"no change ({res['action']})"
        if res.get("file_deleted"):
            human += "\n(--apply would delete the file: install --create made it and nothing else is in it)"
        if res.get("backups_to_remove"):
            human += "\n--apply would remove backups: " + ", ".join(res["backups_to_remove"])
    else:
        human = f"{res['action']}: {args.target_file}" + (f" (backup: {res['backup']})" if res.get("backup") else "")
        if res.get("file_deleted"):
            human += " (file deleted: install --create made it and nothing else was in it)"
        if res.get("backups_removed"):
            human += f" ({len(res['backups_removed'])} backup(s) removed)"
    return env, EXIT_OK, human


def cmd_doctor(args: argparse.Namespace) -> tuple[dict[str, Any], int, str]:
    from . import doctor, kb as kbmod, runner

    kbmod.check_kb_dir(args.kb_dir)
    _check_timeout(args.timeout)
    if args.instructions is not None and not os.path.isfile(args.instructions):
        raise input_error("INPUT_NOT_FOUND", f"--instructions file not found: {args.instructions}")
    questions = doctor.load_questions(args.questions)
    template_argv = runner.split_template(args.agent_cmd)
    if not args.yes and not args.dry_run:
        raise input_error("ARGUMENT_INVALID",
                          "doctor runs the agent command for real; pass --yes to run it or --dry-run to see what "
                          "would run. " + COST_NOTE,
                          argv=template_argv, questions=len(questions))
    # Always on stderr: the command and the question count (spec 3.3).
    print(f"tig-kb doctor: {'dry run of' if args.dry_run else 'running'} {template_argv!r} "
          f"for {len(questions)} question(s). {COST_NOTE}", file=sys.stderr)
    res = doctor.run_doctor(args.kb_dir, args.agent_cmd, questions, timeout=args.timeout, dry_run=args.dry_run,
                            instructions=args.instructions, instruction_name=args.instructions_name,
                            marker=args.marker, keep=args.keep, allow_batch_shim=args.allow_batch_shim)
    warnings: list[dict[str, Any]] = []
    for n in res.pop("notes"):
        add_warning(warnings, "INSTRUCTIONS_NO_BLOCK" if "--instructions" in n else "EXPECTED_NOT_IN_KB", n)
    s = res["summary"]
    if not questions:
        status, code = "empty", EXIT_OK
    elif s.get("error") or s.get("ambiguous"):
        status, code = "partial", EXIT_PARTIAL
        if s.get("error"):
            add_warning(warnings, "AGENT_ERRORS", "some questions ended in a timeout or a nonzero exit", s["error"])
        if s.get("ambiguous"):
            add_warning(warnings, "AMBIGUOUS_QUESTIONS",
                        "the expected text of some questions appears in their own prompt; they were not run",
                        s["ambiguous"])
    else:
        status, code = "ok", EXIT_OK
    params = {"agent_cmd": args.agent_cmd, "timeout": args.timeout, "questions_file": args.questions,
              "dry_run": bool(args.dry_run), "instructions_name": args.instructions_name, "marker": args.marker}
    env = envelope("doctor", status, dir_identity(args.kb_dir), params, warnings, res)
    lines = [f"{'id':<16} {'outcome':<8} detail"]
    for r in res["questions"]:
        detail = r.get("reason") or (" ".join(r["argv"] or [])[:100] if res["dry_run"] else "")
        lines.append(f"{str(r['id'])[:16]:<16} {r['outcome']:<9} {detail}")
    lines.append("summary: " + ", ".join(f"{k} {v}" for k, v in s.items()))
    return env, code, "\n".join(lines)


def cmd_bench(args: argparse.Namespace) -> tuple[dict[str, Any], int, str]:
    from . import bench, kb as kbmod

    _check_timeout(args.timeout)
    if args.engine == "builtin" and args.engine_cmd:
        raise input_error("ARGUMENT_INVALID", "--engine-cmd needs --engine command")
    queries = bench.load_queries(args.queries)
    limits = _kb_limits(args)
    kb = kbmod.load(args.kb_dir, **limits)
    res = bench.run_bench(kb, queries, engine=args.engine, engine_cmd=args.engine_cmd, k=args.k,
                          timeout=args.timeout, allow_batch_shim=args.allow_batch_shim)
    warnings = list(kb.warnings)
    skipped = sum(1 for n in kb.notes.values() if n.text is None)
    if skipped and args.engine == "builtin":
        add_warning(warnings, "NOTES_NOT_INDEXED", "notes that are too large, binary or not UTF-8 were not indexed",
                    skipped)
    if res["relevant_case_mismatch"]:
        add_warning(warnings, "RELEVANT_CASE_MISMATCH",
                    "some relevant paths differ from the note's path only by letter case; the note's path was used",
                    len(res["relevant_case_mismatch"]))
    if res["retrieved_case_mismatch"]:
        add_warning(warnings, "RETRIEVED_CASE_MISMATCH",
                    "the engine returned paths that differ from a note's path only by letter case; the note's path "
                    "was used", len(res["retrieved_case_mismatch"]))
    if res["relevant_not_in_kb"]:
        add_warning(warnings, "RELEVANT_NOT_IN_KB", "some relevant paths are not notes in this knowledge base",
                    len(res["relevant_not_in_kb"]))
    if res["errors"]:
        add_warning(warnings, "ENGINE_ERRORS", "the engine command failed for some queries", len(res["errors"]))
        status, code = "partial", EXIT_PARTIAL
    elif not queries:
        status, code = "empty", EXIT_OK
    else:
        status, code = "ok", EXIT_OK
    params = {"queries_file": args.queries, "engine": args.engine, "engine_cmd": args.engine_cmd, "k": args.k,
              **limits}
    env = envelope("bench", status, dir_identity(args.kb_dir), params, warnings, res)
    lines = [f"{'id':<16} {'recall':>7} {'RR':>7} {'nDCG':>7}"]
    for r in res["queries"]:
        if "error" in r:
            lines.append(f"{str(r['id'])[:16]:<16} error: {r['error']}")
        else:
            lines.append(f"{str(r['id'])[:16]:<16} {r['recall']:7.4f} {r['rr']:7.4f} {r['ndcg']:7.4f}")
    m = res["mean"]
    if m["recall_at_k"] is not None:
        lines.append(f"{'mean':<16} {m['recall_at_k']:7.4f} {m['mrr']:7.4f} {m['ndcg_at_k']:7.4f}  (k={args.k})")
    if res["zero_relevant_hits"]:
        lines.append("no relevant hit: " + ", ".join(str(i) for i in res["zero_relevant_hits"]))
    return env, code, "\n".join(lines)


# --- dispatcher ----------------------------------------------------------------------------------

def _reconfigure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: Sequence[str] | None = None) -> int:
    _reconfigure_utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in argv
    command = next((a for a in argv if a in ("lint", "install", "uninstall", "doctor", "bench")), "")
    parser = build_parser()
    try:
        try:
            args = parser.parse_args(argv)
        except _ArgError as exc:
            raise input_error("ARGUMENT_INVALID", str(exc))
        if not args.command:
            parser.print_usage(sys.stderr)
            raise input_error("ARGUMENT_INVALID", "a command is required: lint, install, uninstall, doctor or bench")
        command = args.command
        want_json = bool(getattr(args, "json", False)) or want_json
        from ._netpath import network_arg
        bad = network_arg(args)  # before any filesystem call: touching it would contact the host
        if bad is not None:
            raise input_error("ARGUMENT_INVALID", f"{bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}")
        if command == "lint":
            env, code, human = cmd_lint(args)
        elif command == "install":
            env, code, human = cmd_install(args)
        elif command == "uninstall":
            env, code, human = cmd_install(args, uninstall=True)
        elif command == "doctor":
            env, code, human = cmd_doctor(args)
        else:
            env, code, human = cmd_bench(args)
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    except KbError as err:
        if want_json:
            print(json.dumps(error_object(command, err), ensure_ascii=False))
        print(f"tig-kb {command}: error: {err.message}", file=sys.stderr)
        return err.exit_code
    except Exception as exc:  # noqa: BLE001 - contract: traceback plus an error object, exit 1
        traceback.print_exc(file=sys.stderr)
        err = KbError(EXIT_INTERNAL, "INTERNAL", f"internal error: {type(exc).__name__}: {exc}")
        if want_json:
            print(json.dumps(error_object(command, err), ensure_ascii=False))
        return EXIT_INTERNAL
    if want_json:
        print(json.dumps(env, ensure_ascii=False))
    else:
        print(human)
    return code


def run() -> None:
    sys.exit(main())

