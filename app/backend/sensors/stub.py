"""Deterministic stub sensors.

Values sit at a plausible mid-load rather than idle, so a panel under design
looks like a working machine. Deterministic by default so renders are
reproducible in tests; pass a phase to animate.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta

from .base import Reading, Snapshot

# path -> (value, unit)
BASE: dict[str, tuple[float, str]] = {
    "cpu.percent": (67.0, "%"),
    "cpu.frequency": (4200.0, " MHz"),
    "cpu.temperature": (62.0, " C"),
    "cpu.fan_speed": (1450.0, " RPM"),
    # Fillable from a connector, so offered for binding even though nothing
    # built in can supply them. Without a stub entry they are not in the
    # editor's picker at all, and a reading you cannot choose is no use.
    "cpu.power": (78.0, " W"),
    "system.temperature": (34.0, " C"),
    "cpu.load.1": (3.4, ""),
    "cpu.load.5": (2.9, ""),
    "cpu.load.15": (2.1, ""),
    "gpu.percent": (50.0, "%"),
    "gpu.memory.percent": (61.0, "%"),
    "gpu.memory.used": (9830.0, " MB"),
    "gpu.memory.total": (16384.0, " MB"),
    "gpu.temperature": (67.0, " C"),
    "gpu.fps": (120.0, " FPS"),
    "gpu.fan_speed": (1800.0, " RPM"),
    "gpu.frequency": (2520.0, " MHz"),
    "memory.virtual.percent": (73.0, "%"),
    "memory.virtual.used": (23.4, " GB"),
    "memory.virtual.free": (8.6, " GB"),
    "memory.virtual.total": (32.0, " GB"),
    "memory.swap.percent": (12.0, "%"),
    "disk.percent": (44.0, "%"),
    "disk.used": (440.0, " GB"),
    "disk.free": (560.0, " GB"),
    "disk.total": (1000.0, " GB"),
    "net.eth.up": (1.2, " MB/s"),
    "net.eth.down": (11.8, " MB/s"),
    "net.eth.uploaded": (4.7, " GB"),
    "net.eth.downloaded": (82.3, " GB"),
    "net.wlo.up": (0.3, " MB/s"),
    "net.wlo.down": (2.1, " MB/s"),
    "uptime.seconds": (284_400.0, " s"),
    "ping": (14.0, " ms"),
    # Exchange rates, fillable from the rates connector. Plausible mid-2020s
    # values against the euro, so a panel under design looks like one that is
    # working rather than one reading zero.
    "fx.usd": (1.09, ""), "fx.eur": (1.0, ""), "fx.gbp": (0.84, ""),
    "fx.jpy": (171.0, ""), "fx.chf": (0.94, ""), "fx.aud": (1.63, ""),
    "fx.cad": (1.47, ""), "fx.cny": (7.78, ""), "fx.inr": (91.0, ""),
    "fx.sgd": (1.41, ""), "fx.php": (62.0, ""), "fx.zar": (19.8, ""),
    "weather.temperature": (28.0, " C"),
    "weather.temperature_felt": (31.0, " C"),
    "weather.humidity": (74.0, "%"),
}

# Paths that wobble when animated, and by how much (peak deviation).
_VOLATILE: dict[str, float] = {
    "cpu.percent": 28.0, "cpu.temperature": 9.0, "cpu.frequency": 600.0,
    "cpu.power": 22.0, "system.temperature": 3.0,
    "gpu.percent": 32.0, "gpu.temperature": 7.0, "gpu.fps": 25.0,
    "memory.virtual.percent": 5.0, "net.eth.down": 10.0, "net.eth.up": 1.1,
    "ping": 8.0, "cpu.fan_speed": 220.0, "gpu.fan_speed": 300.0,
    # A reading with no amplitude here previews as a dead flat line, which is
    # indistinguishable from a sensor this machine cannot read. These are the
    # rest of the ones a panel is likely to chart or put in a bar.
    "net.wlo.down": 1.8, "net.wlo.up": 0.25,
    "gpu.frequency": 450.0, "gpu.memory.percent": 12.0, "gpu.memory.used": 1400.0,
    "memory.virtual.used": 1.6, "memory.virtual.free": 1.6,
    "memory.swap.percent": 4.0, "disk.percent": 1.5,
    "cpu.load.1": 1.4, "cpu.load.5": 0.8, "cpu.load.15": 0.4,
    # Rates move, but by very little against a daily reference. Enough drift
    # that a chart of one is not a flat line, not so much that it looks like a
    # cryptocurrency.
    "fx.usd": 0.012, "fx.gbp": 0.008, "fx.jpy": 1.4, "fx.php": 0.5,
    "fx.chf": 0.009, "fx.aud": 0.015, "fx.cad": 0.013, "fx.cny": 0.05,
    "fx.inr": 0.6, "fx.sgd": 0.012, "fx.zar": 0.14,
    "weather.humidity": 6.0, "weather.temperature": 2.5,
    "weather.temperature_felt": 2.5,
}

_HISTORY = 120


# Readings that exist only because a connector can fill them. Named here, next
# to the values, so the live sensors and the editor agree on which readings are
# waiting on something rather than simply reading zero.
CONNECTOR_ONLY: tuple[str, ...] = tuple(
    p for p in (*BASE, "weather.description", "fx.base", "fx.date")
    if p.split(".")[0] in ("fx", "weather"))


def _wobble(path: str, base: float, amp: float, t: float) -> float:
    """Smooth, deterministic, path-dependent variation. Clamped at zero."""
    seed = sum(ord(c) for c in path)
    v = (math.sin(t * 0.9 + seed) * 0.6 + math.sin(t * 2.3 + seed * 0.7) * 0.3
         + math.sin(t * 5.1 + seed * 1.3) * 0.1)
    return max(0.0, base + v * amp)


def snapshot(phase: float = 0.0, *, live_clock: bool = True) -> Snapshot:
    """Build a full stub snapshot. `phase` advances the animation."""
    snap = Snapshot(at=phase)
    for path, (base, unit) in BASE.items():
        amp = _VOLATILE.get(path, 0.0)
        value = _wobble(path, base, amp, phase) if amp else base
        if path.endswith(("percent",)) or unit == "%":
            value = min(100.0, value)
        snap.readings[path] = Reading(value=value, unit=unit)
        if amp:
            snap.histories[path] = [
                min(100.0, _wobble(path, base, amp, phase - (_HISTORY - 1 - i) * 0.25))
                if unit == "%" else _wobble(path, base, amp, phase - (_HISTORY - 1 - i) * 0.25)
                for i in range(_HISTORY)
            ]

    # The fixed clock advances with the phase rather than standing still. A
    # frozen clock makes a seconds display cost nothing across sampled frames,
    # which understates a panel that redraws its digits every second; the real
    # clock makes the same panel measure differently every time it is asked.
    # Advancing with the phase is both reproducible and true to the cost.
    now = (datetime.now() if live_clock
           else datetime(2026, 12, 30, 13, 45, 0) + timedelta(seconds=phase))
    snap.readings["date.day"] = Reading(text=now.strftime("%a %d %b"), unit="")
    snap.readings["date.hour"] = Reading(text=now.strftime("%H:%M:%S"), unit="")
    up = int(BASE["uptime.seconds"][0])
    snap.readings["uptime.formatted"] = Reading(
        text=f"{up // 86400}d {up % 86400 // 3600:02d}:{up % 3600 // 60:02d}", unit="")
    snap.readings["weather.description"] = Reading(text="light rain", unit="")
    snap.readings["fx.base"] = Reading(text="EUR", unit="")
    snap.readings["fx.date"] = Reading(text=now.strftime("%Y-%m-%d"), unit="")
    return snap


def animated() -> Snapshot:
    """Stub snapshot driven by the wall clock, for live preview."""
    return snapshot(phase=time.time() % 1000.0)
