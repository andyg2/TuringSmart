"""Connectors: extra sources of readings the machine cannot supply on its own."""
from __future__ import annotations

from .base import Probe, Sensor, parse_number, parse_unit
from .jsonhttp import JsonHttpConnector
from .lhm import WebConnector, WmiConnector
from .mapping import TARGETS, auto_map, score

__all__ = ["Probe", "Sensor", "parse_number", "parse_unit", "JsonHttpConnector",
           "WebConnector", "WmiConnector", "TARGETS", "auto_map", "score",
           "build", "KINDS"]

KINDS = {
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


def build(entry: dict):
    """Make a connector from a saved settings entry."""
    kind = entry.get("kind") or "lhm-web"
    url = (entry.get("url") or "").strip()
    if kind == "lhm-web":
        return WebConnector(url or KINDS["lhm-web"]["default_url"])
    if kind == "lhm-wmi":
        return WmiConnector(url or KINDS["lhm-wmi"]["default_url"])
    if kind == "json-http":
        return JsonHttpConnector(url)
    raise ValueError(f"unknown connector kind {kind!r}")
