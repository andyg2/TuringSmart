"""HWiNFO, through its sensors shared memory.

The other widely used monitor that publishes readings without a web server.
Like Core Temp it needs no elevation from us and no package to install, but it
does need "Shared Memory Support" turned on in HWiNFO's settings, and in the
free build that support stops after a while and has to be re-enabled.

Everything is located through the header's own offsets rather than by assuming
a layout, because the element sizes are the one thing HWiNFO is explicitly
allowed to change between versions. The signature is checked first: a wrong
layout must fail loudly here rather than produce confident nonsense on a panel.

Written against HWiNFO's published structure. **Not verified against a running
HWiNFO**, which is not installed on the machine this was built on, so `probe`
reports plainly when it finds something it does not understand.
"""
from __future__ import annotations

import struct

from . import shm
from .base import Probe, Sensor

TAG = "Global\\HWiNFO_SENS_SM2"
SIGNATURE = b"SiWH"          # 'HWiS' little-endian
STR_LEN = 128
UNIT_LEN = 16
MAX_READINGS = 2000

# dwSignature, dwVersion, dwRevision, then an 8-byte poll_time which the
# compiler aligns to 8, then six DWORD offsets and sizes.
_HEADER = struct.Struct("<4sII4xq6I")

# Reading type, as HWiNFO numbers them.
_TYPES = {0: "", 1: "Temperature", 2: "Voltage", 3: "Fan", 4: "Current",
          5: "Power", 6: "Clock", 7: "Load", 8: "Other"}


def _text(raw: bytes) -> str:
    return raw.split(b"\x00")[0].decode("latin-1", "replace").strip()


class HwinfoConnector:
    kind = "hwinfo"

    def __init__(self, tag: str = TAG):
        self.tag = tag or TAG

    refused: str = ""

    def _map(self, size: int) -> bytes | None:
        """Read `size` bytes of the shared block, or None if it is not there.

        The size cannot be guessed, so the header is read first and says how
        much there is. Opened rather than created: HWiNFO publishes under a
        `Global\\` name, and creating there needs a privilege an ordinary
        process lacks, so `mmap` made a monitor that is merely not running look
        exactly like one we are not allowed to read.
        """
        block = shm.read(self.tag, size)
        if block.state == "refused":
            self.refused = block.detail
            return None
        return block.data if block.state == "ok" else None

    def probe(self) -> Probe:
        head = self._map(_HEADER.size)
        if head is None:
            if self.refused:
                return Probe(permission=True,
                             detail=f"{self.refused} HWiNFO is running elevated and this "
                                    f"is not.")
            return Probe(detail="HWiNFO is not running, or Shared Memory Support is "
                                "off. Turn it on in HWiNFO: Settings, Main Settings, "
                                "Shared Memory Support. In the free build it switches "
                                "itself off again after a while.")
        try:
            (_sig, _v, _r, _p, s_off, s_size, s_n,
             r_off, r_size, r_n) = _HEADER.unpack_from(head, 0)
        except struct.error as e:
            return Probe(detail=f"HWiNFO's shared memory header did not parse ({e}).")
        needed = max(r_off + max(0, r_n) * max(0, r_size),
                     s_off + max(0, s_n) * max(0, s_size), _HEADER.size)
        if needed > 64 * 1024 * 1024:
            return Probe(detail=f"HWiNFO declared a {needed} byte block, which cannot "
                                "be right.")
        raw = self._map(needed)
        if raw is None:
            return Probe(detail="HWiNFO's shared memory shrank while it was being "
                                "read. Try again.")
        try:
            (sig, version, revision, _poll, sensor_off, sensor_size, sensor_n,
             reading_off, reading_size, reading_n) = _HEADER.unpack_from(raw, 0)
        except struct.error as e:
            return Probe(detail=f"HWiNFO's shared memory header did not parse ({e}).")

        if sig != SIGNATURE:
            return Probe(detail=f"HWiNFO's shared memory did not start with the "
                                f"expected signature (saw {sig!r}). This build of "
                                f"HWiNFO may publish a layout this does not know.")
        if not (0 < reading_n <= MAX_READINGS) or reading_size < 8:
            return Probe(detail=f"HWiNFO reported {reading_n} readings of "
                                f"{reading_size} bytes, which cannot be right.")

        # Sensor names first, so each reading can say which hardware it is on.
        groups: dict[int, str] = {}
        for i in range(min(sensor_n, MAX_READINGS)):
            base = sensor_off + i * sensor_size
            if base + sensor_size > len(raw):
                break
            orig = _text(raw[base + 8:base + 8 + STR_LEN])
            user = _text(raw[base + 8 + STR_LEN:base + 8 + 2 * STR_LEN])
            groups[i] = user or orig

        found: list[Sensor] = []
        for i in range(reading_n):
            base = reading_off + i * reading_size
            if base + reading_size > len(raw):
                break
            try:
                kind_n, sensor_index, reading_id = struct.unpack_from("<3I", raw, base)
                o = base + 12
                orig = _text(raw[o:o + STR_LEN])
                user = _text(raw[o + STR_LEN:o + 2 * STR_LEN])
                unit = _text(raw[o + 2 * STR_LEN:o + 2 * STR_LEN + UNIT_LEN])
                (value,) = struct.unpack_from("<d", raw, o + 2 * STR_LEN + UNIT_LEN)
            except struct.error:
                break
            label = user or orig
            if not label:
                continue
            unit = unit.replace("\u00b0", "").strip()
            found.append(Sensor(
                id=f"/hwinfo/{sensor_index}/{reading_id}", name=label,
                kind=_TYPES.get(kind_n, "Other"), value=round(float(value), 2),
                unit=("%" if unit == "%" else f" {unit}") if unit else "",
                where=groups.get(sensor_index, "")))

        if not found:
            return Probe(detail="HWiNFO's shared memory was readable but held no "
                                "named readings.")
        return Probe(ok=True, sensors=found,
                     detail=f"{len(found)} readings from HWiNFO "
                            f"(v{version}.{revision}). Nothing needed elevating.")
