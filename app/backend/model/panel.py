"""The panel document: canvas plus an ordered layer stack."""
from __future__ import annotations

import re
from typing import Annotated, Literal, Optional

import yaml
from pydantic import AfterValidator, Field, field_validator, model_validator

from .layers import Layer
from .style import Base, OptionalFill

# Verified against the reference install's background dimensions.
SIZES: dict[str, tuple[int, int]] = {
    '0.96"': (160, 80),
    '2.1"': (480, 480),
    '3.5"': (480, 320),
    '4.6"': (960, 320),
    '5"': (800, 480),
    '5.2"': (1280, 720),
    '8"': (1280, 800),
    '8.8"': (1920, 480),
}


class Meta(Base):
    name: str = "Untitled"
    author: str = ""
    description: str = ""
    # What the gallery files an example under, such as "Energy" or "Media".
    category: str = Field(default="", max_length=40)


class Canvas(Base):
    size: Optional[str] = Field(default=None, description='one of SIZES, e.g. 3.5"')
    orientation: Literal["portrait", "landscape"] = "portrait"
    # The largest Turing screen is 1920 wide. A 100000x100000 canvas would ask
    # Skia for 40 GB.
    width: Optional[int] = Field(default=None, gt=0, le=4096)
    dither: bool = Field(
        default=True,
        description="Ordered dither on the way to 16-bit. Helps gradients and "
                    "glows; makes no difference to photographs, which already "
                    "carry their own texture.")
    height: Optional[int] = Field(default=None, gt=0, le=4096)
    background: OptionalFill = "#000000"

    @model_validator(mode="after")
    def _check(self) -> "Canvas":
        if self.size is None and (self.width is None or self.height is None):
            raise ValueError("canvas needs either size, or both width and height")
        if self.size is not None and self.size not in SIZES:
            raise ValueError(f"unknown size {self.size!r}; known: {', '.join(SIZES)}")
        return self

    def resolve(self) -> tuple[int, int]:
        """Pixel dimensions, taking orientation into account."""
        if self.width is not None and self.height is not None:
            return self.width, self.height
        landscape_w, landscape_h = SIZES[self.size]
        long_side, short_side = max(landscape_w, landscape_h), min(landscape_w, landscape_h)
        if self.orientation == "landscape":
            return long_side, short_side
        return short_side, long_side


_CLOCK = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _clock_time(v: str) -> str:
    if not _CLOCK.match(v.strip()):
        raise ValueError(f"{v!r} is not a time of day such as 22:30")
    return v.strip()


ClockTime = Annotated[str, AfterValidator(_clock_time)]


def minutes_of(clock: str) -> int:
    m = _CLOCK.match(clock)
    return int(m.group(1)) * 60 + int(m.group(2)) if m else 0


class Pages(Base):
    """Several layouts on one panel, shown one at a time.

    Layers carry a page number, 0 meaning every page. The page showing is
    either the reading in `bind`, if one is given and is a page that exists -
    so a Telegram "/page 2" or a Home Assistant switch can choose - or else
    the next one in turn every `seconds`.
    """

    seconds: float = Field(default=0.0, ge=0.0, le=86400.0,
                           description="seconds each page shows; 0 stays on page 1")
    bind: Optional[str] = Field(default=None, max_length=300,
                                description="a reading that picks the page by number")


class Brightness(Base):
    """How bright the screen is, and when it dims.

    Kept in the panel because it is part of how the panel is meant to look:
    a bedside clock wants to be dim at night wherever it is run. Percent, as
    the device takes it.
    """

    day: int = Field(default=50, ge=0, le=100)
    night: int = Field(default=10, ge=0, le=100)
    night_from: ClockTime = "22:00"
    night_to: ClockTime = "07:00"
    # Minutes with no keyboard or mouse input before dimming to `idle`. 0 is
    # never. Read from Windows, so it does nothing elsewhere.
    idle_minutes: float = Field(default=0.0, ge=0.0, le=1440.0)
    idle: int = Field(default=5, ge=0, le=100)

    def level(self, minutes_now: int, idle_seconds: float | None = None) -> int:
        """The brightness for this minute of the day and this much idleness."""
        start, end = minutes_of(self.night_from), minutes_of(self.night_to)
        if start == end:
            at_night = False
        elif start < end:
            at_night = start <= minutes_now < end
        else:                       # across midnight, the usual case
            at_night = minutes_now >= start or minutes_now < end
        level = self.night if at_night else self.day
        if (self.idle_minutes > 0 and idle_seconds is not None
                and idle_seconds >= self.idle_minutes * 60):
            level = min(level, self.idle)
        return level


_TIMER_ID = re.compile(r"^[a-z0-9_]{1,30}$")


class Timer(Base):
    """A reading the panel makes for itself: a clock elsewhere, a countdown,
    or a repeating focus timer.

    Each becomes readings under timer.<id>, so a layer binds timer.london.time
    or timer.focus.remaining like any other reading. They are worked out from
    the clock on every frame, not fetched, which is why a countdown's seconds
    tick where a source read every four seconds could not.
    """

    id: str = Field(description="lower case letters, digits and _, e.g. london")
    kind: Literal["zone", "countdown", "cycle"]
    zone: Optional[str] = Field(default=None, max_length=60,
                                description="zone: a time zone such as Europe/London")
    until: Optional[str] = Field(default=None, max_length=40,
                                 description="countdown: a local date and time, 2027-03-01 09:00")
    work: float = Field(default=25.0, gt=0, le=1440.0, description="cycle: minutes of focus")
    rest: float = Field(default=5.0, ge=0, le=1440.0, description="cycle: minutes of break")
    start: ClockTime = Field(default="09:00", description="cycle: when the first focus begins")

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _TIMER_ID.match(v):
            raise ValueError(f"{v!r}: a timer id is lower case letters, digits and _")
        return v

    @model_validator(mode="after")
    def _needs(self) -> "Timer":
        if self.kind == "zone":
            from zoneinfo import ZoneInfo

            if not self.zone:
                raise ValueError(f"timer {self.id}: a zone timer needs a zone")
            try:
                ZoneInfo(self.zone)
            except Exception:
                raise ValueError(f"timer {self.id}: {self.zone!r} is not a time zone "
                                 f"such as Europe/London") from None
        if self.kind == "countdown":
            from datetime import datetime

            try:
                datetime.fromisoformat((self.until or "").strip())
            except ValueError:
                raise ValueError(f"timer {self.id}: a countdown needs a date and "
                                 f"time such as 2027-03-01 09:00") from None
        return self


class Panel(Base):
    turingsmart: int = Field(default=1, description="format version")
    meta: Meta = Meta()
    canvas: Canvas
    layers: list[Layer] = Field(default_factory=list, max_length=1000)
    pages: Pages = Pages()
    brightness: Optional[Brightness] = None
    timers: list[Timer] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def _unique_timers(self) -> "Panel":
        ids = [t.id for t in self.timers]
        if len(ids) != len(set(ids)):
            raise ValueError("two timers share an id")
        return self

    def page_count(self) -> int:
        return max([layer.page for layer in self.layers] + [1])

    def page_at(self, snap) -> int:
        """Which page shows in this snapshot, from 1."""
        count = self.page_count()
        if self.pages.bind:
            r = snap.readings.get(self.pages.bind)
            if r is not None:
                chosen = int(round(r.value))
                if 1 <= chosen <= count:
                    return chosen
        if self.pages.seconds > 0 and count > 1:
            return int(snap.at // self.pages.seconds) % count + 1
        return 1

    @classmethod
    def from_yaml(cls, text: str) -> "Panel":
        return cls.model_validate(yaml.safe_load(text))

    def to_yaml(self) -> str:
        data = self.model_dump(mode="json", exclude_defaults=True)
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)

    def bound_paths(self) -> set[str]:
        """Every reading some part of the panel shows, wherever it is bound."""
        found: set[str] = set()

        def walk(node) -> None:
            if isinstance(node, dict):
                for key in ("bind", "than"):
                    bind = node.get(key)
                    if isinstance(bind, str) and bind:
                        found.add(bind)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(self.model_dump(mode="json"))
        return found
