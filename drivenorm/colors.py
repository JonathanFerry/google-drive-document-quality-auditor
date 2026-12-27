"""Colors as #rrggbb, and the colors Google's own picker offers."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

_PICKER = """
000000 434343 666666 999999 b7b7b7 cccccc d9d9d9 efefef f3f3f3 ffffff
980000 ff0000 ff9900 ffff00 00ff00 00ffff 4a86e8 0000ff 9900ff ff00ff
e6b8af f4cccc fce5cd fff2cc d9ead3 d0e0e3 c9daf8 cfe2f3 d9d2e9 ead1dc
dd7e6b ea9999 f9cb9c ffe599 b6d7a8 a2c4c9 a4c2f4 9fc5e8 b4a7d6 d5a6bd
cc4125 e06666 f6b26b ffd966 93c47d 76a5af 6d9eeb 6fa8dc 8e7cc3 c27ba0
a61c00 cc0000 e69138 f1c232 6aa84f 45818e 3c78d8 3d85c6 674ea7 a64d79
85200c 990000 b45f06 bf9000 38761d 134f5c 1155cc 0b5394 351c75 741b47
5b0f00 660000 783f04 7f6000 274e13 0c343d 1c4587 073763 20124d 4c1130
"""
# The theme row of the picker in a new spreadsheet.
_THEME = "4285f4 ea4335 fbbc04 34a853 ff6d01 46bdc6"

# The other colors of the theme that a new presentation has.
_SLIDES_THEME = "595959 eeeeee 212121 78909c ffab40 0097a7 eeff41"

GOOGLE_PALETTE = frozenset("#" + c for c in (_PICKER + _THEME).split())
GOOGLE_THEMES = GOOGLE_PALETTE | {"#" + c for c in _SLIDES_THEME.split()}


def _lab(color: str) -> tuple[float, float, float]:
    """CIE L*a*b*, where equal distances look about equally different."""
    r, g, b = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    )
    x, y, z = (
        t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
        for t in (
            (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047,
            0.2126 * r + 0.7152 * g + 0.0722 * b,
            (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883,
        )
    )
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


@lru_cache(maxsize=4096)
def nearest(color: str, among: frozenset[str] = GOOGLE_PALETTE) -> str:
    """The color that looks most like this one. #00b050, Office's green, gives #34a853."""
    here = _lab(color)
    return min(
        sorted(among), key=lambda c: sum((a - b) ** 2 for a, b in zip(here, _lab(c), strict=True))
    )


# Slides also calls these by what they are used for.
SAME_IN_THEME = {"TEXT1": "DARK1", "TEXT2": "DARK2", "BACKGROUND1": "LIGHT1",
                 "BACKGROUND2": "LIGHT2"}  # fmt: skip


def theme_name(color: Any) -> str:
    """ "ACCENT1" for a color that is given by its place in the theme, or ""."""
    color = color or {}
    color = color.get("color") or color.get("opaqueColor") or color
    return str(color.get("themeColor", ""))


def unresolved(color: Any, scheme: dict[str, str], what: str) -> str:
    """Why this is no color that Google's picker names, or "". A color given by its place in
    the theme is looked up there."""
    name = theme_name(color)
    if not name:
        return ""
    value = scheme.get(name) or scheme.get(SAME_IN_THEME.get(name, ""))
    if value is None:
        return f"{what} color {name} is not defined in the theme"
    return "" if value in GOOGLE_THEMES else f"{what} color {value} from the theme"


def from_google(color: dict[str, Any] | None) -> str | None:
    """A color from the Docs, Sheets or Slides API. Channels that are 0 are left out by
    the API, so ``{"rgbColor": {}}`` is black, and no color at all is ``None``."""
    if not color:
        return None
    color = color.get("color") or color.get("opaqueColor") or color
    if "themeColor" in color:
        return None  # a theme color is Google's own
    rgb = color.get("rgbColor")
    if rgb is None:
        return None
    return "#" + "".join(f"{round(rgb.get(c, 0) * 255):02x}" for c in ("red", "green", "blue"))
