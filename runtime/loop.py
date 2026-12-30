"""The update loop: read sensors, composite, push what changed.

Survives the display being unplugged. A panel on a USB cable gets knocked out,
and a monitor that dies permanently the first time that happens is not much of
a monitor, so the loop treats a missing device as a condition to wait through
rather than an error to exit on.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from serial import SerialException

from app.backend.device.rev_a import DeviceNotFound, Display, FrameStreamer
from app.backend.model.panel import Panel
from app.backend.render.compositor import Compositor
from app.backend.sensors.live import LiveSensors

# Back off gently so a long unplug does not spin the CPU or hammer the port,
# but a quick replug is picked up almost at once.
RETRY_FIRST = 1.0
RETRY_MAX = 8.0


def friendly(exc: Exception) -> str:
    """Phrase a device failure for a person, never as a traceback."""
    if isinstance(exc, DeviceNotFound):
        return "No display found. Check the USB cable."
    text = str(exc).lower()
    if "access is denied" in text or "permission" in text:
        return ("The display is in use by another program. Close the Turing "
                "System Monitor app, or any other copy of this panel.")
    if isinstance(exc, SerialException):
        return "Lost contact with the display."
    return f"{type(exc).__name__}: {exc}"


@dataclass
class Stats:
    frames: int = 0
    rects: int = 0
    bytes_sent: int = 0
    composite_ms: float = 0.0
    push_ms: float = 0.0
    reconnects: int = 0
    started: float = field(default_factory=time.monotonic)
    state: str = "starting"      # starting | connected | waiting | stopped
    detail: str | None = None    # why we are waiting
    error: str | None = None     # set only for genuinely fatal problems

    def summary(self) -> str:
        if self.error:
            return self.error
        if self.state == "waiting":
            return self.detail or "Waiting for the display..."
        if not self.frames:
            return "Starting..."
        mins, secs = divmod(int(time.monotonic() - self.started), 60)
        bits = [f"{self.frames} frames",
                f"{self.composite_ms / self.frames:.0f} ms draw, "
                f"{self.push_ms / self.frames:.0f} ms send",
                f"{self.bytes_sent / 1e6:.1f} MB",
                f"up {mins}m {secs:02d}s"]
        if self.reconnects:
            bits.append(f"{self.reconnects} reconnect"
                        f"{'' if self.reconnects == 1 else 's'}")
        return " | ".join(bits)


class PanelRunner:
    """Drives one panel on one display, reconnecting as needed, until stopped."""

    def __init__(self, panel: Panel, asset_dir: Path, *, interval: float = 1.0,
                 brightness: int = 50, max_frames: int | None = None,
                 on_state: Callable[[str, str | None], None] | None = None) -> None:
        self.panel = panel
        self.asset_dir = asset_dir
        self.interval = interval
        self.brightness = brightness
        self.max_frames = max_frames
        self.on_state = on_state
        self.stats = Stats()
        self._stop = threading.Event()
        self._reconnect = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------- control
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="panel")
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        self._set_state("stopped")

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout=timeout)

    def reconnect_now(self) -> None:
        """Ask the loop to drop the current connection and find the panel again."""
        self._reconnect.set()

    # -------------------------------------------------------------- internals
    def _set_state(self, state: str, detail: str | None = None) -> None:
        if self.stats.state == state and self.stats.detail == detail:
            return
        self.stats.state = state
        self.stats.detail = detail
        if self.on_state:
            try:
                self.on_state(state, detail)
            except Exception:
                pass  # a failing notifier must never take the loop down

    def _run(self) -> None:
        try:
            width, height = self.panel.canvas.resolve()
            comp = Compositor(self.panel, base_dir=self.asset_dir)
            sensors = LiveSensors()
        except Exception as e:
            # A bad panel or missing asset is fatal: retrying cannot fix it.
            self.stats.error = f"The panel could not be prepared.\n\n{friendly(e)}"
            self._set_state("stopped")
            return

        delay = RETRY_FIRST
        while not self._stop.is_set():
            try:
                with Display(width, height, brightness=self.brightness) as display:
                    delay = RETRY_FIRST
                    if self.stats.frames:
                        self.stats.reconnects += 1
                    self._set_state("connected")
                    self._reconnect.clear()
                    # A fresh streamer has no previous frame, so reconnecting
                    # redraws the panel whole. That is what we want: the device
                    # was reset by the unplug and its memory is gone.
                    self._session(comp, sensors,
                                  FrameStreamer(display, dither=self.panel.canvas.dither))
                    if self._stop.is_set() or self._finished():
                        return
            except (DeviceNotFound, SerialException, OSError) as e:
                self._set_state("waiting", friendly(e))
            except Exception as e:
                self.stats.error = f"Something went wrong.\n\n{friendly(e)}"
                self._set_state("stopped")
                return
            if self._stop.is_set():
                return
            self._stop.wait(delay)
            delay = min(RETRY_MAX, delay * 2)

    def _finished(self) -> bool:
        return bool(self.max_frames and self.stats.frames >= self.max_frames)

    def _session(self, comp: Compositor, sensors: LiveSensors,
                 streamer: FrameStreamer) -> None:
        """Run until stopped, finished, or the device stops responding."""
        while not self._stop.is_set() and not self._reconnect.is_set():
            cycle = time.perf_counter()
            t0 = time.perf_counter()
            img = comp.frame(sensors.snapshot())
            t1 = time.perf_counter()
            rects, sent = streamer.update(img)   # raises if the device vanished
            t2 = time.perf_counter()

            self.stats.frames += 1
            self.stats.rects += rects
            self.stats.bytes_sent += sent
            self.stats.composite_ms += (t1 - t0) * 1000
            self.stats.push_ms += (t2 - t1) * 1000

            if self._finished():
                return
            # Wait out the remainder rather than sleeping a fixed amount, so a
            # slow frame does not make the clock drift.
            self._stop.wait(max(0.0, self.interval - (time.perf_counter() - cycle)))
