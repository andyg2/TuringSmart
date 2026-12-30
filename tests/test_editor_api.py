"""Editor endpoints: frames with hit boxes, panel storage, device status."""
from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.backend.api.editor import PANELS
from app.backend.main import app
from app.backend.model.panel import Panel

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


@pytest.fixture(scope="module")
def demo() -> dict:
    return Panel.from_yaml(
        (ROOT / "examples" / "demo.panel.yaml").read_text(encoding="utf-8")
    ).model_dump(mode="json")


@pytest.fixture
def tmp_name():
    name = "pytest temp panel"
    yield name
    (PANELS / f"{name}.panel.yaml").unlink(missing_ok=True)


def test_frame_returns_png_and_bounds(demo):
    r = client.post("/api/frame", json={"panel": demo}).json()
    assert r["canvas"] == [320, 480]
    assert r["png"].startswith("data:image/png;base64,")
    img = Image.open(io.BytesIO(base64.b64decode(r["png"].split(",", 1)[1])))
    assert img.size == (320, 480)
    assert len(r["bounds"]) == len(demo["layers"])


def test_bounds_carry_what_the_editor_needs(demo):
    bounds = client.post("/api/frame", json={"panel": demo}).json()["bounds"]
    by_id = {b["id"]: b for b in bounds}
    gauge = by_id["cpu-gauge"]
    # radial is centred on at.x/at.y and sized by radius plus half the stroke
    assert gauge["resize"] == "radius"
    assert gauge["fx"] == 0.5 and gauge["fy"] == 0.5
    assert gauge["w"] == gauge["h"] == pytest.approx(64 * 2 + 15, abs=0.5)
    assert by_id["panel-bg"]["resize"] == "size"
    assert by_id["cpu-label"]["resize"] == "font"
    assert by_id["cpu-label"]["dynamic"] is False
    assert by_id["cpu-gauge"]["dynamic"] is True


def test_bounds_track_anchor(demo):
    """A right-anchored label reports a box ending at its anchor point."""
    b = {x["id"]: x for x in client.post("/api/frame", json={"panel": demo}).json()["bounds"]}
    ram = b["ram-value"]  # anchored top-right at x=290
    assert ram["fx"] == 1.0
    assert ram["x"] + ram["w"] == pytest.approx(290, abs=0.5)


def test_bounds_follow_a_moved_layer(demo):
    moved = {**demo, "layers": [
        {**l, "at": {**l["at"], "x": 40, "y": 40}} if l["id"] == "cpu-gauge" else l
        for l in demo["layers"]]}
    b = {x["id"]: x for x in client.post("/api/frame", json={"panel": moved}).json()["bounds"]}
    assert b["cpu-gauge"]["x"] == pytest.approx(40 - (64 + 7.5), abs=0.5)


def test_panel_save_load_delete_roundtrip(demo, tmp_name):
    assert client.put(f"/api/panels/{tmp_name}", json={"panel": demo}).status_code == 200
    assert tmp_name in client.get("/api/panels").json()["panels"]
    loaded = client.get(f"/api/panels/{tmp_name}").json()["panel"]
    assert loaded["canvas"]["size"] == demo["canvas"]["size"]
    assert len(loaded["layers"]) == len(demo["layers"])
    assert client.delete(f"/api/panels/{tmp_name}").status_code == 200
    assert tmp_name not in client.get("/api/panels").json()["panels"]


def test_saved_panel_still_renders(demo, tmp_name):
    client.put(f"/api/panels/{tmp_name}", json={"panel": demo})
    reloaded = client.get(f"/api/panels/{tmp_name}").json()["panel"]
    assert client.post("/api/frame", json={"panel": reloaded}).status_code == 200


@pytest.mark.parametrize("name", ["../evil", "..", "a/b", "", "x" * 80, "with.dot"])
def test_panel_names_are_sanitised(name, demo):
    """Nothing may write outside panels/."""
    r = client.put(f"/api/panels/{name}", json={"panel": demo})
    assert r.status_code in (400, 404, 405, 422), f"{name!r} was accepted"


def test_missing_panel_is_404():
    assert client.get("/api/panels/definitely not here").status_code == 404


def test_device_status_shape():
    body = client.get("/api/device").json()
    assert isinstance(body["connected"], bool)
    assert "port" in body or "detail" in body


def test_frontend_is_served():
    assert client.get("/").status_code == 200
    assert "text/html" in client.get("/").headers["content-type"]
    for asset in ["/js/app.js", "/js/store.js", "/js/canvas.js",
                  "/js/layers.js", "/js/props.js", "/js/api.js", "/css/app.css"]:
        assert client.get(asset).status_code == 200, asset


def test_release_is_safe_when_nothing_is_open():
    """Releasing an unopened port must not error."""
    assert client.post("/api/device/release").json() == {"released": True}
    assert client.post("/api/device/release").json() == {"released": True}


def test_push_reports_incremental_fields(monkeypatch, demo):
    """A push says how many areas it updated, so the editor can show it."""
    from app.backend.api import editor as ed

    class FakeStreamer:
        def __init__(self, *a, **kw): pass
        def update(self, _img): return 7, 1234

    class FakeDisplay:
        def __init__(self, *a, **k): pass
        def set_brightness(self, _p): pass
        def close(self): pass

    import app.backend.device.rev_a as rev
    monkeypatch.setattr(rev, "Display", FakeDisplay)
    monkeypatch.setattr(rev, "FrameStreamer", FakeStreamer)
    ed._release_device()
    body = client.post("/api/device/push",
                       json={"panel": demo, "phase": 0, "brightness": 50}).json()
    assert body["rects"] == 7 and body["bytes"] == 1234
    assert body["full"] is False
    ed._release_device()


def test_canvas_size_change_reopens_the_device(monkeypatch, demo):
    """A different canvas needs the device reconfigured, not a stale streamer."""
    from app.backend.api import editor as ed
    opened = []

    class FakeDisplay:
        def __init__(self, w, h, **k): opened.append((w, h))
        def set_brightness(self, _p): pass
        def close(self): pass

    class FakeStreamer:
        def __init__(self, *a, **kw): pass
        def update(self, _img): return 1, 10

    import app.backend.device.rev_a as rev
    monkeypatch.setattr(rev, "Display", FakeDisplay)
    monkeypatch.setattr(rev, "FrameStreamer", FakeStreamer)
    ed._release_device()
    client.post("/api/device/push", json={"panel": demo, "phase": 0, "brightness": 50})
    wide = {**demo, "canvas": {**demo["canvas"], "orientation": "landscape"}}
    client.post("/api/device/push", json={"panel": wide, "phase": 0, "brightness": 50})
    assert len(opened) == 2, "canvas change must reopen the display"
    assert opened[0] != opened[1]
    ed._release_device()


def test_force_full_resets_the_streamer(monkeypatch, demo):
    """Full redraw must repaint every pixel, not diff against stale state."""
    from app.backend.api import editor as ed
    resets = []

    class FakeStreamer:
        def __init__(self, *a, **kw): pass
        def reset(self): resets.append(True)
        def update(self, _img): return 1, 307206

    class FakeDisplay:
        def __init__(self, *a, **k): pass
        def set_brightness(self, _p): pass
        def close(self): pass

    import app.backend.device.rev_a as rev
    monkeypatch.setattr(rev, "Display", FakeDisplay)
    monkeypatch.setattr(rev, "FrameStreamer", FakeStreamer)
    ed._release_device()
    client.post("/api/device/push",
                json={"panel": demo, "phase": 0, "brightness": 50})
    assert resets == [], "a normal push must not reset"
    client.post("/api/device/push",
                json={"panel": demo, "phase": 0, "brightness": 50, "force_full": True})
    assert resets == [True], "force_full must reset the streamer"
    ed._release_device()


def test_device_status_reports_transport_settings():
    """A stale server has twice looked like a hardware fault.

    GROW in particular cannot be checked from software behaviour, so the
    running value is exposed to make a stale process obvious.
    """
    from app.backend.device.rev_a import FrameStreamer

    t = client.get("/api/device").json()["transport"]
    assert t["grow"] == FrameStreamer.GROW >= 1
    assert t["tile"] == FrameStreamer.TILE
    assert t["gap"] == FrameStreamer.GAP
    assert ":" in t["started"]
