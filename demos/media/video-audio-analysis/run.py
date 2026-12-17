"""Demo: a synthetic trailer-like clip analysed with media-core and video-mcp, against its ground truth.

One command regenerates everything under out/:
    python demos/media/video-audio-analysis/run.py [--update-preview]

The clip has a hard cut, a black gap, a frozen picture, corner "flash" lights with a beep sound
effect after each one (planted +60 ms audio delay), and a quiet and a loud section (24 dB apart).
Tools are used only through their public CLIs (media-core) and MCP stdio (video-mcp).
Exit 0 when every ground-truth check passes, 1 when one fails.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))
import clip as C  # noqa: E402
from demos.common.env import Checks, Run, fresh_dir, run_cli, run_ffmpeg, write_json  # noqa: E402
from demos.common.html import checks_section, esc, json_details, runs_section, table, write_page  # noqa: E402
from demos.common.mcp import VideoMcp  # noqa: E402
from demos.common.svg import Svg  # noqa: E402

FRAME = 1 / C.FPS
TOL_FRAME = FRAME + 0.001  # video-mcp snaps detector times to frames: within one frame
TOL_EXACT = 0.001          # PTS-exact media-core motion events
TOL_ONSET = 0.002          # 1 ms analysis blocks + the beeps' 2 ms fade-in
TOL_DB = 0.1
INSET = 4  # px inside the flash light, so its border never sees the scene behind it


def flash_region() -> str:
    x, y, w, h = C.FLASH_BOX
    r = ((x + INSET) / C.W, (y + INSET) / C.H, (x + w - INSET) / C.W, (y + h - INSET) / C.H)
    return ",".join(f"{v:.6f}" for v in r)


def media(runs: list, label: str, args: list[str], out: Path) -> dict:
    r = run_cli("media_core", args, cwd=out)
    runs.append((label, r))
    if r.exit_code != 0 or not isinstance(r.data, dict):
        sys.stderr.write(f"{label} failed (exit {r.exit_code}):\n{r.stderr}{r.stdout}\n")
        raise SystemExit(2)
    write_json(out / f"{label.split(':')[0].replace(' ', '-')}.json", r.data)
    return r.data


def mcp_call(runs: list, m: VideoMcp, tool: str, args: dict, out: Path) -> dict:
    err, data, dt = m.call(tool, args)
    shown = ["video-mcp", "tools/call", tool] + [f"{k}={v}" for k, v in args.items()]
    runs.append((f"{tool} (MCP)", Run(shown, 1 if err else 0, "", "", dt, data)))
    if err:
        sys.stderr.write(f"video-mcp {tool} failed: {data}\n")
        raise SystemExit(2)
    write_json(out / f"mcp-{tool}.json", data)
    return data


def timeline(truth: dict, m: dict) -> str:
    T = C.DUR
    pad_l, pad_r = 150, 20
    sv = Svg(1100, 520, "Timeline: ground truth vs measurement")
    pw = sv.w - pad_l - pad_r
    tx = lambda t: pad_l + t / T * pw  # noqa: E731
    for s in range(0, int(T) + 1):
        sv.line(tx(s), 20, tx(s), 490, "#eef1f6")
        sv.text(tx(s), 508, f"{s} s", 11, "#5b6475", "middle")
    colors = {"content": "#93c5fd", "black": "#111827", "frozen": "#a78bfa"}
    rows = [
        ("Picture (truth)", 30), ("Scene cuts", 75), ("Black", 120), ("Frozen", 165), ("Flash light", 210),
        ("Beeps / onsets", 255), ("A/V offset", 300), ("Loudness", 380),
    ]
    for name, y in rows:
        sv.text(pad_l - 10, y + 18, name, 12, "#1d2330", "end", "600")
    y = 30
    for seg in truth["segments"]:
        sv.rect(tx(seg["start"]), y, tx(seg["end"]) - tx(seg["start"]), 28, colors[seg["kind"]], rx=3,
                title=f"{seg['label']} {seg['start']:.3f}-{seg['end']:.3f} s")
        sv.text((tx(seg["start"]) + tx(seg["end"])) / 2, y + 18, seg["label"], 11,
                "#fff" if seg["kind"] == "black" else "#1d2330", "middle")

    def truth_and_measured(y, truth_items, meas_items, color):
        for a, b in truth_items:
            sv.rect(tx(a), y + 2, max(tx(b) - tx(a), 2), 14, "#cbd5e1", rx=2, title=f"truth {a:.3f}-{b:.3f}")
        for a, b in meas_items:
            sv.rect(tx(a), y + 20, max(tx(b) - tx(a), 2), 14, color, rx=2, title=f"measured {a:.3f}-{b:.3f}")

    # Cuts: truth as grey ticks (top half), measured as coloured ticks (bottom half)
    y = 75
    for t in truth["cuts"]:
        sv.line(tx(t), y + 2, tx(t), y + 16, "#94a3b8", 4)
    for s in m["scenes"]:
        sv.line(tx(s["t"]), y + 20, tx(s["t"]), y + 34, "#2563eb", 4)
        sv.text(tx(s["t"]) + 5, y + 32, f"{s['t']:.3f}", 10, "#2563eb")
    truth_and_measured(120, [(s["start"], s["end"]) for s in truth["black"]],
                       [(s["start"], s["end"]) for s in m["black"]], "#111827")
    truth_and_measured(165, [(s["start"], s["end"]) for s in truth["frozen"]],
                       [(s["start"], s["end"]) for s in m["frozen"]], "#7c3aed")
    truth_and_measured(210, [(f["start"], f["end"]) for f in truth["flashes"]],
                       [(e["start"], e["end"]) for e in m["flashes"]], "#f59e0b")
    y = 255
    for b in truth["beeps"]:
        sv.rect(tx(b["start"]), y + 2, tx(b["start"] + C.BEEP_LEN) - tx(b["start"]), 14, "#cbd5e1", rx=2,
                title=f"truth beep {b['start']:.4f} s ({b['level']})")
    for o in m["onsets"]:
        sv.rect(tx(o["start"]), y + 20, max(tx(o["end"]) - tx(o["start"]), 2), 14, "#16a34a", rx=2,
                title=f"onset {o['onset']:.4f} s, {o['level_db']:.1f} dB")
    y = 300
    sv.line(pad_l, y + 40, pad_l + pw, y + 40, "#e5e7eb")
    for p in m["pairs"]:
        x = tx(p["visual_t"])
        ms = 1000 * p["offset"]
        sv.line(x, y + 40, x, y + 40 - ms / 2, "#dc2626", 6)
        sv.text(x, y + 52, f"{ms:+.1f} ms", 10, "#dc2626", "middle")
    sv.text(tx(5.5), y + 30, f"truth: +{1000 * truth['av_offset']:.0f} ms (audio late)", 11, "#5b6475", "middle")
    y = 380
    lo, hi = -60.0, 0.0
    ly = lambda v: y + 90 - (min(max(v, lo), hi) - lo) / (hi - lo) * 90  # noqa: E731
    for v in (-60, -40, -20, 0):
        sv.line(pad_l, ly(v), pad_l + pw, ly(v), "#f1f5f9")
        sv.text(pad_l - 10, ly(v) + 4, f"{v} LUFS", 9, "#94a3b8", "end")
    for key, (a, b), color in (("quiet", C.QUIET_SECTION, "#60a5fa"), ("loud", C.LOUD_SECTION, "#f97316")):
        v = m["sections"][key]
        sv.rect(tx(a), ly(v), tx(b) - tx(a), y + 90 - ly(v), color, opacity=0.85, rx=2,
                title=f"{key} section integrated {v:.2f} LUFS")
        sv.text((tx(a) + tx(b)) / 2, ly(v) - 4, f"{key}: {v:.1f} LUFS", 11, color, "middle", "600")
    sv.text(pad_l + 4, 490, "grey = ground truth (top half of each row); colour = measurement (bottom half)", 11,
            "#5b6475")
    return sv.render()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--update-preview", action="store_true", help="copy out/preview.png to preview.png")
    args = ap.parse_args()
    t0 = time.perf_counter()
    out = fresh_dir(HERE / "out")
    truth = C.truth()
    write_json(out / "ground-truth.json", truth)
    C.build(out)
    f = "trailer.mkv"
    runs: list = []

    scan = media(runs, "scan", ["scan", "--json", f], out)
    me = media(runs, "flash motion-events", ["motion-events", "--json", "--region", flash_region(), f], out)
    (out / "flash-events.json").write_text((out / "flash-motion-events.json").read_text("utf-8"), "utf-8")
    av = media(runs, "av-offset", ["av-offset", "--json", "--visual-events", "flash-events.json", f], out)
    ons = media(runs, "onsets", ["onsets", "--json", "--all", "--rel-db", "-40", f], out)
    loud = media(runs, "loudness", ["loudness", "--json", f], out)
    tp = media(runs, "true-peak", ["true-peak", "--json", f], out)
    for key, (a, b) in (("quiet", C.QUIET_SECTION), ("loud", C.LOUD_SECTION)):
        run_ffmpeg(["-i", str(out / f), "-vn", "-af",
                    f"atrim=start_sample={int(a * C.SR)}:end_sample={int(b * C.SR)}", "-c:a", "pcm_s16le",
                    str(out / f"section-{key}.wav")])
    sec = {k: media(runs, f"loudness-{k}: section", ["loudness", "--json", f"section-{k}.wav"], out)
           for k in ("quiet", "loud")}
    sheet = media(runs, "sheet", ["sheet", "--json", "--out", "sheet", "--every", "0.5", "--cols", "9",
                                  "--rows", "2", "--width", "160", f], out)
    with VideoMcp(out, out / "mcp-out") as m:
        scenes = mcp_call(runs, m, "scenes", {"path": f}, out)
        black = mcp_call(runs, m, "black_frames", {"path": f}, out)
        frozen = mcp_call(runs, m, "frozen_frames", {"path": f}, out)

    meas = {
        "scenes": scenes["result"]["scenes"],
        "black": black["result"]["segments"],
        "frozen": frozen["result"]["segments"],
        "flashes": me["result"]["events"],
        "onsets": ons["result"]["onsets"],
        "pairs": av["result"]["pairs"],
        "sections": {k: sec[k]["result"]["integrated_lufs"] for k in sec},
    }

    ck = Checks()
    sr = scan["result"]
    ck.equal("scan: decoded frames", sr["frames"], truth["frames"])
    ck.equal("scan: variable frame rate", sr["vfr"], False)
    ck.equal("scan: timestamp discontinuities", sr["discontinuity_count"], 0)
    ck.equal("scenes: number of hard cuts", len(meas["scenes"]), len(truth["cuts"]))
    for s, t in zip(meas["scenes"], truth["cuts"]):
        ck.near(f"scene cut at {t:.3f} s", s["t"], t, TOL_FRAME, "s")
    for kind in ("black", "frozen"):
        ck.equal(f"{kind}: number of segments", len(meas[kind]), len(truth[kind]))
        for s, t in zip(meas[kind], truth[kind]):
            ck.near(f"{kind} segment start", s["start"], t["start"], TOL_FRAME, "s")
            ck.near(f"{kind} segment end (last frame)", s["end"], t["end"], TOL_FRAME, "s")
    ck.equal("flash light: number of motion events", len(meas["flashes"]), len(truth["flashes"]))
    for e, t in zip(meas["flashes"], truth["flashes"]):
        ck.near(f"flash at {t['start']:.3f} s: start", e["start"], t["start"], TOL_EXACT, "s")
    ck.equal("onsets: number of beeps", len(meas["onsets"]), len(truth["beeps"]))
    for o, b in zip(meas["onsets"], truth["beeps"]):
        ck.near(f"beep onset ({b['level']}) at {b['start']:.3f} s", o["onset"], b["start"], TOL_ONSET, "s")
    ck.equal("av-offset: number of pairs", len(meas["pairs"]), len(truth["flashes"]))
    for p in meas["pairs"]:
        ck.near(f"A/V offset at flash {p['visual_t']:.3f} s", p["offset"], truth["av_offset"], TOL_ONSET, "s")
    ck.near("loud section minus quiet section (integrated)", meas["sections"]["loud"] - meas["sections"]["quiet"],
            -truth["section_gain_db"], TOL_DB, "LU")
    ck.near("true peak", tp["result"]["true_peak_dbtp"], truth["loud_sample_peak_dbfs"], TOL_DB, "dBTP")
    ck.near("sample peak", tp["result"]["sample_peak_dbfs"], truth["loud_sample_peak_dbfs"], TOL_DB, "dBFS")

    sheet_png = Path(sheet["result"]["sheets"][0]["file"]).name
    run_ffmpeg(["-i", str(out / "sheet" / sheet_png), "-vf", "scale=trunc(iw*0.75/2)*2:-2", "-frames:v", "1",
                str(out / "preview.png")])
    svg = timeline(truth, meas)
    (out / "timeline.svg").write_text(svg, encoding="utf-8")
    elapsed = time.perf_counter() - t0

    lr = loud["result"]
    pair_rows = [[f"{p['visual_t']:.3f}", f"{p['audio_t']:.4f}", f"{1000 * p['offset']:+.1f}",
                  f"{1000 * truth['av_offset']:+.1f}"] for p in meas["pairs"]]
    body = f"""
<div class="card"><b>What you are looking at.</b> A 9-second synthetic clip built like a tiny trailer:
two moving test patterns with a hard cut, a 1-second black gap, a 2-second frozen picture, and a small
corner light that flashes six times. Each flash has a beep sound effect that was planted
<b>{1000 * truth['av_offset']:.0f} ms late</b>. The first beeps are quiet, the last ones are
{-truth['section_gain_db']:.0f} dB louder. The tools measured the clip without being told any of this; the grey
bars are what the generator really put there.</div>
{checks_section(ck)}
<h2>Timeline</h2>{svg}
<h2>Frames every 0.5 s</h2><img src="sheet/{esc(sheet_png)}" alt="contact sheet of the clip">
<h2>A/V offset per flash (media-core av-offset, visual times from motion-events)</h2>
{table(["flash (video) s", "beep onset (audio) s", "measured offset ms", "planted ms"], pair_rows, num_cols={0, 1, 2, 3})}
<p class="muted">offset = t_audio − t_video; positive means the audio is late (CONTRACTS C-T7).</p>
<h2>Loudness and peaks (whole clip)</h2>
{table(["integrated LUFS", "momentary max LUFS", "short-term max LUFS", "LRA LU", "true peak dBTP", "sample peak dBFS"],
       [[f"{lr['integrated_lufs']:.2f}", f"{lr['momentary_max_lufs']:.2f}", f"{lr['short_term_max_lufs']:.2f}",
         f"{lr['lra_lu']:.2f}", f"{tp['result']['true_peak_dbtp']:.2f}", f"{tp['result']['sample_peak_dbfs']:.2f}"]],
       num_cols={0, 1, 2, 3, 4, 5})}
<p class="muted">The whole-clip numbers have no planted truth (they depend on the gating of short beeps); only the
section difference ({-truth['section_gain_db']:.0f} dB) and the peak (a sine of amplitude {C.LOUD_AMP}) are checked.</p>
<h2>What this proves, and what it does not</h2>
<ul><li>On a clean, lossless synthetic clip the cut, black and frozen detectors land on the right frames
(within one frame, {1000 * FRAME:.1f} ms), the beep onsets within {1000 * TOL_ONSET:.0f} ms, and a 60 ms audio
delay is measured as 60 ms (± {1000 * TOL_ONSET:.0f} ms) at both loudness levels.</li>
<li>It does not prove behaviour on compressed or real footage: fades and dissolves, noisy blacks, near-frozen
pictures, music or speech under the effects, or offsets larger than the ±0.3 s search window.</li>
<li>Scene detection is ffmpeg's scene score with its default threshold (0.3); the "picture resumes" moment at
7.033 s is correctly not a cut here because the resumed frame is identical to the still.</li></ul>
<h2>Commands that ran</h2>{runs_section(runs, out)}
<p class="muted">Whole demo: {elapsed:.1f} s.</p>
{json_details('ground truth', truth)}
{json_details('video-mcp scenes', scenes)}
{json_details('media-core av-offset', av)}
"""
    write_page(out / "index.html", "Trailer clip: video and audio analysis",
               "Demo: media-core + video-mcp on a synthetic clip with planted cuts, gaps, freeze and a +60 ms A/V offset.",
               body)
    write_json(out / "checks.json", {"ok": ck.ok, "checks": ck.rows, "seconds": elapsed})
    if args.update_preview:
        shutil.copyfile(out / "preview.png", HERE / "preview.png")
    print(f"video-audio-analysis: {'PASS' if ck.ok else 'FAIL'} in {elapsed:.1f} s")
    print(ck.report())
    print(f"report: {(out / 'index.html').relative_to(HERE.parents[2]).as_posix()}")
    return 0 if ck.ok else 1


if __name__ == "__main__":
    sys.exit(main())
