"""Connectors: extra sources of readings the machine cannot supply on its own."""
from __future__ import annotations

from .base import Probe, Sensor, parse_number, parse_unit
from .coretemp import CoreTempConnector
from .hwinfo import HwinfoConnector
from .jsonhttp import JsonHttpConnector
from .lhm import WebConnector, WmiConnector
from .mapping import TARGETS, auto_map, score

__all__ = ["Probe", "Sensor", "parse_number", "parse_unit", "CoreTempConnector",
           "HwinfoConnector", "JsonHttpConnector", "WebConnector", "WmiConnector",
           "TARGETS", "auto_map", "score", "build", "KINDS", "recommend"]

KINDS = {
    # First because it asks least of the user: if Core Temp is running, it
    # works, with nothing to configure, no port to open, no package to install
    # and nothing of ours needing elevation.
    "coretemp": {
        "label": "Core Temp (shared memory)",
        "needs": "",
        "hint": "Reads the block Core Temp publishes while it is running. "
                "Nothing to configure, no port to open, and this process stays "
                "unelevated. Core Temp just has to be running.",
        "default_url": "",
    },
    "hwinfo": {
        "label": "HWiNFO (shared memory)",
        "needs": "",
        "hint": "Needs Shared Memory Support turned on in HWiNFO: Settings, Main "
                "Settings. In the free build it switches itself off again after "
                "a while and has to be re-enabled.",
        "default_url": "",
    },
    "lhm-web": {
        "label": "LibreHardwareMonitor (web server)",
        "needs": "url",
        "hint": "In the monitor: Options, Remote web server, Run. Then give its "
                "data.json address. Nothing is bundled and nothing is launched.",
        "default_url": "http://localhost:8085/data.json",
    },
    "lhm-wmi": {
        "label": "LibreHardwareMonitor (WMI)",
        "needs": "namespace",
        "hint": "No port to open, but it only exists while the monitor is "
                "running, and may need the same elevation the monitor has.",
        "default_url": "root/LibreHardwareMonitor",
    },
    "json-http": {
        "label": "Any JSON over HTTP",
        "needs": "url",
        "hint": "Any endpoint returning JSON. Numbers are named by their path "
                "into the document, so cpu.package.temp_c reaches that value.",
        "default_url": "",
    },
}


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
    raise ValueError(f"unknown connector kind {kind!r}")


# Tried in order when looking for something that works. The order is how much
# each asks of the user: the first two need only that the program is running,
# the WMI route needs a package installed, and the last two need an address
# typed in, so they can never be auto-detected.
AUTO_KINDS = ("coretemp", "hwinfo", "lhm-web", "lhm-wmi")


# Short, because nothing being there is the common answer and the page is
# waiting on it. Windows tries ::1 before 127.0.0.1, so a refused local
# connection can still take four seconds at the normal allowance.
SWEEP_TIMEOUT = 0.7


def _probe_one(kind: str) -> dict:
    info = KINDS.get(kind, {})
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

    with ThreadPoolExecutor(max_workers=len(AUTO_KINDS)) as pool:
        out = list(pool.map(_probe_one, AUTO_KINDS))
    # Working first, then whichever fills the most readings.
    out.sort(key=lambda e: (not e["ok"], -len(e["fills"])))
    return out
