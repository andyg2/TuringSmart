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
# `want` words score a sensor up, `avoid` words rule it out, and `hardware`
# names the component this reading should belong to. Hardware is a bonus rather
# than a requirement, because a reading from another machine is labelled with
# that machine's hostname, not with a chip name.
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
    # The weather readings have no local source at all: without a connector
    # they are invented by the stub, so a panel bound to them shows a plausible
    # number that means nothing. "outdoor" and "outside" are here because a
    # Home Assistant will have a sensor named that way long before it has one
    # named "weather".
    "weather.temperature": {
        "kind": "Temperature",
        "hardware": ("open-meteo", "weather", "outdoor", "outside"),
        "want": ("temperature", "outdoor", "outside", "air"),
        "avoid": ("feels", "apparent", "cpu", "gpu", "indoor", "inside",
                  "motherboard", "water", "dew"),
        "unit": " C",
    },
    "weather.temperature_felt": {
        "kind": "Temperature",
        "hardware": ("open-meteo", "weather", "outdoor", "outside"),
        "want": ("feels", "apparent"),
        "avoid": ("cpu", "gpu", "indoor", "water"),
        "unit": " C",
    },
    "weather.humidity": {
        "kind": "Humidity",
        "hardware": ("open-meteo", "weather", "outdoor", "outside"),
        "want": ("humidity",),
        "avoid": ("indoor", "inside", "soil"),
        "unit": "%",
    },
    "weather.description": {
        "kind": "Description",
        "hardware": ("open-meteo", "weather"),
        "want": ("condition", "description", "weather", "summary"),
        "avoid": ("temperature", "humidity", "wind", "pressure"),
        "unit": "",
    },
    # Filled by Glances or Prometheus pointed at another machine, which is the
    # only way these can describe something other than the machine the panel
    # happens to be running on.
    "ping": {
        "kind": "Latency",
        "hardware": (),
        "want": ("ping", "latency", "round trip", "rtt"),
        "avoid": ("packet", "loss", "jitter"),
        "unit": " ms",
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

    # Naming the right hardware is worth a lot, but it cannot be a requirement.
    # It was one, and that was wrong twice over: a remote source names the host
    # rather than the chip, so every reading from a Glances or a Home Assistant
    # was rejected outright; and a processor not in the list - an Apple M-series,
    # anything ARM - had its own package sensor refused. What actually keeps a
    # GPU reading out of a CPU slot is the `avoid` list, which says so directly.
    points = 0
    hardware = target.get("hardware") or ()
    if hardware and any(h in hay for h in hardware):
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
