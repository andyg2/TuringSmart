"""Glances, for the full picture of another computer.

Glances runs on Windows, macOS, Linux and the BSDs and serves everything it
knows over HTTP, so this is the way to put a second machine on the panel:
the build server, the NAS, the laptop in the other room.

The API path carries a major version - /api/3, /api/4, /api/5 - and a server
only answers its own. Rather than pin one and break whenever someone upgrades,
this tries the versions newest first and keeps whichever answers.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .base import Probe, Sensor, parse_number, open_url

TIMEOUT = 4.0
DEFAULT_PORT = 61208

# Newest first: a server answers one of these and 404s the rest.
VERSIONS = (5, 4, 3)

MAX_SENSORS = 300


@dataclass
class GlancesConnector:
    base: str = f"http://localhost:{DEFAULT_PORT}"
    timeout: float = TIMEOUT
    version: int = 0            # 0 means discover it

    def _root(self) -> str:
        base = self.base.strip().rstrip("/")
        if not base:
            return ""
        if not base.startswith(("http://", "https://")):
            base = f"http://{base}"
        # Trim a path someone pasted from their browser, back to the host.
        for v in VERSIONS:
            for tail in (f"/api/{v}/all", f"/api/{v}"):
                if base.endswith(tail):
                    return base[: -len(tail)]
        return base

    def _fetch(self, url: str):
        with open_url(url, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    def probe(self) -> Probe:
        root = self._root()
        if not root:
            return Probe(detail=f"Give the address of a Glances server, for example "
                                f"http://localhost:{DEFAULT_PORT}")

        tried = self.version and (self.version,) or VERSIONS
        last = ""
        for v in tried:
            try:
                data = self._fetch(f"{root}/api/{v}/all")
            except urllib.error.HTTPError as e:
                last = f"{e.code} from /api/{v}/all"
                if e.code in (401, 403):
                    return Probe(permission=True,
                                 detail=f"Glances refused the request ({e.code}). It "
                                        f"was started with a password.")
                continue            # wrong major version: try the next
            except Exception as e:
                # A connection that cannot be made will not be made by trying a
                # different path, so stop rather than sit out three timeouts.
                return Probe(detail=f"Could not reach {root}: {e}")
            if not isinstance(data, dict):
                last = f"/api/{v}/all did not return an object"
                continue
            sensors = self._walk(data)
            if not sensors:
                last = f"/api/{v}/all held no numbers"
                continue
            return Probe(ok=True, sensors=sensors,
                         detail=f"Glances {v} at {root}: {len(sensors)} readings.")

        return Probe(detail=f"No Glances API answered at {root}. Tried versions "
                            f"{', '.join(str(v) for v in tried)}"
                            + (f" ({last})." if last else "."))

    def _walk(self, data: dict) -> list[Sensor]:
        """Pull the readings worth having out of the whole dump.

        Glances returns its own structure per section rather than one uniform
        tree, so the sections a panel wants are read by name. Everything else
        is left: a panel has no use for the process list, and walking it would
        bury the handful of useful readings in hundreds.
        """
        out: list[Sensor] = []

        def add(sid, name, kind, value, unit, where):
            if value is None:
                return
            out.append(Sensor(id=f"/glances/{sid}", name=name, kind=kind,
                              value=float(value), unit=unit, where=where))

        host = ""
        if isinstance(data.get("system"), dict):
            host = str(data["system"].get("hostname") or "")
        host = host or "glances"

        cpu = data.get("cpu")
        if isinstance(cpu, dict):
            add("cpu/total", "CPU total", "load", cpu.get("total"), "%", host)
            for key in ("user", "system", "idle", "iowait"):
                add(f"cpu/{key}", f"CPU {key}", "load", cpu.get(key), "%", host)

        mem = data.get("mem")
        if isinstance(mem, dict):
            add("mem/percent", "Memory used", "memory", mem.get("percent"), "%", host)
            for key in ("used", "free", "total", "available"):
                add(f"mem/{key}", f"Memory {key}", "memory",
                    self._mb(mem.get(key)), " MB", host)

        swap = data.get("memswap")
        if isinstance(swap, dict):
            add("swap/percent", "Swap used", "memory", swap.get("percent"), "%", host)

        load = data.get("load")
        if isinstance(load, dict):
            for key, label in (("min1", "1m"), ("min5", "5m"), ("min15", "15m")):
                add(f"load/{key}", f"Load average {label}", "load",
                    load.get(key), "", host)

        for entry in self._items(data.get("sensors")):
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "sensor")
            value = entry.get("value")
            unit = str(entry.get("unit") or "")
            if unit in ("C", "F"):
                kind, unit = "temperature", f" {unit}"
            elif unit == "R":
                kind, unit = "fan", " RPM"
            elif unit == "%":
                kind = "battery"
            else:
                kind = str(entry.get("type") or "sensor")
            add(f"sensors/{label}", label, kind, parse_number(str(value)), unit, host)

        for fs in self._items(data.get("fs")):
            if not isinstance(fs, dict):
                continue
            where = str(fs.get("mnt_point") or fs.get("device_name") or "disk")
            add(f"fs{where}/percent", f"Disk {where}", "disk",
                fs.get("percent"), "%", host)
            for key in ("used", "free", "size"):
                add(f"fs{where}/{key}", f"Disk {where} {key}", "disk",
                    self._gb(fs.get(key)), " GB", host)

        for nic in self._items(data.get("network")):
            if not isinstance(nic, dict):
                continue
            name = str(nic.get("interface_name") or "net")
            for key, label in (("bytes_recv", "down"), ("bytes_sent", "up")):
                rate = nic.get(f"{key}_rate_per_sec")
                if rate is None and f"{key}_cumul" in nic:
                    # Glances 5 renamed them: the bare name is the rate and
                    # the running total moved to "_cumul". In 4 the bare name
                    # was the bytes since the last look, which is not a rate,
                    # so it is only read where the new total sits beside it.
                    rate = nic.get(key)
                if rate is None:
                    continue
                add(f"net/{name}/{label}", f"{name} {label}", "network",
                    round(float(rate) / 1_000_000, 3), " MB/s", host)

        return out[:MAX_SENSORS]

    @staticmethod
    def _items(section) -> list:
        """The rows of a section that holds several things.

        Glances 3 and 4 answer a bare list. Glances 5 wraps it, as
        {"data": [...], "_key": "label", ...}, and reading only the old shape
        lost every sensor, disk and network reading from a Glances 5 without a
        word: the processor and memory still arrived, so it looked connected.
        """
        if isinstance(section, dict):
            section = section.get("data")
        return section if isinstance(section, list) else []

    @staticmethod
    def _mb(v):
        return None if v is None else round(float(v) / 1_048_576, 1)

    @staticmethod
    def _gb(v):
        return None if v is None else round(float(v) / 1_073_741_824, 1)
