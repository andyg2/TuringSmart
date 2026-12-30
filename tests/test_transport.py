"""Choosing between the wire and the editor, and switching when things change.

Only one process can hold the COM port. The rule is that a running editor owns
it and an exported app routes through it; with no editor, the app takes the
port. These cover both directions of that, because getting it wrong leaves
either two programs fighting over a port or a panel nobody is drawing on.
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from PIL import Image
from serial import SerialException

from app.backend.device.rev_a import DeviceNotFound
from runtime import loop as loop_mod
from runtime import transport as transport_mod
from runtime.loop import PanelRunner
from runtime.transport import ApiTransport, EditorUnavailable, open_transport


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(loop_mod, "RETRY_FIRST", 0.02)
    monkeypatch.setattr(loop_mod, "RETRY_MAX", 0.05)
    monkeypatch.setattr(loop_mod, "PROBE_EVERY", 0.05)


@pytest.fixture(autouse=True)
def stub_render(monkeypatch):
    class Comp:
        def __init__(self, *a, **k): pass
        def frame(self, _snap): return Image.new("RGB", (8, 8), (10, 20, 30))

    class Sensors:
        def __init__(self, *a, **k): pass
        def snapshot(self): return object()

    monkeypatch.setattr(loop_mod, "Compositor", Comp)
    monkeypatch.setattr(loop_mod, "LiveSensors", Sensors)


@pytest.fixture
def panel():
    from app.backend.model.panel import Panel
    return Panel.from_yaml(
        "meta: {name: Test Panel}\ncanvas: {size: '3.5\"'}\nlayers: []\n")


class FakeDisplay:
    opened = 0

    def __init__(self, *a, **k):
        FakeDisplay.opened += 1
        self.sent = 0

    def close(self): pass


class FakeStreamer:
    def __init__(self, display, dither=None): self.display = display
    def update(self, _img):
        self.display.sent += 1
        return 1, 128


def use_fake_wire(monkeypatch):
    FakeDisplay.opened = 0
    monkeypatch.setattr(transport_mod, "Display", FakeDisplay)
    monkeypatch.setattr(transport_mod, "FrameStreamer", FakeStreamer)


def run_until(check, seconds=3.0):  # noqa: D103
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return check()


# ------------------------------------------------------------------ choosing

def test_the_editor_is_preferred_when_it_is_running(monkeypatch):
    use_fake_wire(monkeypatch)
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: True)
    t = open_transport(320, 480, brightness=50, dither=True, panel_name="x")
    assert t.via_editor is True
    assert FakeDisplay.opened == 0, "the port was opened even though the editor was up"


def test_the_wire_is_used_when_no_editor_answers(monkeypatch):
    use_fake_wire(monkeypatch)
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: False)
    t = open_transport(320, 480, brightness=50, dither=True, panel_name="x")
    assert t.via_editor is False
    assert FakeDisplay.opened == 1


def test_prefer_direct_takes_the_port_even_with_an_editor_running(monkeypatch):
    use_fake_wire(monkeypatch)
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: True)
    t = open_transport(320, 480, brightness=50, dither=True, panel_name="x",
                       prefer_direct=True)
    assert t.via_editor is False


def test_the_editor_is_a_fallback_when_the_port_is_taken(monkeypatch):
    """prefer_direct must still work when something else holds the port."""
    def busy(*a, **k):
        raise SerialException("Access is denied")
    monkeypatch.setattr(transport_mod, "Display", busy)
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: True)
    t = open_transport(320, 480, brightness=50, dither=True, panel_name="x",
                       prefer_direct=True)
    assert t.via_editor is True


def test_with_neither_available_the_wire_error_is_the_one_reported(monkeypatch):
    """A missing panel is the useful message, not a missing editor."""
    def gone(*a, **k):
        raise DeviceNotFound("No display found")
    monkeypatch.setattr(transport_mod, "Display", gone)
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: False)
    with pytest.raises(DeviceNotFound):
        open_transport(320, 480, brightness=50, dither=True, panel_name="x",
                       prefer_direct=True)


# ------------------------------------------------------------- the api route

def test_api_transport_posts_a_png_with_its_settings(monkeypatch):
    seen = {}

    class Reply:
        status = 200
        def read(self): return b'{"rects": 3, "bytes": 900}'
        def __enter__(self): return self
        def __exit__(self, *e): return None

    def fake_open(req, timeout=None):
        seen["url"] = req.full_url
        seen["headers"] = {k.lower(): v for k, v in req.headers.items()}
        seen["body"] = req.data
        return Reply()

    monkeypatch.setattr(transport_mod.urllib.request, "urlopen", fake_open)
    t = ApiTransport("http://127.0.0.1:8765", panel_name="My Panel",
                     brightness=70, dither=False)
    rects, sent = t.update(Image.new("RGB", (32, 48), (1, 2, 3)))

    assert (rects, sent) == (3, 900)
    assert seen["url"].endswith("/api/device/frame")
    assert seen["headers"]["x-panel-name"] == "My Panel"
    assert seen["headers"]["x-brightness"] == "70"
    assert seen["headers"]["x-dither"] == "0"
    # The body must be a real image the editor can open, not a stand-in.
    got = Image.open(io.BytesIO(seen["body"]))
    assert got.size == (32, 48)


def test_a_dead_editor_raises_so_the_loop_can_change_route(monkeypatch):
    def refused(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(transport_mod.urllib.request, "urlopen", refused)
    t = ApiTransport("http://127.0.0.1:8765", panel_name="x",
                     brightness=50, dither=True)
    with pytest.raises(EditorUnavailable):
        t.update(Image.new("RGB", (8, 8)))


# ----------------------------------------------------------------- switching

def test_an_editor_appearing_takes_the_panel_back(monkeypatch, panel):
    """The app lets go of the port when a person starts editing."""
    use_fake_wire(monkeypatch)
    up = {"now": False}
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: up["now"])
    monkeypatch.setattr(loop_mod, "editor_is_up", lambda *a, **k: up["now"])

    sent = []
    monkeypatch.setattr(transport_mod, "ApiTransport",
                        lambda *a, **k: _CountingApi(sent))

    r = PanelRunner(panel, Path("."), interval=0.01)
    r.start()
    assert run_until(lambda: r.stats.frames >= 3), "never started on the wire"
    assert r.stats.handovers == 0
    assert FakeDisplay.opened == 1

    up["now"] = True                       # the editor starts
    assert run_until(lambda: r.stats.handovers >= 1), "did not hand over"
    assert run_until(lambda: len(sent) >= 2), "did not start feeding the editor"
    r.stop()


def test_a_closing_editor_hands_the_panel_back(monkeypatch, panel):
    """And the app takes the port again when the editor goes away."""
    use_fake_wire(monkeypatch)
    up = {"now": True}
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: up["now"])
    monkeypatch.setattr(loop_mod, "editor_is_up", lambda *a, **k: up["now"])

    sent = []
    monkeypatch.setattr(transport_mod, "ApiTransport",
                        lambda *a, **k: _CountingApi(sent, fails_when=lambda: not up["now"]))

    r = PanelRunner(panel, Path("."), interval=0.01)
    r.start()
    assert run_until(lambda: len(sent) >= 3), "never started via the editor"
    assert FakeDisplay.opened == 0, "took the port while the editor was running"

    up["now"] = False                      # the editor closes
    assert run_until(lambda: FakeDisplay.opened >= 1), "never took the port back"
    assert run_until(lambda: r.stats.frames >= len(sent) + 1)
    r.stop()


class _CountingApi:
    via_editor = True
    name = "the editor (test)"

    def __init__(self, log, fails_when=None):
        self.log = log
        self.fails_when = fails_when

    def update(self, img):
        if self.fails_when and self.fails_when():
            raise EditorUnavailable("the editor stopped answering")
        self.log.append(img)
        return 1, 64

    def close(self): pass


def test_losing_the_editor_does_not_wait_out_a_retry_backoff(monkeypatch, panel):
    """Changing route is not a fault to back off from.

    The retry backoff exists for an unplugged panel, where trying again at once
    is pointless. A vanished editor is the opposite: the panel is most likely
    sitting there free and the whole point is to pick it up immediately.
    Measured on hardware, the backoff made the switch 1.9s where taking the
    port costs 0.9s.
    """
    use_fake_wire(monkeypatch)
    monkeypatch.setattr(loop_mod, "RETRY_FIRST", 2.0)   # would be obvious if waited
    monkeypatch.setattr(loop_mod, "RETRY_MAX", 2.0)
    up = {"now": True}
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: up["now"])
    monkeypatch.setattr(loop_mod, "editor_is_up", lambda *a, **k: up["now"])
    sent = []
    monkeypatch.setattr(transport_mod, "ApiTransport",
                        lambda *a, **k: _CountingApi(sent, fails_when=lambda: not up["now"]))

    r = PanelRunner(panel, Path("."), interval=0.01)
    r.start()
    assert run_until(lambda: len(sent) >= 2)
    up["now"] = False
    t0 = time.monotonic()
    assert run_until(lambda: FakeDisplay.opened >= 1, seconds=1.5), \
        "did not take the port promptly after the editor went"
    assert time.monotonic() - t0 < 1.0, "waited out the backoff to change route"
    r.stop()


def test_an_editor_that_will_not_draw_is_not_asked_again_at_once(monkeypatch, panel):
    """An older editor has no frame endpoint. It answers, so probing says
    "use the editor" forever while nothing reaches the glass."""
    use_fake_wire(monkeypatch)
    transport_mod._shunned.clear()
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: True)
    monkeypatch.setattr(loop_mod, "editor_is_up", lambda *a, **k: True)

    class Refusing:
        via_editor = True
        name = "the editor (refusing)"
        def __init__(self, *a, **k): pass
        def update(self, img):
            transport_mod.shun_editor("http://127.0.0.1:8765")
            raise EditorUnavailable("the editor would not take the frame (404)")
        def close(self): pass

    monkeypatch.setattr(transport_mod, "ApiTransport", Refusing)
    r = PanelRunner(panel, Path("."), interval=0.01)
    r.start()
    assert run_until(lambda: r.stats.frames >= 3), \
        "never fell back to the panel after the editor refused frames"
    assert FakeDisplay.opened == 1, "kept reopening instead of settling on the wire"
    r.stop()
    transport_mod._shunned.clear()


def test_when_neither_route_works_the_panel_error_is_reported(monkeypatch, panel):
    """"No display found, check the USB cable" is actionable.
    "No editor answering" is usually just true and beside the point."""
    def gone(*a, **k):
        raise DeviceNotFound("No display found")
    monkeypatch.setattr(transport_mod, "Display", gone)
    monkeypatch.setattr(transport_mod, "editor_is_up", lambda *a, **k: False)
    r = PanelRunner(panel, Path("."), interval=0.01)
    r.start()
    assert run_until(lambda: r.stats.state == "waiting")
    assert "USB" in (r.stats.detail or ""), r.stats.detail
    r.stop()
