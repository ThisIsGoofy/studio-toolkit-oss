"""`tig-media` command dispatcher (FROZEN, owner: Lead).

Command registry contract: `media_core.video.commands` and `media_core.audio.commands` each expose

    COMMANDS: dict[str, Command]

where Command has `help: str`, `add_arguments(parser) -> None` and `run(args) -> Result`
(`media_core._contracts.Result`). `run` raises `MediaError` for expected failures. The dispatcher adds the
common flags (--json, --fail-empty, --ffmpeg, --ffprobe, --no-hash), sets up UTF-8 output and maps
errors to exit codes. Heavy imports (numpy) happen only inside `run`.
"""
from __future__ import annotations

import argparse
import importlib
import os
import sys
import traceback
from typing import Protocol

from . import _contracts as C

_MODULES = ("media_core.video.commands", "media_core.audio.commands")


class Command(Protocol):
    help: str

    def add_arguments(self, parser: argparse.ArgumentParser) -> None: ...

    def run(self, args: argparse.Namespace) -> C.Result: ...


def _load_commands() -> dict[str, Command]:
    cmds: dict[str, Command] = {}
    for m in _MODULES:
        try:
            mod = importlib.import_module(m)
        except ImportError as e:  # a stream not merged yet must not break the other's commands or --help
            sys.stderr.write(f"note: {m} unavailable ({e})\n")
            continue
        for name, cmd in getattr(mod, "COMMANDS", {}).items():
            if name in cmds:
                raise RuntimeError(f"duplicate command {name}")
            cmds[name] = cmd
    return cmds


def _has_option(parser: argparse.ArgumentParser, flag: str) -> bool:
    return any(flag in a.option_strings for a in parser._actions)


def build_parser(cmds: dict[str, Command]) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=C.TOOL, description="Deterministic media timing and QC measurements.")
    p.add_argument("--version", action="version", version=f"{C.TOOL} {C.TOOL_VERSION}")
    # DX fix: `tig-media --json scan x` works too, as in tig-evidence and tig-kb (own dest: a subparser's
    # default would otherwise overwrite the value parsed here)
    p.add_argument("--json", dest="_json_global", action="store_true",
                   help="print one JSON result/error object on stdout (also accepted after the command)")
    sub = p.add_subparsers(dest="command", metavar="<command>")
    for name, cmd in sorted(cmds.items()):
        sp = sub.add_parser(name, help=cmd.help, description=cmd.help)
        sp.add_argument("--json", action="store_true", help="print one JSON result/error object on stdout")
        sp.add_argument("--fail-empty", action="store_true", help="exit 5 when nothing is found")
        sp.add_argument("--ffmpeg", default=None, help="path to ffmpeg (else TIG_FFMPEG, else PATH)")
        sp.add_argument("--ffprobe", default=None, help="path to ffprobe (else TIG_FFPROBE, else PATH)")
        sp.add_argument("--no-hash", action="store_true", help="do not hash the input file")
        cmd.add_arguments(sp)
        # DX fix: commands whose --out is not already their output folder can write their JSON result to a
        # file, so no shell redirect is needed (PowerShell 5.1's `>` writes UTF-16)
        if not _has_option(sp, "--out"):
            sp.add_argument("--out", metavar="FILE", dest="_out_file", default=None,
                            help="also write the JSON result object to FILE (UTF-8; refused if FILE exists "
                                 "unless --overwrite)")
            if not _has_option(sp, "--overwrite"):
                sp.add_argument("--overwrite", action="store_true", help="replace an existing --out FILE")
        sp.set_defaults(_cmd=cmd)
    return p


def main(argv: list[str] | None = None) -> int:
    C.setup_utf8_stdio()
    cmds = _load_commands()
    parser = build_parser(cmds)
    argv = sys.argv[1:] if argv is None else argv
    as_json = "--json" in argv
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:  # argparse: --help/--version exit 0, bad args exit 2
        code = e.code if isinstance(e.code, int) else 2
        if code != 0 and as_json:
            C.emit_error(argv[0] if argv else "", C.MediaError("ARGUMENT_INVALID", "invalid arguments"), True)
        return code
    if not getattr(args, "command", None):
        parser.print_help()
        return C.INPUT_ERROR
    args.json = bool(getattr(args, "json", False) or getattr(args, "_json_global", False))
    try:
        from ._netpath import network_arg
        bad = network_arg(args)  # before any filesystem call: touching it would contact the host
        if bad is not None:
            raise C.MediaError("ARGUMENT_INVALID", f"{bad[0]}: network paths are not accepted (offline tool; copy "
                               f"the file to a local folder): {bad[1]}", option=bad[0], path=bad[1], reason="network_path")
        out_file = getattr(args, "_out_file", None)
        if out_file is not None and os.path.lexists(out_file) and not getattr(args, "overwrite", False):
            # refused before the (possibly long) measurement, not after it
            raise C.MediaError("OUTPUT_EXISTS", f"output exists (use --overwrite): {out_file}", path=out_file)
        res = args._cmd.run(args)
        if out_file is not None:
            C.write_json_file(out_file, res.envelope(), overwrite=getattr(args, "overwrite", False))
        return C.emit_result(res, args.json, human=res.human, fail_empty=args.fail_empty)
    except C.MediaError as e:
        return C.emit_error(args.command, e, args.json)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001 — contract: bug => exit 1 with an error object, never exit 0
        traceback.print_exc(file=sys.stderr)
        return C.emit_error(args.command, C.MediaError("INTERNAL", f"internal error: {type(e).__name__}: {e}"),
                            args.json)


if __name__ == "__main__":
    sys.exit(main())
