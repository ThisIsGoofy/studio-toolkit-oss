"""Memory bound on large generated GLBs (marked slow). Numbers for the record: tests/perf/measure_check.py."""
from __future__ import annotations

import tracemalloc
from pathlib import Path

import pytest

from builders import Gltf

from asset_readiness import inspect_file


def _peak(path: Path) -> tuple[int, dict]:
    tracemalloc.start()
    try:
        rec = inspect_file(str(path), hash_input=False)
        return tracemalloc.get_traced_memory()[1], rec
    finally:
        tracemalloc.stop()


@pytest.mark.slow
def test_memory_does_not_grow_with_triangles(tmp_path: Path) -> None:
    peaks = {}
    for n in (1_000_000, 4_000_000):  # both above the read chunk (2^18 elements)
        g = Gltf()
        mi, tris, _ = g.grid_mesh(n, minmax=False)  # no min/max: bounds must be computed from the data
        g.scene([g.node(mesh=mi)])
        p = tmp_path / f"m{n}.glb"
        p.write_bytes(g.glb())
        del g
        peak, rec = _peak(p)
        assert rec["facts"]["totals"]["triangles"] == tris == n
        peaks[n] = peak
    # data is read in fixed-size chunks from a memory map: the Python-heap peak stays small and flat
    assert peaks[4_000_000] < 48 * 2**20, peaks
    assert peaks[4_000_000] < peaks[1_000_000] + 4 * 2**20, peaks
