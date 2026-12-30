#!/usr/bin/env python3
"""Render a panel document to a PNG, and optionally push it to the device.

  python tools/render_panel.py examples/demo.panel.yaml -o out.png
  python tools/render_panel.py examples/demo.panel.yaml --push
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.backend.model.panel import Panel          # noqa: E402
from app.backend.render.compositor import render   # noqa: E402
from app.backend.sensors import stub               # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("panel", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=Path("render.png"))
    ap.add_argument("--phase", type=float, default=0.0)
    ap.add_argument("--push", action="store_true", help="also send it to the screen")
    ap.add_argument("--brightness", type=int, default=50)
    args = ap.parse_args()

    panel = Panel.from_yaml(args.panel.read_text(encoding="utf-8"))
    snap = stub.snapshot(args.phase, live_clock=True)

    t0 = time.perf_counter()
    img = render(panel, snap, base_dir=args.panel.parent)
    ms = (time.perf_counter() - t0) * 1000

    img.save(args.out)
    w, h = panel.canvas.resolve()
    print(f"{panel.meta.name}: {w}x{h}, {len(panel.layers)} layers, "
          f"composited in {ms:.1f} ms -> {args.out}")

    if args.push:
        sys.path.insert(0, str(ROOT / "tools"))
        import serial
        from bench_device import blit, find_port, set_orientation, wake
        ser = serial.Serial(find_port(), 115200, timeout=1, write_timeout=30, rtscts=True)
        try:
            wake(ser, args.brightness)
            set_orientation(ser)
            t0 = time.perf_counter()
            blit(ser, img.convert("RGB"), 0, 0, w * 8)
            print(f"pushed to device in {(time.perf_counter() - t0) * 1000:.0f} ms")
        finally:
            ser.close()


if __name__ == "__main__":
    main()
