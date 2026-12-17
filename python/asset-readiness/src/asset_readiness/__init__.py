"""Offline Roblox asset import-readiness checks (Stream J, v0). Provisional names."""
from __future__ import annotations

__version__ = "0.0.0"

from .errors import AssetError  # noqa: E402
from .inspect import inspect_file  # noqa: E402
from .rules import evaluate, load_rules, default_rules_path  # noqa: E402

__all__ = ["AssetError", "inspect_file", "evaluate", "load_rules", "default_rules_path", "__version__"]
