"""Guard against red and blue being swapped on readback.

skia-python's Surface.toarray() returns the surface's native layout, which is
BGRA on this platform. Omitting colorType produces an image that looks fine
structurally and is completely wrong in colour. This has caught us twice.
"""
from __future__ import annotations

import sys
from pathlib import Path

import skia

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.backend.model.panel import Panel
from app.backend.render.compositor import Compositor
from app.backend.sensors.base import Snapshot

ORANGE = (255, 140, 0)  # asymmetric in R and B, so a swap is unmissable


def test_raw_toarray_is_native_order_not_rgba():
    """Documents the trap itself, so the reason for colorType stays visible."""
    surface = skia.Surface(4, 4)
    with surface as canvas:
        canvas.clear(skia.Color(*ORANGE))
    native = tuple(int(v) for v in surface.toarray()[0, 0][:3])
    rgba = tuple(int(v) for v in
                 surface.toarray(colorType=skia.kRGBA_8888_ColorType)[0, 0][:3])
    assert rgba == ORANGE
    assert native == ORANGE[::-1], "platform layout changed; revisit readback"


def test_compositor_preserves_rgb_order():
    panel = Panel.model_validate({
        "canvas": {"width": 8, "height": 8, "background": "#ff8c00"},
        "layers": [],
    })
    img = Compositor(panel).frame(Snapshot())
    assert img.mode == "RGBA"
    assert img.getpixel((4, 4))[:3] == ORANGE


def test_layer_colour_survives_compositing():
    panel = Panel.model_validate({
        "canvas": {"width": 16, "height": 16, "background": "#000000"},
        "layers": [{"id": "r", "type": "rect", "at": {"x": 0, "y": 0},
                    "size": {"w": 16, "h": 16}, "fill": "#ff8c00"}],
    })
    assert Compositor(panel).frame(Snapshot()).getpixel((8, 8))[:3] == ORANGE
