# Inspect a place before merge

**Command:** `python demos/roblox/inspection/run.py` (needs `TIG_LUNE`). Report: `out/index.html`.

## What you see

- A **top-down bounds map**: left, the map area with the base park's parts, the new 30,000-part
  `BlockCastle` (hatched) and the new poster; an arrow points to a part far outside the map.
  Right, the whole world of the head file, where the stray `LostBalloon` stretches the bounds.
- The `place_diff.py` **verdict and flags**, a **counts table** (base, head, change) and an
  **asset id table** (in base / new and on the allow list / new and unexpected).

## How it is made

`make_places.luau` writes two original places with Lune: a small "Picnic Park" (grass, trees,
benches, a pond, a sign decal, a bird chirp sound effect) and the same park after a merge, plus
`manifest.json` with the ground truth. The demo runs the Roblox Inspector `stats`, `assets` and
`bounds` on both files, then the inspect-place-before-merge skill's `place_diff.py` with an allow
list naming the one intended new id. Asset ids are made up and never downloaded.

## What it proves, and what not

- Proves: on these generated files, the inspector counts every part, finds every asset id and the
  far part's bounds, and `place_diff.py` flags exactly the planted changes (`COUNT_GROWTH`,
  `NEW_HEAVY_FLAG`, `UNEXPECTED_ASSET`, `BOUNDS_GROWTH`, verdict `FLAGGED`, exit 7) while the
  allowed id is not flagged. The checks compare against the generator's manifest.
- Does not prove: anything about how the place plays, loads or performs in Roblox (these are
  offline file reads, not engine measurements); mesh triangle counts (not measured by the
  inspector); what an asset id contains or who owns it. The growth limits are studio starting
  points (TARGET), not Roblox limits.
