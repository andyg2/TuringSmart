"""Dirty-rect streaming. No hardware: a fake display records what was sent."""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from app.backend.device.rev_a import FrameStreamer, to_rgb565


class FakeDisplay:
    """Stands in for the panel and records every blit."""

    def __init__(self) -> None:
        self.calls: list[list[tuple[int, int, int, int]]] = []

    def blit_many(self, rects, frame) -> int:
        self.calls.append(list(rects))
        return sum(w * h * 2 + 6 for _, _, w, h in rects)


def solid(w: int, h: int, colour: tuple[int, int, int]) -> Image.Image:
    return Image.new("RGB", (w, h), colour)


@pytest.fixture
def pair():
    d = FakeDisplay()
    return d, FrameStreamer(d)


def test_first_frame_is_sent_whole(pair):
    d, s = pair
    rects, _ = s.update(solid(64, 48, (10, 20, 30)))
    assert rects == 1
    assert d.calls[0] == [(0, 0, 64, 48)]


def test_identical_frame_sends_nothing(pair):
    d, s = pair
    img = solid(64, 48, (10, 20, 30))
    s.update(img)
    rects, sent = s.update(img.copy())
    assert (rects, sent) == (0, 0)
    assert len(d.calls) == 1, "a second blit was issued for an unchanged frame"


def test_only_the_changed_region_is_sent(pair):
    d, s = pair
    a = solid(96, 96, (0, 0, 0))
    s.update(a)
    b = a.copy()
    for y in range(40, 52):
        for x in range(30, 45):
            b.putpixel((x, y), (255, 255, 255))
    s.update(b)
    sent = d.calls[1]
    assert len(sent) == 1, f"expected one merged rect, got {sent}"
    x, y, w, h = sent[0]
    # snapped out to the 3px tile grid, so it covers the change and little else
    assert x <= 30 and y <= 40
    assert x + w >= 45 and y + h >= 52
    assert w <= 18 and h <= 15, "rect is far larger than the change"


def test_adjacent_tiles_merge_into_one_rect(pair):
    """A horizontal band must not arrive as dozens of 3px rectangles."""
    d, s = pair
    a = solid(120, 60, (0, 0, 0))
    s.update(a)
    b = a.copy()
    for y in range(20, 26):
        for x in range(0, 120):
            b.putpixel((x, y), (255, 0, 0))
    s.update(b)
    assert len(d.calls[1]) == 1, f"band should merge to one rect, got {len(d.calls[1])}"
    # Snapped out to whatever the tile grid is, so assert the shape, not numbers
    # that would have to be edited every time the tile size is re-tuned.
    x, y, w, h = d.calls[1][0]
    t = FrameStreamer.TILE
    assert (x, w) == (0, 120), "a full-width band must stay full width"
    assert y <= 20 and y + h >= 26, "rect must cover the changed rows"
    assert h <= 6 + t, "rect is much taller than the change"


def test_separate_regions_stay_separate(pair):
    d, s = pair
    a = solid(120, 60, (0, 0, 0))
    s.update(a)
    b = a.copy()
    b.putpixel((5, 5), (255, 255, 255))
    b.putpixel((110, 50), (255, 255, 255))
    s.update(b)
    assert len(d.calls[1]) == 2


def test_reset_forces_a_full_frame(pair):
    d, s = pair
    img = solid(64, 48, (1, 2, 3))
    s.update(img)
    s.reset()
    rects, _ = s.update(img.copy())
    assert rects == 1 and d.calls[-1] == [(0, 0, 64, 48)]


def test_resize_forces_a_full_frame(pair):
    d, s = pair
    s.update(solid(64, 48, (1, 2, 3)))
    rects, _ = s.update(solid(80, 48, (1, 2, 3)))
    assert d.calls[-1] == [(0, 0, 80, 48)]


def test_rgb565_is_little_endian_16_bit():
    px = to_rgb565(np.array([[[255, 0, 0], [0, 255, 0], [0, 0, 255]]], dtype=np.uint8))
    assert px.dtype == np.uint16
    assert px.tolist() == [[0xF800, 0x07E0, 0x001F]]
