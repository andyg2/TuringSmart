"""Reconnect behaviour. No hardware: the display and renderer are stubbed.

An unplugged panel must be a condition the runtime waits through, not an error
it dies on, so these cover the transitions a real cable yank produces.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from PIL import Image
from serial import SerialException

from app.backend.device.rev_a import DeviceNotFound
from runtime import loop as loop_mod
from runtime import transport as transport_mod
from runtime.loop import PanelRunner, friendly


def direct_runner(panel, **kw):
    """A runner pinned to the wire.

    These tests are about surviving a yanked cable, not about which route to
    the panel is chosen, so they take the port directly and never consult an
    editor. Routing has its own tests.
    """
    kw.setdefault("allow_editor", False)
    return PanelRunner(panel, Path("."), **kw)


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    monkeypatch.setattr(loop_mod, "RETRY_FIRST", 0.02)
    monkeypatch.setattr(loop_mod, "RETRY_MAX", 0.05)


@pytest.fixture(autouse=True)
def stub_render(monkeypatch):
    class Comp:
        def __init__(self, *a, **k): pass
        def frame(self, _snap): return Image.new("RGB", (8, 8))

    class Sensors:
        def __init__(self, *a, **k): pass
        def snapshot(self): return object()

    monkeypatch.setattr(loop_mod, "Compositor", Comp)
    monkeypatch.setattr(loop_mod, "LiveSensors", Sensors)


class FakeStreamer:
    """Fails on demand, the way a yanked cable fails mid-write."""

    def __init__(self, display, dither=None): self.display = display

    def update(self, _img):
        if self.display.fail_after is not None and self.display.sent >= self.display.fail_after:
            raise SerialException("write failed")
        self.display.sent += 1
        return 1, 128


def make_display(script):
    """script: list of exceptions to raise on construction, then succeed."""
    attempts = {"n": 0}

    class FakeDisplay:
        instances = []

        def __init__(self, *a, fail_after=None, **k):
            i = attempts["n"]
            attempts["n"] += 1
            if i < len(script) and script[i] is not None:
                raise script[i]
            self.sent = 0
            self.fail_after = FakeDisplay.fail_after
            FakeDisplay.instances.append(self)

        def __enter__(self): return self
        def __exit__(self, *e): return None

    FakeDisplay.fail_after = None
    FakeDisplay.attempts = attempts
    return FakeDisplay


def run_for(runner, seconds=1.5, until=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if until and until():
            return True
        time.sleep(0.01)
    return bool(until and until())


@pytest.fixture
def panel():
    from app.backend.model.panel import Panel
    return Panel.from_yaml("canvas: {size: '3.5\"'}\nlayers: []\n")


def test_runs_when_the_display_is_present(monkeypatch, panel):
    monkeypatch.setattr(transport_mod, "Display", make_display([]))
    monkeypatch.setattr(transport_mod, "FrameStreamer", FakeStreamer)
    r = direct_runner(panel, interval=0.01)
    r.start()
    assert run_for(r, until=lambda: r.stats.frames >= 3)
    r.stop()
    assert r.stats.state == "stopped"
    assert r.stats.error is None


def test_absent_display_waits_instead_of_dying(monkeypatch, panel):
    """Plugging the panel in after launch must work."""
    monkeypatch.setattr(transport_mod, "Display",
                        make_display([DeviceNotFound("nope")] * 3))
    monkeypatch.setattr(transport_mod, "FrameStreamer", FakeStreamer)
    r = direct_runner(panel, interval=0.01)
    r.start()
    assert run_for(r, until=lambda: r.stats.state == "waiting")
    assert r.stats.error is None, "a missing display is not a fatal error"
    assert "USB" in (r.stats.detail or "")
    # once it appears, the loop picks it up without being told
    assert run_for(r, until=lambda: r.stats.frames >= 2)
    assert r.stats.state == "connected"
    r.stop()


def test_disconnect_midway_reconnects_and_counts(monkeypatch, panel):
    Fake = make_display([])
    Fake.fail_after = 3           # die after three frames, like a cable yank
    monkeypatch.setattr(transport_mod, "Display", Fake)
    monkeypatch.setattr(transport_mod, "FrameStreamer", FakeStreamer)
    r = direct_runner(panel, interval=0.01)
    r.start()
    assert run_for(r, until=lambda: r.stats.reconnects >= 2)
    r.stop()
    assert r.stats.error is None
    assert len(Fake.instances) >= 3, "each reconnect must build a fresh Display"


def test_reconnect_redraws_the_whole_panel(monkeypatch, panel):
    """The device loses its memory when unplugged, so a fresh streamer is required."""
    Fake = make_display([])
    Fake.fail_after = 2
    made = []
    monkeypatch.setattr(transport_mod, "Display", Fake)
    monkeypatch.setattr(transport_mod, "FrameStreamer",
                        lambda d, **kw: made.append(d) or FakeStreamer(d))
    r = direct_runner(panel, interval=0.01)
    r.start()
    run_for(r, until=lambda: r.stats.reconnects >= 1)
    r.stop()
    assert len(made) >= 2, "a reconnect reused the old streamer"


def test_state_callback_reports_transitions(monkeypatch, panel):
    Fake = make_display([])
    Fake.fail_after = 2
    monkeypatch.setattr(transport_mod, "Display", Fake)
    monkeypatch.setattr(transport_mod, "FrameStreamer", FakeStreamer)
    seen = []
    r = direct_runner(panel, interval=0.01,
                    on_state=lambda s, d: seen.append(s))
    r.start()
    run_for(r, until=lambda: r.stats.reconnects >= 1)
    r.stop()
    assert "connected" in seen and "waiting" in seen
    assert seen.index("connected") < seen.index("waiting")


def test_a_failing_notifier_cannot_stop_the_panel(monkeypatch, panel):
    monkeypatch.setattr(transport_mod, "Display", make_display([]))
    monkeypatch.setattr(transport_mod, "FrameStreamer", FakeStreamer)

    def boom(_s, _d):
        raise RuntimeError("tray exploded")

    r = direct_runner(panel, interval=0.01, on_state=boom)
    r.start()
    assert run_for(r, until=lambda: r.stats.frames >= 3)
    r.stop()
    assert r.stats.error is None


def test_each_runner_has_its_own_reconnect_flag(panel):
    """A shared class-level Event would make one runner reconnect another."""
    a = PanelRunner(panel, Path("."))
    b = PanelRunner(panel, Path("."))
    a.reconnect_now()
    assert a._reconnect.is_set() and not b._reconnect.is_set()


@pytest.mark.parametrize("exc,expect", [
    (DeviceNotFound("x"), "USB"),
    (SerialException("Access is denied."), "in use by another program"),
    (SerialException("device reports readiness"), "Lost contact"),
])
def test_device_errors_are_plain_english(exc, expect):
    message = friendly(exc)
    assert expect in message
    assert "Traceback" not in message and "Exception" not in message
