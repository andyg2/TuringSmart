"""Any HTTP endpoint that returns JSON.

So the project is not tied to one monitor. HWiNFO, Glances, Scaphandre, a
Raspberry Pi in the loft, or a script of your own: if it serves JSON over HTTP,
it can fill a binding. Each sensor is named by a dotted path into the document,
so `cpu.package.temp_c` reaches {"cpu": {"package": {"temp_c": 58.4}}}.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .base import Probe, Sensor, parse_number, parse_unit

TIMEOUT = 2.5
MAX_SENSORS = 400


def _flatten(node: object, prefix: str, out: list[Sensor], depth: int = 0) -> None:
    """Every numeric leaf, named by its path into the document."""
    if depth > 8 or len(out) >= MAX_SENSORS:
        return
    if isinstance(node, dict):
        for key, child in node.items():
            _flatten(child, f"{prefix}.{key}" if prefix else str(key), out, depth + 1)
    elif isinstance(node, list):
        for i, child in enumerate(node):
            _flatten(child, f"{prefix}.{i}" if prefix else str(i), out, depth + 1)
    else:
        value = parse_number(node)
        if value is not None:
            out.append(Sensor(id=prefix, name=prefix.split(".")[-1],
                              kind="", value=value, unit=parse_unit(node),
                              where=".".join(prefix.split(".")[:-1])))


class JsonHttpConnector:
    kind = "json-http"

    def __init__(self, url: str, timeout: float = TIMEOUT):
        self.url = url
        self.timeout = timeout

    def probe(self) -> Probe:
        if not self.url:
            return Probe(detail="No address given.")
        try:
            req = urllib.request.Request(self.url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            return Probe(detail=f"{self.url} answered {e.code}.")
        except Exception as e:
            return Probe(detail=f"Nothing answered at {self.url} ({e}).")
        try:
            doc = json.loads(raw)
        except Exception as e:
            return Probe(detail=f"{self.url} did not return JSON ({e}).")
        found: list[Sensor] = []
        _flatten(doc, "", found)
        if not found:
            return Probe(detail=f"{self.url} returned JSON with no numbers in it.")
        return Probe(ok=True, sensors=found,
                     detail=f"{len(found)} numeric values from {self.url}")
