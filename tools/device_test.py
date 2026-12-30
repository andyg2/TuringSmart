#!/usr/bin/env python3
"""Wake a Turing rev A panel and show an unmistakable test pattern.

Also useful as a recovery tool: the benchmarks leave a very dark frame on
screen, which at low brightness is indistinguishable from a blank panel.

Usage: python tools/device_test.py [--brightness 50] [--reset]
"""
from __future__ import annotations

import argparse
import time

import numpy as np
import serial
from PIL import Image, ImageDraw, ImageFont

from bench_device import W, H, blit, cmd, find_port, set_orientation

SCREEN_ON, SCREEN_OFF, SET_BRIGHTNESS, RESET, CLEAR = 109, 108, 110, 101, 102
FONT = "assets/fonts/jetbrains-mono/JetBrainsMono-Bold.ttf"


def send(ser: serial.Serial, c: int, x: int = 0, y: int = 0, ex: int = 0, ey: int = 0) -> None:
    ser.write(cmd(x, y, ex, ey, c))
    ser.flush()


def set_brightness(ser: serial.Serial, percent: int) -> None:
    """Device scale is inverted: 0 is brightest, 255 is darkest."""
    level = int(255 - (max(0, min(100, percent)) / 100) * 255)
    send(ser, SET_BRIGHTNESS, x=level)


def test_pattern() -> Image.Image:
    """Bright, high contrast, obviously synthetic. Hard to mistake for noise."""
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    bars = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255)]
    bw = W // len(bars)
    for i, c in enumerate(bars):
        d.rectangle([i * bw, 0, (i + 1) * bw, 120], fill=c)
    d.rectangle([0, 120, W, 180], fill=(0, 0, 0))
    f = ImageFont.truetype(FONT, 30)
    fs = ImageFont.truetype(FONT, 15)
    d.text((W // 2, 150), "TURINGSMART", font=f, fill=(255, 255, 255), anchor="mm")
    # greyscale ramp: shows whether RGB565 banding is visible
    for i in range(16):
        v = int(i * 255 / 15)
        d.rectangle([i * (W // 16), 190, (i + 1) * (W // 16), 250], fill=(v, v, v))
    d.text((W // 2, 275), "if you can read this,", font=fs, fill=(0, 0, 0), anchor="mm")
    d.text((W // 2, 297), "the link works", font=fs, fill=(0, 0, 0), anchor="mm")
    # corner markers prove the full canvas is addressed and oriented correctly
    for (cx, cy, lbl) in ((6, 6, "TL"), (W - 6, 6, "TR"), (6, H - 6, "BL"), (W - 6, H - 6, "BR")):
        d.rectangle([cx - 6, cy - 6, cx + 6, cy + 6], fill=(255, 0, 0))
    d.text((W // 2, H - 60), f"{W}x{H} portrait", font=fs, fill=(0, 0, 0), anchor="mm")
    return img


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--brightness", type=int, default=50)
    ap.add_argument("--reset", action="store_true", help="hard reset first (port may change, ~6s)")
    args = ap.parse_args()

    port = args.port or find_port()
    print(f"port {port}")
    ser = serial.Serial(port, 115200, timeout=1, write_timeout=30, rtscts=True)
    try:
        if args.reset:
            print("sending RESET, waiting 6s for the device to come back...")
            send(ser, RESET)
            ser.close()
            time.sleep(6)
            port = args.port or find_port()
            ser = serial.Serial(port, 115200, timeout=1, write_timeout=30, rtscts=True)
            print(f"reopened on {port}")

        print("SCREEN_ON")
        send(ser, SCREEN_ON)
        time.sleep(0.2)
        print(f"SET_BRIGHTNESS {args.brightness}%")
        set_brightness(ser, args.brightness)
        time.sleep(0.2)
        print("SET_ORIENTATION portrait")
        set_orientation(ser)
        time.sleep(0.2)
        print("blitting test pattern...")
        ms = blit(ser, test_pattern(), 0, 0, W * 8) * 1000
        print(f"done in {ms:.0f} ms")
    finally:
        ser.close()


if __name__ == "__main__":
    main()
