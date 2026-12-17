import os
import sys
from pathlib import Path

import pytest

ANALYZER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ANALYZER))
sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture
def criteria():
    from tweentrace_analyzer import load_criteria

    return load_criteria()


def lune_path():
    p = os.environ.get("TIG_LUNE")
    return p if p and Path(p).is_file() else None
