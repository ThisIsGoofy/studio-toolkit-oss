"""Streaming analysers. Each takes blocks of float64 samples (frames, channels) via `feed` and reports via
`finish`. Detection uses the channel-power signal p[n] = sum_c x_c[n]^2 / C (spec 4.1), never a signed sum.

Public API (also used by the tests):
- `power(x)`                         channel-power signal of a block
- `FirstSound(fs, floor_db)`         first sample with p >= floor
- `OnsetReference`, `OnsetDetector`  the two streaming passes of the 4.3 onset rule
- `Loudness(fs, channels, weights)`  BS.1770-4 integrated / momentary / short-term / LRA
- `TruePeak(fs, channels, factor)`   BS.1770-4 Annex 2 true peak and sample peak
- `AvOffset(...)`                    per-visual-time onset search (spec 4.6)
- `channel_weights(positions, channels)`
"""
from __future__ import annotations

import math
from array import array

import numpy as np

from .dsp import IIRFilter, Oversampler, kweighting_sections, oversample_factor

LFE = ("LFE",)
SURROUND = ("BL", "BR", "SL", "SR")


def db10(p: float) -> float | None:
    """10*log10 for a power; None (JSON null) for zero, negative or non-finite."""
    if p is None or not (p > 0) or not math.isfinite(p):
        return None
    return 10.0 * math.log10(p)


def db20(a: float) -> float | None:
    if a is None or not (a > 0) or not math.isfinite(a):
        return None
    return 20.0 * math.log10(a)


def finite(v):
    return v if (v is not None and math.isfinite(v)) else None


def power(x: np.ndarray) -> np.ndarray:
    """Channel-power signal p[n] = mean over channels of x_c[n]^2."""
    if x.shape[1] == 1:
        return x[:, 0] * x[:, 0]
    return np.einsum("ij,ij->i", x, x) / x.shape[1]


def block_len(fs: int) -> int:
    """Samples in a nominal 1 ms detection block."""
    return max(1, int(round(fs / 1000.0)))


def channel_weights(positions, channels: int) -> tuple[list[float], list[str], bool]:
    """BS.1770-4 weights: 1.0 for L, R, C (and other front/top/back-centre positions), 1.41 for surrounds
    (SL, SR, BL, BR), 0 for LFE, 1.0 for a channel whose position is unknown ("UNKNOWN").
    Returns (weights, positions used, order_assumed). Positions from the file are always kept, even when some
    channels are unassigned; the default layout is used (order_assumed for > 2 channels) only when the file gives
    no positions at all."""
    from .source import DEFAULT_LAYOUTS

    assumed = False
    if positions is None or len(positions) != channels:
        positions = DEFAULT_LAYOUTS.get(channels, tuple("UNKNOWN" for _ in range(channels)))
        assumed = channels > 2
    w = [0.0 if p in LFE else 1.41 if p in SURROUND else 1.0 for p in positions]
    return w, list(positions), assumed


class FirstSound:
    def __init__(self, fs: int, floor_db: float = -60.0):
        self.fs = fs
        self.floor = 10.0 ** (floor_db / 10.0)
        self.pos = 0
        self.index: int | None = None

    def feed_power(self, p: np.ndarray) -> None:
        if self.index is None and p.size:
            hit = np.flatnonzero(p >= self.floor)
            if hit.size:
                self.index = self.pos + int(hit[0])
        self.pos += p.size


class BlockSums:
    """Streaming sums of p over consecutive blocks of B samples on a fixed grid from sample 0."""

    def __init__(self, B: int):
        self.B = B
        self._carry = np.zeros(0)

    def feed(self, p: np.ndarray) -> np.ndarray:
        if self._carry.size:
            p = np.concatenate([self._carry, p])
        nfull = p.size // self.B
        self._carry = p[nfull * self.B:].copy()
        return p[:nfull * self.B].reshape(nfull, self.B).sum(axis=1)

    def flush(self) -> tuple[float, int] | None:
        """The last, shorter block (sum, length), if any."""
        if not self._carry.size:
            return None
        out = (float(self._carry.sum()), int(self._carry.size))
        self._carry = np.zeros(0)
        return out


class OnsetReference:
    """Pass 1 of spec 4.3: mean power of the loudest window of 100 consecutive 1 ms blocks (the whole input when
    it is shorter). Keeps only the last 99 block sums: memory O(block)."""

    def __init__(self, fs: int, B: int | None = None):
        self.B = B or block_len(fs)
        self.nwin = max(1, int(round(0.1 * fs / self.B)))
        self._bs = BlockSums(self.B)
        self._hs = np.zeros(0)
        self._hl = np.zeros(0)
        self.best = 0.0
        self.nblocks = 0
        self.total_s = 0.0
        self.total_l = 0

    def _add(self, s: np.ndarray, ln: np.ndarray) -> None:
        if not s.size:
            return
        self.nblocks += s.size
        self.total_s += float(s.sum())
        self.total_l += int(ln.sum())
        S = np.concatenate([self._hs, s])
        L = np.concatenate([self._hl, ln])
        w = self.nwin
        if S.size >= w:
            cs = np.concatenate([[0.0], np.cumsum(S)])
            cl = np.concatenate([[0.0], np.cumsum(L)])
            self.best = max(self.best, float(np.max((cs[w:] - cs[:-w]) / (cl[w:] - cl[:-w]))))
        keep = w - 1
        # keep the last nwin-1 blocks; with fewer blocks so far keep them all (a negative start would wrap)
        self._hs = S[max(0, S.size - keep):] if keep else np.zeros(0)
        self._hl = L[max(0, L.size - keep):] if keep else np.zeros(0)

    def feed_power(self, p: np.ndarray) -> None:
        s = self._bs.feed(p)
        self._add(s, np.full(s.size, float(self.B)))

    def finish(self) -> float:
        fl = self._bs.flush()
        if fl is not None:
            self._add(np.array([fl[0]]), np.array([float(fl[1])]))
        if self.nblocks == 0:
            return 0.0
        if self.nblocks <= self.nwin:
            return self.total_s / self.total_l
        return self.best


def threshold_power(ref: float, rel_db: float, floor_db: float) -> float | None:
    """Spec 4.3 threshold, or None when the loudest window is digital silence or below the floor."""
    if not (ref > 0) or 10.0 * math.log10(ref) < floor_db:
        return None
    return ref * 10.0 ** (rel_db / 10.0)


class OnsetDetector:
    """Pass 2 of spec 4.3 with a known threshold: the first 1 ms block whose mean power reaches it, or with
    `all_onsets` every onset (a new one needs >= 50 ms at least 6 dB below the threshold first). Events are
    (first block, last block not 6 dB below the threshold, onset block mean power)."""

    def __init__(self, fs: int, B: int, thr: float, all_onsets: bool = False):
        self.B, self.thr, self.all = B, thr, all_onsets
        self.low = thr * 10.0 ** (-6.0 / 10.0)
        self.quiet_need = max(1, int(math.ceil(0.05 * fs / B - 1e-9)))
        self._bs = BlockSums(B)
        self.k = 0
        self.first: int | None = None
        self.first_power: float | None = None
        self.events: list[list] = []
        self._armed = True
        self._run = 0

    @property
    def done(self) -> bool:
        return not self.all and self.first is not None

    def feed_power(self, p: np.ndarray) -> None:
        s = self._bs.feed(p)
        self._blocks(s / self.B)

    def finish(self) -> None:
        fl = self._bs.flush()
        if fl is not None:
            self._blocks(np.array([fl[0] / fl[1]]))

    def _blocks(self, mean: np.ndarray) -> None:
        if not mean.size:
            return
        if self.first is None:
            hit = np.flatnonzero(mean >= self.thr)
            if hit.size:
                self.first = self.k + int(hit[0])
                self.first_power = float(mean[hit[0]])
        if self.all:
            above = (mean >= self.thr).tolist()
            quiet = (mean <= self.low).tolist()
            for j in range(mean.size):
                if self._armed:
                    if above[j]:
                        self.events.append([self.k + j, self.k + j, float(mean[j])])
                        self._armed, self._run = False, 0
                elif quiet[j]:
                    self._run += 1
                    if self._run >= self.quiet_need:
                        self._armed = True
                else:
                    self._run = 0
                    self.events[-1][1] = self.k + j
        self.k += mean.size


def reference_power(sums: np.ndarray, lens: np.ndarray, nwin: int) -> float:
    """Mean power of the loudest window of `nwin` consecutive blocks (whole input if shorter)."""
    if sums.size == 0:
        return 0.0
    if sums.size <= nwin:
        return float(sums.sum() / lens.sum())
    cs = np.concatenate([[0.0], np.cumsum(sums)])
    cl = np.concatenate([[0.0], np.cumsum(lens)])
    ws = cs[nwin:] - cs[:-nwin]
    wl = cl[nwin:] - cl[:-nwin]
    return float(np.max(ws / wl))


def onset_rule(sums: np.ndarray, lens: np.ndarray, fs: int, B: int, rel_db: float, floor_db: float):
    """Spec 4.3 on in-memory block sums (one av-offset search window): (first block or None, ref, threshold)."""
    nwin = max(1, int(round(0.1 * fs / B)))
    ref = reference_power(sums, lens, nwin)
    thr = threshold_power(ref, rel_db, floor_db)
    if thr is None:
        return None, ref, None
    mean = sums / lens
    hit = np.flatnonzero(mean >= thr)
    return (int(hit[0]) if hit.size else None), ref, thr


class Loudness:
    """BS.1770-4 / EBU R128 loudness with IIR state carried across blocks."""

    def __init__(self, fs: int, channels: int, weights):
        self.fs = fs
        self.filt = IIRFilter(kweighting_sections(fs), channels)
        self.w = np.asarray(weights, dtype=np.float64)
        self.pos = 0
        self.seg = 0                 # index of the current 100 ms segment
        self.acc = 0.0
        # one value per 100 ms segment (8 + 8 bytes): BS.1770 gating and the LRA percentiles need every block
        self.seg_sums = array("d")
        self.seg_lens = array("q")

    def _bound(self, k: int) -> int:
        return (k * self.fs) // 10  # segment k = samples [floor(k fs/10), floor((k+1) fs/10))

    def feed(self, x: np.ndarray) -> None:
        if x.shape[0] == 0:
            return
        y = self.filt.process(x)
        e = (y * y) @ self.w
        i = 0
        n = e.size
        while i < n:
            end = self._bound(self.seg + 1)
            take = min(n - i, end - self.pos)
            self.acc += float(e[i:i + take].sum())
            i += take
            self.pos += take
            if self.pos == end:
                self.seg_sums.append(self.acc)
                self.seg_lens.append(end - self._bound(self.seg))
                self.acc = 0.0
                self.seg += 1

    @staticmethod
    def _lufs(p):
        with np.errstate(divide="ignore"):
            return -0.691 + 10.0 * np.log10(p)

    def _windows(self, nseg: int):
        s = np.frombuffer(self.seg_sums, dtype=np.float64) if len(self.seg_sums) else np.zeros(0)
        ln = np.asarray(self.seg_lens, dtype=np.float64)
        if s.size < nseg:
            return np.zeros(0)
        cs = np.concatenate([[0.0], np.cumsum(s)])
        cl = np.concatenate([[0.0], np.cumsum(ln)])
        return (cs[nseg:] - cs[:-nseg]) / (cl[nseg:] - cl[:-nseg])

    def finish(self) -> dict:
        mom = self._windows(4)      # 400 ms blocks, 75 % overlap
        st = self._windows(30)      # 3 s blocks, 100 ms hop
        res: dict = {"integrated_lufs": None, "momentary_max_lufs": None, "short_term_max_lufs": None,
                     "lra_lu": None, "lra_low_lufs": None, "lra_high_lufs": None, "lra_reason": None,
                     "relative_gate_lufs": None, "blocks_400ms": int(mom.size), "blocks_gated": 0,
                     "short_term_blocks": int(st.size)}
        if mom.size:
            lm = self._lufs(mom)
            res["momentary_max_lufs"] = finite(float(lm.max()))
            keep = lm > -70.0
            if keep.any():
                gr = float(self._lufs(mom[keep].mean())) - 10.0
                keep2 = keep & (lm > gr)
                res["relative_gate_lufs"] = gr
                res["blocks_gated"] = int(keep2.sum())
                if keep2.any():
                    res["integrated_lufs"] = finite(float(self._lufs(mom[keep2].mean())))
        if st.size:
            ls = self._lufs(st)
            res["short_term_max_lufs"] = finite(float(ls.max()))
            keep = ls > -70.0
            if keep.any():
                gr = float(self._lufs(st[keep].mean())) - 20.0   # EBU Tech 3342 relative gate
                vals = ls[keep & (ls > gr)]
                if vals.size:
                    lo, hi = np.percentile(vals, [10.0, 95.0])
                    res["lra_low_lufs"], res["lra_high_lufs"] = float(lo), float(hi)
                    res["lra_lu"] = float(hi - lo)
                else:
                    res["lra_reason"] = "no short-term block passed the gates"
            else:
                res["lra_reason"] = "no short-term block above the -70 LUFS absolute gate"
        else:
            res["lra_reason"] = "shorter than one 3 s short-term block"
        return res


class TruePeak:
    def __init__(self, fs: int, channels: int, factor: int | None = None):
        self.factor = factor or oversample_factor(fs)
        self.os = Oversampler(channels, self.factor)
        self.sample_peak = np.zeros(channels)

    def feed(self, x: np.ndarray) -> None:
        if x.shape[0]:
            self.sample_peak = np.maximum(self.sample_peak, np.abs(x).max(axis=0))
            self.os.feed(x)

    def finish(self) -> dict:
        tp = self.os.finish()
        tp = np.maximum(tp, self.sample_peak)
        return {"true_peak_dbtp": db20(float(tp.max())) if tp.size else None,
                "true_peak_per_channel_dbtp": [db20(float(v)) for v in tp],
                "sample_peak_dbfs": db20(float(self.sample_peak.max())) if tp.size else None,
                "sample_peak_per_channel_dbfs": [db20(float(v)) for v in self.sample_peak],
                "oversampling": self.os.L,
                "true_peak_linear": float(tp.max()) if tp.size else None}


class AvOffset:
    """Spec 4.6: for each visual time v, the 4.3 onset rule applied inside [v - window, v + window], refined to
    a sample: the first sample n (from one block before the onset block to its end) whose trailing 1 ms mean
    power reaches the threshold. Keeps only the samples of the windows still pending (bounded memory)."""

    def __init__(self, fs: int, start_time: float, visual_times, window: float, rel_db: float, floor_db: float):
        self.fs, self.t0, self.window, self.rel_db, self.floor_db = fs, start_time, window, rel_db, floor_db
        self.B = block_len(fs)
        wins = []
        for i, v in enumerate(visual_times):
            ws = max(0, int(math.ceil((v - window - start_time) * fs - 1e-9)))
            we = int(math.floor((v + window - start_time) * fs + 1e-9)) + 1
            wins.append((ws, max(ws, we), i, v))
        self.pending = sorted(wins)
        self.results: dict[int, dict] = {}
        self.buf = np.zeros(0)
        self.buf_start = 0
        self.pos = 0

    def _keep_from(self) -> int:
        return (self.pending[0][0] - self.B) if self.pending else self.pos

    def feed_power(self, p: np.ndarray) -> None:
        start = self.pos
        self.pos += p.size
        keep = max(self._keep_from(), 0)
        if self.buf.size == 0:
            self.buf_start = max(keep, start)
            self.buf = p[self.buf_start - start:].copy() if self.buf_start < self.pos else np.zeros(0)
        else:
            self.buf = np.concatenate([self.buf, p])
        while self.pending and self.pending[0][1] <= self.pos:
            self._process(self.pending.pop(0))
        keep = max(self._keep_from(), 0)
        if keep > self.buf_start:
            drop = min(keep - self.buf_start, self.buf.size)
            self.buf = self.buf[drop:]
            self.buf_start += drop
            if self.buf.size == 0:
                self.buf_start = keep

    def finish(self) -> list[dict]:
        while self.pending:
            self._process(self.pending.pop(0))
        return [self.results[i] for i in sorted(self.results)]

    def _process(self, win) -> None:
        ws, we, i, v = win
        we = min(we, self.pos)
        rec = {"visual_t": v, "audio_t": None, "offset": None, "reference_db": None, "threshold_db": None,
               "window_start": self.t0 + ws / self.fs, "window_end": self.t0 + max(ws, we - 1) / self.fs}
        self.results[i] = rec
        if we <= ws or ws < self.buf_start:
            return
        a = ws - self.buf_start
        seg = self.buf[a:a + (we - ws)]
        if seg.size == 0:
            return
        B = self.B
        idx = np.arange(0, seg.size, B)
        sums = np.add.reduceat(seg, idx)
        lens = np.diff(np.append(idx, seg.size)).astype(np.float64)
        k, ref, thr = onset_rule(sums, lens, self.fs, B, self.rel_db, self.floor_db)
        rec["reference_db"] = db10(ref)
        if thr is None or k is None:
            return
        rec["threshold_db"] = db10(thr)
        bs = ws + k * B
        be = min(bs + B, we)
        # trailing mean over B samples, using samples before the window when they are buffered
        lo = max(self.buf_start, bs - 2 * B + 1, 0)
        ext = self.buf[lo - self.buf_start:be - self.buf_start]
        cs = np.concatenate([[0.0], np.cumsum(ext)])
        n0 = max(ws, bs - B + 1)
        n_idx = np.arange(n0, be)
        hi_i = n_idx - lo + 1
        lo_i = np.maximum(n_idx - B + 1 - lo, 0)
        tr = (cs[hi_i] - cs[lo_i]) / B
        hit = np.flatnonzero(tr >= thr)
        n = int(n_idx[hit[0]]) if hit.size else bs
        t = self.t0 + n / self.fs
        rec["audio_t"] = t
        rec["offset"] = t - v
        rec["onset_block_t"] = self.t0 + bs / self.fs
