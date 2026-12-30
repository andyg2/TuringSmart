#!/usr/bin/env python3
"""Measure real blit throughput on a Turing Smart Screen rev A.

The stock app's "about 5 seconds to show an image" is dominated by a hardcoded
time.sleep(5) in its Reset(), not by transfer. This measures transfer alone, so
the refresh strategy can be designed against real numbers.

Protocol (rev A), taken from the upstream driver and nothing else:
  6-byte command: x, y, ex, ey packed 10 bits each, then the command byte.
  DISPLAY_BITMAP = 197 sets an inclusive destination rect; raw RGB565-LE follows.

Usage:  python tools/bench_device.py [--port COM3] [--repeats 3] [--keep]
"""
from __future__ import annotations

import argparse
import statistics
import time

import numpy as np
import serial
from PIL import Image
from serial.tools.list_ports import comports

DISPLAY_BITMAP = 197
SET_ORIENTATION = 121
SET_BRIGHTNESS = 110
SCREEN_ON = 109
PORTRAIT = 0
W, H = 320, 480


def find_port() -> str:
    for p in comports():
        if p.serial_number == "USB35INCHIPSV2" or (p.vid == 0x1A86 and p.pid == 0x5722):
            return p.device
    raise SystemExit("No Turing rev A display found. Is the stock monitor holding the port?")


def cmd(x: int, y: int, ex: int, ey: int, c: int) -> bytes:
    """Pack the 6-byte command. Each coordinate is 10 bits."""
    return bytes([
        (x >> 2) & 0xFF,
        (((x & 3) << 6) + (y >> 4)) & 0xFF,
        (((y & 15) << 4) + (ex >> 6)) & 0xFF,
        (((ex & 63) << 2) + (ey >> 8)) & 0xFF,
        ey & 0xFF,
        c,
    ])


def to_rgb565_le(img: Image.Image) -> bytes:
    """Raw little-endian RGB565. No compression exists on this revision."""
    a = np.asarray(img.convert("RGB")).reshape(-1, 3).astype(np.uint16)
    v = ((a[:, 0] >> 3) << 11) | ((a[:, 1] >> 2) << 5) | (a[:, 2] >> 3)
    return v.astype("<u2").tobytes()


def set_orientation(ser: serial.Serial) -> None:
    b = bytearray(16)
    b[0:6] = cmd(0, 0, 0, 0, SET_ORIENTATION)
    b[6] = PORTRAIT + 100
    b[7], b[8] = (W >> 8) & 0xFF, W & 0xFF
    b[9], b[10] = (H >> 8) & 0xFF, H & 0xFF
    ser.write(bytes(b))
    ser.flush()


def wake(ser: serial.Serial, brightness: int = 50) -> None:
    """Turn the panel on and set a visible brightness.

    Always call this before blitting. Skipping it is why an early benchmark run
    looked like a dead device: the pixels arrived correctly into a dark panel.
    Device brightness is inverted, 0 brightest and 255 darkest.
    """
    ser.write(cmd(0, 0, 0, 0, SCREEN_ON))
    ser.flush()
    time.sleep(0.1)
    level = int(255 - (max(0, min(100, brightness)) / 100) * 255)
    ser.write(cmd(level, 0, 0, 0, SET_BRIGHTNESS))
    ser.flush()
    time.sleep(0.1)


def blit(ser: serial.Serial, img: Image.Image, x: int, y: int, chunk: int) -> float:
    """Send one rectangle. Returns seconds for command + data + flush."""
    data = to_rgb565_le(img)
    w, h = img.size
    t0 = time.perf_counter()
    ser.write(cmd(x, y, x + w - 1, y + h - 1, DISPLAY_BITMAP))
    for i in range(0, len(data), chunk):
        ser.write(data[i:i + chunk])
    ser.flush()
    return time.perf_counter() - t0


def gradient(w: int, h: int, phase: int = 0) -> Image.Image:
    """Smooth gradient: also useful for eyeballing RGB565 banding later."""
    xs = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    ys = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    r = (np.sin((xs * 3 + phase * 0.3)) * 0.5 + 0.5) * 255
    g = (ys * 180 + 40)
    b = (np.cos((xs * 2 + ys * 2 + phase * 0.2)) * 0.5 + 0.5) * 255
    arr = np.dstack([np.broadcast_to(r, (h, w)), np.broadcast_to(g, (h, w)),
                     np.broadcast_to(b, (h, w))]).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--keep", action="store_true", help="leave the last test image on screen")
    args = ap.parse_args()

    port = args.port or find_port()
    print(f"port {port}, opening at 115200 with RTS/CTS\n")
    ser = serial.Serial(port, 115200, timeout=1, write_timeout=30, rtscts=True)
    try:
        wake(ser)
        set_orientation(ser)
        time.sleep(0.2)

        cases = [
            ("full frame     320x480", W, H),
            ("half frame     320x240", W, 240),
            ("quarter        160x240", 160, 240),
            ("widget-ish     160x60", 160, 60),
            ("small rect     80x40", 80, 40),
            ("tiny rect      40x20", 40, 20),
            ("single row     320x1", W, 1),
        ]
        chunk = W * 8  # upstream's chunk size

        print(f"{'case':<24}{'bytes':>9}{'median ms':>12}{'KB/s':>10}{'per-blit overhead':>20}")
        print("-" * 75)
        results = []
        for label, w, h in cases:
            img = gradient(w, h)
            times = [blit(ser, img, 0, 0, chunk) for _ in range(args.repeats)]
            med = statistics.median(times)
            nbytes = w * h * 2
            results.append((label, nbytes, med))
            print(f"{label:<24}{nbytes:>9}{med * 1000:>12.1f}{nbytes / med / 1024:>10.1f}{'':>20}")

        # Throughput by least squares over every case. A two-point estimate from
        # the extremes is noise-dominated and can even yield a negative overhead.
        xs = np.array([r[1] for r in results], dtype=float)
        ys = np.array([r[2] for r in results], dtype=float)
        slope, intercept = np.polyfit(xs, ys, 1)
        rate = 1.0 / slope
        print("-" * 75)
        print(f"throughput (fit)    : {rate / 1024:.1f} KB/s  ({rate * 8 / 1e6:.2f} Mbit/s)")
        print(f"implied full frames : {1 / (max(ys)):.2f} per second")
        nominal = 115200 / 10
        print(f"115200 baud would be {nominal / 1024:.1f} KB/s; measured is "
              f"{rate / nominal:.1f}x that, so the baud setting is "
              f"{'nominal and ignored' if rate > nominal * 2 else 'apparently real'}.")

        # Per-blit cost measured directly: same total pixels, increasing blit count.
        # This is the constant the dirty-rect merge rule depends on, so it is worth
        # isolating rather than inferring.
        print("\n--- per-blit overhead: N blits of a 16x16 tile ---")
        tile = gradient(16, 16)
        counts, totals = [], []
        for n in (1, 10, 25, 50, 100, 200):
            ts = []
            for _ in range(args.repeats):
                t0 = time.perf_counter()
                for i in range(n):
                    blit(ser, tile, (i * 16) % (W - 16), (i * 16 // (W - 16)) * 16, chunk)
                ts.append(time.perf_counter() - t0)
            med = statistics.median(ts)
            counts.append(n); totals.append(med)
            print(f"{n:>4} blits ({n * 512:>6} bytes): {med * 1000:>8.2f} ms"
                  f"  -> {med / n * 1000:>6.3f} ms each")
        cs, tt = np.array(counts, dtype=float), np.array(totals, dtype=float)
        per_blit, base = np.polyfit(cs, tt, 1)
        data_ms = 512 / rate * 1000
        print(f"\nfit: {per_blit * 1000:.3f} ms per blit, of which {data_ms:.3f} ms is the "
              f"512 bytes of data")
        fixed = per_blit * 1000 - data_ms
        print(f"fixed cost per blit : {fixed:.3f} ms")
        print(f"merge rule          : coalescing two rects saves {fixed:.3f} ms, so it pays "
              f"when it wastes fewer than {fixed / 1000 * rate:.0f} bytes "
              f"({fixed / 1000 * rate / 2:.0f} pixels)")

        print("\n--- chunk size sweep, full frame ---")
        img = gradient(W, H)
        for cs in (512, 1024, 2560, 8192, 32768, W * H * 2):
            times = [blit(ser, img, 0, 0, cs) for _ in range(args.repeats)]
            med = statistics.median(times)
            tag = " (upstream)" if cs == W * 8 else (" (single write)" if cs >= W * H * 2 else "")
            print(f"chunk {cs:>7}: {med * 1000:>8.1f} ms  {W * H * 2 / med / 1024:>8.1f} KB/s{tag}")

        if not args.keep:
            blit(ser, gradient(W, H, phase=3), 0, 0, chunk)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
