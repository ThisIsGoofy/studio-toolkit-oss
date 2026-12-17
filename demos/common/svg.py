"""Tiny SVG builder for the demo charts (hand-written, no libraries)."""
from __future__ import annotations

import html
from typing import Iterable


class Svg:
    def __init__(self, w: int, h: int, title: str = "") -> None:
        self.w, self.h = w, h
        self.parts: list[str] = []
        if title:
            self.parts.append(f"<title>{html.escape(title)}</title>")

    def add(self, s: str) -> None:
        self.parts.append(s)

    def line(self, x1, y1, x2, y2, color="#888", width=1.0, dash: str | None = None, opacity=1.0) -> None:
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" '
                 f'stroke-width="{width}" stroke-opacity="{opacity}"{d}/>')

    def rect(self, x, y, w, h, fill="#ccc", stroke="none", opacity=1.0, rx=0, title: str | None = None) -> None:
        t = f"<title>{html.escape(title)}</title>" if title else ""
        self.add(f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(w, 0):.2f}" height="{max(h, 0):.2f}" fill="{fill}" '
                 f'stroke="{stroke}" fill-opacity="{opacity}" rx="{rx}">{t}</rect>')

    def circle(self, x, y, r, fill="#000", stroke="none", title: str | None = None) -> None:
        t = f"<title>{html.escape(title)}</title>" if title else ""
        self.add(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{fill}" stroke="{stroke}">{t}</circle>')

    def polyline(self, pts: Iterable[tuple[float, float]], color="#000", width=2.0, dash: str | None = None) -> None:
        p = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<polyline points="{p}" fill="none" stroke="{color}" stroke-width="{width}"'
                 f' stroke-linejoin="round"{d}/>')

    def text(self, x, y, s: str, size=12, color="#1d2330", anchor="start", weight="normal") -> None:
        self.add(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
                 f'font-weight="{weight}" font-family="system-ui,Segoe UI,sans-serif">{html.escape(s)}</text>')

    def render(self) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
                f'width="{self.w}" height="{self.h}">' + "".join(self.parts) + "</svg>")


def nice_ticks(lo: float, hi: float, n: int = 8) -> list[float]:
    import math
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw), default=raw)
    start = math.ceil(lo / step) * step
    out = []
    v = start
    while v <= hi + 1e-9:
        out.append(round(v, 10))
        v += step
    return out
