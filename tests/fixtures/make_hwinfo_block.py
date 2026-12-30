"""Build an HWiNFO-shaped shared memory block, for testing the reader."""
from __future__ import annotations

import struct

STR_LEN, UNIT_LEN = 128, 16
HEADER = struct.Struct("<4sII4xq6I")
SENSOR_SIZE = 8 + 2 * STR_LEN
READING_SIZE = 12 + 2 * STR_LEN + UNIT_LEN + 4 * 8


def _fixed(text: str, n: int) -> bytes:
    return text.encode("latin-1")[: n - 1].ljust(n, b"\x00")


def build(sensors: list[str], readings: list[tuple[int, int, str, str, float]]) -> bytes:
    """readings: (type, sensor_index, label, unit, value)."""
    sensor_off = HEADER.size
    reading_off = sensor_off + len(sensors) * SENSOR_SIZE
    head = HEADER.pack(b"SiWH", 7, 12, 0, sensor_off, SENSOR_SIZE, len(sensors),
                       reading_off, READING_SIZE, len(readings))
    body = b""
    for i, name in enumerate(sensors):
        body += struct.pack("<2I", i, 0) + _fixed(name, STR_LEN) + _fixed("", STR_LEN)
    for kind, index, label, unit, value in readings:
        body += struct.pack("<3I", kind, index, 0)
        body += _fixed(label, STR_LEN) + _fixed("", STR_LEN) + _fixed(unit, UNIT_LEN)
        body += struct.pack("<4d", value, value, value, value)
    return head + body
