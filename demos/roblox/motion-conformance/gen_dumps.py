"""Writes synthetic TweenTrace dumps (schema tig.tweentrace-dump/v0) for the motion-conformance demo.

The format follows luau/tweentrace/README.md ("Recorder API"): `F` rows every frame
`["F", frame, t, dt, cb]`, change-only `C` rows `["C", frame, t, track, prop, value]` (track and
prop are 1-based ids into `tracks[]` and its `props`), `M` rows `["M", frame, t, label]` for the
marker `motion:<name>` that Motion:play writes. UDim2 values are `[xScale, xOffset, yScale, yOffset]`.

This generator is independent of the toolkit: its own token reader and its own easing formulas.
One dump per variant, each a single run in which three objects play their motion one after another:
  correct        every step as the spec says;
  late-60ms      every step starts 60 ms after the spec's time (the marker stays on time);
  wrong-easing   every step uses Linear instead of the spec's easing style.
The dumps are synthetic (meta.synthetic = true): no engine, no Studio, no device.
Usage: python gen_dumps.py SPEC --out DIR
"""
from __future__ import annotations

import argparse
import sys
import json
import math
from pathlib import Path

FPS = 60.0
T_FIRST = 10.0           # recorder clock at the first frame (os.clock-like, not zero)
PLAYS = [                # (motion, tracked object, its properties, time after T_FIRST)
    ("button.press", "PlayButtonScale", ["Scale"], 0.20),
    ("panel.open", "ShopPanel", ["Size", "BackgroundTransparency"], 0.80),
    ("toast.in", "CoinToast", ["Position", "BackgroundTransparency"], 1.50),
]
INITIAL = {"Scale": [1.0], "Size": [0.0, 0, 0.0, 0], "Position": [0.5, 0, 1.15, 0], "BackgroundTransparency": [1.0]}
KINDS = {"Scale": "number", "Size": "udim2", "Position": "udim2", "BackgroundTransparency": "number"}
VARIANTS = {"correct": {}, "late-60ms": {"late": 0.060}, "wrong-easing": {"ease": ("Linear", "In")}}
END_T = 2.2


# ------------------------------------------------------------------ easing (own formulas)

def _in(style: str, x: float) -> float:
    if style == "Linear":
        return x
    if style == "Quad":
        return x * x
    if style == "Back":
        s = 1.70158
        return x * x * ((s + 1) * x - s)
    raise ValueError(f"easing style not needed by this demo: {style}")


def ease(alpha: float, style: str, direction: str) -> float:
    x = min(max(alpha, 0.0), 1.0)
    if direction == "In":
        return _in(style, x)
    if direction == "Out":
        return 1.0 - _in(style, 1.0 - x)
    return _in(style, 2 * x) / 2 if x < 0.5 else 1.0 - _in(style, 2 - 2 * x) / 2


# ------------------------------------------------------------------ spec reading

def _deref(tokens: dict, v):
    for _ in range(100):
        if not isinstance(v, str):
            return v
        v = tokens[v]
    raise ValueError("token chain too long")


def _value(tokens: dict, v) -> list[float]:
    v = _deref(tokens, v)
    if isinstance(v, dict):
        (comps,) = v.values()
        return [float(c) for c in comps]
    return [float(v)]


def steps_of(spec: dict, motion: str) -> list[dict]:
    """Resolved steps: property, from (or None), to, delay, duration, style, direction."""
    tokens = spec["tokens"]
    out = []
    for s in spec["motions"][motion]["steps"]:
        e = _deref(tokens, s["ease"])
        out.append({"property": s["property"], "from": _value(tokens, s["from"]) if "from" in s else None,
                    "to": _value(tokens, s["to"]), "delay": float(_deref(tokens, s.get("delay", 0))),
                    "duration": float(_deref(tokens, s["duration"])), "style": e["style"],
                    "direction": e["direction"]})
    return out


def value_at(spec: dict, motion: str, prop: str, dt: float, start: list[float], late: float = 0.0,
             ease_override: tuple[str, str] | None = None) -> list[float]:
    """The property's value `dt` seconds after the marker, as the spec (plus a fault) says."""
    v = list(start)
    for s in sorted((s for s in steps_of(spec, motion) if s["property"] == prop), key=lambda s: s["delay"]):
        a = list(s["from"]) if s["from"] is not None else list(v)
        t0 = s["delay"] + late
        if dt < t0:
            break
        style, direction = ease_override or (s["style"], s["direction"])
        w = ease((dt - t0) / s["duration"], style, direction)
        v = [x + (y - x) * w for x, y in zip(a, s["to"])]
    return v


def _encode(kind: str, v: list[float]):
    if kind == "number":
        return v[0]
    if kind == "udim2":  # offsets are whole pixels (Lune and, INFERRED, the engine store integers)
        return [v[0], int(round(v[1])), v[2], int(round(v[3]))]
    return v


def make_dump(spec: dict, variant: str) -> dict:
    fault = VARIANTS[variant]
    late, ov = fault.get("late", 0.0), fault.get("ease")
    tracks, track_of = [], {}
    for i, (motion, obj, props, _) in enumerate(PLAYS, 1):
        tracks.append({"id": i, "name": obj, "props": props, "kinds": [KINDS[p] for p in props]})
        track_of[motion] = i
    rows: list[list] = []
    last: dict[tuple[int, int], object] = {}
    frame, t = 0, T_FIRST
    pending = [(T_FIRST + at, motion) for motion, _, _, at in PLAYS]
    played: dict[str, float] = {}
    while t <= T_FIRST + END_T + 1e-9:
        while pending and pending[0][0] <= t:
            tp, motion = pending.pop(0)
            rows.append(["M", frame, tp, "motion:" + motion])
            played[motion] = tp
        frame += 1
        rows.append(["F", frame, t, 1.0 / FPS, 0.00004])
        for motion, obj, props, _ in PLAYS:
            tid = track_of[motion]
            for pi, prop in enumerate(props, 1):
                if motion in played:
                    v = value_at(spec, motion, prop, t - played[motion], INITIAL[prop], late, ov)
                else:
                    v = INITIAL[prop]
                enc = _encode(KINDS[prop], v)
                if last.get((tid, pi)) != enc:
                    rows.append(["C", frame, t, tid, pi, enc])
                    last[(tid, pi)] = enc
        t = T_FIRST + frame / FPS
    return {
        "schema": "tig.tweentrace-dump/v0", "tool": "demo-gen-dumps", "tool_version": "0.0.0",
        "run": "demo-" + variant,
        "meta": {"device_class": "desktop-studio", "scenario": "motion-demo." + variant, "group": "motion",
                 "synthetic": True, "variant": variant,
                 "note": "generated offline by demos/roblox/motion-conformance/gen_dumps.py; not recorded in Studio"},
        "clock": "os.clock", "step_event": "synthetic", "started_t": T_FIRST, "stopped_t": t,
        "overflow": False, "overflow_t": None, "overflow_frame": None, "marks_rejected": 0,
        "tracks": tracks, "rows": rows, "stats": {"rows": len(rows), "max_rows": None},
    }


def _network_arg(ns):
    """Network audit (docs/security/network-audit.md): a `\\\\host\\share`, `//host/share`, `\\\\?\\UNC` path or
    a mapped network drive is refused before any filesystem call; on Windows touching it makes the OS
    contact the host (SMB, then WebDAV) and can send the user's credentials hash. Pure string work."""
    if sys.platform != "win32":
        return None
    import ctypes
    for k, v in sorted(vars(ns).items()):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            s = x.replace("/", "\\") if isinstance(x, str) else ""
            if s.startswith("\\\\") or s.upper().startswith("\\??\\") or (
                    len(s) >= 2 and s[1] == ":" and s[0].isalpha()
                    and ctypes.windll.kernel32.GetDriveTypeW(s[0] + ":\\") == 4):  # DRIVE_REMOTE
                return k, x
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("spec")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    truth = {"fps": FPS, "plays": [{"motion": m, "object": o, "props": p} for m, o, p, _ in PLAYS], "variants": {}}
    for name, fault in VARIANTS.items():
        d = make_dump(spec, name)
        (out / f"{name}.json").write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
        truth["variants"][name] = {"late_s": fault.get("late", 0.0), "ease_override": fault.get("ease"),
                                   "rows": len(d["rows"])}
        print(f"wrote {name}.json ({len(d['rows'])} rows)")
    (out / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
