"""The streamer must reproduce every frame exactly on a simulated panel.

This is the oracle the hardware cannot give us: apply the blits the streamer
emits to a virtual framebuffer and compare against the frame that should be
showing. Any divergence is a dropped or misplaced update.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.backend.device.rev_a import FrameStreamer, to_rgb565
from app.backend.model.panel import Panel
from app.backend.render.compositor import Compositor
from app.backend.sensors import stub

ROOT = Path(__file__).resolve().parents[1]


class VirtualPanel:
    """Applies blits the way the device is specified to."""

    def __init__(self, w: int, h: int) -> None:
        self.buf = np.zeros((h, w), dtype="<u2")

    def blit_many(self, rects, src) -> int:
        total = 0
        for x, y, w, h in rects:
            self.buf[y:y + h, x:x + w] = src[y:y + h, x:x + w]
            total += w * h * 2 + 6
        return total


@pytest.mark.parametrize("name", ["demo.panel.yaml", "diagnostic.panel.yaml"])
def test_streamed_frames_match_exactly(name):
    """Gradients, alpha, shadows and antialiased text included."""
    panel = Panel.from_yaml((ROOT / "examples" / name).read_text(encoding="utf-8"))
    comp = Compositor(panel, base_dir=ROOT / "examples")
    w, h = panel.canvas.resolve()
    vp = VirtualPanel(w, h)
    streamer = FrameStreamer(vp)

    for i in range(25):
        img = comp.frame(stub.snapshot(i * 0.37))
        expected = to_rgb565(np.asarray(img.convert("RGB")))
        streamer.update(img)
        wrong = int((vp.buf != expected).sum())
        assert wrong == 0, f"{name} frame {i}: {wrong} pixels differ from the frame sent"


def test_reset_repaints_everything():
    """force_full must restore a panel whose contents drifted."""
    panel = Panel.from_yaml((ROOT / "examples" / "diagnostic.panel.yaml")
                            .read_text(encoding="utf-8"))
    comp = Compositor(panel, base_dir=ROOT / "examples")
    vp = VirtualPanel(320, 480)
    streamer = FrameStreamer(vp)
    streamer.update(comp.frame(stub.snapshot(0)))

    vp.buf[100:200, 50:150] = 0xF81F      # corrupt the panel behind our back
    img = comp.frame(stub.snapshot(0))
    expected = to_rgb565(np.asarray(img.convert("RGB")))

    streamer.update(img)
    assert (vp.buf != expected).sum() > 0, "an incremental push cannot know about drift"

    streamer.reset()
    streamer.update(img)
    assert (vp.buf != expected).sum() == 0, "reset must repaint every pixel"
