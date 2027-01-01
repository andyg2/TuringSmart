"""Live hardware sensors.

Deliberately dependency-light and failure-tolerant: anything unavailable reads
zero and is listed in `unavailable`, rather than raising. A panel bound to a
sensor this machine cannot provide should show 0, not crash the runtime on
someone else's hardware.

CPU temperature and fan speed need LibreHardwareMonitor and administrator
rights on Windows, so they are normally unavailable. NVIDIA GPUs report fully
through NVML without elevation.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from collections import deque
from datetime import datetime

import psutil

from .base import Reading, Snapshot

HISTORY = 120
_VIRTUAL_HINTS = ("loopback", "vethernet", "virtual", "pseudo", "teredo", "isatap")


def _nvml():
    try:
        import pynvml
        pynvml.nvmlInit()
        if pynvml.nvmlDeviceGetCount() > 0:
            return pynvml, pynvml.nvmlDeviceGetHandleByIndex(0)
    except Exception:
        pass
    return None, None


class LiveSensors:
    """Polls real hardware and produces Snapshots.

    Cheap readings refresh every call; expensive ones are throttled. Network
    rates are derived from counter deltas, so the first snapshot reports zero.
    """

    def __init__(self, *, eth: str | None = None, wlo: str | None = None,
                 ping_host: str = "8.8.8.8", disk: str | None = None,
                 wanted: set[str] | None = None) -> None:
        # The readings the panel shows. A source supplying none of them is not
        # read at all; None, for the editor, reads every source.
        self._wanted = set(wanted) if wanted is not None else None
        self._nvml, self._gpu = _nvml()
        self._hist: dict[str, deque[float]] = {}
        self._net_prev: dict[str, tuple[float, float, float]] = {}
        self._disk = disk or ("C:\\" if psutil.WINDOWS else "/")
        self._eth, self._wlo = self._pick_interfaces(eth, wlo)
        self._ping_host = ping_host
        self._ping_ms = 0.0
        self._slow: dict[str, float] = {}
        self._slow_at = 0.0
        psutil.cpu_percent(interval=None)  # prime the delta
        self._start_ping_thread()
        self.unavailable: set[str] = set()
        # Readings from a connector the user configured, such as a hardware
        # monitor they installed themselves. Refreshed on its own slow clock:
        # a temperature does not change meaningfully in a second and reading it
        # goes over HTTP, which must not sit in the frame path.
        self._extra: dict[str, tuple[float, str]] = {}
        self._extra_at = 0.0
        self._extra_error: str | None = None
        self._connectors_loaded = False
        # Each source is kept between reads, so what it caches survives: the
        # exchange rates are meant to be fetched hourly, not every 4 seconds.
        self._built: dict[str, object] = {}
        self._extra_thread: threading.Thread | None = None
        # Each source's last answer and when it came, reused for its cache
        # seconds so a public service is not asked every refresh.
        self._read: dict[str, tuple[float, object]] = {}

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _pick_interfaces(eth: str | None, wlo: str | None) -> tuple[str | None, str | None]:
        """Choose the two busiest real interfaces when not configured."""
        counters = psutil.net_io_counters(pernic=True)
        real = {n: c for n, c in counters.items()
                if not any(h in n.lower() for h in _VIRTUAL_HINTS)}
        ranked = sorted(real, key=lambda n: real[n].bytes_sent + real[n].bytes_recv, reverse=True)
        return (eth or (ranked[0] if ranked else None),
                wlo or (ranked[1] if len(ranked) > 1 else None))

    def _start_ping_thread(self) -> None:
        """TCP connect timing. No raw sockets, so no elevation needed."""
        def loop() -> None:
            while True:
                t0 = time.perf_counter()
                try:
                    with socket.create_connection((self._ping_host, 53), timeout=2):
                        self._ping_ms = (time.perf_counter() - t0) * 1000
                except OSError:
                    self._ping_ms = 0.0
                time.sleep(10)
        threading.Thread(target=loop, daemon=True, name="ping").start()

    def _push(self, path: str, value: float) -> None:
        h = self._hist.setdefault(path, deque(maxlen=HISTORY))
        h.append(value)

    def _net_rate(self, nic: str | None) -> tuple[float, float, float, float]:
        """(up MB/s, down MB/s, uploaded GB, downloaded GB)."""
        if not nic:
            return 0.0, 0.0, 0.0, 0.0
        c = psutil.net_io_counters(pernic=True).get(nic)
        if c is None:
            return 0.0, 0.0, 0.0, 0.0
        now = time.monotonic()
        prev = self._net_prev.get(nic)
        self._net_prev[nic] = (now, c.bytes_sent, c.bytes_recv)
        if prev is None:
            return 0.0, 0.0, c.bytes_sent / 1e9, c.bytes_recv / 1e9
        dt = max(1e-3, now - prev[0])
        return ((c.bytes_sent - prev[1]) / dt / 1e6, (c.bytes_recv - prev[2]) / dt / 1e6,
                c.bytes_sent / 1e9, c.bytes_recv / 1e9)

    def _slow_values(self) -> dict[str, float]:
        """Disk usage and anything else not worth polling every frame."""
        if time.monotonic() - self._slow_at > 10:
            try:
                du = psutil.disk_usage(self._disk)
                self._slow = {"used": du.used / 1e9, "free": du.free / 1e9,
                              "total": du.total / 1e9, "percent": du.percent}
            except OSError:
                self._slow = {"used": 0.0, "free": 0.0, "total": 0.0, "percent": 0.0}
            self._slow_at = time.monotonic()
        return self._slow

    # -------------------------------------------------------------- public
    # A connector read costs a round trip, so it is not done per frame.
    EXTRA_EVERY = 4.0
    RETRY_FAILED = 60

    def _refresh_extra(self) -> None:
        """Re-read the configured connectors, at most every EXTRA_EVERY seconds.

        Failure is silent to the panel and recorded for the editor: a monitor
        that has been closed must leave the panel showing its last known value
        rather than taking the runtime down.
        """
        now = time.monotonic()
        if self._connectors_loaded and now - self._extra_at < self.EXTRA_EVERY:
            return
        self._extra_at = now
        self._connectors_loaded = True
        try:
            from ..settings import load as load_settings
            from .connectors import build as build_connector
            from .connectors import cache_seconds

            # value, unit, text. Text matters for readings that are a word -
            # a weather description, a battery state - which a panel shows
            # instead of the number standing behind them.
            found: dict[str, tuple[float, str, str]] = {}
            errors = []
            built: dict[str, object] = {}
            read: dict[str, tuple[float, object]] = {}
            for entry in load_settings().get("connectors") or []:
                if not entry.get("enabled", True):
                    continue
                mapping = entry.get("mapping") or {}
                if not mapping:
                    continue
                if self._wanted is not None and not any(p in self._wanted for p in mapping):
                    continue
                try:
                    key = json.dumps(entry, sort_keys=True, default=str)
                    source = self._built.get(key) or build_connector(entry)
                    built[key] = source
                    last = self._read.get(key)
                    keep = cache_seconds(entry)
                    if last is not None and not last[1].ok:
                        # A failed answer is retried sooner, but not every
                        # refresh: a service that is down is not helped by it.
                        keep = min(keep, self.RETRY_FAILED)
                    if last is None or now - last[0] >= keep:
                        last = (now, source.probe())
                    read[key] = last
                    probe = last[1]
                except Exception as e:
                    errors.append(f"{entry.get('kind')}: {e}")
                    continue
                if not probe.ok:
                    errors.append(probe.detail)
                    continue
                by_id = {sensor.id: sensor for sensor in probe.sensors}
                for path, chosen in mapping.items():
                    sensor_id = chosen.get("sensor_id") if isinstance(chosen, dict) else chosen
                    sensor = by_id.get(sensor_id)
                    if sensor is not None:
                        unit = (chosen.get("unit") if isinstance(chosen, dict) else "") \
                            or sensor.unit
                        found[path] = (sensor.value, unit, sensor.text)
            self._extra = found
            self._built = built
            self._read = read
            self._extra_error = "; ".join(errors) if errors and not found else None
        except Exception as e:
            self._extra_error = f"{type(e).__name__}: {e}"

    def snapshot(self) -> Snapshot:
        snap = Snapshot(at=time.monotonic())
        unavailable: set[str] = set()

        def put(path: str, value: float, unit: str = "", *, history: bool = False) -> None:
            snap.readings[path] = Reading(value=value, unit=unit)
            if history:
                self._push(path, value)
                snap.histories[path] = list(self._hist[path])

        # CPU
        put("cpu.percent", psutil.cpu_percent(interval=None), "%", history=True)
        freq = psutil.cpu_freq()
        put("cpu.frequency", freq.current if freq else 0.0, " MHz", history=True)
        try:
            one, five, fifteen = psutil.getloadavg()
        except (AttributeError, OSError):
            one = five = fifteen = 0.0
        put("cpu.load.1", one); put("cpu.load.5", five); put("cpu.load.15", fifteen)
        # No processor temperature or fan here, not even a zero. Nothing
        # built in can read them, and a zero in this list is a reading the
        # editor offers and a panel then shows. They arrive under the path of
        # whichever source reads them, /coretemp1/temperature/max, and are
        # simply absent until one is set up.

        # GPU via NVML
        if self._gpu is not None:
            n = self._nvml
            try:
                util = n.nvmlDeviceGetUtilizationRates(self._gpu)
                mem = n.nvmlDeviceGetMemoryInfo(self._gpu)
                put("gpu.percent", float(util.gpu), "%", history=True)
                put("gpu.memory.percent", mem.used / mem.total * 100, "%", history=True)
                put("gpu.memory.used", mem.used / 1e6, " MB")
                put("gpu.memory.total", mem.total / 1e6, " MB")
                put("gpu.temperature", float(n.nvmlDeviceGetTemperature(self._gpu, 0)), " C",
                    history=True)
                try:
                    put("gpu.fan_speed", float(n.nvmlDeviceGetFanSpeed(self._gpu)), "%")
                except Exception:
                    put("gpu.fan_speed", 0.0, "%"); unavailable.add("gpu.fan_speed")
                put("gpu.frequency",
                    float(n.nvmlDeviceGetClockInfo(self._gpu, 0)), " MHz", history=True)
            except Exception:
                self._gpu = None
        if self._gpu is None:
            for p, u in (("gpu.percent", "%"), ("gpu.memory.percent", "%"),
                         ("gpu.memory.used", " MB"), ("gpu.memory.total", " MB"),
                         ("gpu.temperature", " C"), ("gpu.fan_speed", "%"),
                         ("gpu.frequency", " MHz")):
                put(p, 0.0, u, history=p.endswith(("percent", "temperature")))
                unavailable.add(p)
        put("gpu.fps", 0.0, " FPS")
        unavailable.add("gpu.fps")

        # Memory
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        put("memory.virtual.percent", vm.percent, "%", history=True)
        put("memory.virtual.used", vm.used / 1e9, " GB")
        put("memory.virtual.free", vm.available / 1e9, " GB")
        put("memory.virtual.total", vm.total / 1e9, " GB")
        put("memory.swap.percent", sw.percent, "%")

        # Disk
        d = self._slow_values()
        put("disk.percent", d["percent"], "%")
        put("disk.used", d["used"], " GB")
        put("disk.free", d["free"], " GB")
        put("disk.total", d["total"], " GB")

        # Network
        for key, nic in (("eth", self._eth), ("wlo", self._wlo)):
            up, down, upd, downd = self._net_rate(nic)
            put(f"net.{key}.up", up, " MB/s", history=True)
            put(f"net.{key}.down", down, " MB/s", history=True)
            put(f"net.{key}.uploaded", upd, " GB")
            put(f"net.{key}.downloaded", downd, " GB")
            if nic is None:
                unavailable |= {f"net.{key}.up", f"net.{key}.down"}

        put("ping", self._ping_ms, " ms", history=True)

        # Clock and uptime
        now = datetime.now()
        snap.readings["date.day"] = Reading(text=now.strftime("%a %d %b"))
        snap.readings["date.hour"] = Reading(text=now.strftime("%H:%M:%S"))
        up_s = int(time.time() - psutil.boot_time())
        put("uptime.seconds", float(up_s), " s")
        snap.readings["uptime.formatted"] = Reading(
            text=f"{up_s // 86400}d {up_s % 86400 // 3600:02d}:{up_s % 3600 // 60:02d}")

        # Readings no built-in sensor can produce: the weather, and exchange
        # rates. Zero and unavailable until a connector fills them below.
        #
        # They have to be named here rather than left out. A path the stub
        # offers but the live snapshot never mentions was treated as available,
        # so an exchange rate bound today looked right in the editor and read 0
        # on the glass with no warning anywhere - the exact failure the
        # unavailable list exists to prevent.
        from . import stub as _stub

        for p in _stub.CONNECTOR_ONLY:
            r = _stub.BASE.get(p)
            if r is None or r[1] == "" and p.endswith((".description", ".base", ".date")):
                snap.readings[p] = Reading(text="")
            else:
                put(p, 0.0, r[1])
            unavailable.add(p)

        # Anything a connector supplies overrides the built-in zero and stops
        # being reported as unavailable, which is what makes the editor's
        # warning disappear once a monitor is wired up.
        self._kick_extra()
        for path, (value, unit, text) in self._extra.items():
            # An empty text stays text: it is a word with nothing to say just
            # now, and turning it into None printed the number behind it, 0.
            snap.readings[path] = Reading(value=value, unit=unit, text=text)
            self._push(path, value)
            snap.histories[path] = list(self._hist[path])
            unavailable.discard(path)

        self.unavailable = unavailable
        return snap

    def _kick_extra(self) -> None:
        """Keep the connector readings fresh without the frame waiting on them.

        The first read is done in line, so the first frame shows real values.
        Later ones run on a thread: a weather service takes a second to answer
        and up to its timeout when it is down, and a frame that waited would
        reach the screen late, followed at once by the next one.
        """
        if not self._connectors_loaded:
            self._refresh_extra()
            return
        if time.monotonic() - self._extra_at < self.EXTRA_EVERY:
            return
        if self._extra_thread is not None and self._extra_thread.is_alive():
            return
        self._extra_thread = threading.Thread(target=self._refresh_extra,
                                              name="connectors", daemon=True)
        self._extra_thread.start()

    def describe(self) -> dict:
        return {"gpu": bool(self._gpu), "eth": self._eth, "wlo": self._wlo,
                "disk": self._disk, "unavailable": sorted(self.unavailable)}
