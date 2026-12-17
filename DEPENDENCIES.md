# Dependency audit (Phase 0/1)

Required runtime dependencies are kept to the minimum. Nothing is vendored or bundled.

| Dependency | Used by | Required? | Licence | Why | Notes |
|---|---|---|---|---|---|
| Python ≥ 3.10 | all Python packages | required | PSF | runtime | Tested locally on 3.12.16 (Windows) |
| numpy | media-core, asset-readiness, tweentrace analyzer | required | BSD-3-Clause | array maths, PNG and PCM buffers | Tested with 2.5.5 |
| pytest | tests only | dev | MIT | test runner | Tested with 9.2.0 |
| scipy | media-core audio | **optional accelerator** (not installed in the dev env) | BSD-3-Clause | faster IIR filtering | Results must match without it |
| ffmpeg / ffprobe | media-core | external binary, found at run time | LGPL/GPL depending on the build | decoding, PTS | **Never bundled.** Local tests used a GPL "essentials" build installed by the owner; CI installs the distribution package |
| Lune | tweentrace, camera-lease (tests, place builders), roblox-inspector (the tool itself), motion-specs Luau adapters and tests, skills (commands call `"${TIG_LUNE:-lune}"`) | external binary (dev and inspector run time) | MPL-2.0 | offline Luau tests, place-file reading and writing | Local tests used an existing Lune 0.10.5 binary on this PC; others install it via rokit or aftman |
| setuptools ≥ 78.1.1 | every `pyproject.toml` (build backend) | build only | MIT | building and installing the packages | Floor raised from 61/69 to 78.1.1 (the release with the path-traversal fix for CVE-2025-47273) |
| git | evidence (build identity) | optional at run time | GPL-2.0 (external tool) | commit and tree capture | Invoked as a subprocess, if present |
| bash | skills (command sequences, dry runs) | external, needed for skills only | GPL-3.0 (external tool) | the skills' bash code blocks | Git Bash on Windows tested; `TIG_BASH` names it if not on `PATH` |
| Roblox Studio | the attended Studio kits (TweenTrace, CameraLease, Motion Specs, asset import experiments) | external application, attended runs only | proprietary | running the kits in the engine | Never bundled; tested 0.751 desktop |

The standard library covers JSON, hashing, zlib/PNG, subprocess and argparse. No jsonschema, OpenCV, Pillow, psutil or scipy is required.

`tools/scan_staged.py` flags any import outside the stdlib + this list.

Licence details per package (including test-only dependencies) and CI action pinning: `docs/release/DEPENDENCIES_INVENTORY.md`.
