# Third-party notices, attribution and trademarks

The MIT licence in [LICENSE](LICENSE) covers the material written for this repository. It does not
cover the third-party works named below, which keep their own terms.

## Bundled third-party code

None. No third-party source code, binaries, fonts or media are included. Runtime dependencies
(numpy, setuptools at build time; pytest for tests) are installed by the user from their own
distributions; ffmpeg/ffprobe and Lune are external programs the user installs. Their licences are
listed in [docs/release/DEPENDENCIES_INVENTORY.md](docs/release/DEPENDENCIES_INVENTORY.md).

## Formulas and published data used

- **Easing equations.** The easing curves in
  `luau/tweentrace/analyzer/tweentrace_analyzer/easing.py` and
  `python/motion-specs/src/motion_specs/easing.py` implement the widely published easing equations
  originated by Robert Penner (the same forms appear in many public references). They were written
  from the published formulas, not copied from another code base. Attribution, as requested by the
  original distribution:

  > Copyright © 2001 Robert Penner. All rights reserved.
  > Released under the BSD License (Redistribution and use in source and binary forms, with or
  > without modification, are permitted provided that the copyright notice, this list of conditions
  > and the following disclaimer are retained; the name of the author may not be used to endorse or
  > promote derived products without permission). THIS SOFTWARE IS PROVIDED "AS IS" AND ANY EXPRESS
  > OR IMPLIED WARRANTIES ARE DISCLAIMED.

- **Loudness.** `python/media-core/src/media_core/audio/` implements the measurement described in
  Recommendation ITU-R BS.1770-4 (and EBU R 128 gating); the 48 kHz filter coefficients are taken from
  the table published in that Recommendation. No ITU text is reproduced.
- **Roblox limits.** Asset Readiness rules restate limits published in Roblox's creator
  documentation (each rule names its source page); the documentation itself is not reproduced.

## AI-generated code

Most of this repository was written by AI coding agents (Claude Code, by Anthropic) working from
written specifications, with human direction and review; see [docs/CLEAN_ROOM.md](docs/CLEAN_ROOM.md)
and [PROVENANCE.md](PROVENANCE.md). It is not represented as human-written. Copyright protection for
purely machine-generated material may be limited in some jurisdictions; the MIT licence grants
whatever rights the copyright holder has.

## Trademarks and affiliation

Roblox, Roblox Studio and Luau are trademarks of Roblox Corporation. Claude and Claude Code are
trademarks of Anthropic. Codex is a trademark of OpenAI. FFmpeg is a trademark of Fabrice Bellard.
Names are used only to describe compatibility. This project is independent: it is **not affiliated
with, endorsed by, or supported by** Roblox Corporation, Anthropic, OpenAI or any other company, and
no third party is responsible for the quality of these tools.
