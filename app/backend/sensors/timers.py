"""Readings a panel makes for itself: clocks elsewhere, countdowns, focus timers.

They come from the clock, not from a source, so they are worked out on every
frame rather than on a source's four second clock. A countdown read from a
connector would have ticked in jumps of four.

Both routes call `apply`: the runtime with the real time, and the editor's
preview with its own clock, which stands still at a fixed moment when a figure
has to be reproducible. So the preview is the real arithmetic, not a stand-in.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from .base import Reading, Snapshot


def _hms(seconds: float) -> str:
    seconds = int(max(0, seconds))
    days, rest = divmod(seconds, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    if days:
        return f"{days}d {h:02d}:{m:02d}:{s:02d}"
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _zone(timer, now: datetime, put) -> None:
    from zoneinfo import ZoneInfo

    there = now.astimezone(ZoneInfo(timer.zone))
    put("time", text=there.strftime("%H:%M"))
    put("seconds", text=there.strftime("%H:%M:%S"))
    put("time12", text=there.strftime("%I:%M %p").lstrip("0").lower())
    put("day", text=there.strftime("%a %d %b"))
    put("weekday", text=there.strftime("%a"))
    # As a number too, so a dial can be a clock face: 13.5 is half past one.
    put("hour", there.hour + there.minute / 60 + there.second / 3600)
    offset = there.utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    put("offset", minutes / 60, text=f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}")
    put("zone", text=str(timer.zone).rsplit("/", 1)[-1].replace("_", " "))


def _countdown(timer, now: datetime, put) -> None:
    target = datetime.fromisoformat(timer.until.strip())
    if target.tzinfo is None:
        # A date written without a zone is this machine's local time, which
        # is what anyone typing "2027-03-01 09:00" means.
        target = target.astimezone()
    left = (target - now).total_seconds()
    put("remaining", left, " s", text=_hms(left) if left > 0 else "00:00")
    put("days", max(0.0, left) / 86400, text=str(max(0, math.floor(left / 86400))))
    put("hours", max(0.0, left) / 3600)
    put("minutes", max(0.0, left) / 60)
    # Since, once it has passed: the same timer counts up from the event.
    put("elapsed", max(0.0, -left), " s", text=_hms(-left) if left < 0 else "00:00")
    put("done", 1.0 if left <= 0 else 0.0, text="done" if left <= 0 else "")


def _cycle(timer, now: datetime, put) -> None:
    """Focus then break, over and over, from a start time each day.

    Worked out from the time of day rather than kept as state, so every copy
    of the panel, and every restart, agrees on where in the cycle it is.
    """
    from ..model.panel import minutes_of

    work, rest = timer.work * 60, timer.rest * 60
    period = work + rest
    local = now.astimezone()
    start = local.replace(hour=0, minute=0, second=0, microsecond=0) \
        + timedelta(minutes=minutes_of(timer.start))
    if local < start:
        start -= timedelta(days=1)
    into = (local - start).total_seconds()
    round_no, at = divmod(into, period)
    focus = at < work
    length = work if focus else rest
    left = (work - at) if focus else (period - at)
    put("phase", 1.0 if focus else 0.0, text="focus" if focus else "break")
    put("remaining", left, " s", text=_hms(left))
    put("fraction", (length - left) / length * 100 if length else 0.0, "%")
    put("round", float(round_no + 1), text=str(int(round_no) + 1))


_KINDS = {"zone": _zone, "countdown": _countdown, "cycle": _cycle}


def apply(snap: Snapshot, timers, now: datetime | None = None) -> Snapshot:
    """Add every timer's readings to a snapshot. A failing timer is skipped.

    `now` is an aware datetime; None is the real time.
    """
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    for timer in timers or ():
        def put(name: str, value: float = 0.0, unit: str = "", *, text: str | None = None,
                _id=timer.id) -> None:
            snap.readings[f"timer.{_id}.{name}"] = Reading(value=float(value), unit=unit,
                                                          text=text)
        try:
            _KINDS[timer.kind](timer, now, put)
        except Exception:
            continue
    return snap


def paths(timer) -> list[str]:
    """Every reading a timer makes, for the editor's picker."""
    names = {
        "zone": ("time", "seconds", "time12", "day", "weekday", "hour", "offset", "zone"),
        "countdown": ("remaining", "days", "hours", "minutes", "elapsed", "done"),
        "cycle": ("phase", "remaining", "fraction", "round"),
    }[timer.kind]
    return [f"timer.{timer.id}.{n}" for n in names]
