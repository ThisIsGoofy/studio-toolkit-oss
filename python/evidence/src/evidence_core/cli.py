"""tig-evidence command line (spec section 3; CONTRACTS sections 2-4).

With --json every run prints exactly one JSON object to stdout: a tig.evidence-result/v0
envelope, or a tig.error/v0 object on exit codes 1, 2, 4 and 6.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import traceback
from typing import Any, Sequence

from . import __version__
from . import errors as E
from .jsonload import DEFAULT_MAX_BYTES, JSONLoadError, decode_strict, read_input_file
from .rules import problem, validate_record
from .schema import record_validator
from .timeutil import parse_rfc3339, utc_now

TOOL = "tig-evidence"
RESULT_SCHEMA = "tig.evidence-result/v0"
ERROR_SCHEMA = "tig.error/v0"


def tool_version() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("tig-evidence")
        except PackageNotFoundError:
            return __version__
    except Exception:  # pragma: no cover - metadata machinery unavailable
        return __version__


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise _ArgError(f"{self.prog}: {message}")


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False, allow_nan=False)


class Output:
    def __init__(self, as_json: bool, command: str) -> None:
        self.as_json = as_json
        self.command = command

    def envelope(self, status: str, input_info: dict[str, Any] | None, params: dict[str, Any],
                 warnings: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
        return {"schema": RESULT_SCHEMA, "tool": TOOL, "tool_version": tool_version(),
                "command": self.command, "status": status, "input": input_info, "params": params,
                "warnings": warnings, "result": result}

    def emit_result(self, env: dict[str, Any], human: str) -> None:
        if self.as_json:
            sys.stdout.write(_dump(env) + "\n")
        else:
            sys.stdout.write(human.rstrip("\n") + "\n")
        sys.stdout.flush()

    def emit_error(self, code: str, exit_code: int, message: str, details: dict[str, Any] | None = None) -> int:
        obj = {"schema": ERROR_SCHEMA, "tool": TOOL, "command": self.command, "code": code,
               "exit_code": exit_code, "message": message, "details": details or {}}
        if self.as_json:
            sys.stdout.write(_dump(obj) + "\n")
            sys.stdout.flush()
        sys.stderr.write(f"{TOOL} {self.command}: error {code}: {message}\n")
        if not self.as_json:
            for p in (details or {}).get("problems", [])[:200]:
                loc = f" at {p['path']}" if p.get("path") else ""
                sys.stderr.write(f"  - {p['code']}{loc}: {p['message']}\n")
        sys.stderr.flush()
        return exit_code


# -- argument parsing ----------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog=TOOL, description="Evidence records: validate, detect tampering, check build identity, "
                                        "re-measure claims with registered verifiers.")
    p.add_argument("--version", action="version", version=f"{TOOL} {tool_version()}")
    p.add_argument("--json", action="store_true", help="print one JSON object to stdout")
    sub = p.add_subparsers(dest="command", parser_class=_Parser, metavar="COMMAND")

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--json", action="store_true", help="print one JSON object to stdout")

    n = sub.add_parser("new", help="build a record and hash its artifacts")
    common(n)
    n.add_argument("--claim", required=True, help="the claim statement")
    n.add_argument("--kind", default="observation", choices=["measurement", "test-run", "observation", "decision"])
    n.add_argument("--status", default="experimental", choices=["experimental", "verified", "production", "outdated"])
    n.add_argument("--label", default="NOT_TESTED",
                   choices=["PLAYED", "SIMULATED", "FORCED", "DEV_UNLOCK", "EMULATOR", "NOT_TESTED"],
                   help="evidence_label")
    n.add_argument("--device-class", default="none", choices=["desktop", "emulator", "physical", "ci", "none"])
    n.add_argument("--os", dest="device_os")
    n.add_argument("--model", dest="device_model")
    n.add_argument("--device-notes")
    n.add_argument("--metric", nargs=3, action="append", metavar=("NAME", "VALUE", "UNIT"), default=[],
                   help="a claimed metric; VALUE is a JSON number/true/false, else a string")
    n.add_argument("--tolerance", action="append", default=[], metavar="NAME=TOL",
                   help="absolute tolerance for a metric")
    n.add_argument("--verifier", help="registered verifier name")
    n.add_argument("--verifier-params", default="{}", metavar="JSON", help="verifier params as a JSON object")
    n.add_argument("--approver")
    n.add_argument("--approver-role")
    n.add_argument("--approved-at")
    n.add_argument("--live-build-id")
    n.add_argument("--live-source")
    n.add_argument("--live-window-start")
    n.add_argument("--live-window-end")
    n.add_argument("--supersedes")
    n.add_argument("--superseded-by")
    n.add_argument("--outdated-reason")
    n.add_argument("--notes")
    n.add_argument("--root", required=True, help="directory the artifact paths are relative to")
    n.add_argument("--artifact", action="append", default=[], metavar="REL",
                   help="artifact path relative to --root, with forward slashes (repeatable)")
    n.add_argument("--artifact-role", action="append", default=[], metavar="REL=ROLE")
    n.add_argument("--receipt", action="append", default=[], metavar="FILE",
                   help="attach a receipt JSON written by run-receipt (repeatable)")
    n.add_argument("--created-at", help="RFC 3339 UTC time (default: now)")
    n.add_argument("--no-git", action="store_true", help="do not read build identity (vcs: none)")
    n.add_argument("--git", help="path to the git binary (default: TIG_GIT, then PATH)")
    n.add_argument("--out", required=True, metavar="FILE")
    n.add_argument("--overwrite", action="store_true")

    v = sub.add_parser("validate", help="check a record against the schema and rules R1-R6")
    common(v)
    v.add_argument("file")
    v.add_argument("--max-record-bytes", type=int, default=DEFAULT_MAX_BYTES)

    f = sub.add_parser("verify", help="validate, check artifact identity, build identity and re-measure")
    common(f)
    f.add_argument("file")
    f.add_argument("--root", required=True)
    f.add_argument("--check-build", action="store_true", help="compare build.commit and tree with git at --root")
    f.add_argument("--strict-build", action="store_true", help="a build mismatch is an error (implies --check-build)")
    f.add_argument("--rerun", action="store_true", help="run the claim's registered verifier in-process")
    f.add_argument("--git", help="path to the git binary (default: TIG_GIT, then PATH)")
    f.add_argument("--max-record-bytes", type=int, default=DEFAULT_MAX_BYTES)

    r = sub.add_parser("run-receipt", help="run YOUR command (after --) and write a receipt")
    common(r)
    r.add_argument("--out", required=True, metavar="FILE")
    r.add_argument("--overwrite", action="store_true")
    r.add_argument("--kind", default="tool-run", choices=["tool-run", "test-run"])
    r.add_argument("--tool-version")
    r.add_argument("--result-file", help="hash this file after the run into result_sha256")
    r.add_argument("--allow-batch-shim", action="store_true",
                   help="Windows: allow a .bat/.cmd program (run by cmd.exe); arguments holding "
                        "cmd.exe metacharacters are still refused")
    return p


def _split_argv(argv: Sequence[str]) -> tuple[list[str], list[str] | None]:
    args = list(argv)
    if "--" in args:
        i = args.index("--")
        return args[:i], args[i + 1:]
    return args, None


def _guess_command(args: Sequence[str]) -> str:
    for a in args:
        if a in ("new", "validate", "verify", "run-receipt"):
            return a
    return "none"


# -- commands ------------------------------------------------------------------------------------

def _load_record(path: str, max_bytes: int) -> tuple[Any, dict[str, Any]]:
    data = read_input_file(path, max_bytes)
    info = {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    try:
        doc = decode_strict(data)
    except JSONLoadError as exc:
        raise E.EvidenceError(E.EVIDENCE_INVALID, f"record is not acceptable JSON: {exc.message}",
                              {"problems": [problem(exc.code, exc.message, "")], "input": info}) from None
    return doc, info


def cmd_validate(ns: argparse.Namespace, out: Output) -> int:
    if ns.max_record_bytes <= 0:
        raise E.EvidenceError(E.ARGUMENT_INVALID, "--max-record-bytes must be positive")
    doc, info = _load_record(ns.file, ns.max_record_bytes)
    problems = validate_record(doc, registry=_registry())
    if problems:
        return out.emit_error(E.EVIDENCE_INVALID, E.EXIT_INPUT_ERROR,
                              f"record is invalid: {len(problems)} problem(s)",
                              {"problems": problems, "input": info})
    rid = doc["record_id"]
    out.emit_result(out.envelope("ok", info, {}, [], {"valid": True, "record_id": rid, "problems": []}),
                    f"valid: {ns.file} (record_id {rid})")
    return E.EXIT_OK


def _registry():
    from .verifiers import default_registry
    return default_registry


def cmd_verify(ns: argparse.Namespace, out: Output) -> int:
    from .verify import verify_record
    if ns.max_record_bytes <= 0:
        raise E.EvidenceError(E.ARGUMENT_INVALID, "--max-record-bytes must be positive")
    if ns.root == "":
        raise E.EvidenceError(E.ARGUMENT_INVALID, "--root must not be empty")
    doc, info = _load_record(ns.file, ns.max_record_bytes)
    check_build = ns.check_build or ns.strict_build
    rep = verify_record(doc, ns.root, check_build=check_build, strict_build=ns.strict_build,
                        rerun=ns.rerun, registry=_registry(), git=ns.git)
    params = {"root": ns.root, "check_build": check_build, "strict_build": ns.strict_build, "rerun": ns.rerun}
    if rep.error_code is not None:
        return out.emit_error(rep.error_code, rep.exit_code, rep.error_message or rep.error_code,
                              {"problems": rep.problems, "input": info, "result": rep.result()})
    lines = [f"verify {ns.file}: {rep.status.upper()} (exit {rep.exit_code})",
             f"  identity_verified: {rep.identity_verified}  ({rep.artifacts_checked} artifact(s), {rep.bytes_hashed} bytes)",
             f"  build_matches: {rep.build_matches}",
             f"  claim_verified: {rep.claim_verified}"]
    for k, val in rep.measured.items():
        lines.append(f"  measured {k} = {val!r}")
    for p in rep.problems:
        lines.append(f"  - [{p['severity']}] {p['code']}: {p['message']}")
    out.emit_result(out.envelope(rep.status, info, params, rep.warnings, rep.result()), "\n".join(lines))
    return rep.exit_code


def _parse_metric_value(s: str) -> Any:
    try:
        v = json.loads(s)
    except ValueError:
        return s
    if isinstance(v, bool) or (isinstance(v, (int, float)) and v == v and v not in (float("inf"), float("-inf"))):
        return v
    return s


def _kv(items: list[str], flag: str) -> dict[str, str]:
    out = {}
    for it in items:
        if "=" not in it:
            raise E.EvidenceError(E.ARGUMENT_INVALID, f"{flag} expects NAME=VALUE, got {it!r}")
        k, v = it.split("=", 1)
        out[k] = v
    return out


def cmd_new(ns: argparse.Namespace, out: Output) -> int:
    from .newrecord import build_record, capture_build_or_error, hash_artifacts, write_json_file

    if ns.root == "":
        raise E.EvidenceError(E.ARGUMENT_INVALID, "--root must not be empty")
    if os.path.lexists(ns.out) and not ns.overwrite:
        raise E.EvidenceError(E.OUTPUT_EXISTS, f"output exists (use --overwrite): {ns.out}")
    for flag, val in (("--created-at", ns.created_at), ("--approved-at", ns.approved_at),
                      ("--live-window-start", ns.live_window_start), ("--live-window-end", ns.live_window_end)):
        if val is not None and parse_rfc3339(val) is None:
            raise E.EvidenceError(E.ARGUMENT_INVALID, f"{flag} is not an RFC 3339 date-time: {val!r}")
    tolerances = _kv(ns.tolerance, "--tolerance")
    metrics = []
    for name, value, unit in ns.metric:
        m: dict[str, Any] = {"name": name, "value": _parse_metric_value(value), "unit": unit}
        if name in tolerances:
            try:
                m["tolerance"] = float(tolerances.pop(name))
            except ValueError:
                raise E.EvidenceError(E.ARGUMENT_INVALID, f"--tolerance for {name!r} is not a number") from None
        metrics.append(m)
    if tolerances:
        raise E.EvidenceError(E.ARGUMENT_INVALID, f"--tolerance for unknown metric(s): {sorted(tolerances)}")
    verifier = None
    if ns.verifier:
        try:
            params = json.loads(ns.verifier_params)
        except ValueError as exc:
            raise E.EvidenceError(E.ARGUMENT_INVALID, f"--verifier-params is not JSON: {exc}") from None
        if not isinstance(params, dict):
            raise E.EvidenceError(E.ARGUMENT_INVALID, "--verifier-params must be a JSON object")
        verifier = {"name": ns.verifier, "params": params}
    device: dict[str, Any] = {"class": ns.device_class}
    for key, val in (("os", ns.device_os), ("model", ns.device_model), ("notes", ns.device_notes)):
        if val is not None:
            device[key] = val
    roles = _kv(ns.artifact_role, "--artifact-role")
    unknown_roles = set(roles) - set(ns.artifact)
    if unknown_roles:
        raise E.EvidenceError(E.ARGUMENT_INVALID, f"--artifact-role for paths not given with --artifact: {sorted(unknown_roles)}")
    artifacts = hash_artifacts(ns.root, ns.artifact, roles)
    receipts = []
    receipt_schema = record_validator()
    for rf in ns.receipt:
        data = read_input_file(rf, DEFAULT_MAX_BYTES)
        try:
            rec = decode_strict(data)
        except JSONLoadError as exc:
            raise E.EvidenceError(E.EVIDENCE_INVALID, f"receipt {rf} is not acceptable JSON: {exc.message}") from None
        issues = receipt_schema.errors(rec, receipt_schema.subschema("#/$defs/receipt"))
        if issues:
            raise E.EvidenceError(E.EVIDENCE_INVALID, f"receipt {rf} is invalid",
                                  {"problems": [problem("SCHEMA", i.message, i.path) for i in issues]})
        receipts.append(rec)
    build = {"vcs": "none"} if ns.no_git else capture_build_or_error(ns.root, ns.git)
    extra: dict[str, Any] = {}
    if ns.approver:
        extra["approver"] = {"name": ns.approver, "at": ns.approved_at or utc_now()}
        if ns.approver_role:
            extra["approver"]["role"] = ns.approver_role
    live_parts = (ns.live_build_id, ns.live_source, ns.live_window_start, ns.live_window_end)
    if any(x is not None for x in live_parts):
        if not all(x is not None for x in live_parts):
            raise E.EvidenceError(E.ARGUMENT_INVALID, "live needs --live-build-id, --live-source, "
                                                      "--live-window-start and --live-window-end together")
        extra["live"] = {"build_id": ns.live_build_id, "source": ns.live_source,
                         "window_start": ns.live_window_start, "window_end": ns.live_window_end}
    for key, val in (("supersedes", ns.supersedes), ("superseded_by", ns.superseded_by),
                     ("outdated_reason", ns.outdated_reason), ("notes", ns.notes)):
        if val is not None:
            extra[key] = val
    record = build_record(statement=ns.claim, kind=ns.kind, status=ns.status, evidence_label=ns.label,
                          device=device, build=build, artifacts=artifacts, receipts=receipts,
                          metrics=metrics, verifier=verifier, created_at=ns.created_at, extra=extra)
    problems = validate_record(record, registry=_registry())
    if problems:
        return out.emit_error(E.EVIDENCE_INVALID, E.EXIT_INPUT_ERROR,
                              f"the record would be invalid: {len(problems)} problem(s); nothing written",
                              {"problems": problems})
    write_json_file(ns.out, json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", ns.overwrite)
    params = {"root": ns.root, "out": ns.out, "artifacts": list(ns.artifact), "no_git": ns.no_git}
    result = {"record_id": record["record_id"], "out": ns.out, "artifacts": len(artifacts),
              "receipts": len(receipts), "build": record["build"]}
    out.emit_result(out.envelope("ok", None, params, [], result),
                    f"wrote {ns.out} (record_id {record['record_id']}, {len(artifacts)} artifact(s), "
                    f"build vcs {record['build']['vcs']})")
    return E.EXIT_OK


def cmd_run_receipt(ns: argparse.Namespace, out: Output, cmd: list[str] | None) -> int:
    from .newrecord import write_json_file
    from .receipt import run_receipt
    if not cmd:
        raise E.EvidenceError(E.ARGUMENT_INVALID, "run-receipt needs a command after '--'")
    if os.path.lexists(ns.out) and not ns.overwrite:
        raise E.EvidenceError(E.OUTPUT_EXISTS, f"output exists (use --overwrite): {ns.out}")
    warnings: list[dict[str, Any]] = []
    rec = run_receipt(cmd, kind=ns.kind, tool_version=ns.tool_version, result_file=ns.result_file,
                      allow_batch_shim=ns.allow_batch_shim, warnings=warnings)
    for w in warnings:
        sys.stderr.write(f"warning: {w['code']}: {w['message']}\n")
    write_json_file(ns.out, json.dumps(rec, ensure_ascii=False, indent=2, sort_keys=True) + "\n", ns.overwrite)
    params = {"out": ns.out, "kind": ns.kind, "allow_batch_shim": ns.allow_batch_shim}
    out.emit_result(out.envelope("ok", None, params, warnings, {"receipt": rec, "out": ns.out}),
                    f"wrote {ns.out}: exit_code {rec['exit_code']}, stdout_sha256 {rec['stdout_sha256']}")
    return E.EXIT_OK


# -- entry points --------------------------------------------------------------------------------

def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: Sequence[str] | None = None) -> int:
    _reconfigure_streams()
    raw = list(sys.argv[1:] if argv is None else argv)
    head, tail = _split_argv(raw)
    as_json = "--json" in head
    out = Output(as_json, _guess_command(head))
    try:
        parser = build_parser()
        try:
            ns = parser.parse_args(head)
        except _ArgError as exc:
            return out.emit_error(E.ARGUMENT_INVALID, E.EXIT_INPUT_ERROR, str(exc))
        except SystemExit as exc:  # --help / --version
            return int(exc.code or 0)
        out.command = ns.command or "none"
        if ns.command is None:
            parser.print_help(sys.stderr)
            return out.emit_error(E.ARGUMENT_INVALID, E.EXIT_INPUT_ERROR, "no command given")
        if tail is not None and ns.command != "run-receipt":
            return out.emit_error(E.ARGUMENT_INVALID, E.EXIT_INPUT_ERROR,
                                  "'--' is only accepted by run-receipt")
        from ._netpath import network_arg
        bad = network_arg(ns)  # before any filesystem call: touching it would contact the host
        if bad is not None:
            return out.emit_error(E.ARGUMENT_INVALID, E.EXIT_INPUT_ERROR, f"{bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}",
                                  {"option": bad[0], "path": bad[1], "reason": "network_path"})
        if ns.command == "new":
            return cmd_new(ns, out)
        if ns.command == "validate":
            return cmd_validate(ns, out)
        if ns.command == "verify":
            return cmd_verify(ns, out)
        return cmd_run_receipt(ns, out, tail)
    except E.EvidenceError as exc:
        return out.emit_error(exc.code, exc.exit_code, exc.message, exc.details)
    except Exception as exc:  # INTERNAL: traceback to stderr and an error object
        traceback.print_exc(file=sys.stderr)
        return out.emit_error(E.INTERNAL, E.EXIT_INTERNAL, f"internal error: {type(exc).__name__}: {exc}")


def run() -> None:
    sys.exit(main())
