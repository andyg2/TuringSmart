"""Translation from the panel format's style objects into Skia paints."""
from __future__ import annotations

import functools
import math
import os
from pathlib import Path

import skia

from ..model.style import Fill, GradientFill, Shadow, SolidFill, Stroke, parse_color

# In a PyInstaller bundle the source tree is gone, so the asset root has to be
# redirectable. The exported runtime calls set_asset_dir() with its own folder.
ASSETS = Path(os.environ.get("TURINGSMART_ASSETS")
               or Path(__file__).resolve().parents[3] / "assets")
FONT_DIR = ASSETS / "fonts"


def set_asset_dir(path: "Path | str") -> None:
    global ASSETS, FONT_DIR
    ASSETS = Path(path)
    FONT_DIR = ASSETS / "fonts"
    typeface.cache_clear()

_CAPS = {"butt": skia.Paint.kButt_Cap, "round": skia.Paint.kRound_Cap,
         "square": skia.Paint.kSquare_Cap}
_JOINS = {"miter": skia.Paint.kMiter_Join, "round": skia.Paint.kRound_Join,
          "bevel": skia.Paint.kBevel_Join}


def cap_style(name: str):
    return _CAPS[name]


def color(hex_str: str) -> int:
    r, g, b, a = parse_color(hex_str)
    return skia.Color(r, g, b, a)


@functools.lru_cache(maxsize=64)
def typeface(rel_path: str) -> skia.Typeface:
    """Load a font by path relative to assets/fonts."""
    full = FONT_DIR / rel_path
    if not full.exists():
        raise FileNotFoundError(f"font not found: {rel_path} (looked in {FONT_DIR})")
    tf = skia.Typeface.MakeFromFile(str(full))
    if tf is None:
        raise ValueError(f"could not load font: {rel_path}")
    return tf


def font(rel_path: str, size: float) -> skia.Font:
    f = skia.Font(typeface(rel_path), size)
    f.setSubpixel(True)
    f.setEdging(skia.Font.Edging.kAntiAlias)
    return f


# Fonts a diagnostic can fall back on, best first. Skia's own default typeface
# is deprecated upstream and warns, so prefer something that actually ships.
_FALLBACKS = ("roboto/Roboto-Regular.ttf", "roboto-mono/RobotoMono-Regular.ttf",
              "jetbrains-mono/JetBrainsMono-Regular.ttf")


@functools.lru_cache(maxsize=8)
def fallback_font(size: float) -> skia.Font:
    """A font for messages drawn by the renderer itself, needing no panel asset.

    Used for the placeholder that stands in for a missing picture, which has to
    work even when the panel names no font at all.
    """
    for rel in _FALLBACKS:
        if (FONT_DIR / rel).exists():
            return font(rel, size)
    return skia.Font(None, size)      # last resort; warns, but still draws


def _shader(fill: GradientFill, rect: skia.Rect) -> skia.Shader:
    colors = [color(s.color) for s in fill.stops]
    positions = [s.at for s in fill.stops]
    cx = rect.left() + rect.width() * fill.center[0]
    cy = rect.top() + rect.height() * fill.center[1]

    if fill.type == "linear":
        # angle 0 points left to right; measured clockwise in screen space
        rad = math.radians(fill.angle)
        half = max(rect.width(), rect.height()) / 2
        dx, dy = math.cos(rad) * half, math.sin(rad) * half
        return skia.GradientShader.MakeLinear(
            points=[(cx - dx, cy - dy), (cx + dx, cy + dy)],
            colors=colors, positions=positions)
    if fill.type == "radial":
        radius = max(rect.width(), rect.height()) / 2
        return skia.GradientShader.MakeRadial(
            center=(cx, cy), radius=radius, colors=colors, positions=positions)
    return skia.GradientShader.MakeSweep(cx=cx, cy=cy, colors=colors, positions=positions)


def fill_paint(fill: Fill, rect: skia.Rect, *, alpha: float = 1.0) -> skia.Paint:
    p = skia.Paint(AntiAlias=True, Style=skia.Paint.kFill_Style)
    if isinstance(fill, SolidFill):
        p.setColor(color(fill.color))
    else:
        p.setShader(_shader(fill, rect))
    if alpha < 1.0:
        p.setAlphaf(p.getAlphaf() * alpha)
    return p


def stroke_paint(stroke: Stroke, rect: skia.Rect, *, alpha: float = 1.0) -> skia.Paint:
    p = fill_paint(stroke.fill, rect, alpha=alpha)
    p.setStyle(skia.Paint.kStroke_Style)
    p.setStrokeWidth(stroke.width)
    p.setStrokeCap(_CAPS[stroke.cap])
    p.setStrokeJoin(_JOINS[stroke.join])
    return p


def with_shadow(paint: skia.Paint, shadow: Shadow | None) -> skia.Paint:
    """Attach a drop shadow. Skia blur sigma is roughly radius/2."""
    if shadow is None:
        return paint
    paint.setImageFilter(skia.ImageFilters.DropShadow(
        shadow.dx, shadow.dy, shadow.blur / 2, shadow.blur / 2, color(shadow.color)))
    return paint
