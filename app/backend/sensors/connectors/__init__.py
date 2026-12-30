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
from .mapping import TARGETS, auto_map, score

__all__ = ["Probe", "Sensor", "parse_number", "parse_unit", "CoreTempConnector",
           "HwinfoConnector", "JsonHttpConnector", "WebConnector", "WmiConnector",
           "GlancesConnector", "HomeAssistantConnector", "OpenMeteoConnector",
           "PrometheusConnector", "MqttConnector", "ExchangeConnector",
           "TARGETS", "auto_map", "score", "build", "KINDS", "recommend",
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
        "default_url": "EUR: USD, GBP, JPY, CHF, AUD, CAD, CNY, INR, SGD, "
                       "PHP, ZAR",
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
# Readings that no built-in sensor can produce. They exist in the picker only
# because a connector can fill them, so offering one before its connector works
# is offering a binding that will read 0 on the glass while looking correct in
# the editor. That is the worst failure this project has, so these are hidden
# until something real is behind them.
#
# `prefix` groups a whole family; `paths` names individual readings that sit
# among working ones, like a temperature in with the processor's load.
FAMILIES: tuple[dict, ...] = (
    {"prefix": "fx", "label": "Exchange rates", "kind": "exchange",
     "action": "Add the exchange rates connector"},
    {"prefix": "weather", "label": "Weather", "kind": "open-meteo",
     "action": "Add a weather connector"},
)

# Individual readings a hardware monitor can fill, which live among readings
# this machine takes for itself. The group cannot be collapsed, so these are
# hidden one at a time and summarised by a single line in their group.
MONITOR_PATHS = ("cpu.temperature", "cpu.fan_speed", "cpu.power",
                 "system.temperature", "gpu.temperature", "gpu.fan_speed")
MONITOR_ACTION = "Add a hardware monitor"


def family_of(path: str) -> dict | None:
    """The connector family a reading belongs to, if any."""
    head = path.split(".")[0]
    for fam in FAMILIES:
        if fam["prefix"] == head:
            return fam
    return None


def filler_for(path: str) -> dict | None:
    """What would have to be connected for this reading to be real.

    None means nothing would: gpu.fps and a missing network interface are not
    waiting on a connector, so saying "add one" would be a lie.
    """
    fam = family_of(path)
    if fam is not None:
        return fam
    if path in MONITOR_PATHS:
        return {"prefix": path.split(".")[0], "label": "Hardware monitor",
                "kind": "", "action": MONITOR_ACTION}
    return None


CUSTOM_PREFIX = "custom."
_SLUG_KEEP = "abcdefghijklmnopqrstuvwxyz0123456789"


def _slug(part: str) -> str:
    low = part.lower().replace("[", "").replace("]", "")
    return "".join(c if c in _SLUG_KEEP else "_" for c in low).strip("_")


def panel_path_for(source: str, taken=()) -> str:
    """A binding name for a reading discovered inside someone's JSON.

    `data.result.metrics.house[0].temp.value[1]` is exact but far too long to
    pick out of a list, so the name is built from the end of the path, which is
    the part that says what the reading is. More of the path is taken only when
    that would collide: two readings quietly sharing a name is one of them
    silently replacing the other on the panel.
    """
    parts = [_slug(p) for p in source.replace("]", "]. ").split(".")]
    parts = [p for p in (x.strip() for x in parts) if p]
    if not parts:
        return f"{CUSTOM_PREFIX}reading"
    taken = set(taken)
    for depth in range(1, len(parts) + 1):
        name = f"{CUSTOM_PREFIX}{'_'.join(parts[-depth:])}"
        if name not in taken:
            return name
    # Every length collided, which means the same path twice. Number it rather
    # than hand back a name that is already in use.
    base = f"{CUSTOM_PREFIX}{'_'.join(parts)}"
    n = 2
    while f"{base}_{n}" in taken:
        n += 1
    return f"{base}_{n}"


def _parts(source: str) -> list[str]:
    parts = [_slug(p) for p in source.replace("]", "]. ").split(".")]
    return [p for p in (x.strip() for x in parts) if p] or ["reading"]


def name_discovered(sources) -> dict[str, str]:
    """Panel paths for a set of discovered readings, free of collisions.

    Readings that would share a name all lengthen together, rather than the
    first one keeping the short name and the rest growing. Two temperatures
    from two rooms should be told apart by the room, and that only works if
    both names mention it: `value1` and `house1_temp_value1` look like
    different quantities rather than the same one in two places.
    """
    sources = list(dict.fromkeys(sources))
    chosen: dict[str, str] = {}
    pending = {src: _parts(src) for src in sources}

    depth = 1
    while pending:
        names: dict[str, list[str]] = {}
        for src, parts in pending.items():
            name = f"{CUSTOM_PREFIX}{'_'.join(parts[-depth:])}"
            names.setdefault(name, []).append(src)
        still: dict[str, list[str]] = {}
        for name, owners in names.items():
            # Unique among the pending ones, and not already handed out.
            if len(owners) == 1 and name not in set(chosen.values()):
                chosen[owners[0]] = name
            else:
                for src in owners:
                    still[src] = pending[src]
        if len(still) == len(pending) and depth > max(
                len(p) for p in pending.values()):
            # The whole path is identical: the same source listed twice. Number
            # them rather than hand back a name that is already in use.
            for n, src in enumerate(still, start=2):
                base = f"{CUSTOM_PREFIX}{'_'.join(pending[src])}"
                chosen[src] = f"{base}_{n}"
            break
        pending = still
        depth += 1
    return {src: chosen[src] for src in sources if src in chosen}


def family_paths(paths) -> dict[str, list[str]]:
    """Group readings by the family that fills them, for the picker."""
    out: dict[str, list[str]] = {}
    for p in paths:
        fill = filler_for(p)
        if fill is not None:
            out.setdefault(fill["action"], []).append(p)
    return out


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
            "fills": sorted(auto_map(probe.sensors)) if probe.ok else []}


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
