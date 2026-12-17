"""Synthetic video fixtures with ground truth (spec section 7). Generated media goes outside the repository (GEN_DIR below).

Every frame carries its master index as a binary code in large high-contrast blocks along the top edge (12 data
bits + 4 check bits, 16x16-pixel blocks), so each decoded frame can be identified independently of the
container, and its true presentation time looked up from the generator's own timing.

A bright square appears inside a known region at known master frames, moves 6 px per frame, then disappears.
The ground-truth changed frames are computed from the pristine (pre-compression) frames.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
# Generated media goes outside the repository: under TIG_MEDIA_TEST_DIR when it is set (kept, e.g. to
# reuse fixtures between runs; the measure_*.py scripts set it to the git-ignored tests/<kind>/_generated),
# else in one folder per process in the system temp directory, which the test session removes when it
# ends (tests/audio/conftest.py, tests/video/conftest.py).
TEMP_RUN_DIR = os.path.join(tempfile.gettempdir(), f"tig-media-core-tests-{os.getpid()}")
GEN_DIR = os.path.join(os.environ.get("TIG_MEDIA_TEST_DIR") or TEMP_RUN_DIR, "video")
W, H = 320, 240
BLOCK, DATA_BITS, CHECK_BITS = 16, 12, 4
BG, OBJ = 40, 200
OBJ_SIZE, STEP = 40, 6
# The motion region used by the tests (fractions) and its pixel box on 320x240.
REGION = (0.3, 0.4, 0.7, 0.9)
REGION_PX = (96, 96, 224, 216)
OBJ_X0, OBJ_Y0 = 100, 130
VFR_TB = 90000
RATES = ["24", "30", "30000/1001", "60", "60000/1001"]


def ffmpeg_bin() -> str:
    return os.environ.get("TIG_FFMPEG") or "ffmpeg"


def ffprobe_bin() -> str:
    return os.environ.get("TIG_FFPROBE") or "ffprobe"


def _check(n: int) -> int:
    return (n * 7 + 3) % 16


def draw_identity(img: np.ndarray, n: int) -> None:
    bits = [(n >> i) & 1 for i in range(DATA_BITS)] + [(_check(n) >> i) & 1 for i in range(CHECK_BITS)]
    for i, b in enumerate(bits):
        img[0:BLOCK, i * BLOCK:(i + 1) * BLOCK] = 255 if b else 0


def read_identity(img: np.ndarray, scale: float = 1.0) -> int | None:
    """Decode the master index from a decoded frame (gray or RGB, possibly scaled by `scale`)."""
    g = img.astype(np.float64)
    if g.ndim == 3:
        g = g.mean(axis=2)
    bits = []
    for i in range(DATA_BITS + CHECK_BITS):
        x0, x1 = int((i * BLOCK + 4) * scale), int(((i + 1) * BLOCK - 4) * scale)
        y0, y1 = int(4 * scale), int((BLOCK - 4) * scale)
        x1, y1 = max(x1, x0 + 1), max(y1, y0 + 1)
        bits.append(1 if g[y0:y1, x0:x1].mean() > 128 else 0)
    n = sum(b << i for i, b in enumerate(bits[:DATA_BITS]))
    chk = sum(b << i for i, b in enumerate(bits[DATA_BITS:]))
    return n if chk == _check(n) else None


@dataclass
class Scene:
    """Object appearances: list of (first_master_frame, visible_frames)."""
    appearances: list = field(default_factory=list)
    w: int = W
    h: int = H
    static: bool = False
    id_offset: int = 0

    def render(self, n: int) -> np.ndarray:
        img = np.full((self.h, self.w), BG, dtype=np.uint8)
        if not self.static:
            for a, L in self.appearances:
                if a <= n < a + L:
                    x = OBJ_X0 + STEP * (n - a)
                    img[OBJ_Y0:OBJ_Y0 + OBJ_SIZE, x:x + OBJ_SIZE] = OBJ
        draw_identity(img, n + self.id_offset)
        return img


def truth_changed(scene: Scene, n_frames: int, region_px=REGION_PX) -> list[int]:
    """Master frames k >= 1 whose region pixels differ from frame k-1 (pristine frames)."""
    x0, y0, x1, y1 = region_px
    out, prev = [], None
    for n in range(n_frames):
        cur = scene.render(n)[y0:y1, x0:x1]
        if prev is not None and not np.array_equal(cur, prev):
            out.append(n)
        prev = cur
    return out


def group_runs(frames: list[int]) -> list[tuple[int, int]]:
    runs: list[list[int]] = []
    for f in frames:
        if runs and f == runs[-1][1] + 1:
            runs[-1][1] = f
        else:
            runs.append([f, f])
    return [(a, b) for a, b in runs]


# ---- timing models --------------------------------------------------------------------------------------
def vfr_ticks(n: int) -> int:
    """VFR clip: t(n) = 0.052 n + 0.07 sin(0.7 n) seconds -> intervals 4..100 ms; floor to 1/90000 ticks.
    The same expression is given to ffmpeg's setpts (which evaluates it in double precision)."""
    return math.floor(VFR_TB * (0.052 * n + 0.07 * math.sin(0.7 * n)))


VFR_SETPTS = f"floor({VFR_TB}*(0.052*N+0.07*sin(0.7*N)))"


@dataclass
class Clip:
    path: str
    n_frames: int
    times: list          # true time (float s) of master frame n
    scene: Scene
    rate: str | None = None

    def truth_events(self, region_px=REGION_PX, gap: float = 0.25) -> list[tuple[float, float]]:
        """Ground-truth events: changed frames grouped by the spec's rule (merge when the unchanged time between
        them, from the first unchanged frame to the next changed frame, is < gap)."""
        ch = truth_changed(self.scene, self.n_frames, region_px)
        events: list[list[int]] = []
        for k in ch:
            if events:
                last = events[-1][1]
                if k == last + 1 or float(self.times[k] - self.times[last + 1]) < gap:
                    events[-1][1] = k
                    continue
            events.append([k, k])
        return [(self.times[a], self.times[b]) for a, b in events]


def _run_encoder(cmd: list[str], scene: Scene, n_frames: int, w: int, h: int) -> None:
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for n in range(n_frames):
            p.stdin.write(scene.render(n).tobytes())
        p.stdin.close()
    except BrokenPipeError:
        pass
    err = p.stderr.read().decode("utf-8", "replace")
    if p.wait() != 0:
        raise RuntimeError(f"fixture encode failed: {err[-2000:]}")


def _cache_path(name: str, spec: dict, ext: str) -> str:
    os.makedirs(GEN_DIR, exist_ok=True)
    key = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:10]
    return os.path.join(GEN_DIR, f"{name}-{key}.{ext}")


def cfr_clip(rate: str, n_frames: int, scene: Scene, *, ext: str = "mp4", extra: list | None = None,
             name: str | None = None, w: int = W, h: int = H, codec: list | None = None) -> Clip:
    fr = Fraction(rate)
    spec = {"kind": "cfr", "rate": rate, "n": n_frames, "app": scene.appearances, "static": scene.static,
            "id": scene.id_offset, "ext": ext, "extra": extra, "w": w, "h": h, "codec": codec, "v": 3}
    path = _cache_path(name or f"cfr_{rate.replace('/', '_')}", spec, ext)
    if not os.path.exists(path):
        tmp = path + ".part." + ext
        codec = codec or ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-bf", "0", "-pix_fmt", "yuv420p"]
        cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
               "-s", f"{w}x{h}", "-framerate", rate, "-i", "-", *codec, "-fps_mode", "passthrough",
               *(extra or []), tmp]
        _run_encoder(cmd, scene, n_frames, w, h)
        os.replace(tmp, path)
    return Clip(path, n_frames, [n / fr for n in range(n_frames)], scene, rate)


def vfr_clip(n_frames: int, scene: Scene, *, extra: list | None = None, name: str = "vfr") -> Clip:
    spec = {"kind": "vfr", "n": n_frames, "app": scene.appearances, "static": scene.static, "extra": extra, "v": 3}
    path = _cache_path(name, spec, "mp4")
    if not os.path.exists(path):
        tmp = path + ".part.mp4"
        cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
               "-s", f"{W}x{H}", "-framerate", "1000", "-i", "-",
               "-vf", f"settb=1/{VFR_TB},setpts='{VFR_SETPTS}'", "-fps_mode", "passthrough",
               "-enc_time_base", f"1/{VFR_TB}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-bf", "0",
               "-pix_fmt", "yuv420p", "-video_track_timescale", str(VFR_TB), *(extra or []), tmp]
        _run_encoder(cmd, scene, n_frames, W, H)
        os.replace(tmp, path)
    return Clip(path, n_frames, [vfr_ticks(n) / VFR_TB for n in range(n_frames)], scene, None)


def standard_scene(rate: float, n_frames: int) -> Scene:
    """Three appearances at about 0.4 s, 1.4 s, 2.4 s of a clip at `rate` fps, 12 visible frames each."""
    return Scene([(round(t * rate), 12) for t in (0.4, 1.4, 2.4) if round(t * rate) + 13 < n_frames])


# ---- damaged copies -------------------------------------------------------------------------------------
def derived(src: str, name: str, fn) -> str:
    """Derive a damaged copy of src with fn(bytes) -> bytes, cached by the source name."""
    base = os.path.splitext(os.path.basename(src))[0]
    path = os.path.join(GEN_DIR, f"{base}.{name}{os.path.splitext(src)[1]}")
    if not os.path.exists(path):
        with open(src, "rb") as f:
            data = f.read()
        with open(path + ".part", "wb") as f:
            f.write(fn(data))
        os.replace(path + ".part", path)
    return path


def truncate_at(fraction: float):
    return lambda data: data[: int(len(data) * fraction)]


def corrupt_middle(seed: int = 7, chunks: int = 8, size: int = 400, lo: float = 0.35, hi: float = 0.65):
    def fn(data: bytes) -> bytes:
        rng = np.random.default_rng(seed)
        b = bytearray(data)
        for i in range(chunks):
            pos = int(len(b) * (lo + (hi - lo) * i / max(chunks - 1, 1)))
            b[pos:pos + size] = rng.integers(0, 256, size, dtype=np.uint8).tobytes()
        return bytes(b)
    return fn


def random_bytes_file(n: int = 65536, seed: int = 1234) -> str:
    os.makedirs(GEN_DIR, exist_ok=True)
    path = os.path.join(GEN_DIR, f"random-{seed}.bin")
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(np.random.default_rng(seed).integers(0, 256, n, dtype=np.uint8).tobytes())
    return path


def audio_only_file() -> str:
    os.makedirs(GEN_DIR, exist_ok=True)
    path = os.path.join(GEN_DIR, "audio-only-beep.wav")
    if not os.path.exists(path):
        subprocess.run([ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=1000:duration=0.5", path + ".part.wav"], check=True)
        os.replace(path + ".part.wav", path)
    return path


def ffprobe_frame_times(path: str) -> list[float]:
    """Independent reference: ffprobe's own per-frame timestamps (best_effort_timestamp_time)."""
    out = subprocess.run([ffprobe_bin(), "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "frame=best_effort_timestamp_time", "-of", "csv=p=0", path],
                         capture_output=True, check=True).stdout.decode()
    vals = [x.strip().rstrip(",").strip() for x in out.splitlines()]
    return [float(v) for v in vals if v and v != "N/A"]


# ---- special clips --------------------------------------------------------------------------------------
def backwards_pts_ts() -> tuple[str, int, int]:
    """MPEG-TS whose PTS jumps backwards: segment A (ids 0..29) shifted +5 s with setpts, then segment B
    (ids 1000..1029) at its normal time, concatenated byte-wise (a stream splice). Returns (path, nA, nB)."""
    a = cfr_clip("30", 30, Scene([], static=True), ext="ts", name="seg_a",
                 extra=["-vf", "setpts=PTS+5/TB"])
    b = cfr_clip("30", 30, Scene([], static=True, id_offset=1000), ext="ts", name="seg_b")
    path = os.path.join(GEN_DIR, "backwards-pts.ts")
    if not os.path.exists(path):
        with open(path + ".part", "wb") as f:
            for src in (a.path, b.path):
                with open(src, "rb") as g:
                    f.write(g.read())
        os.replace(path + ".part", path)
    return path, 30, 30


def odd_size_rotated() -> str:
    """641x359 H.264 4:4:4 with a 90-degree display-matrix rotation (metadata only)."""
    src = cfr_clip("30", 20, Scene([], w=641, h=359, static=True), name="odd641",
                   codec=["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv444p"],
                   w=641, h=359)
    path = os.path.join(GEN_DIR, "odd641-rot90.mp4")
    if not os.path.exists(path):
        subprocess.run([ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-display_rotation", "90",
                        "-i", src.path, "-c", "copy", path + ".part.mp4"], check=True)
        os.replace(path + ".part.mp4", path)
    return path


def long_1080p60(seconds: int) -> str:
    """1920x1080 60 fps H.264 (moving test pattern) for the memory measurement."""
    os.makedirs(GEN_DIR, exist_ok=True)
    path = os.path.join(GEN_DIR, f"long-1080p60-{seconds}s.mp4")
    if not os.path.exists(path):
        subprocess.run([ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=size=1920x1080:rate=60:duration={seconds}", "-c:v", "libx264", "-preset",
                        "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p", path + ".part.mp4"], check=True)
        os.replace(path + ".part.mp4", path)
    return path


# ---- review-fix fixtures ---------------------------------------------------------------------------------
def resolution_change_ts() -> str:
    """MPEG-TS splice: 30 frames at 320x240 (ids 0..29), then 30 frames at 640x480 (ids 30..59) one second
    later in time (setpts +1 s). The second segment's identity blocks are twice as large."""
    a = cfr_clip("30", 30, Scene([], static=True), ext="ts", name="res_a")
    b = cfr_clip("30", 30, Scene([], static=True, id_offset=30, w=640, h=480), ext="ts", name="res_b",
                 w=640, h=480, extra=["-vf", "setpts=PTS+1/TB"])
    path = os.path.join(GEN_DIR, "resolution-change.ts")
    if not os.path.exists(path):
        with open(path + ".part", "wb") as f:
            for src in (a.path, b.path):
                with open(src, "rb") as g:
                    f.write(g.read())
        os.replace(path + ".part", path)
    return path


def packet_table(path: str) -> list[tuple[int, int]]:
    """(byte position, size) of each video packet, from ffprobe."""
    out = subprocess.run([ffprobe_bin(), "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos,size",
                          "-of", "csv=p=0", path], capture_output=True, check=True).stdout.decode()
    rows = []
    for ln in out.splitlines():
        parts = [p for p in ln.strip().split(",") if p]
        if len(parts) >= 2 and parts[0] != "N/A":
            rows.append((int(parts[1]), int(parts[0])))
    return rows


def corrupt_packet(src: str, name: str, packet: int, seed: int = 3, start: int = 0, length: int = 64) -> str:
    """Copy of src with `length` random bytes written at offset `start` inside video packet number `packet`."""
    pos, size = packet_table(src)[packet]

    def fn(data: bytes) -> bytes:
        b = bytearray(data)
        n = min(length, size - start)
        b[pos + start:pos + start + n] = np.random.default_rng(seed).integers(0, 256, n, dtype=np.uint8).tobytes()
        return bytes(b)
    return derived(src, name, fn)


def ts_break_sync(seed: int = 5, every: int = 9, lo: float = 0.4, hi: float = 0.6):
    """Damage MPEG-TS at the container level: clear the 0x47 sync byte of every `every`-th 188-byte packet
    between lo and hi of the file."""
    def fn(data: bytes) -> bytes:
        b = bytearray(data)
        n = len(b) // 188
        for k in range(int(n * lo), int(n * hi), every):
            if b[k * 188] == 0x47:
                b[k * 188] = 0x00
        return bytes(b)
    return fn


def setpts_clip(name: str, n_frames: int, expr: str, scene: Scene | None = None) -> str:
    """H.264 MP4 whose PTS (in 1/90000 ticks) is the ffmpeg expression `expr` of the frame number N."""
    scene = scene or Scene([], static=True)
    spec = {"kind": "setpts", "n": n_frames, "expr": expr, "app": scene.appearances, "v": 1}
    path = _cache_path(name, spec, "mp4")
    if not os.path.exists(path):
        tmp = path + ".part.mp4"
        cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
               "-s", f"{W}x{H}", "-framerate", "30", "-i", "-",
               "-vf", f"settb=1/{VFR_TB},setpts='{expr}'", "-fps_mode", "passthrough",
               "-enc_time_base", f"1/{VFR_TB}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-bf", "0",
               "-pix_fmt", "yuv420p", "-video_track_timescale", str(VFR_TB), tmp]
        _run_encoder(cmd, scene, n_frames, W, H)
        os.replace(tmp, path)
    return path


def edit_list_cut(src: str, seconds: float) -> str:
    """Stream-copy cut that starts between keyframes: MP4 with an edit list hiding the pre-roll frames."""
    path = os.path.join(GEN_DIR, os.path.splitext(os.path.basename(src))[0] + f".cut{seconds}.mp4")
    if not os.path.exists(path):
        subprocess.run([ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-ss", str(seconds), "-i", src,
                        "-c", "copy", path + ".part.mp4"], check=True)
        os.replace(path + ".part.mp4", path)
    return path
