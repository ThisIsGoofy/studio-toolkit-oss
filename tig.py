#!/usr/bin/env python3
"""Run any of this toolkit's command-line tools straight from the source tree, with no install.

    python tig.py <tool> [arguments...]

is the no-install equivalent of the installed entry point (`python tig.py media scan clip.mp4`
does what `tig-media scan clip.mp4` does). It works the same on Windows and POSIX, needs only
the standard library, and passes the arguments through untouched (spaces and non-ASCII text
included) and the tool's exit code back unchanged.

| tool         | installed command   | module                | source folder(s) put on sys.path            |
|--------------|---------------------|-----------------------|---------------------------------------------|
| media        | tig-media           | media_core            | python/media-core/src                       |
| evidence     | tig-evidence        | evidence_core         | python/evidence/src                         |
| kb           | tig-kb              | agent_kb              | python/agent-kb/src                         |
| motion       | tig-motion          | motion_specs          | python/motion-specs/src, the TweenTrace analyzer |
| asset        | tig-asset           | asset_readiness       | python/asset-readiness/src                  |
| tweentrace   | tig-tweentrace      | tweentrace_analyzer   | luau/tweentrace/analyzer                    |
| video-mcp    | video-mcp           | video_mcp             | python/video-mcp/src                        |

Third-party needs are unchanged: media, asset, tweentrace and motion's `conform` need numpy in
the Python that runs this file. For video-mcp, the media-core child process is pointed at
python/media-core/src (VIDEO_MCP_MEDIA_CORE_PATH) unless that variable or --media-core-path is
already given. `python tig.py --list` prints the table; `python tig.py --help` this text.
Exit codes: the tool's own; 2 for an unknown tool or a missing tool name.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# tool -> (entry point "module:function" exactly as in the package's [project.scripts],
#          installed command, source folders relative to ROOT)
TOOLS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "media": ("media_core.cli:main", "tig-media", ("python/media-core/src",)),
    "evidence": ("evidence_core.cli:run", "tig-evidence", ("python/evidence/src",)),
    "kb": ("agent_kb.cli:run", "tig-kb", ("python/agent-kb/src",)),
    "motion": ("motion_specs.cli:run", "tig-motion", ("python/motion-specs/src", "luau/tweentrace/analyzer")),
    "asset": ("asset_readiness.cli:run", "tig-asset", ("python/asset-readiness/src",)),
    "tweentrace": ("tweentrace_analyzer.cli:main", "tig-tweentrace", ("luau/tweentrace/analyzer",)),
    "video-mcp": ("video_mcp.__main__:main", "video-mcp", ("python/video-mcp/src",)),
}
MEDIA_CORE_SRC = "python/media-core/src"


def usage() -> str:
    rows = "\n".join(f"  {name:<11} = {cmd:<15} (python -m {ep.split('.')[0]})" for name, (ep, cmd, _) in TOOLS.items())
    return f"usage: python tig.py <tool> [arguments...]\n\ntools:\n{rows}\n"


def prepare(tool: str, environ: dict | None = None) -> tuple[str, list[str]]:
    """The entry point ("module:function") to call and the folders to put first on sys.path; sets the child-process
    variables a tool needs (video-mcp: VIDEO_MCP_MEDIA_CORE_PATH) when they are not set."""
    environ = os.environ if environ is None else environ
    ep, _cmd, rels = TOOLS[tool]
    paths = [str(ROOT / r) for r in rels]
    if tool == "video-mcp" and not environ.get("VIDEO_MCP_MEDIA_CORE_PATH"):
        environ["VIDEO_MCP_MEDIA_CORE_PATH"] = str(ROOT / MEDIA_CORE_SRC)
    return ep, paths


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        out = sys.stdout if argv else sys.stderr
        out.write((__doc__ or "") + "\n" + usage())
        return 0 if argv else 2
    if argv[0] == "--list":
        sys.stdout.write(usage())
        return 0
    tool = argv[0]
    if tool not in TOOLS:
        sys.stderr.write(f"tig.py: unknown tool {tool!r}\n" + usage())
        return 2
    ep, paths = prepare(tool)
    # as for an installed command, the repository root itself is not an import root (its
    # top-level folders, such as tools/, must not shadow anything)
    here = str(ROOT)
    sys.path[:] = paths + [p for p in sys.path if p and os.path.abspath(p) != here]
    mod, _, fn = ep.partition(":")
    # exactly what the installed console script does: argv[0] is the command name, the entry
    # function's return value (or SystemExit) is the exit code
    sys.argv = [TOOLS[tool][1], *argv[1:]]
    try:
        code = getattr(importlib.import_module(mod), fn)()
    except SystemExit as exc:
        code = exc.code
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    sys.stderr.write(f"{code}\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
