# Dependency inventory (0.1.0-beta)

Source: [`DEPENDENCIES.md`](../../DEPENDENCIES.md) (the dependency audit), each package's
`pyproject.toml`, and the licence fields of the packages installed by the real install test
(2026-12-16, read from their installed metadata). **Nothing is vendored or bundled**: no third-party
code is copied into this repository, and no binary ships with it.

## Python runtime and build

| Dependency | Version tested | Required by | Kind | Licence |
|---|---|---|---|---|
| Python | 3.12.16 (`>= 3.10` declared) | every Python package | runtime | PSF License (Python Software Foundation License Version 2) |
| numpy | 2.5.5 | media-core, asset-readiness, tweentrace analyzer (and so motion-specs `conform`, video-mcp's media child) | required runtime | BSD-3-Clause; its metadata also lists bundled-component licences: 0BSD, MIT, Zlib, CC0-1.0 |
| setuptools | `>= 78.1.1` (floor raised for the path-traversal fix CVE-2025-47273) | every `pyproject.toml` (build backend) | build only, fetched by pip/uv | MIT |
| scipy | not installed | media-core audio (optional accelerator; results must match without it) | optional | BSD-3-Clause |

Standard-library only: evidence, agent-kb, video-mcp (its media child needs numpy), motion-specs
`validate`/`compile`/`diff`, camera-lease parser, `tig.py`, `tools/`, skills scripts.

## Test-only (Python)

| Dependency | Version tested | Licence (installed metadata) |
|---|---|---|
| pytest | 9.2.0 | MIT |
| iniconfig (pytest dependency) | 2.3.1 | MIT |
| pluggy (pytest dependency) | 1.7.0 | MIT |
| packaging (pytest dependency) | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pygments (pytest dependency) | 2.21.0 | BSD-2-Clause |
| colorama (pytest dependency, Windows) | 0.4.6 | BSD License (classifier) |

## External programs (found at run time, never bundled)

| Program | Version tested | Used by | Licence | Notes |
|---|---|---|---|---|
| ffmpeg / ffprobe | 9.0.2 "essentials" Windows build | media-core, video-mcp, media demos, media tests | LGPL-2.1+ or GPL-2+/GPL-3 depending on how the build was configured | **Not bundled.** The tested build is a GPL build installed by the owner; CI installs the OS distribution package. Users choose and obtain their own build |
| Lune | 0.10.5 | Roblox Inspector (run time), Luau tests, place builders, skills | MPL-2.0 | **Not bundled.** Installed with rokit or aftman |
| git | any recent | evidence build identity (optional), development | GPL-2.0 | Run as a subprocess when present |
| bash | Git Bash on Windows | skills command sequences and dry runs | GPL-3.0 | Not bundled |
| Roblox Studio | 0.751 | attended Studio kits only | proprietary (Roblox Corporation terms) | Not bundled; the toolkit never modifies existing games |
| uv (optional installer) | 0.13.7 | the real install test | Apache-2.0 OR MIT | Optional; pip works too |

## CI (authored, never run)

`.github/workflows/ci.yml` uses `actions/checkout@v4` and `actions/setup-python@v5`, **pinned by
tag only** (not by commit SHA), and installs ffmpeg with `apt-get`, `brew` or `choco`, and
`numpy pytest` with pip. Pinning actions by commit SHA is a release-checklist item.

## Not used

No jsonschema, OpenCV, Pillow, psutil, MCP SDK, YAML library or HTTP library. `tools/scan_staged.py`
flags any import outside the standard library and this list.

Licence: MIT ([LICENSE](../../LICENSE)); third-party notices in [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md).
