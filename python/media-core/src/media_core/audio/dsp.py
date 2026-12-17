"""Signal processing for the audio measurements (numpy only; scipy is never needed).

- `kweighting_sections(fs)`: the BS.1770-4 K-weighting filter (shelving pre-filter + RLB high-pass),
  designed for the file's own sample rate: the analog prototype is derived from the standard's 48 kHz table
  and re-discretised by the prewarped bilinear transform.
- `IIRFilter`: an exact, block-vectorised IIR filter whose state carries across calls, so streaming in any
  block size gives the same output as filtering the whole file at once (to floating-point rounding).
- `Oversampler`: a linear-phase windowed-sinc polyphase interpolator for true-peak measurement
  (BS.1770-4 Annex 2), with input history carried across blocks.
"""
from __future__ import annotations

import math

import numpy as np

# ITU-R BS.1770-4, Annex 1, Tables 1 and 2: the normative K-weighting coefficients at 48 kHz (a0 = 1).
BS1770_48K_FS = 48000.0
BS1770_48K_PREFILTER = ((1.53512485958697, -2.69169618940638, 1.19839281085285),
                        (1.0, -1.69065929318241, 0.73248077421585))
BS1770_48K_RLB = ((1.0, -2.0, 1.0), (1.0, -1.99004745483398, 0.99007225036621))


def _prototype_from_digital(b, a, fs: float) -> dict:
    """Invert the prewarped bilinear transform of one biquad.

    A second-order section made by the bilinear transform with prewarping at its characteristic frequency
    f0 (K = tan(pi f0 / fs)) has, with D = 1 + K/Q + K^2:
        a1 = 2 (K^2 - 1) / D,  a2 = (1 - K/Q + K^2) / D
    so 1 + a1 + a2 = 4 K^2 / D and 1 - a1 + a2 = 4 / D, giving K^2, D and K/Q. For the shelving pre-filter the
    numerator is (Vh + Vb K/Q + K^2, 2 (K^2 - Vh), Vh - Vb K/Q + K^2) / D, giving Vh and Vb.
    """
    a1, a2 = a[1] / a[0], a[2] / a[0]
    k2 = (1.0 + a1 + a2) / (1.0 - a1 + a2)
    d = 4.0 / (1.0 - a1 + a2)
    k = math.sqrt(k2)
    k_over_q = (1.0 - a2) * d / 2.0
    b0, b1, b2 = (v / a[0] for v in b)
    return {"f0": math.atan(k) * fs / math.pi, "q": k / k_over_q,
            "vh": k2 - b1 * d / 2.0, "vb": (b0 - b2) * d / (2.0 * k_over_q)}


# Analog prototypes derived at import time from the published 48 kHz table (no other source).
PREFILTER_PROTOTYPE = _prototype_from_digital(*BS1770_48K_PREFILTER, BS1770_48K_FS)
RLB_PROTOTYPE = _prototype_from_digital(*BS1770_48K_RLB, BS1770_48K_FS)


def kweighting_sections(fs: float) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    """Return [(b, a), (b, a)] for stage 1 (pre-filter) and stage 2 (RLB) at `fs`, with a = (1, a1, a2): the same
    analog prototypes, re-discretised by the prewarped bilinear transform. The RLB numerator stays (1, -2, 1) as
    in the standard's table (it is not normalised by D)."""
    p = PREFILTER_PROTOTYPE
    k = math.tan(math.pi * p["f0"] / fs)
    kq = k / p["q"]
    d = 1.0 + kq + k * k
    b1 = ((p["vh"] + p["vb"] * kq + k * k) / d, 2.0 * (k * k - p["vh"]) / d, (p["vh"] - p["vb"] * kq + k * k) / d)
    a1 = (1.0, 2.0 * (k * k - 1.0) / d, (1.0 - kq + k * k) / d)
    p = RLB_PROTOTYPE
    k = math.tan(math.pi * p["f0"] / fs)
    kq = k / p["q"]
    d = 1.0 + kq + k * k
    b2 = (1.0, -2.0, 1.0)
    a2 = (1.0, 2.0 * (k * k - 1.0) / d, (1.0 - kq + k * k) / d)
    return [(b1, a1), (b2, a2)]


def _section_ss(b, a):
    """Transposed direct form II of one section as a state-space model (A, B, C, D)."""
    b = np.asarray(b, dtype=np.float64) / a[0]
    a = np.asarray(a, dtype=np.float64) / a[0]
    n = len(a) - 1
    b = np.concatenate([b, np.zeros(n + 1 - len(b))])
    A = np.zeros((n, n))
    A[:, 0] = -a[1:]
    A[:-1, 1:] = np.eye(n - 1)
    B = b[1:] - a[1:] * b[0]
    C = np.zeros(n)
    C[0] = 1.0
    return A, B, C, float(b[0])


def _series(s1, s2):
    A1, B1, C1, D1 = s1
    A2, B2, C2, D2 = s2
    n1, n2 = len(B1), len(B2)
    A = np.zeros((n1 + n2, n1 + n2))
    A[:n1, :n1] = A1
    A[n1:, :n1] = np.outer(B2, C1)
    A[n1:, n1:] = A2
    B = np.concatenate([B1, B2 * D1])
    C = np.concatenate([D2 * C1, C2])
    return A, B, C, D1 * D2


class IIRFilter:
    """Cascade of IIR sections applied to (frames, channels) blocks, state kept between calls.

    Exact block method: within a sub-block of m samples, y = T x + P s0 (T: lower-triangular Toeplitz matrix
    of the impulse response, P: free response to the initial state), and the end state is A^m s0 + G x.
    The matrix products are vectorised over all sub-blocks; only the m-sample state hand-over is sequential.
    """

    def __init__(self, sections, channels: int, m: int = 256):
        ss = _section_ss(*sections[0])
        for sec in sections[1:]:
            ss = _series(ss, _section_ss(*sec))
        A, B, C, D = ss
        n = len(B)
        self.m, self.n, self.channels = m, n, channels
        apow = np.empty((m + 1, n, n))
        apow[0] = np.eye(n)
        for k in range(1, m + 1):
            apow[k] = A @ apow[k - 1]
        h = np.empty(m)
        h[0] = D
        for k in range(1, m):
            h[k] = C @ apow[k - 1] @ B
        idx = np.arange(m)
        diff = idx[:, None] - idx[None, :]
        T = np.where(diff >= 0, h[np.clip(diff, 0, m - 1)], 0.0)
        self.T = T                                              # (m, m): y[j] += T[j, i] x[i]
        self.Tt = np.ascontiguousarray(T.T)
        self.G = np.stack([apow[m - 1 - i] @ B for i in range(m)])  # (m, n): end-state gain of x[i]
        self.P = np.stack([C @ apow[j] for j in range(m)])          # (m, n): y[j] += P[j] . s0
        self.apow = apow
        self.state = np.zeros((channels, n))

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        N = x.shape[0]
        m = self.m
        y = np.empty_like(x)
        s = self.state
        nsub = N // m
        if nsub:
            X = np.ascontiguousarray(x[:nsub * m].T).reshape(self.channels, nsub, m)
            Y = X @ self.Tt                       # zero-state response, (C, nsub, m)
            E = X @ self.G                        # zero-state end state, (C, nsub, n)
            S = np.empty((self.channels, nsub, self.n))
            am_t = self.apow[m].T.copy()
            for k in range(nsub):
                S[:, k] = s
                s = s @ am_t + E[:, k]
            Y += S @ self.P.T
            y[:nsub * m] = Y.reshape(self.channels, nsub * m).T
        r = N - nsub * m
        if r:
            xr = x[nsub * m:]
            y[nsub * m:] = self.T[:r, :r] @ xr + self.P[:r] @ s.T
            s = s @ self.apow[r].T + xr.T @ self.G[m - r:]
        self.state = s
        return y


def oversample_factor(fs: int) -> int:
    """BS.1770-4 Annex 2 asks for at least 4x below 96 kHz and 2x from 96 to 192 kHz. We use twice that
    (8x / 4x, and 2x above 192 kHz), so the oversampled rate is >= 352.8 kHz: the worst-case under-read of a
    high-frequency sine drops from about 0.7 dB at 4x to about 0.2 dB."""
    if fs < 96000:
        return 8
    return 4 if fs <= 192000 else 2


class Oversampler:
    """Linear-phase windowed-sinc (Kaiser) interpolator returning the |max| of the oversampled signal.

    Phase p of L evaluates the band-limited reconstruction at t = k + p/L from the 2*half_taps nearest
    input samples. Phase 0 is the input itself. History of 2*half_taps-1 samples carries across blocks; the
    signal is taken as zero before its start and after its end (flushed by `finish`).
    """

    def __init__(self, channels: int, factor: int, half_taps: int = 24, beta: float = 9.0, chunk: int = 8192):
        self.L, self.half, self.channels, self.chunk = factor, half_taps, channels, chunk
        M = 2 * half_taps
        self.M = M
        if factor > 1:
            q = np.arange(M)
            cols = []
            for p in range(1, factor):
                t = (half_taps - 1 - q) + p / factor       # time distance from the output point
                w = np.i0(beta * np.sqrt(np.clip(1.0 - (t / half_taps) ** 2, 0.0, None))) / np.i0(beta)
                g = np.sinc(t) * w
                cols.append(g / g.sum())                   # unity gain at DC for every phase
            self.H = np.stack(cols, axis=1)                # (M, L-1)
        else:
            self.H = None
        self.hist = np.zeros((M - 1, channels))
        self.peak = np.zeros(channels)

    def feed(self, x: np.ndarray) -> None:
        if x.shape[0] == 0:
            return
        self.peak = np.maximum(self.peak, np.abs(x).max(axis=0))
        if self.H is None:
            return
        xin = np.concatenate([self.hist, x], axis=0)
        self._run(xin)
        self.hist = xin[-(self.M - 1):]

    def _run(self, xin: np.ndarray) -> None:
        nout = xin.shape[0] - self.M + 1
        for c in range(self.channels):
            col = np.ascontiguousarray(xin[:, c])
            win = np.lib.stride_tricks.sliding_window_view(col, self.M)
            for i in range(0, nout, self.chunk):
                v = np.abs(win[i:i + self.chunk] @ self.H).max()
                if v > self.peak[c]:
                    self.peak[c] = v

    def finish(self) -> np.ndarray:
        if self.H is not None:
            xin = np.concatenate([self.hist, np.zeros((self.M - 1, self.channels))], axis=0)
            self._run(xin)
            self.hist = xin[-(self.M - 1):]
        return self.peak.copy()
