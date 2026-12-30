#!/usr/bin/env python3
"""Compare refresh strategies on real hardware using a realistic frame-to-frame delta.

Three strategies, same visual result:
  full      - retransmit the whole frame every tick
  widgets   - upstream's model: one blit per widget bounding box, whether or not
              its pixels actually changed
  tiles     - composite the whole frame, diff against the last transmitted frame,
              blit only the tiles that actually differ
"""
from __future__ import annotations

import argparse
import statistics
import time

import numpy as np
import serial
from PIL import Image, ImageDraw, ImageFont

from bench_device import W, H, blit, cmd, find_port, set_orientation, to_rgb565_le, wake

FONT = "assets/fonts/jetbrains-mono/JetBrainsMono-Bold.ttf"

# A plausible 3.5" panel: 8 readouts, each a label plus a value that ticks.
WIDGETS = [
    ("CPU", 20, 30, 160, 44), ("GPU", 20, 90, 160, 44),
    ("RAM", 20, 150, 160, 44), ("DISK", 20, 210, 160, 44),
    ("TEMP", 20, 270, 160, 44), ("FAN", 20, 330, 160, 44),
    ("NET", 20, 390, 160, 44), ("PING", 180, 390, 120, 44),
]


def frame(values: list[int]) -> Image.Image:
    img = Image.new("RGB", (W, H), (14, 18, 28))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 26)
    fs = ImageFont.truetype(FONT, 12)
    for (label, x, y, w, h), v in zip(WIDGETS, values):
        d.text((x, y - 14), label, font=fs, fill=(120, 132, 150))
        d.text((x, y), f"{v:3d}%", font=f, fill=(255, 140, 0))
    # a gauge arc that moves with the first value
    d.arc([200, 30, 300, 130], 120, 120 + 300 * values[0] / 100, fill=(80, 200, 255), width=12)
    return img


def dirty_tiles(a: np.ndarray, b: np.ndarray, tile: int) -> list[tuple[int, int, int, int]]:
    """Tiles that differ between two frames. Returns (x, y, w, h) boxes."""
    th, tw = (H + tile - 1) // tile, (W + tile - 1) // tile
    out = []
    for ty in range(th):
        y0, y1 = ty * tile, min((ty + 1) * tile, H)
        for tx in range(tw):
            x0, x1 = tx * tile, min((tx + 1) * tile, W)
            if not np.array_equal(a[y0:y1, x0:x1], b[y0:y1, x0:x1]):
                out.append((x0, y0, x1 - x0, y1 - y0))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()

    base = [67, 50, 73, 44, 61, 38, 12, 24]
    tick = [68, 52, 73, 44, 62, 38, 19, 24]  # 5 of 8 readouts changed, gauge moved
    fa, fb = frame(base), frame(tick)
    na, nb = np.asarray(fa), np.asarray(fb)
    changed_px = int((na != nb).any(axis=2).sum())
    print(f"frame delta: {changed_px} pixels actually changed "
          f"({changed_px / (W * H) * 100:.2f}% of the panel)\n")

    port = args.port or find_port()
    ser = serial.Serial(port, 115200, timeout=1, write_timeout=30, rtscts=True)
    chunk = W * 8
    try:
        wake(ser)
        set_orientation(ser)
        blit(ser, fa, 0, 0, chunk)
        time.sleep(0.3)

        def timed(fn) -> float:
            ts = []
            for _ in range(args.repeats):
                blit(ser, fa, 0, 0, chunk)      # reset to frame A
                time.sleep(0.05)
                t0 = time.perf_counter(); fn(); ts.append(time.perf_counter() - t0)
            return statistics.median(ts)

        def strat_full():
            blit(ser, fb, 0, 0, chunk)

        def strat_widgets():
            for _, x, y, w, h in WIDGETS:
                blit(ser, fb.crop((x, y - 16, x + w, y - 16 + h)), x, y - 16, chunk)
            blit(ser, fb.crop((200, 30, 301, 131)), 200, 30, chunk)

        print(f"{'strategy':<28}{'bytes':>9}{'median ms':>12}{'vs full':>10}")
        print("-" * 59)
        t_full = timed(strat_full)
        print(f"{'full frame':<28}{W * H * 2:>9}{t_full * 1000:>12.1f}{'1.00x':>10}")

        wb = sum(w * h * 2 for _, _, _, w, h in WIDGETS) + 101 * 101 * 2
        t_w = timed(strat_widgets)
        print(f"{'per-widget boxes':<28}{wb:>9}{t_w * 1000:>12.1f}{t_full / t_w:>9.1f}x")

        for tile in (8, 16, 32, 64):
            boxes = dirty_tiles(na, nb, tile)
            tb = sum(w * h * 2 for _, _, w, h in boxes)

            def strat_tiles(bs=boxes):
                for x, y, w, h in bs:
                    blit(ser, fb.crop((x, y, x + w, y + h)), x, y, chunk)

            t = timed(strat_tiles)
            print(f"{'dirty tiles  ' + str(tile) + 'px  (' + str(len(boxes)) + ' blits)':<28}"
                  f"{tb:>9}{t * 1000:>12.1f}{t_full / t:>9.1f}x")

        print("\nbudget at 250 KB/s: 256000 bytes/s = 128000 pixels/s = "
              f"{128000 / (W * H) * 100:.0f}% of a full frame per second")
    finally:
        # Leave something clearly visible. A dark frame reads as a dead panel.
        from device_test import test_pattern
        blit(ser, test_pattern(), 0, 0, chunk)
        ser.close()


if __name__ == "__main__":
    main()
