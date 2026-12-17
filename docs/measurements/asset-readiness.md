# Measurements: asset readiness (`tig-asset`), v0

**Status: VERIFIED (measured by us), 2026-12-16.** Windows 11 x64 (10.0.26300), AMD64, Python
3.12.16, numpy 2.5.5, warm file cache, local SSD. Command, from `python/asset-readiness`:

```
python tests/perf/measure_check.py --repeat 5               # accessor min/max present
python tests/perf/measure_check.py --repeat 5 --no-minmax   # bounds computed from the vertex data
```

The script generates a single-mesh GLB of exactly 2,000,000 triangles (1,002,001 vertices, uint32
indices, POSITION + TEXCOORD_0) in a temporary folder, then measures in fresh processes:
`inspect_file` + rule evaluation in-process (5 runs), the whole CLI process
`python -m asset_readiness check FILE --json` (5 runs, includes start-up, SHA-256 of the file and
JSON output), the peak working set (Windows `GetProcessMemoryInfo`), and the Python-heap peak with
`tracemalloc` (numpy allocations included).

| Case | File | Inspect + evaluate (in-process) | Whole CLI process | Peak working set | Idle interpreter + imports | tracemalloc peak |
|---|---|---|---|---|---|---|
| min/max present | 44.0 MB | 0.068-0.077 s | 0.45-0.49 s | 62.2-62.6 MB | 38.4 MB | 4.2 MB |
| no min/max (bounds read from data) | 44.0 MB | 0.118-0.130 s | 0.50-0.53 s | 82.3-82.9 MB | 38.5 MB | 12.6 MB |

Every run reported 2,000,000 triangles and exit 3 (`RBX-TRI-PER-MESH` fails, as it should for a
mesh over 20,000 triangles).

Notes:
- The working set includes the pages of the memory-mapped file that were touched (the 6 million
  indices are always scanned to check the index range), so it is not all heap.
- Data is read in chunks of 2^18 elements; `tests/test_perf.py` (marked `slow`) checks that the
  Python-heap peak for 4,000,000 triangles is under 48 MiB and within 4 MiB of the peak for
  1,000,000 triangles (both above the chunk size), i.e. it does not grow with the mesh.
- The "peak private bytes" counter read about 830 MB in every process, including the idle one
  (numpy start-up commits it); it is not caused by the check and is not reported above.
- Not measured: cold cache, network drives, macOS/Linux, OBJ of similar size (streamed line by
  line; expected to be much slower per triangle than GLB because it is parsed in Python: TARGET,
  not measured).
