"""Deciding which of a connector's sensors fills which binding path.

A machine commonly reports several temperatures and several fans. Choosing
wrongly is worse than choosing nothing: a motherboard probe reads like a
plausible CPU temperature and nobody notices it is the wrong number. So the
automatic choice is deliberately narrow, every guess is scored and shown with
its reasoning, and the mapping is saved so that a correction sticks.
"""
from __future__ import annotations

import re

from .base import Sensor

# Paths this project knows how to fill from a connector, with what to look for.
# `want` words score a sensor up, `avoid` words rule it out. Order matters only
# in that the first listed hardware hint is preferred.
TARGETS: dict[str, dict] = {
    "cpu.temperature": {
        "kind": "Temperature",
        "hardware": ("cpu", "ryzen", "intel", "core i", "amdcpu", "processor"),
        # Tctl/Tdie on AMD and Package on Intel are the package sensors. A
        # per-core or per-CCD reading is a real temperature but not the one a
        # panel labelled "CPU" should show.
        # "package" first: on Core Temp that is the hottest core, which is what
        # a gauge labelled CPU conventionally shows and what throttling follows.
        # An individual core or the average of them is a real temperature but
        # not that one.
        "want": ("package", "tctl", "tdie", "cpu package", "core (", "cpu"),
        "avoid": ("ccd", "core #", "distance", "below throttling", "average",
                  "motherboard", "vrm", "chipset", "gpu", "nvme", "ssd", "ambient"),
        "unit": " C",
    },
    "cpu.fan_speed": {
        "kind": "Fan",
        "hardware": (),
        "want": ("cpu fan", "cpu_fan", "cpu"),
        "avoid": ("system", "chassis", "pump", "aux", "gpu", "case", "rear",
                  "front", "water"),
        "unit": " RPM",
    },
    "gpu.temperature": {
        "kind": "Temperature",
        "hardware": ("gpu", "nvidia", "radeon", "geforce", "rtx", "gtx", "arc"),
        "want": ("gpu core", "core", "gpu"),
        "avoid": ("hot spot", "hotspot", "memory", "vrm", "cpu", "motherboard"),
        "unit": " C",
    },
    "gpu.fan_speed": {
        "kind": "Fan",
        "hardware": ("gpu", "nvidia", "radeon", "geforce", "rtx", "gtx"),
        "want": ("gpu", "fan"),
        "avoid": ("cpu", "system", "chassis", "pump"),
        "unit": "%",
    },
    "system.temperature": {
        "kind": "Temperature",
        "hardware": (),
        "want": ("motherboard", "system", "mainboard", "ambient"),
        "avoid": ("cpu", "gpu", "nvme", "ssd", "vrm", "throttl"),
        "unit": " C",
    },
    "cpu.power": {
        "kind": "Power",
        "hardware": ("cpu", "ryzen", "intel", "amdcpu"),
        "want": ("package", "cpu"),
        "avoid": ("gpu", "soc", "cores"),
        "unit": " W",
    },
}


def _words(sensor: Sensor) -> str:
    return f"{sensor.where} {sensor.name} {sensor.id}".lower()


def score(sensor: Sensor, target: dict) -> int:
    """How well this sensor fits, or a negative number if it must not be used.

    Scoring rather than first-match, because the best candidate is often not
    the first one the monitor lists.
    """
    kind = (target.get("kind") or "").lower()
    if kind and sensor.kind.lower() != kind:
        return -1
    hay = _words(sensor)
    for bad in target.get("avoid", ()):
        if bad in hay:
            return -1

    points = 0
    hardware = target.get("hardware") or ()
    if hardware:
        if not any(h in hay for h in hardware):
            return -1                      # wrong piece of hardware entirely
        points += 10

    # Earlier words in `want` are the better match, so they score higher.
    wants = target.get("want", ())
    for i, word in enumerate(wants):
        if word in sensor.name.lower():
            return points + (len(wants) - i) * 5
    for i, word in enumerate(wants):
        if word in hay:
            return points + (len(wants) - i) * 2

    # Matching nothing we asked for is not a weak match, it is the wrong
    # sensor. Scoring it zero left it eligible, which mapped "degrees below
    # throttling" onto the motherboard temperature: a real number, in the right
    # unit, meaning something else entirely.
    return -1


def auto_map(sensors: list[Sensor], only: tuple[str, ...] | None = None) -> dict[str, dict]:
    """Best guess at a mapping, with the reasoning kept for display.

    Every entry carries the runners-up, because the automatic choice is only a
    suggestion and the person looking at the settings page is the one who knows
    which fan is actually on the processor.
    """
    out: dict[str, dict] = {}
    for path, target in TARGETS.items():
        if only and path not in only:
            continue
        ranked = sorted(
            ((score(s, target), s) for s in sensors),
            key=lambda pair: (-pair[0], pair[1].id))
        eligible = [(n, s) for n, s in ranked if n >= 0]
        if not eligible:
            continue
        best_score, best = eligible[0]

        # Alternatives are every sensor of the right kind, not only the ones
        # that scored. The guess is a suggestion, and the person reading the
        # settings page is the one who knows which fan is on the processor; an
        # empty list would leave them nothing to correct it with.
        kind = (target.get("kind") or "").lower()
        others = [s for n, s in ranked
                  if s.id != best.id and (not kind or s.kind.lower() == kind)]

        out[path] = {
            "sensor_id": best.id,
            "name": best.name,
            "where": best.where,
            "value": best.value,
            "unit": target.get("unit") or best.unit,
            "confident": bool(len(eligible) == 1 or best_score > eligible[1][0]),
            "alternatives": [
                {"sensor_id": s.id, "name": s.name, "where": s.where,
                 "value": s.value, "unit": s.unit}
                for s in others
            ],
        }
    return out
