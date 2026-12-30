"""Extra sources of readings, beyond what psutil and NVML can supply.

psutil cannot read CPU temperature on Windows at all, and nothing bundled with
this project can: it needs a driver that reads the hardware directly. Rather
than ship one, which would mean a kernel driver and the antivirus arguments
that come with it, a connector points at something the user has already
installed and vetted themselves.

A connector is deliberately a small thing: say whether it can be reached, and
hand back a flat dictionary of sensor id to value. Mapping those onto panel
binding paths is a separate step, so a connector never has to know what a panel
is, and a mapping can be corrected without touching the connector.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(slots=True)
class Sensor:
    """One reading from a connector, before it is mapped to a binding path."""

    id: str              # the source's own id, e.g. /amdcpu/0/temperature/0
    name: str            # what the source calls it, e.g. "Core (Tctl/Tdie)"
    kind: str            # Temperature, Fan, Load, Clock, Power, Voltage, ...
    value: float
    unit: str = ""
    where: str = ""      # the hardware it belongs to, for telling two apart
    # Some readings are a word, not a number: a weather description, a battery
    # state, a fan mode. `value` still carries whatever number stands behind it
    # so a gauge bound to one is not an error, but `text` is what a panel shows.
    text: str = ""


@dataclass
class Probe:
    """What a connector found, or why it found nothing."""

    ok: bool = False
    detail: str = ""
    sensors: list[Sensor] = field(default_factory=list)
    # True when the failure was Windows refusing access rather than nothing
    # being there. This is the only case where running elevated could change
    # the answer, so it is recorded rather than left for someone to guess at.
    permission: bool = False


def looks_like_access_denied(exc: BaseException) -> bool:
    """Whether an exception is Windows refusing access.

    Checked by number where possible: error 5 is ERROR_ACCESS_DENIED. The text
    is a fallback, because WMI surfaces the same refusal through a COM error
    that carries no useful errno.
    """
    if isinstance(exc, PermissionError):
        return True
    if getattr(exc, "winerror", None) == 5:
        return True
    text = str(exc).lower()
    return "access is denied" in text or "access denied" in text


class Connector(Protocol):
    kind: str            # the connector type, e.g. "lhm"

    def probe(self) -> Probe: ...


# Values arrive as display strings, not numbers: "41,0 °C", "1114 RPM",
# "3,5 GHz". The decimal separator follows the machine's locale, so a German or
# Filipino machine writes a comma where this one writes a dot. Reading that as a
# thousands separator would turn 41.0 degrees into 410.
_NUM = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def parse_number(text: object) -> float | None:
    """Pull a number out of a display string, whatever the decimal separator.

    Returns None rather than 0.0 when there is no number at all, because a
    sensor reporting nothing and a sensor reading zero are different things and
    only one of them is worth showing on a panel.
    """
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    if not isinstance(text, str):
        return None
    m = _NUM.search(text.strip())
    if not m:
        return None
    return float(m.group(0).replace(",", "."))


def parse_unit(text: object) -> str:
    """The trailing unit of a display string: ' C', ' RPM', '%', ' MHz'.

    The degree sign is dropped: panels write their own, and a stray U+00B0
    through a font that lacks it draws as a blank box.
    """
    if not isinstance(text, str):
        return ""
    m = _NUM.search(text.strip())
    if not m:
        return ""
    unit = text.strip()[m.end():].strip()
    unit = unit.replace("\u00b0", "").strip()
    if not unit:
        return ""
    return unit if unit == "%" else f" {unit}"
