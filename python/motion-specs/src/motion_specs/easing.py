"""Expected easing curves for conformance.

(Robert Penner's published easing equations; attribution in THIRD_PARTY_NOTICES.md.)
Linear, Quad, Cubic, Sine, Back, Bounce and Elastic come from the TweenTrace
analyzer's public ``ease`` function (passed in by the caller, so this module
has no import of it). The four styles the analyzer does not cover (Quart,
Quint, Exponential, Circular) are written here from the commonly published
formulas.

INFERRED: Roblox does not publish its easing formulas (the Enum.EasingStyle
page lists names only, checked 2026-12-16). Back, Elastic and Exponential
constants in particular may differ from the engine's; conform reports which
source was used, and the engine's own ``TweenService:GetValue`` is the ground
truth when a runner records it.
"""
from __future__ import annotations

import math
from typing import Callable

OWN_STYLES = ("Quart", "Quint", "Exponential", "Circular")
INFERRED_CONSTANT_STYLES = ("Back", "Elastic", "Exponential")


def _in(style: str, t: float) -> float:
    if style == "Quart":
        return t ** 4
    if style == "Quint":
        return t ** 5
    if style == "Exponential":
        return 0.0 if t <= 0.0 else 2.0 ** (10.0 * t - 10.0)
    if style == "Circular":
        return 1.0 - math.sqrt(max(0.0, 1.0 - t * t))
    raise ValueError(style)


def own_ease(alpha: float, style: str, direction: str) -> float:
    t = min(max(float(alpha), 0.0), 1.0)
    if t >= 1.0:
        return 1.0
    if direction == "In":
        return _in(style, t)
    if direction == "Out":
        return 1.0 - _in(style, 1.0 - t)
    if direction == "InOut":
        return _in(style, 2.0 * t) / 2.0 if t < 0.5 else 1.0 - _in(style, 2.0 - 2.0 * t) / 2.0
    raise ValueError(direction)


def make_ease(analyzer_ease: Callable[[float, str, str], float]) -> Callable[[float, str, str], float]:
    """An ease(alpha, style, direction) covering all 11 Roblox styles."""

    def ease(alpha: float, style: str, direction: str) -> float:
        if style in OWN_STYLES:
            return own_ease(alpha, style, direction)
        return float(analyzer_ease(alpha, style, direction))

    return ease


def source_of(style: str) -> str:
    return "motion_specs" if style in OWN_STYLES else "tweentrace_analyzer"
