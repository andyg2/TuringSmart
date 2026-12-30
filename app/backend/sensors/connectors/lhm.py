"""LibreHardwareMonitor and OpenHardwareMonitor.

Both are read without bundling anything: the user installs the one they trust
and this points at it. Two ways in, because neither works everywhere:

- **Its web server.** Options > Remote web server > Run, then `data.json` on the
  chosen port. Works from any process, needs no elevation on our side, and is
  the one to prefer. The monitor itself still needs its own elevation to read
  the hardware, which is its business rather than ours.
- **Its WMI namespace.** No port to open, but it only appears while the monitor
  is running, and reading it can need the same elevation the monitor has.

Values from both arrive as display strings, so they go through `parse_number`.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .base import Probe, Sensor, looks_like_access_denied, parse_number, parse_unit

# LibreHardwareMonitor's default. OpenHardwareMonitor uses the same port.
DEFAULT_URL = "http://localhost:8085/data.json"
TIMEOUT = 2.5


# Sensor, machine, hardware, category, sensor: the hardware a reading belongs
# to sits at this depth when the node carries no HardwareId to say so.
HARDWARE_DEPTH = 2


def _walk(node: dict, where: str, out: list[Sensor], depth: int = 0) -> None:
    """Collect every sensor in the tree, noting the hardware each belongs to.

    Recursive on purpose: sensors sit several levels down, under hardware and
    then under a group such as "Temperatures", and a non-recursive read of
    Children misses most of them.

    The hardware name matters because a machine commonly has several sensors
    with the same name. "Temperature" alone cannot tell a CPU package from a
    motherboard probe, and picking the wrong one puts a believable but wrong
    number on the panel. Newer builds mark hardware with a HardwareId; older
    ones do not, so depth is the fallback.
    """
    text = str(node.get("Text") or "")
    sid = node.get("SensorId")
    if node.get("HardwareId") or (depth == HARDWARE_DEPTH and not sid):
        if text:
            where = text
    if sid:
        value = parse_number(node.get("Value"))
        if value is not None:
            out.append(Sensor(
                id=str(sid), name=text, where=where,
                kind=str(node.get("Type") or "").strip(),
                value=value, unit=parse_unit(node.get("Value"))))
    for child in node.get("Children") or ():
        if isinstance(child, dict):
            _walk(child, where, out, depth + 1)


class WebConnector:
    """Read a monitor's `data.json` over HTTP."""

    kind = "lhm-web"

    def __init__(self, url: str = DEFAULT_URL, timeout: float = TIMEOUT):
        self.url = url or DEFAULT_URL
        self.timeout = timeout

    def probe(self) -> Probe:
        try:
            req = urllib.request.Request(self.url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            return Probe(detail=f"{self.url} answered {e.code}. Is this the data.json address?")
        except Exception as e:
            return Probe(detail=f"Nothing answered at {self.url}. Is the monitor running "
                                f"with its web server enabled? ({e})")
        try:
            tree = json.loads(raw)
        except Exception as e:
            return Probe(detail=f"{self.url} did not return JSON ({e})")

        found: list[Sensor] = []
        _walk(tree if isinstance(tree, dict) else {}, "", found)
        if not found:
            return Probe(detail=f"{self.url} answered, but held no sensors with values. "
                                "The monitor may need running as administrator to read them.")
        return Probe(ok=True, sensors=found,
                     detail=f"{len(found)} sensors from {self.url}")


class WmiConnector:
    """Read a monitor's WMI namespace, which exists only while it is running."""

    kind = "lhm-wmi"
    NAMESPACES = ("root/LibreHardwareMonitor", "root/OpenHardwareMonitor")

    def __init__(self, namespace: str | None = None):
        self.namespace = namespace or self.NAMESPACES[0]

    def probe(self) -> Probe:
        try:
            import wmi  # noqa: F401
        except ImportError:
            return Probe(detail="Reading the WMI namespace needs the 'wmi' package "
                                "installed. The web server route needs nothing.")
        try:
            import wmi

            conn = wmi.WMI(namespace=self.namespace)
            rows = conn.Sensor()
        except Exception as e:
            if looks_like_access_denied(e):
                return Probe(permission=True,
                             detail=f"Windows refused access to {self.namespace} ({e}). "
                                    f"The monitor is running elevated and this is not.")
            return Probe(detail=f"Could not read {self.namespace}: {e}. The monitor must "
                                f"be running, and may need to be run as administrator.")
        found = []
        for row in rows:
            value = parse_number(getattr(row, "Value", None))
            if value is None:
                continue
            found.append(Sensor(
                id=str(getattr(row, "Identifier", "") or ""),
                name=str(getattr(row, "Name", "") or ""),
                kind=str(getattr(row, "SensorType", "") or ""),
                where=str(getattr(row, "Parent", "") or ""),
                value=value))
        if not found:
            return Probe(detail=f"{self.namespace} exists but reported no sensors.")
        return Probe(ok=True, sensors=found,
                     detail=f"{len(found)} sensors from {self.namespace}")
