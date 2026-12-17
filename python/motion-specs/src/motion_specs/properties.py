"""Supported tweenable properties, their value type and the unit of each component.

Written from the public Roblox API reference (create.roblox.com/docs: GuiObject,
TextLabel/TextButton/TextBox, ImageLabel/ImageButton, ScrollingFrame,
CanvasGroup, UIScale, UICorner, UIPadding, UIListLayout). A step names one of
these properties; the instance passed to ``Motion:play`` must have it (the
``classes`` column says which classes do).

Units drive the tolerance a value is judged with:
``px`` -> ``value_px``, ``unit`` (scale, transparency, 0-1 colour) ->
``value_unit``, ``deg`` -> ``value_deg``.
"""
from __future__ import annotations

from typing import NamedTuple


class PropertyInfo(NamedTuple):
    kind: str            # number | udim2 | udim | color3 | vector2
    units: tuple[str, ...]
    classes: str


_U2 = ("unit", "px", "unit", "px")
_UD = ("unit", "px")
_C3 = ("unit", "unit", "unit")

PROPERTIES: dict[str, PropertyInfo] = {
    # GuiObject
    "Position": PropertyInfo("udim2", _U2, "GuiObject"),
    "Size": PropertyInfo("udim2", _U2, "GuiObject"),
    "AnchorPoint": PropertyInfo("vector2", ("unit", "unit"), "GuiObject"),
    "Rotation": PropertyInfo("number", ("deg",), "GuiObject"),
    "BackgroundTransparency": PropertyInfo("number", ("unit",), "GuiObject"),
    "BackgroundColor3": PropertyInfo("color3", _C3, "GuiObject"),
    "BorderColor3": PropertyInfo("color3", _C3, "GuiObject"),
    # text objects
    "TextTransparency": PropertyInfo("number", ("unit",), "TextLabel, TextButton, TextBox"),
    "TextStrokeTransparency": PropertyInfo("number", ("unit",), "TextLabel, TextButton, TextBox"),
    "TextColor3": PropertyInfo("color3", _C3, "TextLabel, TextButton, TextBox"),
    "TextStrokeColor3": PropertyInfo("color3", _C3, "TextLabel, TextButton, TextBox"),
    "TextSize": PropertyInfo("number", ("px",), "TextLabel, TextButton, TextBox"),
    # image objects
    "ImageTransparency": PropertyInfo("number", ("unit",), "ImageLabel, ImageButton"),
    "ImageColor3": PropertyInfo("color3", _C3, "ImageLabel, ImageButton"),
    "ImageRectOffset": PropertyInfo("vector2", ("px", "px"), "ImageLabel, ImageButton"),
    "ImageRectSize": PropertyInfo("vector2", ("px", "px"), "ImageLabel, ImageButton"),
    "SliceScale": PropertyInfo("number", ("unit",), "ImageLabel, ImageButton"),
    # scrolling frame
    "CanvasPosition": PropertyInfo("vector2", ("px", "px"), "ScrollingFrame"),
    "ScrollBarImageTransparency": PropertyInfo("number", ("unit",), "ScrollingFrame"),
    "ScrollBarImageColor3": PropertyInfo("color3", _C3, "ScrollingFrame"),
    # canvas group
    "GroupTransparency": PropertyInfo("number", ("unit",), "CanvasGroup"),
    "GroupColor3": PropertyInfo("color3", _C3, "CanvasGroup"),
    # UI modifiers (play the motion on the modifier instance itself)
    "Scale": PropertyInfo("number", ("unit",), "UIScale"),
    "CornerRadius": PropertyInfo("udim", _UD, "UICorner"),
    "PaddingTop": PropertyInfo("udim", _UD, "UIPadding"),
    "PaddingBottom": PropertyInfo("udim", _UD, "UIPadding"),
    "PaddingLeft": PropertyInfo("udim", _UD, "UIPadding"),
    "PaddingRight": PropertyInfo("udim", _UD, "UIPadding"),
    "Padding": PropertyInfo("udim", _UD, "UIListLayout"),
}

UNIT_TOLERANCE_KEY = {"px": "value_px", "unit": "value_unit", "deg": "value_deg"}
