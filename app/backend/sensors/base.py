"""Sensor readings and the snapshot a render is given.

A snapshot is a complete set of values for one frame. The compositor never
reads hardware itself: it is handed a snapshot, which makes preview, export
and tests identical code paths.
"""
from __future__ import annotations

from dataclasses import dataclass, field


class Tidy(float):
    """A reading's number, written tidily when its format gives no precision.

    A bare {value} used Python's own float formatting, so an air quality
    index printed as 20.86993164742477. No panel wants that: with no
    precision asked for, a number is written with at most two decimals, and
    trailing zeros dropped. A number below 0.1 keeps two significant figures
    instead, so a rate of 0.0155 reads 0.016 rather than 0.02.
    A format that does ask, {value:.4f}, gets exactly what it asks for.
    """

    def __format__(self, spec: str) -> str:
        if spec:
            return float.__format__(self, spec)
        return self.__str__()

    def __str__(self) -> str:
        v = float(self)
        if v != v or v in (float("inf"), float("-inf")):
            return float.__repr__(v)
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        if abs(v) < 0.1:
            return f"{v:.2g}"
        return f"{v:.2f}".rstrip("0").rstrip(".")


@dataclass(slots=True)
class Reading:
    value: float = 0.0
    unit: str = ""
    text: str | None = None  # set for non-numeric readings such as dates

    def formatted(self, spec: str) -> str:
        """Render with a format string like '{value:.0f}{unit}'.

        Textual readings (dates, descriptions) substitute their text for
        {value}, so a panel can use one spec for either kind. A numeric format
        spec applied to text raises, and we fall back to the bare text rather
        than printing a misleading zero.
        """
        from ..safety import format_problem

        val: float | str = self.text if self.text is not None else Tidy(self.value)
        # Checked here too, not only when a panel loads: this is the one place
        # every format reaches, including the format preview's query string.
        if format_problem(spec):
            return str(val)
        try:
            return spec.format(value=val, unit=self.unit, text=self.text or "")
        except Exception:
            return str(val)


@dataclass
class Snapshot:
    readings: dict[str, Reading] = field(default_factory=dict)
    histories: dict[str, list[float]] = field(default_factory=dict)
    # Seconds, for anything that advances on its own rather than on a reading:
    # slideshows, mainly. Supplied by the sensor source so that tests and the
    # editor's scrubber can drive it deterministically instead of using a clock.
    at: float = 0.0

    def reading(self, path: str) -> Reading:
        return self.readings.get(path, Reading())

    def value(self, path: str) -> float:
        return self.reading(path).value

    def text(self, path: str, spec: str) -> str:
        return self.reading(path).formatted(spec)

    def history(self, path: str, n: int) -> list[float]:
        h = self.histories.get(path) or [self.value(path)]
        if len(h) >= n:
            return h[-n:]
        return [h[0]] * (n - len(h)) + h  # left-pad so the line starts at the left edge

    def paths(self) -> list[str]:
        return sorted(self.readings)
