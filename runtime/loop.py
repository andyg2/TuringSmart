"""The update loop: read sensors, composite, push what changed."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from serial import SerialException

from app.backend.device.rev_a import DeviceNotFound, Display, FrameStreamer
from app.backend.model.panel import Panel
from app.backend.render.compositor import Compositor
from app.backend.sensors.live import LiveSensors


@dataclass
class Stats:
    frames: int = 0
    rects: int = 0
    bytes_sent: int = 0
    composite_ms: float = 0.0
    push_ms: float = 0.0
    started: float = field(default_factory=time.monotonic)
    error: str | None = None

    def summary(self) -> str:
        if self.error:
            return self.error
        if not self.frames:
            return "starting..."
        mins, secs = divmod(int(time.monotonic() - self.started), 60)
        return (f"{self.frames} frames | {self.composite_ms / self.frames:.0f} ms draw, "
                f"{self.push_ms / self.frames:.0f} ms send | "
                f"{self.bytes_sent / 1e6:.1f} MB | up {mins}m {secs:02d}s")


class PanelRunner:
    """Drives one panel on one display until stopped."""

    def __init__(self, panel: Panel, asset_dir: Path, *, interval: float = 1.0,
                 brightness: int = 50, max_frames: int | None = None) -> None:
        self.panel = panel
        self.asset_dir = asset_dir
        self.interval = interval
        self.brightness = brightness
        self.max_frames = max_frames
        self.stats = Stats()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="panel")
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def wait(self, timeout: float | None = None) -> None:
        """Block until the loop finishes or the timeout expires."""
        if self._thread:
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        try:
            width, height = self.panel.canvas.resolve()
            comp = Compositor(self.panel, base_dir=self.asset_dir)
            sensors = LiveSensors()
            with Display(width, height, brightness=self.brightness) as display:
                streamer = FrameStreamer(display)
                while not self._stop.is_set():
                    cycle = time.perf_counter()
                    t0 = time.perf_counter()
                    img = comp.frame(sensors.snapshot())
                    t1 = time.perf_counter()
                    rects, sent = streamer.update(img)
                    t2 = time.perf_counter()

                    self.stats.frames += 1
                    self.stats.rects += rects
                    self.stats.bytes_sent += sent
                    self.stats.composite_ms += (t1 - t0) * 1000
                    self.stats.push_ms += (t2 - t1) * 1000

                    if self.max_frames and self.stats.frames >= self.max_frames:
                        return
                    # Wait out the remainder rather than sleeping a fixed amount,
                    # so a slow frame does not make the clock drift.
                    self._stop.wait(max(0.0, self.interval - (time.perf_counter() - cycle)))
        except DeviceNotFound:
            self.stats.error = ("No Turing display found.\n\n"
                                "Check the USB cable is connected, then choose "
                                "Reconnect from the tray menu.")
        except SerialException as e:
            # Almost always another program holding the port: the stock Turing
            # app, or a second copy of this one.
            busy = "access is denied" in str(e).lower() or "permission" in str(e).lower()
            self.stats.error = (
                "The display is in use by another program.\n\n"
                "Close the Turing System Monitor app, or any other copy of this "
                "panel, then choose Reconnect from the tray menu."
                if busy else f"Lost contact with the display.\n\n{e}")
        except Exception as e:  # keep the tray alive and readable
            self.stats.error = f"Something went wrong.\n\n{type(e).__name__}: {e}"
