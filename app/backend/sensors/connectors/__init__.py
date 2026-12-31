"""Connectors: extra sources of readings the machine cannot supply on its own.

Each kind declares two things beyond how to reach it:

`platforms` - where it can work at all. Shared memory published by a Windows
program is not something a Raspberry Pi can read, and offering it there wastes
the reader's time and makes the settings page look broken. The runtime is meant
to run on other machines and architectures even though the editor stays on
Windows, so this is checked rather than assumed.

`requires` - the importable modules it needs that are not in the standard
library. The exe builder reads these so a build carries only what the panel
actually uses: bundling an MQTT client into an exe that reads a temperature
over HTTP makes it bigger, slower to start and more interesting to antivirus,
for nothing.
"""
from __future__ import annotations

import sys

from .base import Probe, Sensor, parse_number, parse_unit
from .coretemp import CoreTempConnector
from .glances import GlancesConnector
from .homeassistant import HomeAssistantConnector
from .hwinfo import HwinfoConnector
from .jsonhttp import JsonHttpConnector
from .exchange import FX_CHOICES, ExchangeConnector
from .lhm import WebConnector, WmiConnector
from .mqtt import MqttConnector
from .openmeteo import OpenMeteoConnector
from .prometheus import PrometheusConnector

__all__ = ["Probe", "Sensor", "parse_number", "parse_unit", "CoreTempConnector",
           "HwinfoConnector", "JsonHttpConnector", "WebConnector", "WmiConnector",
           "GlancesConnector", "HomeAssistantConnector", "OpenMeteoConnector",
           "PrometheusConnector", "MqttConnector", "ExchangeConnector",
           "build", "KINDS", "recommend", "cache_seconds", "sources_for",
           "available_kinds", "runs_here", "requirements_for", "missing_requirement"]

ANY = None          # runs anywhere Python does
WINDOWS = ("win32",)

KINDS = {
    # First because it asks least of the user: if Core Temp is running, it
    # works, with nothing to configure, no port to open, no package to install
    # and nothing of ours needing elevation.
    "coretemp": {
        "label": "Core Temp (shared memory)",
        "platforms": WINDOWS,
        "requires": (),
        "needs": "",
        "hint": "Reads the block Core Temp publishes while it is running. "
                "Nothing to configure, no port to open, and this process stays "
                "unelevated. Core Temp just has to be running.",
        "default_url": "",
    },
    "hwinfo": {
        "label": "HWiNFO (shared memory)",
        "platforms": WINDOWS,
        "requires": (),
        "needs": "",
        "hint": "Needs Shared Memory Support turned on in HWiNFO: Settings, Main "
                "Settings. In the free build it switches itself off again after "
                "a while and has to be re-enabled.",
        "default_url": "",
    },
    "lhm-web": {
        "label": "LibreHardwareMonitor (web server)",
        # The monitor is Windows-only, but its web server is just HTTP, so a
        # panel running on a Pi can read the Windows box across the room.
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "hint": "In the monitor: Options, Remote web server, Run. Then give its "
                "data.json address. Nothing is bundled and nothing is launched.",
        "default_url": "http://localhost:8085/data.json",
    },
    "lhm-wmi": {
        "label": "LibreHardwareMonitor (WMI)",
        "platforms": WINDOWS,
        "requires": ("wmi",),
        "needs": "namespace",
        "hint": "No port to open, but it only exists while the monitor is "
                "running, and may need the same elevation the monitor has.",
        "default_url": "root/LibreHardwareMonitor",
    },
    "hass": {
        "label": "Home Assistant",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "token": True,
        "hint": "Reaches everything your Home Assistant already knows: water "
                "levels, weather stations, energy meters, door sensors. Needs a "
                "long-lived access token from your profile page, Security tab.",
        "default_url": "http://homeassistant.local:8123",
    },
    "prometheus": {
        "label": "Prometheus",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "query": True,
        "hint": "For a machine that is not this one. Anything running "
                "node_exporter publishes its temperatures, load, memory and "
                "disks. The default query gathers the ones a panel would show.",
        "default_url": "http://localhost:9090",
    },
    "glances": {
        "label": "Glances (another computer)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "hint": "Full stats from any machine running Glances in web mode: "
                "glances -w. Works against versions 3, 4 and 5, whichever that "
                "server happens to answer.",
        "default_url": "http://localhost:61208",
    },
    "open-meteo": {
        "label": "Weather (Open-Meteo)",
        "platforms": ANY,
        "requires": (),
        "needs": "coords",
        "hint": "Real weather, no account and no key. Give a latitude and "
                "longitude. This is the only connector that uses the internet, "
                "and those coordinates do leave this machine.",
        "default_url": "",
    },
    "exchange": {
        "label": "Exchange rates",
        "platforms": ANY,
        "requires": (),
        "needs": "currencies",
        # The page shows these as a base to pick and a list to tick, rather
        # than a line to type: a currency code is either exactly right or
        # silently wrong, and there is no way to tell which from looking.
        "choices": FX_CHOICES,
        "hint": "Daily reference rates, no account and no key. Published once "
                "a day on working days, so a weekend shows Friday's rates.",
        # The base alone means every rate, and US dollars is the base the
        # exchange rates example is built for.
        "default_url": "USD",
    },
    "mqtt": {
        "label": "MQTT broker",
        "platforms": ANY,
        # The only connector with a dependency outside the standard library.
        # The exe builder bundles it only when a saved connector uses this.
        "requires": ("paho.mqtt",),
        "pip": "paho-mqtt",
        "needs": "url",
        "topic": True,
        "hint": "For devices that publish rather than answer: ESPHome, Tasmota, "
                "a water level float, a rain gauge. Only topics something has "
                "published to since connecting can be seen, so a device that "
                "reports hourly takes that long to appear.",
        "default_url": "localhost:1883",
    },
    "json-http": {
        "label": "Any JSON over HTTP",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "hint": "Any endpoint returning JSON. Numbers are named by their path "
                "into the document, so cpu.package.temp_c reaches that value.",
        "default_url": "",
    },
}


def runs_here(kind: str, platform: str | None = None) -> bool:
    """Whether this kind can work on this machine at all."""
    allowed = KINDS.get(kind, {}).get("platforms", ANY)
    return allowed is ANY or (platform or sys.platform) in allowed


def available_kinds(platform: str | None = None) -> dict:
    """The kinds worth offering here, in the registry's order."""
    return {k: v for k, v in KINDS.items() if runs_here(k, platform)}


# How long a reading fetched over the network is kept before asking again, by
# kind, unless the source sets its own. Public services are the reason: rates
# are published daily and the weather every 15 minutes, so asking every few
# seconds only spends their free quota. A monitor on this machine or the next
# one costs nothing to ask, so those start at 0, which means every refresh.
CACHE_DEFAULTS = {
    "exchange": 3600, "open-meteo": 900, "json-http": 30, "hass": 10,
    "lhm-web": 0, "prometheus": 0, "glances": 0,
}
CACHE_MAX = 86400
for _kind, _seconds in CACHE_DEFAULTS.items():
    KINDS[_kind]["cache"] = _seconds


def cache_seconds(entry: dict) -> int:
    """How long this source's readings are reused before it is asked again."""
    default = CACHE_DEFAULTS.get(entry.get("kind") or "", 0)
    raw = entry.get("cache")
    if raw is None or raw == "":
        return default
    try:
        return max(0, min(CACHE_MAX, int(float(raw))))
    except (TypeError, ValueError):
        return default


def sources_for(connectors: list[dict], bound: set[str]) -> list[dict]:
    """The sources supplying at least one reading a panel binds.

    A built panel only reads these. Reading the rest fetched a weather forecast
    and exchange rates every few seconds for a panel that showed neither.
    """
    return [c for c in connectors
            if any(path in bound for path in (c.get("mapping") or {}))]


def requirements_for(kinds) -> tuple[str, ...]:
    """Every module the named kinds need, deduplicated and sorted.

    Used by the exe builder so a build carries only what it will actually use.
    """
    out: set[str] = set()
    for kind in kinds:
        out.update(KINDS.get(kind, {}).get("requires", ()))
    return tuple(sorted(out))


def missing_requirement(kind: str) -> str | None:
    """The first module this kind needs that is not installed, if any.

    Checked by importing rather than by consulting a list, because the list is
    what a build was told to include and the import is what it actually has.
    """
    import importlib.util

    for module in KINDS.get(kind, {}).get("requires", ()):
        try:
            if importlib.util.find_spec(module) is None:
                return module
        except (ImportError, ValueError):
            return module
    return None


def build(entry: dict, timeout: float | None = None):
    """Make a connector from a saved settings entry.

    `timeout` is for the network routes, and exists for the recommendation
    sweep: a monitor on this machine answers at once, so waiting the full
    allowance only lengthens the "checking" message.
    """
    kind = entry.get("kind") or "lhm-web"
    url = (entry.get("url") or "").strip()
    if kind == "coretemp":
        return CoreTempConnector()
    if kind == "hwinfo":
        return HwinfoConnector()
    if kind == "lhm-web":
        c = WebConnector(url or KINDS["lhm-web"]["default_url"])
        if timeout:
            c.timeout = timeout
        return c
    if kind == "lhm-wmi":
        return WmiConnector(url or KINDS["lhm-wmi"]["default_url"])
    if kind == "json-http":
        c = JsonHttpConnector(url)
        if timeout:
            c.timeout = timeout
        return c
    if kind == "hass":
        c = HomeAssistantConnector(base=url or KINDS["hass"]["default_url"],
                                   token=entry.get("token") or "")
        if timeout:
            c.timeout = timeout
        return c
    if kind == "prometheus":
        c = PrometheusConnector(base=url or KINDS["prometheus"]["default_url"],
                                query=entry.get("query") or "")
        if timeout:
            c.timeout = timeout
        return c
    if kind == "glances":
        c = GlancesConnector(base=url or KINDS["glances"]["default_url"])
        if timeout:
            c.timeout = timeout
        return c
    if kind == "open-meteo":
        c = OpenMeteoConnector(base=url)
        if timeout:
            c.timeout = timeout
        return c
    if kind == "exchange":
        c = ExchangeConnector(base=url or KINDS["exchange"]["default_url"])
        c.cache_for = float(cache_seconds(entry))
        if timeout:
            c.timeout = timeout
        return c
    if kind == "mqtt":
        c = MqttConnector(base=url or KINDS["mqtt"]["default_url"],
                          topic=entry.get("topic") or "#",
                          username=entry.get("username") or "",
                          password=entry.get("password") or "")
        if timeout:
            c.timeout = timeout
        return c
    raise ValueError(f"unknown connector kind {kind!r}")


# Tried in order when looking for something that works. The order is how much
# each asks of the user: the first two need only that the program is running,
# the WMI route needs a package installed, and the last two need an address
# typed in, so they can never be auto-detected.
# Glances is in here because its default port is a fixed, well-known one, so
# "is anything listening on 61208" is a question worth asking unprompted.
# Home Assistant needs a token, Prometheus a query and Open-Meteo coordinates,
# so none of those three can be found without being told, and sweeping for
# them would only ever produce three identical failures.
# What each kind calls itself in a binding path. The number of the instance is
# appended, so three weather sources are weather1, weather2, weather3 and a
# panel can show three towns at once.
SOURCE_NAMES = {
    "coretemp": "coretemp", "hwinfo": "hwinfo", "lhm-web": "lhm",
    "lhm-wmi": "lhm", "hass": "hass", "prometheus": "prom",
    "glances": "glances", "open-meteo": "weather", "exchange": "fx",
    "mqtt": "mqtt", "json-http": "json",
}


def source_name(kind: str) -> str:
    return SOURCE_NAMES.get(kind, kind.replace("-", "") or "source")


def next_instance(kind: str, existing) -> int:
    """The number for a new source of this kind.

    Numbers only go up, and nothing is ever renumbered. Two different traps
    sit here. Renumbering on removal would turn weather2 into weather1, so
    every panel binding /weather2/... would silently start showing a different
    town. Filling the gap left by a removal is the same trap wearing a hat: a
    new source taking the free number 1 inherits every layer bound to
    /weather1/..., which then shows somewhere nobody chose.

    If every source of a kind is gone the count starts again, which is safe:
    those bindings have nothing behind them either way.
    """
    used = {int(e.get("instance") or 0) for e in existing
            if e.get("kind") == kind}
    return max(used) + 1 if used else 1


def binding_path(kind: str, instance: int, sensor_id: str) -> str:
    """The path a panel binds to for one reading of one source.

    The reading keeps the name its own source gave it: a humidity from
    Open-Meteo is /weather1/relative_humidity_2m, not a project-wide name that
    three weather sources would then have to fight over.
    """
    name = source_name(kind)
    tail = sensor_id.lstrip("/")
    head = f"{name}/"
    if tail.startswith(head):
        tail = tail[len(head):]
    return f"/{name}{int(instance) or 1}/{tail}"


AUTO_KINDS = ("coretemp", "hwinfo", "lhm-web", "lhm-wmi", "glances")


# Short, because nothing being there is the common answer and the page is
# waiting on it. Windows tries ::1 before 127.0.0.1, so a refused local
# connection can still take four seconds at the normal allowance.
SWEEP_TIMEOUT = 0.7


def _probe_one(kind: str) -> dict:
    info = KINDS.get(kind, {})
    if not runs_here(kind):
        return {"kind": kind, "label": info.get("label", kind), "ok": False,
                "detail": f"Not available on {sys.platform}.", "fills": []}
    missing = missing_requirement(kind)
    if missing:
        return {"kind": kind, "label": info.get("label", kind), "ok": False,
                "detail": f"Needs the {missing} package, which is not installed.",
                "fills": []}
    try:
        probe = build({"kind": kind}, timeout=SWEEP_TIMEOUT).probe()
    except Exception as e:
        return {"kind": kind, "label": info.get("label", kind), "ok": False,
                "detail": f"{type(e).__name__}: {e}", "fills": []}
    return {"kind": kind, "label": info.get("label", kind), "ok": probe.ok,
            "detail": probe.detail, "sensors": len(probe.sensors),
            # What it would bring, by name. Not which project-wide readings it
            # would fill: there are none, so the honest answer is how many
            # readings are there and what the first few are called.
            "fills": [x.name for x in probe.sensors[:6]] if probe.ok else []}


def recommend() -> list[dict]:
    """Which connectors work on this machine right now, best first.

    Probing is the only honest test. A program being installed says nothing
    about whether it is running or whether its shared memory is switched on,
    and guessing from the installed list would recommend things that then fail.

    Probed in parallel because most of the cost is waiting: the two network
    routes each sit out their own timeout, and done one after another that is
    the better part of ten seconds staring at "checking".
    """
    from concurrent.futures import ThreadPoolExecutor

    kinds = [k for k in AUTO_KINDS if runs_here(k)]
    if not kinds:
        return []
    with ThreadPoolExecutor(max_workers=len(kinds)) as pool:
        out = list(pool.map(_probe_one, kinds))
    # Working first, then whichever fills the most readings.
    out.sort(key=lambda e: (not e["ok"], -len(e["fills"])))
    return out
