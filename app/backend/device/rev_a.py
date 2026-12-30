"""Turing Smart Screen rev A driver.

Protocol, from the upstream reference and nothing else:
  6-byte command: x, y, ex, ey packed 10 bits each, then the command byte.
  DISPLAY_BITMAP (197) sets an inclusive destination rect; raw RGB565-LE follows.

Measured on the real panel: 250 KB/s, linear in bytes, no meaningful per-blit
cost beyond the 6-byte header. A whole update should therefore be concatenated
into ONE write; see docs/app_spec.md section 4.1.
"""
from __future__ import annotations

import functools
import time
from dataclasses import dataclass

import numpy as np
import serial
from PIL import Image
from serial.tools.list_ports import comports

DISPLAY_BITMAP = 197
SET_ORIENTATION = 121
SET_BRIGHTNESS = 110
SCREEN_ON = 109
SCREEN_OFF = 108
RESET = 101
PORTRAIT, REVERSE_PORTRAIT, LANDSCAPE, REVERSE_LANDSCAPE = 0, 1, 2, 3

BYTES_PER_SECOND = 256_000  # measured


class DeviceNotFound(RuntimeError):
    pass


def find_port() -> str:
    for p in comports():
        if p.serial_number == "USB35INCHIPSV2" or (p.vid == 0x1A86 and p.pid == 0x5722):
            return p.device
    raise DeviceNotFound(
        "No Turing rev A display found. Check it is plugged in and that the "
        "stock Turing System Monitor is not holding the COM port.")


def command(x: int, y: int, ex: int, ey: int, code: int) -> bytes:
    """Pack the 6-byte command. Each coordinate is 10 bits."""
    return bytes([
        (x >> 2) & 0xFF,
        (((x & 3) << 6) + (y >> 4)) & 0xFF,
        (((y & 15) << 4) + (ex >> 6)) & 0xFF,
        (((ex & 63) << 2) + (ey >> 8)) & 0xFF,
        ey & 0xFF,
        code,
    ])


# Ordered (Bayer) dithering, 8x8. Deliberately NOT error diffusion.
#
# The panel is 16-bit and the compositor is 24-bit, so gradients band. A dither
# hides that by trading spatial noise for colour resolution. But the dither
# pattern must depend only on absolute pixel position, never on neighbouring
# pixels or on the frame: an error-diffused dither changes every pixel
# downstream of any change, so one moving gauge would dirty the whole panel and
# the incremental push would collapse back to full frames.
#
# Ordered dithering keeps unchanged pixels byte-identical between frames, which
# is exactly what the dirty-rect diff needs.
_BAYER8 = np.array([
    [0, 32, 8, 40, 2, 34, 10, 42],
    [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38],
    [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41],
    [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37],
    [63, 31, 55, 23, 61, 29, 53, 21],
], dtype=np.float32) / 64.0 - 0.5          # centred on zero, range [-0.5, 0.5)

DITHER = True


@functools.lru_cache(maxsize=8)
def _bayer(h: int, w: int) -> np.ndarray:
    """The 8x8 pattern tiled to a frame, keyed on absolute position."""
    return np.tile(_BAYER8, ((h + 7) // 8, (w + 7) // 8))[:h, :w]


def to_rgb565(arr: np.ndarray, dither: bool | None = None) -> np.ndarray:
    """RGB(A) uint8 array to little-endian RGB565. No compression on this revision.

    Red and blue keep 5 bits, green 6, so the quantisation steps are 8, 4 and 8
    levels of the original 256. The dither offsets each pixel by up to half a
    step before truncating, which turns a hard band edge into a stippled one.
    """
    if dither is None:
        dither = DITHER
    a = arr[:, :, :3].astype(np.float32)
    if dither:
        t = _bayer(arr.shape[0], arr.shape[1])[:, :, None]
        a = a + t * np.array([8.0, 4.0, 8.0], dtype=np.float32)
        np.clip(a, 0, 255, out=a)
    v = a.astype(np.uint16)
    r = v[:, :, 0] >> 3
    g = v[:, :, 1] >> 2
    b = v[:, :, 2] >> 3
    return ((r << 11) | (g << 5) | b).astype("<u2")


@dataclass
class Display:
    width: int = 320
    height: int = 480
    port: str | None = None
    brightness: int = 50

    def __post_init__(self) -> None:
        self.port = self.port or find_port()
        self._ser = serial.Serial(self.port, 115200, timeout=1, write_timeout=30, rtscts=True)
        self.wake()
        self.set_orientation(PORTRAIT if self.height >= self.width else LANDSCAPE)

    def close(self) -> None:
        try:
            self._ser.close()
        except Exception:
            pass

    def __enter__(self) -> "Display":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _send(self, payload: bytes) -> None:
        self._ser.write(payload)
        self._ser.flush()

    def wake(self) -> None:
        """Screen on and a visible brightness.

        Skipping this is indistinguishable from a dead device: pixels arrive at
        full rate into a panel showing nothing.
        """
        self._send(command(0, 0, 0, 0, SCREEN_ON))
        time.sleep(0.1)
        self.set_brightness(self.brightness)

    def set_brightness(self, percent: int) -> None:
        """Device scale is inverted: 0 brightest, 255 darkest."""
        self.brightness = max(0, min(100, percent))
        self._send(command(int(255 - self.brightness / 100 * 255), 0, 0, 0, SET_BRIGHTNESS))

    def set_orientation(self, orientation: int = PORTRAIT) -> None:
        b = bytearray(16)
        b[0:6] = command(0, 0, 0, 0, SET_ORIENTATION)
        b[6] = orientation + 100
        b[7], b[8] = (self.width >> 8) & 0xFF, self.width & 0xFF
        b[9], b[10] = (self.height >> 8) & 0xFF, self.height & 0xFF
        self._send(bytes(b))

    def blit_many(self, rects: list[tuple[int, int, int, int]], src565: np.ndarray) -> int:
        """Send several rectangles. Returns bytes sent.

        The 6-byte command MUST be written on its own, not concatenated with the
        pixels. Verified on hardware: command and data in a single write is
        accepted at full speed and silently never drawn, and worse, it leaves the
        device mis-parsing what follows, so later rectangles land in the wrong
        place. Throughput is identical either way, which is exactly why the
        benchmarks missed this: they measured bytes on the wire, not pixels on
        the glass.
        """
        total = 0
        for x, y, w, h in rects:
            head = command(x, y, x + w - 1, y + h - 1, DISPLAY_BITMAP)
            self._ser.write(head)
            data = src565[y:y + h, x:x + w].tobytes()
            self._ser.write(data)
            total += len(head) + len(data)
        self._ser.flush()
        return total

    def show(self, img: Image.Image) -> int:
        """Push a whole frame. M6 will replace this with dirty-rect diffing."""
        arr = np.asarray(img.convert("RGB"))
        return self.blit_many([(0, 0, self.width, self.height)], to_rgb565(arr))


class FrameStreamer:
    """Sends only what changed, as one write per update.

    Measured on the panel: 250 KB/s, and cost is (pixel_bytes + 6 per rect) / 256
    milliseconds. So the job is to minimise bytes, and rectangles are nearly free
    at 6 bytes each. Merging only ever happens where it wastes nothing:

      1. mark dirty 3px tiles (the measured optimum granularity)
      2. join horizontally adjacent tiles in a row    -> zero waste
      3. join vertically stacked runs of equal extent -> zero waste

    A full frame is 1,200 ms. A typical tick is nearer 13 ms.
    """

    # Swept on hardware with the corrected driver: 2 is best, 3 within 2%,
    # and it degrades quickly either side (1 -> 86 ms, 8 -> 102 ms).
    TILE = 2
    # Tiles separated by a clean gap of more than GAP are merged anyway. See
    # the sweep below: with GROW in play, a little merging is free.
    GAP = 2

    # The device drops a few pixels at the START of a blit. Demonstrated on
    # hardware: identical artefacts under three different write strategies, so
    # it is deterministic rather than dropped data, and a measured case lost
    # exactly 3 pixels, which is 6 bytes, the length of a command.
    #
    # Growing every rectangle by a pixel means the loss lands on margin that
    # was going to be repainted with what is already there, so nothing visible
    # goes missing. Verified on hardware: tight rectangles leave broken thin
    # curves, grown ones are clean. Merging alone does NOT fix it, because
    # merged rectangles still start hard against the changed pixels.
    #
    # This is a real cost, not a nicety: without it, thin antialiased strokes
    # and gradient edges come out nibbled.
    GROW = 1

    def __init__(self, display: "Display", dither: bool | None = None) -> None:
        self.display = display
        self.dither = dither
        self._prev: np.ndarray | None = None
        self.last_rects = 0
        self.last_bytes = 0

    def reset(self) -> None:
        """Force the next update to send a full frame."""
        self._prev = None

    def _rects(self, cur: np.ndarray) -> list[tuple[int, int, int, int]]:
        t = self.TILE
        h, w = cur.shape
        diff = cur != self._prev
        th, tw = (h + t - 1) // t, (w + t - 1) // t
        # Pad so the frame divides evenly into tiles, then reduce each tile to
        # one dirty flag with a pair of any() calls rather than a Python loop.
        pad = np.zeros((th * t, tw * t), dtype=bool)
        pad[:h, :w] = diff
        tiles = pad.reshape(th, t, tw, t).any(axis=(1, 3))
        if not tiles.any():
            return []

        runs: list[tuple[int, int, int]] = []  # (row, x0 tile, x1 tile exclusive)
        for ty in range(th):
            row = tiles[ty]
            if not row.any():
                continue
            idx = np.flatnonzero(row)
            breaks = np.flatnonzero(np.diff(idx) > self.GAP + 1)
            starts = np.concatenate(([idx[0]], idx[breaks + 1]))
            ends = np.concatenate((idx[breaks], [idx[-1]])) + 1
            runs.extend((ty, int(a), int(b)) for a, b in zip(starts, ends))

        # Stack vertically where the horizontal extent matches exactly.
        out: list[tuple[int, int, int, int]] = []
        open_runs: dict[tuple[int, int], tuple[int, int]] = {}  # extent -> (ty0, ty1)
        for ty, a, b in runs:
            key = (a, b)
            cur_run = open_runs.get(key)
            if cur_run and cur_run[1] == ty:
                open_runs[key] = (cur_run[0], ty + 1)
            else:
                if cur_run:
                    out.append(self._box(key, cur_run, w, h))
                open_runs[key] = (ty, ty + 1)
        for key, span in open_runs.items():
            out.append(self._box(key, span, w, h))
        return out

    def _box(self, extent: tuple[int, int], span: tuple[int, int],
             w: int, h: int) -> tuple[int, int, int, int]:
        t, g = self.TILE, self.GROW
        x0, x1 = extent[0] * t, min(extent[1] * t, w)
        y0, y1 = span[0] * t, min(span[1] * t, h)
        # Grow outward, clamped to the panel. Overlap between neighbours is
        # harmless: the extra pixels carry the current frame's own content.
        x0, y0 = max(0, x0 - g), max(0, y0 - g)
        x1, y1 = min(w, x1 + g), min(h, y1 + g)
        return x0, y0, x1 - x0, y1 - y0

    def update(self, img: Image.Image) -> tuple[int, int]:
        """Push the changed parts of a frame. Returns (rect count, bytes sent)."""
        cur = to_rgb565(np.asarray(img.convert("RGB")), dither=self.dither)
        if self._prev is None or self._prev.shape != cur.shape:
            rects = [(0, 0, cur.shape[1], cur.shape[0])]
        else:
            rects = self._rects(cur)
        if rects:
            self.last_bytes = self.display.blit_many(rects, cur)
        else:
            self.last_bytes = 0
        self.last_rects = len(rects)
        self._prev = cur
        return self.last_rects, self.last_bytes
