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
    # None is a number; "" is a word that is currently empty, such as the
    # meeting in progress when there is none. The two must stay apart: an
    # empty word treated as a number put a "0" on the panel.
    text: str | None = None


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
# A number may be written with nothing before the point: Apache prints a load
# of 0.00734 as ".00734", which used to be read as 734.
_NUM = re.compile(r"[-+]?(?:\d+(?:[.,]\d+)?|[.,]\d+)")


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


# ------------------------------------------------------- talking to a source

MAX_REPLY = 8 * 1024 * 1024     # far above any real reply; LHM's is ~200 KB


class _NoRedirect(__import__("urllib.request").request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None             # a 30x surfaces as an HTTPError instead


class _Capped:
    """A reply that refuses to read past MAX_REPLY."""

    def __init__(self, response):
        self._r = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._r.close()

    def read(self, n: int = -1) -> bytes:
        body = self._r.read(MAX_REPLY + 1)
        if len(body) > MAX_REPLY:
            raise ValueError(f"the reply was over {MAX_REPLY // 1024 // 1024} MB")
        return body if n < 0 else body[:n]

    def __getattr__(self, name):
        return getattr(self._r, name)


def open_url(target, timeout: float):
    """urlopen for a source's address, with the checks a typed address needs.

    Only http and https: urllib would otherwise read file:// and ftp://, so
    an address could be used to read files from this machine. The reply is
    capped in size. A request carrying a token is not redirected, because
    urllib would send the token on to wherever the redirect pointed.
    """
    import urllib.parse
    import urllib.request

    url = target.full_url if isinstance(target, urllib.request.Request) else str(target)
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        raise ValueError("only http:// and https:// addresses can be used")
    has_token = (isinstance(target, urllib.request.Request)
                 and target.get_header("Authorization") is not None)
    if has_token:
        opener = urllib.request.build_opener(_NoRedirect())
        return _Capped(opener.open(target, timeout=timeout))
    return _Capped(urllib.request.urlopen(target, timeout=timeout))
