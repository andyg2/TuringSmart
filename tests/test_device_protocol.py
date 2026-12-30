"""Wire-level rules that cost real debugging time to find.

The panel accepts a command concatenated with its pixel data at full speed and
silently never draws it, so nothing but a test can stop this regressing: no
exception is raised and throughput is unchanged. It is only visible on the glass.
"""
from __future__ import annotations

import numpy as np
import pytest

from app.backend.device.rev_a import DISPLAY_BITMAP, Display, command, to_rgb565


class RecordingSerial:
    """Captures each write separately, which is the whole point here."""

    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.flushes = 0

    def write(self, data) -> int:
        self.writes.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        self.flushes += 1

    def close(self) -> None:
        pass


@pytest.fixture
def display(monkeypatch):
    d = Display.__new__(Display)
    d.width, d.height, d.brightness = 320, 480, 50
    d._ser = RecordingSerial()
    return d


def frame(w: int, h: int) -> np.ndarray:
    return to_rgb565(np.zeros((h, w, 3), dtype=np.uint8))


def test_command_is_written_separately_from_pixels(display):
    """The bug: one write of command+data is accepted and never drawn."""
    display.blit_many([(0, 0, 4, 2)], frame(320, 480))
    writes = display._ser.writes
    assert len(writes) == 2, f"expected a command write then a data write, got {len(writes)}"
    assert len(writes[0]) == 6, "first write must be the bare 6-byte command"
    assert writes[0] == command(0, 0, 3, 1, DISPLAY_BITMAP)
    assert len(writes[1]) == 4 * 2 * 2, "second write must be exactly the pixels"


def test_no_write_ever_mixes_command_and_data(display):
    """Each rectangle contributes exactly one 6-byte write and one data write."""
    rects = [(0, 0, 4, 2), (10, 10, 6, 3), (40, 7, 2, 2)]
    display.blit_many(rects, frame(320, 480))
    writes = display._ser.writes
    assert len(writes) == 2 * len(rects)
    for i, (x, y, w, h) in enumerate(rects):
        head, data = writes[2 * i], writes[2 * i + 1]
        assert head == command(x, y, x + w - 1, y + h - 1, DISPLAY_BITMAP)
        assert len(data) == w * h * 2
        assert len(head) == 6


def test_rect_is_flushed_once_per_update(display):
    display.blit_many([(0, 0, 4, 2), (8, 8, 4, 2)], frame(320, 480))
    assert display._ser.flushes == 1, "batch should flush once, not per rectangle"


def test_byte_count_includes_the_commands(display):
    sent = display.blit_many([(0, 0, 4, 2), (8, 8, 4, 2)], frame(320, 480))
    assert sent == sum(len(w) for w in display._ser.writes)
    assert sent == 2 * (6 + 4 * 2 * 2)


def test_command_rect_is_inclusive(display):
    """DISPLAY_BITMAP takes an inclusive end coordinate, not a width."""
    display.blit_many([(0, 0, 320, 480)], frame(320, 480))
    assert display._ser.writes[0] == command(0, 0, 319, 479, DISPLAY_BITMAP)


def test_merging_never_wastes_pixels():
    """GAP 0 was the measured optimum; raising it silently costs bandwidth."""
    from app.backend.device.rev_a import FrameStreamer
    assert FrameStreamer.GAP == 0
