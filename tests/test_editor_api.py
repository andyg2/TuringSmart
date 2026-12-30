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
