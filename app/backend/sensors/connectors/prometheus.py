"""Prometheus, for readings that live on another machine.

This is the answer to "the server in the cupboard". Anything running
node_exporter publishes its temperatures, load, memory, disk and network, and
every exporter ever written lands in the same place in the same shape.

A Prometheus holds far more series than a 320x480 panel could ever show, so
this asks for a query rather than listing everything. The default gathers the
handful node_exporter publishes that a panel would actually want.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .base import Probe, Sensor, open_url

TIMEOUT = 4.0

# Everything node_exporter offers that a panel might show, in one query.
# The names are matched in one selector, not joined with `or`: `or` keeps a
# series from its right side only when nothing on the left has the same labels,
# and the metric name is not a label it compares. Every load and memory series
# of one machine carries the same instance and job, so a chain of `or` returned
# node_load1 and silently dropped the rest. Seen against a real Prometheus.
# The filesystem can still be joined on, because its labels are its own.
DEFAULT_QUERY = (
    "{__name__=~\"node_hwmon_temp_celsius|node_hwmon_fan_rpm"
    "|node_load1|node_load5|node_load15"
    "|node_memory_MemAvailable_bytes|node_memory_MemTotal_bytes|up\"}"
    " or node_filesystem_avail_bytes{mountpoint=\"/\"}"
)

MAX_SERIES = 300


@dataclass
class PrometheusConnector:
    """Runs one instant query and turns each returned series into a reading."""

    base: str = "http://localhost:9090"
    query: str = DEFAULT_QUERY
    timeout: float = TIMEOUT

    def _url(self) -> str:
        base = self.base.strip().rstrip("/")
        if not base:
            return ""
        if not base.startswith(("http://", "https://")):
            base = f"http://{base}"
        # Trim an endpoint someone pasted whole, so the query is always built
        # the same way rather than appended to whatever they had.
        for tail in ("/api/v1/query", "/api/v1", "/api", "/graph"):
            if base.endswith(tail):
                base = base[: -len(tail)]
                break
        return f"{base}/api/v1/query"

    def probe(self) -> Probe:
        url = self._url()
        if not url:
            return Probe(detail="Give the address of your Prometheus, for example "
                                "http://localhost:9090")
        query = (self.query or DEFAULT_QUERY).strip()
        full = f"{url}?{urllib.parse.urlencode({'query': query})}"
        try:
            with open_url(full, timeout=self.timeout) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            # Prometheus explains a bad query in the body, and that explanation
            # is far more use than the status code it arrives with.
            detail = ""
            try:
                detail = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
            except Exception:
                pass
            if e.code in (401, 403):
                return Probe(permission=True,
                             detail=f"Prometheus refused the request ({e.code}). It "
                                    f"may be behind a proxy that wants a login.")
            return Probe(detail=f"Prometheus answered {e.code}"
                                + (f": {detail}" if detail else f" at {url}."))
        except Exception as e:
            return Probe(detail=f"Could not reach {url}: {e}")

        if payload.get("status") != "success":
            return Probe(detail=f"Prometheus rejected the query: "
                                f"{payload.get('error', 'no reason given')}")
        data = payload.get("data") or {}
        if data.get("resultType") != "vector":
            return Probe(detail=f"That query returns a {data.get('resultType')}, and "
                                f"a panel needs one value per series. Drop any range "
                                f"selector such as [5m].")

        sensors = self._series(data.get("result") or [])
        if not sensors:
            return Probe(detail=f"Prometheus answered, but the query matched nothing. "
                                f"Is the exporter running and being scraped?")
        return Probe(ok=True, sensors=sensors,
                     detail=f"Prometheus at {url}: {len(sensors)} series.")

    def _series(self, result: list) -> list[Sensor]:
        out: list[Sensor] = []
        for item in result[:MAX_SERIES]:
            metric = item.get("metric") or {}
            pair = item.get("value") or []
            if len(pair) != 2:
                continue
            try:
                # Prometheus sends every sample as a string, including NaN
                # and +Inf, which float() accepts and a panel cannot draw.
                value = float(pair[1])
            except (TypeError, ValueError):
                continue
            if value != value or value in (float("inf"), float("-inf")):
                continue
            name = metric.get("__name__") or "value"
            labels = {k: v for k, v in metric.items() if k != "__name__"}
            out.append(Sensor(
                id=f"/prom/{name}{self._label_key(labels)}",
                name=self._label_name(name, labels),
                kind=name,
                value=value,
                unit=self._unit(name),
                where=labels.get("instance") or labels.get("job") or "prometheus",
            ))
        return out

    @staticmethod
    def _label_key(labels: dict) -> str:
        """A stable id for a series, so a saved mapping survives a restart.

        Sorted, because Prometheus does not promise label order and an id that
        reshuffles would quietly unbind whatever the panel was showing.
        """
        if not labels:
            return ""
        inner = ",".join(f"{k}={labels[k]}" for k in sorted(labels))
        return "{" + inner + "}"

    @staticmethod
    def _label_name(name: str, labels: dict) -> str:
        bits = [labels[k] for k in ("chip", "sensor", "device", "mountpoint", "cpu")
                if labels.get(k)]
        return f"{name} {' '.join(bits)}".strip() if bits else name

    @staticmethod
    def _unit(name: str) -> str:
        """The unit from the metric's own name, which Prometheus convention puts
        there as a suffix. Guessing from the value would be worse."""
        for suffix, unit in (("_celsius", " C"), ("_bytes", " B"), ("_rpm", " RPM"),
                             ("_seconds", " s"), ("_volts", " V"), ("_watts", " W"),
                             ("_amps", " A"), ("_hertz", " Hz"), ("_percent", "%"),
                             ("_ratio", "")):
            if name.endswith(suffix):
                return unit
        return ""
