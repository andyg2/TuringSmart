"""Render endpoint and compositor integration."""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.backend.main import app
from app.backend.model.panel import Panel

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


@pytest.fixture(scope="module")
def demo() -> dict:
    return Panel.from_yaml(
        (ROOT / "examples" / "demo.panel.yaml").read_text(encoding="utf-8")
    ).model_dump(mode="json")


def test_health():
    assert client.get("/api/health").json()["status"] == "ok"


def test_render_returns_a_png_of_the_right_size(demo):
    r = client.post("/api/render", json={"panel": demo})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(r.content))
    assert img.size == (320, 480)
    assert r.headers["X-Canvas"] == "320x480"


def test_render_reports_dynamic_layer_count(demo):
    r = client.post("/api/render", json={"panel": demo})
    assert int(r.headers["X-Dynamic-Layers"]) == 13


def test_phase_changes_the_image(demo):
    a = client.post("/api/render", json={"panel": demo, "phase": 0.0, "live_clock": False})
    b = client.post("/api/render", json={"panel": demo, "phase": 5.0, "live_clock": False})
    assert a.content != b.content, "sensor phase should move the gauges"


def test_invalid_panel_is_rejected():
    r = client.post("/api/render", json={"panel": {"canvas": {"size": "nope"}, "layers": []}})
    assert r.status_code == 422


def test_a_missing_image_does_not_take_the_panel_down():
    """One absent picture must not blank a whole panel.

    It draws a placeholder instead, which says what is wrong where the problem
    is. In an exported app this is the difference between a missing photo and a
    display that shows nothing at all.
    """
    panel = {"canvas": {"size": '3.5"'},
             "layers": [{"id": "i", "type": "image", "at": {"x": 0, "y": 0},
                         "size": {"w": 200, "h": 150},
                         "source": "definitely-not-here.png"},
                        {"id": "t", "type": "text", "at": {"x": 10, "y": 400},
                         "text": "still here", "size": 18,
                         "font": "roboto/Roboto-Regular.ttf", "fill": "#ffffff"}]}
    r = client.post("/api/render", json={"panel": panel})
    assert r.status_code == 200, r.text
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_sensor_catalogue_is_populated():
    paths = {p["path"] for p in client.get("/api/sensors").json()["paths"]}
    assert {"cpu.percent", "gpu.temperature", "net.eth.down", "date.hour"} <= paths


def test_sizes_match_the_model():
    from app.backend.model.panel import SIZES
    assert len(client.get("/api/sizes").json()["sizes"]) == len(SIZES)


def test_fonts_are_discoverable():
    fams = {f["family"] for f in client.get("/api/fonts").json()["families"]}
    assert "jetbrains-mono" in fams


def test_example_panel_loads():
    listing = client.get("/api/examples").json()["examples"]
    files = {e["file"] for e in listing}
    assert "demo.panel.yaml" in files
    assert client.get("/api/examples/demo.panel.yaml").status_code == 200
    assert client.get("/api/examples/nope.yaml").status_code == 404


def test_the_example_listing_describes_each_panel():
    """The gallery shows a panel, not a filename, so it needs more than names."""
    for e in client.get("/api/examples").json()["examples"]:
        assert e["name"] and not e["name"].endswith(".yaml"), e
        assert e["layers"] > 0, e
        assert "error" not in e, f"{e['file']} does not load: {e.get('error')}"


def test_every_example_renders():
    """A broken example is worse than no example: it is the first thing seen."""
    for e in client.get("/api/examples").json()["examples"]:
        r = client.get(f"/api/examples/{e['file']}/thumb")
        assert r.status_code == 200, f"{e['file']}: {r.text[:200]}"
        assert r.content[:4] == b"RIFF", f"{e['file']} did not return an image"


def test_every_example_binds_to_readings_that_exist():
    """A binding with a typo silently reads zero, which is miserable to spot."""
    known = {p["path"] for p in client.get("/api/sensors").json()["paths"]}
    for e in client.get("/api/examples").json()["examples"]:
        panel = client.get(f"/api/examples/{e['file']}").json()["panel"]
        for layer in panel["layers"]:
            bind = layer.get("bind")
            assert bind is None or bind in known, \
                f"{e['file']} layer {layer['id']!r} binds to {bind!r}, which does not exist"


def test_a_font_file_is_served_and_confined():
    assert client.get("/api/fonts/file/roboto/Roboto-Regular.ttf").status_code == 200
    assert client.get("/api/fonts/file/roboto/nope.ttf").status_code == 404
    escape = client.get("/api/fonts/file/..%2F..%2F/CLAUDE.md")
    assert escape.status_code in (400, 404), "a font path escaped the font directory"
