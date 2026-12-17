"""Demo: reference vs candidate UI animation, timed with media-core motion-events.

One command regenerates everything under out/:
    python demos/media/reference-animation/run.py [--update-preview]

The two clips are drawn frame by frame with numpy (so the true position of the card in
every frame is known exactly) and encoded losslessly (FFV1) by ffmpeg. media-core is used
only through its CLI. Exit 0 when every ground-truth check passes, 1 when one fails.
"""
from __future__ import annotations

import argparse
import math
import shutil
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from demos.common.env import Checks, fresh_dir, run_cli, run_ffmpeg, write_json  # noqa: E402
from demos.common.html import checks_section, esc, json_details, runs_section, table, write_page  # noqa: E402
from demos.common.svg import Svg, nice_ticks  # noqa: E402

W, H, FPS, DUR = 640, 360, 50, 2.0
CARD_W, CARD_H, CARD_Y, X0, TRAVEL = 120, 80, 140, 60, 400
# Detector settings: a 1-pixel step of the card edge must count as change, and the clip is
# lossless, so static frames score exactly 0.
THRESHOLD, GRID, GAP = 2.0, 16, 0.25
REGION = (0.0, CARD_Y / H, 1.0, (CARD_Y + CARD_H) / H)
TOL_S = 0.001  # times are PTS-exact; 1 ms covers float printing only


def ease_out_cubic(p: float) -> float:
    return 1 - (1 - p) ** 3


def ease_out_back(p: float) -> float:
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (p - 1) ** 3 + c1 * (p - 1) ** 2


CLIPS = {
    "reference": {"start": 0.50, "duration": 0.60, "easing": "ease-out cubic", "fn": ease_out_cubic,
                  "color": "#2563eb"},
    "candidate": {"start": 0.54, "duration": 0.60, "easing": "ease-out back (overshoot)", "fn": ease_out_back,
                  "color": "#d9480f"},
}
PLANTED_DELAY = CLIPS["candidate"]["start"] - CLIPS["reference"]["start"]  # 40 ms


def positions(spec: dict) -> list[int]:
    out = []
    for n in range(int(round(DUR * FPS))):
        t = n / FPS
        p = min(max((t - spec["start"]) / spec["duration"], 0.0), 1.0)
        out.append(X0 + int(math.floor(TRAVEL * spec["fn"](p) + 0.5)))
    return out


def card_sprite() -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[0:CARD_H, 0:CARD_W]
    r = 16
    cx = np.clip(xx, r, CARD_W - 1 - r)
    cy = np.clip(yy, r, CARD_H - 1 - r)
    mask = (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r
    img = np.zeros((CARD_H, CARD_W, 3), np.uint8)
    img[:] = (255, 204, 51)  # warm yellow card
    img[28:52, 18:102] = (255, 255, 255)  # a white "button" bar
    img[34:46, 24:40] = (46, 160, 67)  # a green check-mark block
    return img, mask


def background() -> np.ndarray:
    g = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    bg = np.zeros((H, W, 3), np.float32)
    bg[..., 0] = 24 + 10 * g
    bg[..., 1] = 36 + 18 * g
    bg[..., 2] = 64 + 30 * g
    bg[300:304, 40:600] = (90, 110, 150)  # a static "floor" line
    return bg.astype(np.uint8)


def render(name: str, xs: list[int], out: Path) -> Path:
    sprite, mask = card_sprite()
    bg = background()
    frames = bytearray()
    for x in xs:
        f = bg.copy()
        region = f[CARD_Y:CARD_Y + CARD_H, x:x + CARD_W]
        region[mask] = sprite[mask]
        frames += f.tobytes()
    path = out / f"{name}.mkv"
    run_ffmpeg(["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-framerate", str(FPS), "-i", "-",
                "-c:v", "ffv1", "-pix_fmt", "yuv444p", str(path)], stdin_bytes=bytes(frames))
    return path


def truth_events(xs: list[int]) -> list[dict]:
    """First/last frame whose drawn position differs from the previous frame, merged with GAP."""
    changed = [n / FPS for n in range(1, len(xs)) if xs[n] != xs[n - 1]]
    events: list[dict] = []
    for t in changed:
        if events and t - events[-1]["end"] < GAP:
            events[-1]["end"] = t
        else:
            events.append({"start": t, "end": t})
    return events


def chart(data: dict, ref_ev: list, cand_ev: list) -> str:
    t_lo, t_hi = 0.35, 1.35
    pad_l, pad_r, top, plot_h = 70, 30, 30, 260
    bars_top = top + plot_h + 40
    sv = Svg(1000, bars_top + 150, "Card position over time and measured motion intervals")
    pw = sv.w - pad_l - pad_r
    tx = lambda t: pad_l + (t - t_lo) / (t_hi - t_lo) * pw  # noqa: E731
    ymin, ymax = X0 - 10, X0 + TRAVEL * 1.12
    py = lambda v: top + plot_h - (v - ymin) / (ymax - ymin) * plot_h  # noqa: E731
    for t in nice_ticks(t_lo, t_hi, 10):
        sv.line(tx(t), top, tx(t), bars_top + 110, "#eef1f6")
        sv.text(tx(t), bars_top + 128, f"{t:.1f} s", 11, "#5b6475", "middle")
    for v in nice_ticks(ymin, ymax, 5):
        sv.line(pad_l, py(v), pad_l + pw, py(v), "#eef1f6")
        sv.text(pad_l - 6, py(v) + 4, f"{v:.0f}", 11, "#5b6475", "end")
    sv.text(14, top + plot_h / 2, "x (px)", 11, "#5b6475")
    sv.text(pad_l, top - 10, "Card x position per frame (drawn = ground truth; one dot per 20 ms frame)", 13,
            weight="600")
    for name in ("reference", "candidate"):
        xs = data[name]["xs"]
        color = CLIPS[name]["color"]
        pts = [(tx(n / FPS), py(x)) for n, x in enumerate(xs) if t_lo <= n / FPS <= t_hi]
        sv.polyline(pts, color, 2)
        for (x, y), n in zip(pts, [n for n in range(len(xs)) if t_lo <= n / FPS <= t_hi]):
            sv.circle(x, y, 2.2, color, title=f"{name} t={n / FPS:.2f}s x={xs[n]}")
        st = CLIPS[name]["start"]
        sv.line(tx(st), top, tx(st), top + plot_h, color, 1, "4 3")
    sv.text(pad_l, bars_top - 12, "Measured by media-core motion-events (bars) vs ground truth (black ticks)", 13,
            weight="600")
    for row, (name, evs) in enumerate((("reference", ref_ev), ("candidate", cand_ev))):
        y = bars_top + row * 42
        color = CLIPS[name]["color"]
        sv.text(pad_l - 6, y + 20, name, 12, color, "end", "600")
        for e in evs:
            sv.rect(tx(e["start"]), y + 6, tx(e["end"]) - tx(e["start"]), 22, color, opacity=0.8, rx=3,
                    title=f"{name}: {e['start']:.4f}-{e['end']:.4f} s")
        for e in data[name]["truth"]:
            for t in (e["start"], e["end"]):
                sv.line(tx(t), y + 2, tx(t), y + 32, "#000", 2)
    if ref_ev and cand_ev:
        a, b = ref_ev[0]["start"], cand_ev[0]["start"]
        y = bars_top + 92
        sv.line(tx(a), y, tx(b), y, "#7c3aed", 2)
        sv.line(tx(a), y - 6, tx(a), y + 6, "#7c3aed", 2)
        sv.line(tx(b), y - 6, tx(b), y + 6, "#7c3aed", 2)
        sv.text(tx(b) + 8, y + 4, f"start difference {1000 * (b - a):.1f} ms (measured)", 12, "#7c3aed", "start",
                "600")
    return sv.render()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="copy out/preview.png to preview.png")
    args = ap.parse_args()
    t_start = time.perf_counter()
    out = fresh_dir(HERE / "out")
    region = ",".join(f"{v:.6f}" for v in REGION)
    data: dict = {}
    runs = []
    for name, spec in CLIPS.items():
        xs = positions(spec)
        clip = render(name, xs, out)
        r = run_cli("media_core", ["motion-events", "--json", "--region", region, "--threshold", str(THRESHOLD),
                                   "--grid", str(GRID), "--gap", str(GAP), clip.name], cwd=out)
        runs.append((f"{name}: motion-events", r))
        if r.exit_code != 0 or not isinstance(r.data, dict):
            sys.stderr.write(r.stderr + r.stdout)
            return 2
        write_json(out / f"{name}.motion-events.json", r.data)
        s = run_cli("media_core", ["sheet", "--json", "--out", f"sheet-{name}", "--start", "0.46",
                                   "--end", "1.24", "--every", "0.02", "--cols", "8", "--rows", "5",
                                   "--width", "144", clip.name], cwd=out)
        runs.append((f"{name}: contact sheet", s))
        if s.exit_code != 0:
            sys.stderr.write(s.stderr + s.stdout)
            return 2
        data[name] = {"xs": xs, "truth": truth_events(xs), "result": r.data, "sheet": s.data}

    ref_ev = data["reference"]["result"]["result"]["events"]
    cand_ev = data["candidate"]["result"]["result"]["events"]
    checks = Checks()
    for name, evs in (("reference", ref_ev), ("candidate", cand_ev)):
        truth = data[name]["truth"]
        checks.equal(f"{name}: number of motion events", len(evs), len(truth))
        for i, (e, g) in enumerate(zip(evs, truth)):
            checks.near(f"{name}: event {i + 1} start (first changed frame)", e["start"], g["start"], TOL_S, "s")
            checks.near(f"{name}: event {i + 1} end (last changed frame)", e["end"], g["end"], TOL_S, "s")
    if ref_ev and cand_ev:
        checks.near("start difference candidate - reference", cand_ev[0]["start"] - ref_ev[0]["start"],
                    PLANTED_DELAY, TOL_S, "s")
        tr, tc = data["reference"]["truth"][0], data["candidate"]["truth"][0]
        checks.near("visible-motion length difference", (cand_ev[0]["end"] - cand_ev[0]["start"])
                    - (ref_ev[0]["end"] - ref_ev[0]["start"]),
                    (tc["end"] - tc["start"]) - (tr["end"] - tr["start"]), 2 * TOL_S, "s")

    # Side-by-side preview: the two first contact sheets next to each other.
    sheets = {}
    for name in CLIPS:
        sh = data[name]["sheet"]["result"]["sheets"][0]
        src = out / f"sheet-{name}" / Path(sh["file"]).name
        sheets[name] = src
    run_ffmpeg(["-i", str(sheets["reference"]), "-i", str(sheets["candidate"]), "-filter_complex",
                "[0]pad=iw+12:ih+12:6:6:0x2563eb[a];[1]pad=iw+12:ih+12:6:6:0xd9480f[b];"
                "[a][b]hstack=inputs=2,scale=trunc(iw*0.6/2)*2:-2", "-frames:v", "1", str(out / "preview.png")])
    svg = chart(data, ref_ev, cand_ev)
    (out / "timing-chart.svg").write_text(svg, encoding="utf-8")

    rows = []
    for name in CLIPS:
        spec, evs, truth = CLIPS[name], data[name]["result"]["result"]["events"], data[name]["truth"]
        e = evs[0] if evs else {}
        g = truth[0] if truth else {}
        rows.append([name, spec["easing"], f"{spec['start']:.3f}", f"{spec['duration']:.3f}",
                     f"{e.get('start', float('nan')):.4f}", f"{g.get('start', float('nan')):.4f}",
                     f"{e.get('end', float('nan')):.4f}", f"{g.get('end', float('nan')):.4f}",
                     f"{1000 * (e.get('end', 0) - e.get('start', 0)):.1f}"])
    d_ms = 1000 * (cand_ev[0]["start"] - ref_ev[0]["start"]) if ref_ev and cand_ev else float("nan")
    elapsed = time.perf_counter() - t_start
    body = f"""
<div class="card"><b>What you are looking at.</b> Two short clips of the same UI card sliding in.
The <span style="color:{CLIPS['reference']['color']}">reference</span> starts at
{CLIPS['reference']['start']:.2f} s with an ease-out curve. The
<span style="color:{CLIPS['candidate']['color']}">candidate</span> was made with a planted
{1000 * PLANTED_DELAY:.0f} ms late start and an overshooting ease-out-back curve. media-core's
<code>motion-events</code> measured both clips without being told any of this.
Measured start difference: <b>{d_ms:.1f} ms</b>.</div>
{checks_section(checks)}
<h2>Timing chart</h2>{svg}
<p class="muted">Top: the card's x position in every frame, as drawn by the generator (ground truth).
Dashed lines: the scheduled start of each animation. Bottom: the motion intervals media-core reported (bars)
and the first/last frames in which the drawn position really changed (black ticks).
An ease-out tail moves less than a pixel per frame near the end, so "visible motion" ends before
the scheduled end time; the ground truth here is the last frame whose pixels changed.</p>
<h2>Contact sheets, side by side</h2>
<p class="muted">Every 20 ms (every frame) from 0.46 s to 1.24 s. Timestamps are drawn by media-core <code>sheet</code>.</p>
<div class="grid2"><div><h3>Reference</h3><img src="sheet-reference/{esc(sheets['reference'].name)}" alt="reference contact sheet"></div>
<div><h3>Candidate</h3><img src="sheet-candidate/{esc(sheets['candidate'].name)}" alt="candidate contact sheet"></div></div>
<h2>Measured intervals</h2>
{table(["clip", "easing (designed)", "scheduled start s", "duration s", "measured start s", "true first change s",
        "measured end s", "true last change s", "visible motion ms"], rows, num_cols={2, 3, 4, 5, 6, 7, 8})}
<h2>What this proves, and what it does not</h2>
<ul><li>It proves motion-events reports the first and last changed frame of a lossless synthetic clip exactly
(PTS times, within {1000 * TOL_S:.0f} ms), so a 40 ms late start is measured as 40 ms.</li>
<li>It does not measure the easing curve itself: motion-events reports intervals, not positions. The curves
above are the generator's own data. It does not show behaviour on compressed, noisy or real game footage,
where the threshold must be raised and a 1-pixel step can be missed.</li>
<li>A late start is only visible as a late first change when the animation moves at least about one pixel
in its first frame; a slow ease-in would be measured later than it was scheduled.</li></ul>
<h2>Commands that ran</h2>{runs_section(runs, out)}
<p class="muted">Whole demo: {elapsed:.1f} s.</p>
{json_details('reference motion-events JSON', data['reference']['result'])}
{json_details('candidate motion-events JSON', data['candidate']['result'])}
"""
    write_page(out / "index.html", "Reference vs candidate UI animation",
               "Demo: media-core motion-events on two synthetic clips, with a planted 40 ms late start.", body)
    write_json(out / "checks.json", {"ok": checks.ok, "checks": checks.rows, "seconds": elapsed})
    if args.update_preview:
        shutil.copyfile(out / "preview.png", HERE / "preview.png")
    print(f"reference-animation: {'PASS' if checks.ok else 'FAIL'} in {elapsed:.1f} s")
    print(checks.report())
    print(f"report: {(out / 'index.html').relative_to(HERE.parents[2]).as_posix()}")
    return 0 if checks.ok else 1


if __name__ == "__main__":
    sys.exit(main())
