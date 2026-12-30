"""Ordered dithering: it must help gradients without costing incremental updates.

The dither pattern depends only on absolute pixel position. That is the whole
design: an error-diffused dither would change every pixel downstream of any
change, so one moving gauge would dirty the entire panel and the dirty-rect
transmission would collapse back to full frames.
"""
from __future__ import annotations

import numpy as np
import pytest

import app.backend.device.rev_a as rev
from app.backend.device.rev_a import to_rgb565


def ramp(w: int = 512, h: int = 64) -> np.ndarray:
    a = np.zeros((h, w, 3), np.uint8)
    a[:, :, 0] = np.linspace(0, 120, w, dtype=np.uint8)[None, :]
    a[:, :, 2] = np.linspace(60, 255, w, dtype=np.uint8)[None, :]
    return a


def shown(v: np.ndarray) -> np.ndarray:
    """Expand 565 back to 8-bit, i.e. what the panel displays."""
    r, g, b = (v >> 11) & 31, (v >> 5) & 63, v & 31
    return np.dstack([(r << 3) | (r >> 2), (g << 2) | (g >> 4),
                      (b << 3) | (b >> 2)]).astype(np.float32)


def local_mean(a: np.ndarray, k: int = 4) -> np.ndarray:
    c = np.cumsum(np.cumsum(a.astype(np.float64), 0), 1)
    c = np.pad(c, ((1, 0), (1, 0), (0, 0)))
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def test_dither_is_deterministic():
    """Same pixels in, same bytes out. Anything else breaks the diff."""
    a = ramp()
    assert np.array_equal(to_rgb565(a, dither=True), to_rgb565(a, dither=True))


def test_dither_depends_only_on_position():
    """Changing one pixel must not alter any other pixel's output."""
    a = ramp()
    before = to_rgb565(a, dither=True)
    b = a.copy()
    b[10, 10] = (255, 255, 255)
    after = to_rgb565(b, dither=True)
    differing = np.argwhere(before != after)
    assert differing.tolist() == [[10, 10]], "a single pixel change rippled outwards"


def test_dither_improves_a_gradient():
    a = ramp()
    err = {d: np.abs(local_mean(shown(to_rgb565(a, dither=d))) - local_mean(a)).mean()
           for d in (False, True)}
    assert err[True] < err[False], f"dither made the ramp worse: {err}"


def test_undithered_is_exact_truncation():
    a = ramp()
    v = to_rgb565(a, dither=False)
    expected = ((a[:, :, 0].astype(np.uint16) >> 3) << 11) | \
               ((a[:, :, 1].astype(np.uint16) >> 2) << 5) | (a[:, :, 2].astype(np.uint16) >> 3)
    assert np.array_equal(v, expected.astype("<u2"))


@pytest.mark.parametrize("colour,expect", [
    ((255, 0, 0), 0xF800), ((0, 255, 0), 0x07E0), ((0, 0, 255), 0x001F),
    ((0, 0, 0), 0x0000), ((255, 255, 255), 0xFFFF),
])
def test_dither_never_shifts_pure_endpoints(colour, expect):
    """Saturated and black pixels must not be dithered off their value."""
    a = np.full((16, 16, 3), colour, np.uint8)
    v = to_rgb565(a, dither=True)
    assert (v == expect).all(), f"{colour} drifted under dithering"


def test_dither_barely_changes_the_dirty_area():
    """The point of ordered dithering: incremental updates stay cheap."""
    from pathlib import Path

    from app.backend.device.rev_a import FrameStreamer
    from app.backend.model.panel import Panel
    from app.backend.render.compositor import Compositor
    from app.backend.sensors import stub

    root = Path(__file__).resolve().parents[1]
    panel = Panel.from_yaml((root / "examples" / "diagnostic.panel.yaml")
                            .read_text(encoding="utf-8"))
    comp = Compositor(panel, base_dir=root / "examples")
    frames = [comp.frame(stub.snapshot(i * 0.37)) for i in range(8)]

    class Sink:
        def blit_many(self, rects, src):
            return sum(w * h * 2 + 6 for _, _, w, h in rects)

    counts = {}
    original = rev.DITHER
    try:
        for d in (False, True):
            rev.DITHER = d
            s = FrameStreamer(Sink())
            s.update(frames[0])
            counts[d] = max(s.update(f)[1] for f in frames[1:])
    finally:
        rev.DITHER = original

    growth = counts[True] / counts[False]
    assert growth < 1.25, f"dithering inflated the update by {growth:.2f}x"
