"""Built-in 5x7 bitmap font for contact-sheet labels: digits, '.', ':', 's' and '-'. No OS font files."""
from __future__ import annotations

import numpy as np

_GLYPHS = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    "s": ["00000", "00000", "01111", "10000", "01110", "00001", "11110"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    " ": ["00000"] * 7,
}
GLYPH_W, GLYPH_H = 5, 7
_BITMAPS = {k: np.array([[c == "1" for c in row] for row in v], dtype=bool) for k, v in _GLYPHS.items()}


def text_size(text: str, scale: int = 2) -> tuple[int, int]:
    """(width, height) in pixels of `text` drawn at `scale`, with one pixel column of spacing per glyph."""
    return len(text) * (GLYPH_W + 1) * scale, GLYPH_H * scale


def draw_text(img: np.ndarray, text: str, x: int, y: int, color=(255, 255, 255), scale: int = 2) -> None:
    """Draw `text` into img (h, w) or (h, w, 3) at (x, y), clipped to the image. Unknown characters are skipped."""
    h, w = img.shape[:2]
    cx = x
    for ch in text:
        bm = _BITMAPS.get(ch)
        if bm is not None:
            big = np.kron(bm, np.ones((scale, scale), dtype=bool))
            gh, gw = big.shape
            x0, y0 = max(cx, 0), max(y, 0)
            x1, y1 = min(cx + gw, w), min(y + gh, h)
            if x1 > x0 and y1 > y0:
                sub = big[y0 - y:y1 - y, x0 - cx:x1 - cx]
                region = img[y0:y1, x0:x1]
                if img.ndim == 2:
                    region[sub] = color if np.isscalar(color) else int(np.mean(color))
                else:
                    region[sub] = color
        cx += (GLYPH_W + 1) * scale


def format_time(t: float) -> str:
    """Label text: seconds with 4 decimals; minutes as m:ss.ssss from 60 s; trailing 's'."""
    sign = "-" if t < 0 else ""
    a = round(abs(t), 4)
    if a < 60:
        return f"{sign}{a:.4f}s"
    m = int(a // 60)
    return f"{sign}{m}:{a - 60 * m:07.4f}s"
