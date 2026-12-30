"""Core Temp, through the shared memory block it publishes.

The best of the options on Windows, where one is installed:

- It needs nothing from us. Core Temp runs its own driver; we only read a block
  of shared memory it publishes, so this process stays unelevated and ships no
  driver of its own.
- It needs no extra package. `mmap` is in the standard library, so unlike the
  WMI route there is nothing to install and nothing to bundle.
- It needs no port opened and nothing configured in the monitor. If Core Temp
  is running, this works.

The layout is Core Temp's own documented CORE_TEMP_SHARED_DATA. Two fields
change what the temperatures mean and both have to be honoured: `ucFahrenheit`
when the display is set to Fahrenheit, and `ucDeltaToTjMax` when Core Temp is
showing distance to the throttle point rather than absolute temperature. Ignore
the second and a 45 C processor reads as 50 C, which is close enough to look
right and be wrong.
"""
from __future__ import annotations

import struct

from . import shm
from .base import Probe, Sensor

TAG = "CoreTempMappingObject"


class _Refused(Exception):
    """Windows refused the mapping, rather than there being nothing there."""

# uiLoad[256] uiTjMax[128] uiCoreCnt uiCPUCnt fTemp[256]
# fVID fCPUSpeed fFSBSpeed fMultiplier sCPUName[100] ucFahrenheit ucDeltaToTjMax
_LOAD, _TJMAX, _COUNTS, _TEMP, _FLOATS, _NAME = 0, 1024, 1536, 1544, 2568, 2584
SIZE = 2686
MAX_CORES = 64          # sanity bound; the block declares 256 slots


def _read_block(tag: str = TAG) -> shm.Block:
    """The shared block, opened rather than created.

    Opened through `shm` so that nothing-there and not-allowed stay distinct:
    `mmap` would create a zero-filled block of our own under the same name and
    report success, which reads as a monitor publishing nothing.
    """
    block = shm.read(tag, SIZE)
    if block.state != "ok":
        return block
    try:
        core_cnt, cpu_cnt = struct.unpack_from("<2I", block.data, _COUNTS)
    except struct.error:
        return shm.Block("absent", detail="Core Temp's block was too short to read.")
    if core_cnt == 0 or cpu_cnt == 0:
        return shm.Block("absent", detail="Core Temp's block holds no cores yet.")
    return block


class CoreTempConnector:
    kind = "coretemp"

    def __init__(self, tag: str = TAG):
        self.tag = tag or TAG

    def probe(self) -> Probe:
        block = _read_block(self.tag)
        if block.state == "refused":
            return Probe(permission=True,
                         detail=f"{block.detail} Core Temp is running elevated and this "
                                f"is not.")
        if block.state != "ok":
            return Probe(detail="Core Temp is not running, or is not publishing its "
                                "shared memory. Start Core Temp and try again; "
                                "nothing needs configuring in it.")
        raw = block.data
        try:
            load = struct.unpack_from("<256I", raw, _LOAD)
            tjmax = struct.unpack_from("<128I", raw, _TJMAX)
            core_cnt, cpu_cnt = struct.unpack_from("<2I", raw, _COUNTS)
            temp = struct.unpack_from("<256f", raw, _TEMP)
            vid, speed, fsb, mult = struct.unpack_from("<4f", raw, _FLOATS)
            name = raw[_NAME:_NAME + 100].split(b"\x00")[0].decode("latin-1", "replace")
            fahrenheit, delta_mode = struct.unpack_from("<2B", raw, _NAME + 100)
        except struct.error as e:
            return Probe(detail=f"Core Temp's shared memory did not have the expected "
                                f"shape ({e}). Its version may differ from the one "
                                f"this was written against.")

        cores = core_cnt * cpu_cnt
        if not 0 < cores <= MAX_CORES:
            return Probe(detail=f"Core Temp reported {cores} cores, which cannot be "
                                "right. Its version may differ from the one this was "
                                "written against.")

        def celsius(i: int) -> float:
            t = (tjmax[i] - temp[i]) if delta_mode else temp[i]
            return (t - 32.0) * 5.0 / 9.0 if fahrenheit else t

        temps = [celsius(i) for i in range(cores)]
        where = name or "CPU"
        found: list[Sensor] = []

        # The hottest core first, because that is what a gauge labelled "CPU"
        # conventionally shows and what throttling actually follows.
        found.append(Sensor(id="/coretemp/temperature/max", name="CPU Package (hottest core)",
                            kind="Temperature", value=round(max(temps), 1),
                            unit=" C", where=where))
        found.append(Sensor(id="/coretemp/temperature/avg", name="CPU average of cores",
                            kind="Temperature", value=round(sum(temps) / cores, 1),
                            unit=" C", where=where))
        for i, t in enumerate(temps):
            found.append(Sensor(id=f"/coretemp/temperature/{i}", name=f"CPU Core #{i}",
                                kind="Temperature", value=round(t, 1), unit=" C",
                                where=where))
        if tjmax[0]:
            found.append(Sensor(id="/coretemp/distance", name="Degrees below throttling",
                                kind="Temperature", value=round(tjmax[0] - max(temps), 1),
                                unit=" C", where=where))
        for i in range(cores):
            found.append(Sensor(id=f"/coretemp/load/{i}", name=f"CPU Core #{i} load",
                                kind="Load", value=float(load[i]), unit="%", where=where))
        found.append(Sensor(id="/coretemp/load/avg", name="CPU Total load", kind="Load",
                            value=round(sum(load[:cores]) / cores, 1), unit="%",
                            where=where))
        if speed:
            found.append(Sensor(id="/coretemp/clock", name="CPU Clock", kind="Clock",
                                value=round(speed, 1), unit=" MHz", where=where))
        if vid:
            found.append(Sensor(id="/coretemp/vid", name="CPU VID", kind="Voltage",
                                value=round(vid, 3), unit=" V", where=where))

        mode = " (reported as distance to TjMax)" if delta_mode else ""
        return Probe(ok=True, sensors=found,
                     detail=f"{name}, {cores} cores, hottest {max(temps):.1f} C, "
                            f"throttles at {tjmax[0]} C{mode}. "
                            f"Read from Core Temp's shared memory; "
                            f"nothing needed elevating. "
                            f"({fsb:.0f} MHz x {mult:.1f})")
