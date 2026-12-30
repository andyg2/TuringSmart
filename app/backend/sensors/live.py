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
                 ping_host: str = "8.8.8.8", disk: str | None = None) -> None:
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
        # Needs LibreHardwareMonitor and elevation on Windows.
        put("cpu.temperature", 0.0, " C", history=True)
        put("cpu.fan_speed", 0.0, " RPM")
        unavailable |= {"cpu.temperature", "cpu.fan_speed"}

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

        # Weather needs an API key; not wired up.
        for p, u in (("weather.temperature", " C"), ("weather.temperature_felt", " C"),
                     ("weather.humidity", "%")):
            put(p, 0.0, u); unavailable.add(p)
        snap.readings["weather.description"] = Reading(text="")
        unavailable.add("weather.description")

        self.unavailable = unavailable
        return snap

    def describe(self) -> dict:
        return {"gpu": bool(self._gpu), "eth": self._eth, "wlo": self._wlo,
                "disk": self._disk, "unavailable": sorted(self.unavailable)}
