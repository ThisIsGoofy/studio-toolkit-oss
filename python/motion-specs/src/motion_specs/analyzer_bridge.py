"""Finds the TweenTrace analyzer (``tweentrace_analyzer``), used through its public API only.

Search order:
1. an installed package (``pip install -e luau/tweentrace/analyzer``);
2. the folder named by the environment variable ``TIG_TWEENTRACE_ANALYZER``
   (the analyzer folder, the one holding ``tweentrace_analyzer/``);
3. this repository's own copy, found by walking up from this file to
   ``luau/tweentrace/analyzer``.

Cases 2 and 3 load the package from that folder by file location (no change
to ``sys.path``); the package is registered in ``sys.modules`` because its
modules import each other relatively. Not found -> DEPENDENCY_MISSING (exit 4).
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

from .errors import EXIT_DEPENDENCY, MotionError

PACKAGE = "tweentrace_analyzer"
ENV = "TIG_TWEENTRACE_ANALYZER"
REPO_RELATIVE = Path("luau") / "tweentrace" / "analyzer"


def _from_folder(folder: Path) -> ModuleType | None:
    init = folder / PACKAGE / "__init__.py"
    if not init.is_file():
        return None
    spec = importlib.util.spec_from_file_location(PACKAGE, init, submodule_search_locations=[str(init.parent)])
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(PACKAGE, None)
        raise
    return mod


def candidate_folders(env: dict | None = None, here: Path | None = None) -> list[Path]:
    env = os.environ if env is None else env
    out = []
    if env.get(ENV):
        out.append(Path(env[ENV]))
    start = (here or Path(__file__)).resolve()
    for parent in start.parents:
        cand = parent / REPO_RELATIVE
        if (cand / PACKAGE).is_dir():
            out.append(cand)
            break
    return out


def load_analyzer() -> ModuleType:
    """Returns the analyzer package; its public names are read lazily from it."""
    if PACKAGE in sys.modules:
        return sys.modules[PACKAGE]
    try:
        return importlib.import_module(PACKAGE)
    except ImportError:
        pass
    for folder in candidate_folders():
        try:
            mod = _from_folder(folder)
        except ImportError as exc:
            raise MotionError("DEPENDENCY_MISSING", EXIT_DEPENDENCY, f"the TweenTrace analyzer could not be imported: {exc}") from exc
        if mod is not None:
            return mod
    raise MotionError(
        "DEPENDENCY_MISSING", EXIT_DEPENDENCY,
        f"the TweenTrace analyzer ({PACKAGE}) was not found: install luau/tweentrace/analyzer or set {ENV}",
    )
