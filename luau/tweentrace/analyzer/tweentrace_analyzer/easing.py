"""Cross-check easing curves (Robert Penner's published easing equations; see THIRD_PARTY_NOTICES.md).

These are the commonly published formulas, written from public descriptions.
Roblox's exact constants (Back overshoot, Elastic period, InOut variants) are
not stated on the TweenService pages, so this module is a CROSS-CHECK only:
the analyzer's value errors always use the engine's own values
(TweenService:GetValue, emitted by the runner) when they are present.
"""
from __future__ import annotations

import math

_C1 = 1.70158
_C2 = _C1 * 1.525
_C3 = _C1 + 1.0
_C4 = (2.0 * math.pi) / 3.0
_C5 = (2.0 * math.pi) / 4.5

STYLES = ("Linear", "Quad", "Cubic", "Back", "Bounce", "Elastic", "Sine")
DIRECTIONS = ("In", "Out", "InOut")


def _bounce_out(t: float) -> float:
    n1, d1 = 7.5625, 2.75
    if t < 1.0 / d1:
        return n1 * t * t
    if t < 2.0 / d1:
        t -= 1.5 / d1
        return n1 * t * t + 0.75
    if t < 2.5 / d1:
        t -= 2.25 / d1
        return n1 * t * t + 0.9375
    t -= 2.625 / d1
    return n1 * t * t + 0.984375


def ease(alpha: float, style: str, direction: str) -> float:
    """Eased value for alpha in [0, 1] (clamped)."""
    t = min(max(float(alpha), 0.0), 1.0)
    if style not in STYLES or direction not in DIRECTIONS:
        raise ValueError(f"unknown easing {style} {direction}")
    if style == "Linear":
        return t
    if style == "Quad":
        if direction == "In":
            return t * t
        if direction == "Out":
            return 1.0 - (1.0 - t) ** 2
        return 2.0 * t * t if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 2 / 2.0
    if style == "Cubic":
        if direction == "In":
            return t ** 3
        if direction == "Out":
            return 1.0 - (1.0 - t) ** 3
        return 4.0 * t ** 3 if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0
    if style == "Sine":
        if direction == "In":
            return 1.0 - math.cos(t * math.pi / 2.0)
        if direction == "Out":
            return math.sin(t * math.pi / 2.0)
        return -(math.cos(math.pi * t) - 1.0) / 2.0
    if style == "Back":
        if direction == "In":
            return _C3 * t ** 3 - _C1 * t * t
        if direction == "Out":
            return 1.0 + _C3 * (t - 1.0) ** 3 + _C1 * (t - 1.0) ** 2
        if t < 0.5:
            return ((2.0 * t) ** 2 * ((_C2 + 1.0) * 2.0 * t - _C2)) / 2.0
        return ((2.0 * t - 2.0) ** 2 * ((_C2 + 1.0) * (t * 2.0 - 2.0) + _C2) + 2.0) / 2.0
    if style == "Bounce":
        if direction == "In":
            return 1.0 - _bounce_out(1.0 - t)
        if direction == "Out":
            return _bounce_out(t)
        return (1.0 - _bounce_out(1.0 - 2.0 * t)) / 2.0 if t < 0.5 else (1.0 + _bounce_out(2.0 * t - 1.0)) / 2.0
    # Elastic
    if t == 0.0 or t == 1.0:
        return t
    if direction == "In":
        return -(2.0 ** (10.0 * t - 10.0)) * math.sin((t * 10.0 - 10.75) * _C4)
    if direction == "Out":
        return 2.0 ** (-10.0 * t) * math.sin((t * 10.0 - 0.75) * _C4) + 1.0
    if t < 0.5:
        return -(2.0 ** (20.0 * t - 10.0) * math.sin((20.0 * t - 11.125) * _C5)) / 2.0
    return (2.0 ** (-20.0 * t + 10.0) * math.sin((20.0 * t - 11.125) * _C5)) / 2.0 + 1.0
