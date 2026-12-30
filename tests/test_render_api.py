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


def test_missing_image_asset_reports_cleanly():
    panel = {"canvas": {"size": '3.5"'},
             "layers": [{"id": "i", "type": "image", "at": {"x": 0, "y": 0},
                         "source": "definitely-not-here.png"}]}
    r = client.post("/api/render", json={"panel": panel})
    assert r.status_code == 422
    assert "not found" in r.json()["detail"]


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
    assert "demo.panel.yaml" in client.get("/api/examples").json()["examples"]
    assert client.get("/api/examples/demo.panel.yaml").status_code == 200
    assert client.get("/api/examples/nope.yaml").status_code == 404
