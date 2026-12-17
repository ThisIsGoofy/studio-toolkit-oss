# Engineering and documentation standards (v0)

## Packages
- Each package lives in its own folder with its own `pyproject.toml`, tests and README:
  - `python/media-core`;
  - `python/evidence`;
  - `luau/tweentrace`.
- Packages do not import each other's private modules. Cross-package use goes only through a documented public API.
- **Dependencies:** standard library + numpy for the Python cores. Anything else needs a `DEPENDENCIES.md` entry, with the reason, licence and an "optional or required" note, *before* it is imported. `tools/scan_staged.py` flags new imports.
- **External binaries** (ffmpeg, ffprobe, Lune) are located at run time and never bundled.

## Code
- Python ≥ 3.10, type hints on public functions, no global state, no network access.
- Every CLI follows `docs/contracts/CONTRACTS.md`: exit codes, JSON envelope, UTF-8 output, `--help` without dependencies.
- **Never hard-code expected test outputs inside an implementation.**
- **Never weaken a test to make it pass.** If a requirement is wrong, change the spec in a reviewed commit, with the reason.
- Bounded memory for media; caps produce `RESOURCE_LIMIT`, never silent truncation.

## Tests
- Fixtures are generated synthetically by code in the test tree, together with their ground truth.
- Generated media is never committed: generated files go under ignored folders, and the generators are the source of truth.
- Each spec acceptance criterion maps to at least one named test. The spec lists the test names.
- Adversarial tests cover:
  - malformed input;
  - missing dependencies;
  - silent failure;
  - empty results;
  - long inputs;
  - memory;
  - timestamp discontinuities;
  - channel layouts;
  - tampering;
  - unsafe paths.
- Slow tests are marked `@pytest.mark.slow`. Tests needing ffmpeg are marked `@pytest.mark.needs_ffmpeg`.

## Documentation
- Each package README covers what it measures, install, CLI usage, its JSON outputs (pointing to the schema), its limits and accuracy (measured, with the evidence path), and what it does **not** do.
- Claims of accuracy or performance cite a measurement (`docs/measurements/…`) with the date, platform and command. Anything unmeasured is written as a target, not a result.
- Labels: **VERIFIED** (we ran it), **REPORTED**, **INFERRED**, **TARGET**.

## Provenance and independent implementation
- Every source file has a row in `PROVENANCE.md`: origin, author type, source spec, reviewer.
- Implementers work from `specs/` and public documentation only. Restricted material never enters the repository and is not given to implementers. This is procedural isolation, not a clean room: see `docs/CLEAN_ROOM.md` for who wrote what and the limits.

## Git
- Work happens on `dev/*` and `stream/*` branches. `main` is untouched until the owner approves.
- No pushes. Repository-local identity only.
- Before every commit, run `python tools/scan_staged.py` (with the private denylist) and `python tools/check_provenance.py`.
