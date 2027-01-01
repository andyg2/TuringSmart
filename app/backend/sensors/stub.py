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
    # No processor temperature, fan or power here. Nothing built in can read
    # them, so there is no honest stub value: a source supplies them under its
    # own path, such as /coretemp1/cpu_package. They were offered as bindings
    # with invented numbers, which made a panel look finished in the editor
    # and read 0 on the glass.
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
}

_HISTORY = 120


# Readings that only a connector can produce. They have no stub value and are
# not offered as bindings: a source supplies them under its own path, such as
# /weather1/temperature_2m, so there is no project-wide name to stand in for
# one. Named here only so the live sensors agree they are not simply zero.
CONNECTOR_ONLY: tuple[str, ...] = ()


def _wobble(path: str, base: float, amp: float, t: float) -> float:
    """Smooth, deterministic, path-dependent variation. Clamped at zero."""
    seed = sum(ord(c) for c in path)
    v = (math.sin(t * 0.9 + seed) * 0.6 + math.sin(t * 2.3 + seed * 0.7) * 0.3
         + math.sin(t * 5.1 + seed * 1.3) * 0.1)
    return max(0.0, base + v * amp)


FIXED_CLOCK = datetime(2026, 12, 30, 13, 45, 0)


def clock(phase: float = 0.0, live_clock: bool = True) -> datetime:
    """The preview's time: the real one, or a fixed moment moved on by the phase."""
    return datetime.now() if live_clock else FIXED_CLOCK + timedelta(seconds=phase)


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
    now = clock(phase, live_clock)
    snap.readings["date.day"] = Reading(text=now.strftime("%a %d %b"), unit="")
    snap.readings["date.hour"] = Reading(text=now.strftime("%H:%M:%S"), unit="")
    up = int(BASE["uptime.seconds"][0])
    snap.readings["uptime.formatted"] = Reading(
        text=f"{up // 86400}d {up % 86400 // 3600:02d}:{up % 3600 // 60:02d}", unit="")
    return snap


def animated() -> Snapshot:
    """Stub snapshot driven by the wall clock, for live preview."""
    return snapshot(phase=time.time() % 1000.0)


def fill_missing(snap: Snapshot, layers, phase: float, live: dict | None = None,
                 extra: tuple[str, ...] = ()) -> Snapshot:
    """Give every bound reading the stub lacks something to show in a preview.

    A reading from a source, /fx1/USD, has no stub value, so a panel built on
    one previewed as blank text and empty charts: nothing to judge a design
    by, and Play showed nothing moving. It now previews like everything else.

    Where the source is connected, the preview moves gently around the value
    it last returned, so the design is judged against real magnitudes. Where
    nothing supplies it, the value moves within the range of a layer bound to
    it - the bar's or graph's own min and max - or 0 to 100 if no layer gives
    one.

    This is the preview only. The runtime reads the real sources, so a reading
    nothing supplies still shows 0 on the glass, and the editor marks such a
    layer in red rather than letting the invented value pass for a real one.
    """
    live = live or {}
    ranges: dict[str, tuple[float, float]] = {}
    wanted: list[str] = []
    for layer in layers or ():
        # Readings a rule, a condition or the page chooser watches count too:
        # a status tile has no binding of its own, only a rule on /check1/nas/up,
        # and left unfilled every tile previewed red.
        watched = [c.bind for c in [getattr(layer, "show_when", None),
                                    *(getattr(layer, "rules", None) or [])]
                   if c is not None and c.bind]
        for p in watched + list(extra):
            if p not in snap.readings and p not in wanted:
                wanted.append(p)
        path = getattr(layer, "bind", None)
        if not path or path in snap.readings:
            continue
        if path not in wanted:
            wanted.append(path)
        lo, hi = getattr(layer, "min", None), getattr(layer, "max", None)
        if lo is not None and hi is not None and hi > lo and path not in ranges:
            ranges[path] = (float(lo), float(hi))

    from .samples import sample_for

    for path in wanted:
        here = live.get(path)
        if here is None:
            # Nothing supplies it: a believable stand-in, a word for a word,
            # rather than a number invented for a message or a song title.
            sample = sample_for(path)
            if sample is not None and (sample.text is not None or not sample.moves):
                snap.readings[path] = Reading(value=sample.value, unit=sample.unit,
                                              text=sample.text)
                continue
            if sample is not None:
                here = {"value": sample.value, "unit": sample.unit, "text": None}
        if here and here.get("text") is not None:
            snap.readings[path] = Reading(value=float(here.get("value") or 0.0),
                                          text=here["text"],
                                          unit=here.get("unit") or "")
            continue
        if here is not None:
            base = float(here.get("value") or 0.0)
            # In proportion to the value and nothing else: a fixed floor made
            # a rate of 0.0175 swing by more than half its size. A reading that
            # really is 0 stays at 0 rather than going negative.
            amp = abs(base) * 0.03
            unit = here.get("unit") or ""
        else:
            lo, hi = ranges.get(path, (0.0, 100.0))
            base = (lo + hi) / 2
            amp = (hi - lo) * 0.3
            unit = ""
        # Not clamped at zero the way _wobble is: a reading can be negative.
        seed = sum(ord(c) for c in path)

        def at(t: float) -> float:
            v = (math.sin(t * 0.9 + seed) * 0.6 + math.sin(t * 2.3 + seed * 0.7) * 0.3
                 + math.sin(t * 5.1 + seed * 1.3) * 0.1)
            return base + v * amp

        snap.readings[path] = Reading(value=at(phase), unit=unit)
        snap.histories[path] = [at(phase - (_HISTORY - 1 - i) * 0.25)
                                for i in range(_HISTORY)]
    return snap
