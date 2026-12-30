"""Turing Smart Screen rev A driver.

Protocol, from the upstream reference and nothing else:
  6-byte command: x, y, ex, ey packed 10 bits each, then the command byte.
  DISPLAY_BITMAP (197) sets an inclusive destination rect; raw RGB565-LE follows.

Measured on the real panel: 250 KB/s, linear in bytes, no meaningful per-blit
cost beyond the 6-byte header. A whole update should therefore be concatenated
into ONE write; see docs/app_spec.md section 4.1.
"""
from __future__ import annotations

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


def to_rgb565(arr: np.ndarray) -> np.ndarray:
    """RGB(A) uint8 array to little-endian RGB565. No compression on this revision."""
    r = arr[:, :, 0].astype(np.uint16) >> 3
    g = arr[:, :, 1].astype(np.uint16) >> 2
    b = arr[:, :, 2].astype(np.uint16) >> 3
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
        """Send several rectangles as a single write. Returns bytes sent."""
        parts: list[bytes] = []
        for x, y, w, h in rects:
            parts.append(command(x, y, x + w - 1, y + h - 1, DISPLAY_BITMAP))
            parts.append(src565[y:y + h, x:x + w].tobytes())
        payload = b"".join(parts)
        self._send(payload)
        return len(payload)

    def show(self, img: Image.Image) -> int:
        """Push a whole frame. M6 will replace this with dirty-rect diffing."""
        arr = np.asarray(img.convert("RGB"))
        return self.blit_many([(0, 0, self.width, self.height)], to_rgb565(arr))
