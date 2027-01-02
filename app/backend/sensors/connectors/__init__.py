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
from collections.abc import Mapping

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
from .airsea import AirQualityConnector, MarineConnector
from .calendar import CalendarConnector
from .checks import CheckConnector
from .crypto import CryptoConnector
from .quakes import QuakeConnector
from .github import GitHubConnector
from .media import MediaConnector
from .picture import PictureConnector
from .rss import RssConnector
from .telegram import TelegramConnector
from .ups import UpsConnector

__all__ = ["Probe", "Sensor", "parse_number", "parse_unit", "CoreTempConnector",
           "HwinfoConnector", "JsonHttpConnector", "WebConnector", "WmiConnector",
           "GlancesConnector", "HomeAssistantConnector", "OpenMeteoConnector",
           "PrometheusConnector", "MqttConnector", "ExchangeConnector",
           "CheckConnector", "GitHubConnector", "MediaConnector", "PictureConnector",
           "RssConnector", "TelegramConnector", "UpsConnector", "CalendarConnector",
           "QuakeConnector", "CryptoConnector", "AirQualityConnector", "MarineConnector",
           "build", "KINDS", "BUILT_IN", "recommend", "cache_seconds", "sources_for",
           "available_kinds", "runs_here", "requirements_for", "missing_requirement"]

ANY = None          # runs anywhere Python does
WINDOWS = ("win32",)

BUILT_IN = {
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
    "media": {
        "label": "Now playing (Windows media)",
        "platforms": WINDOWS,
        "requires": ("winrt.windows.media.control", "winrt.windows.storage.streams",
                     "winrt.windows.foundation"),
        "pip": "winrt-runtime winrt-Windows.Media.Control winrt-Windows.Storage.Streams "
               "winrt-Windows.Foundation winrt-Windows.Foundation.Collections",
        "needs": "",
        "hint": "The title, artist, progress and album art of whatever is playing on "
                "this PC: Spotify, a browser, any player that shows in the Windows "
                "volume flyout. No account, no key, and nothing playing is a status, "
                "not an error.",
        "default_url": "",
    },
    "telegram": {
        "label": "Telegram bot",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "token": True,
        "url_label": "Allowed chat ids",
        "url_hint": "Chat ids allowed to post, separated by commas. Blank accepts "
                    "anyone, and the chat ids that message the bot are shown.",
        "token_hint": "In Telegram, message @BotFather, send /newbot, and paste the "
                      "token it gives you.",
        "hint": "Shows messages sent to your bot, and commands such as /note buy milk "
                "or /page 2 as readings of their own. Anyone who finds a bot can "
                "message it, so put your own chat id in the allowed list.",
        "default_url": "",
    },
    "rss": {
        "label": "News feed (RSS or Atom)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "Feed address",
        "url_hint": "The feed's own address, usually ending in rss, feed or .xml, "
                    "not the web page's.",
        "hint": "The newest five headlines of any news site, blog or status page, as "
                "a list or one ticker line. No account and no key.",
        "default_url": "https://feeds.bbci.co.uk/news/rss.xml",
    },
    "github": {
        "label": "GitHub repository",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "token": True,
        "url_label": "Repository",
        "url_hint": "owner/repo, or paste the repository's github.com address.",
        "token_hint": "Optional for a public repository. A fine-grained token with "
                      "read access raises the limit from 60 to 5000 requests an hour "
                      "and reaches private ones.",
        "hint": "Stars, forks, open issues and pull requests, and whether the latest "
                "CI run passed. Without a token GitHub allows 60 requests an hour, "
                "which the five minute cache stays well inside.",
        "default_url": "",
    },
    "check": {
        "label": "Status checks (is it up)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "Addresses to check",
        "url_hint": "Web addresses or host:port, separated by commas, with an optional "
                    "Name= in front, for example NAS=192.168.1.10:445.",
        "hint": "Up or down and how quickly, for each site or machine listed. Web "
                "addresses are fetched and host:port is connected to; nothing is "
                "pinged, because that needs elevation.",
        "default_url": "",
    },
    "ups": {
        "label": "UPS (NUT or apcupsd)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "UPS server",
        "url_hint": "host:3493/upsname for NUT, or host:3551 for apcupsd. Leave the "
                    "UPS name off to use the first one.",
        "hint": "Battery charge, runtime left, load and whether it is on mains, from "
                "Network UPS Tools or apcupsd. On another machine the daemon must "
                "listen beyond localhost: LISTEN in upsd.conf, or NISIP in apcupsd.conf.",
        "default_url": "localhost:3493",
    },
    "calendar": {
        "label": "Calendar (iCal address)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "Calendar address (.ics)",
        "url_hint": "In Google Calendar: Settings, the calendar, Integrate calendar, "
                    "Secret address in iCal format. A webcal:// link works too.",
        "hint": "The next few events from any calendar that publishes an iCal "
                "address, such as Google or Outlook. The address is a secret: "
                "anyone holding it can read the calendar.",
        "default_url": "",
    },
    "air": {
        "label": "Air quality (Open-Meteo)",
        "platforms": ANY,
        "requires": (),
        "needs": "coords",
        "hint": "Air quality index, particles, gases and UV for one place, no "
                "account and no key. The coordinates are sent to Open-Meteo.",
        "default_url": "",
    },
    "sea": {
        "label": "Sea conditions (Open-Meteo)",
        "platforms": ANY,
        "requires": (),
        "needs": "coords",
        "url_label": "Latitude, longitude at sea",
        "url_hint": "A point on the coast or offshore. A point on land has no sea data.",
        "hint": "Waves, swell, sea temperature and current for one point, no "
                "account and no key. The coordinates are sent to Open-Meteo.",
        "default_url": "",
    },
    "quakes": {
        "label": "Earthquakes (USGS)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "Place and radius (optional)",
        "url_hint": "Latitude, longitude and radius in km, such as 51.5, -0.13, 500. "
                    "Blank is the whole world.",
        "hint": "Earthquakes in the last 24 hours from the US Geological Survey, no "
                "account and no key. The whole world's list is downloaded and "
                "filtered here, so your coordinates never leave this machine.",
        "default_url": "",
    },
    "crypto": {
        "label": "Crypto prices (Coinbase)",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "Coins",
        "url_hint": "Coin codes and the currency to price them in, such as "
                    "BTC, ETH, SOL in USD.",
        "hint": "Live prices and the change over 24 hours from Coinbase's public "
                "market data, no account and no key.",
        "default_url": "BTC, ETH in USD",
    },
    "picture": {
        "label": "Picture from an address",
        "platforms": ANY,
        "requires": (),
        "needs": "url",
        "url_label": "Picture address",
        "url_hint": "An http or https address that opens a picture, such as a "
                    "webcam's snapshot.jpg or a weather radar image.",
        "hint": "Fetches the picture on every refresh and keeps it on this machine "
                "for a picture layer to show. If a fetch fails, the last picture stays "
                "on the panel.",
        "default_url": "",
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
    "telegram": 0, "rss": 600, "github": 300, "picture": 60,
    "check": 30, "ups": 10, "media": 0,
    # The calendar keeps its file for five minutes on its own and works the
    # readings out again each time, so "in 25 min" is never five minutes stale.
    "calendar": 60, "quakes": 300, "crypto": 60, "air": 900, "sea": 900,
}
CACHE_MAX = 86400
for _kind, _seconds in CACHE_DEFAULTS.items():
    BUILT_IN[_kind]["cache"] = _seconds


class _Kinds(Mapping):
    """The built-in kinds, then every installed spec, looked up afresh.

    A mapping rather than a dict so a spec dropped into the specs folder is a
    kind at once, everywhere a kind is looked up, without a restart.
    """

    def _specs(self) -> dict:
        try:
            from .. import specs
        except Exception:       # pragma: no cover - the runtime must still start
            return {}
        return {k: specs.kind_info(v) for k, v in specs.all_specs().items()
                if k not in BUILT_IN}

    def __getitem__(self, kind):
        if kind in BUILT_IN:
            return BUILT_IN[kind]
        return self._specs()[kind]

    def __iter__(self):
        yield from BUILT_IN
        yield from self._specs()

    def __len__(self):
        return len(BUILT_IN) + len(self._specs())

    def __contains__(self, kind):
        return kind in BUILT_IN or kind in self._specs()


KINDS = _Kinds()


def is_spec(entry_or_kind) -> bool:
    """Whether a saved source (or a kind) is read through a spec."""
    if isinstance(entry_or_kind, dict):
        if isinstance(entry_or_kind.get("spec_doc"), dict):
            return True
        entry_or_kind = entry_or_kind.get("kind") or ""
    return entry_or_kind not in BUILT_IN and entry_or_kind in KINDS


def cache_seconds(entry: dict) -> int:
    """How long this source's readings are reused before it is asked again."""
    kind = entry.get("kind") or ""
    default = CACHE_DEFAULTS.get(kind, 0)
    floor = 0
    if kind not in BUILT_IN:
        info = _spec_info(entry)
        if info:
            default, floor = info["cache"], info["cache_min"]
    raw = entry.get("cache")
    if raw is None or raw == "":
        return default
    try:
        # A vendor's floor is not the person's to go below: asking more often
        # than its terms allow gets the account or the address blocked.
        return max(floor, min(CACHE_MAX, int(float(raw))))
    except (TypeError, ValueError):
        return default


def _spec_info(entry: dict) -> dict | None:
    from .. import specs

    doc = entry.get("spec_doc")
    try:
        spec = specs.Spec.model_validate(doc) if isinstance(doc, dict) \
            else specs.get(entry.get("kind") or "")
    except Exception:
        return None
    return specs.kind_info(spec) if spec else None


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
    simple = {
        "telegram": lambda: TelegramConnector(base=url, token=entry.get("token") or ""),
        "rss": lambda: RssConnector(base=url or KINDS["rss"]["default_url"]),
        "github": lambda: GitHubConnector(base=url, token=entry.get("token") or ""),
        "picture": lambda: PictureConnector(base=url),
        "check": lambda: CheckConnector(base=url),
        "ups": lambda: UpsConnector(base=url or KINDS["ups"]["default_url"]),
        "media": lambda: MediaConnector(),
        "quakes": lambda: QuakeConnector(base=url),
        "crypto": lambda: CryptoConnector(base=url or KINDS["crypto"]["default_url"]),
        "air": lambda: AirQualityConnector(base=url),
        "sea": lambda: MarineConnector(base=url),
    }
    if kind == "calendar":
        c = CalendarConnector(base=url)
        c.feed_for = float(max(300, cache_seconds(entry)))
        if timeout:
            c.timeout = timeout
        return c
    if kind in simple:
        c = simple[kind]()
        if timeout:
            c.timeout = timeout
        return c
    if is_spec(entry):
        from .. import specs

        try:
            return specs.source_for(entry, timeout=timeout)
        except specs.SpecError as e:
            raise ValueError(str(e)) from e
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
    "telegram": "telegram", "rss": "rss", "github": "github", "picture": "picture",
    "check": "check", "ups": "ups", "media": "media",
    "calendar": "calendar", "quakes": "quakes", "crypto": "crypto",
    "air": "air", "sea": "sea",
}


def source_name(kind: str) -> str:
    if kind in SOURCE_NAMES:
        return SOURCE_NAMES[kind]
    if kind not in BUILT_IN:
        from .. import specs

        spec = specs.get(kind)
        if spec is not None:
            return spec.source
    return kind.replace("-", "") or "source"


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
