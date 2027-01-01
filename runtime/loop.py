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
from datetime import datetime
from pathlib import Path

from serial import SerialException

from app.backend.device.rev_a import DeviceNotFound
from app.backend.model.panel import Panel
from app.backend.render.compositor import Compositor
from app.backend.sensors import timers
from app.backend.sensors.idle import idle_seconds
from app.backend.sensors.live import LiveSensors

from .transport import (DEFAULT_EDITOR, PROBE_EVERY, DirectTransport,
                        EditorUnavailable, editor_is_shunned, editor_is_up,
                        open_transport)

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
    handovers: int = 0           # times the route to the panel changed
    route: str = ""              # how frames are reaching the panel now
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
        # Which way the frames are going matters when the editor is involved:
        # "via the editor" explains both the extra hop and why the editor's own
        # push gets overwritten a second later.
        if self.route:
            bits.append(f"via {self.route}")
        if self.handovers:
            bits.append(f"{self.handovers} handover"
                        f"{'' if self.handovers == 1 else 's'}")
        return " | ".join(bits)


class PanelRunner:
    """Drives one panel on one display, reconnecting as needed, until stopped."""

    def __init__(self, panel: Panel, asset_dir: Path, *, interval: float = 1.0,
                 brightness: int = 50, max_frames: int | None = None,
                 on_state: Callable[[str, str | None], None] | None = None,
                 editor: str = DEFAULT_EDITOR, prefer_direct: bool = False,
                 allow_editor: bool = True) -> None:
        self.panel = panel
        self.asset_dir = asset_dir
        self.interval = interval
        self.brightness = brightness
        self.max_frames = max_frames
        self.on_state = on_state
        self.editor = editor
        self.prefer_direct = prefer_direct
        self.allow_editor = allow_editor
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
            sensors = LiveSensors(wanted=self.panel.bound_paths())
        except Exception as e:
            # A bad panel or missing asset is fatal: retrying cannot fix it.
            self.stats.error = f"The panel could not be prepared.\n\n{friendly(e)}"
            self._set_state("stopped")
            return

        delay = RETRY_FIRST
        while not self._stop.is_set():
            transport = None
            try:
                transport = self._open(width, height)
                delay = RETRY_FIRST
                if self.stats.frames:
                    # A different route is a handover, not a reconnect: the
                    # panel never went anywhere, we just reached it another way.
                    if self.stats.route and self.stats.route != transport.name:
                        self.stats.handovers += 1
                    else:
                        self.stats.reconnects += 1
                self.stats.route = transport.name
                self._set_state("connected", f"via {transport.name}")
                self._reconnect.clear()
                # A new transport has no previous frame, so taking one over
                # redraws the panel whole. That is what we want: after an
                # unplug or a handover we cannot know what is on the glass.
                self._session(comp, sensors, transport)
                if self._stop.is_set() or self._finished():
                    return
            except EditorUnavailable as e:
                # The editor going away is not a fault to back off from: the
                # panel is most likely sitting there free, and the whole point
                # is to pick it up at once. Backing off here cost 1.9 seconds
                # to change route where taking the port costs 0.9.
                self._set_state("waiting", friendly(e))
                delay = 0.0
            except (DeviceNotFound, SerialException, OSError) as e:
                self._set_state("waiting", friendly(e))
            except Exception as e:
                self.stats.error = f"Something went wrong.\n\n{friendly(e)}"
                self._set_state("stopped")
                return
            finally:
                if transport is not None:
                    transport.close()
            if self._stop.is_set():
                return
            if delay:
                self._stop.wait(delay)
            delay = min(RETRY_MAX, max(RETRY_FIRST, delay * 2))

    def _open(self, width: int, height: int):
        """Open the best available route to the panel."""
        if not self.allow_editor:
            return DirectTransport(width, height, brightness=self.brightness,
                                   dither=self.panel.canvas.dither)
        return open_transport(width, height, brightness=self.brightness,
                              dither=self.panel.canvas.dither,
                              panel_name=self._name(), editor=self.editor,
                              prefer_direct=self.prefer_direct)

    def _name(self) -> str:
        meta = getattr(self.panel, "meta", None)
        return (getattr(meta, "name", None) or "an exported app") if meta else "an exported app"

    def _should_switch(self, transport) -> bool:
        """Has the other side appeared, so we should hand the panel over?

        Only one process can hold the COM port, so the editor and an exported
        app must not both want it. The rule is that a running editor owns it:
        if we are on the port and an editor turns up, we let go; the editor is
        the one a person is actually looking at.

        Going the other way needs no check here, because losing the editor
        shows up as a failed frame, which ends the session and reopens.
        """
        if not self.allow_editor or self.prefer_direct:
            return False
        if transport.via_editor:
            return False
        if editor_is_shunned(self.editor):
            return False      # it answers, but we already know it cannot draw
        return editor_is_up(self.editor)

    def _apply_brightness(self, transport) -> None:
        """Follow the panel's brightness schedule, if it has one.

        Sent only when the level changes: the editor route carries it on every
        frame anyway, and the direct route should not spend a command a second
        saying the same thing.
        """
        schedule = getattr(self.panel, "brightness", None)
        if schedule is None:
            return
        now = datetime.now()
        level = schedule.level(now.hour * 60 + now.minute,
                               idle_seconds() if schedule.idle_minutes else None)
        if level == getattr(transport, "brightness", None):
            return
        try:
            transport.set_brightness(level)
        except Exception:
            pass        # a dimming that fails must not stop the frames
        self.brightness = level

    def _finished(self) -> bool:
        return bool(self.max_frames and self.stats.frames >= self.max_frames)

    def _session(self, comp: Compositor, sensors: LiveSensors, streamer) -> None:
        """Run until stopped, finished, handed over, or the device goes away."""
        next_probe = time.monotonic() + PROBE_EVERY
        while not self._stop.is_set() and not self._reconnect.is_set():
            now = time.monotonic()
            if now >= next_probe:
                next_probe = now + PROBE_EVERY
                if self._should_switch(streamer):
                    self._set_state("waiting", "Handing the panel to the editor.")
                    return
            cycle = time.perf_counter()
            self._apply_brightness(streamer)
            t0 = time.perf_counter()
            snap = timers.apply(sensors.snapshot(), self.panel.timers)
            img = comp.frame(snap)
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
