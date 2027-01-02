"""Render endpoint and compositor integration."""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.backend.api import render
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
    import re

    source_path = re.compile(r"^/[a-z]+[0-9]+/.+")
    known = {p["path"] for p in client.get("/api/sensors").json()["paths"]}
    for e in client.get("/api/examples").json()["examples"]:
        panel = client.get(f"/api/examples/{e['file']}").json()["panel"]
        # The panel's own timers make readings of their own, from the clock.
        from app.backend.model.panel import Timer
        from app.backend.sensors import timers

        own = {p for t in panel.get("timers") or [] for p in timers.paths(Timer(**t))}
        for layer in panel["layers"]:
            bind = layer.get("bind")
            # A reading that comes from a source someone sets up is named by
            # that source, so it is absent here until one is. That is the
            # point: there is no invented value standing in for it.
            if bind is None or source_path.match(bind):
                continue
            assert bind in known or bind in own, \
                f"{e['file']} layer {layer['id']!r} binds to {bind!r}, which does not exist"


def test_a_font_file_is_served_and_confined():
    assert client.get("/api/fonts/file/roboto/Roboto-Regular.ttf").status_code == 200
    assert client.get("/api/fonts/file/roboto/nope.ttf").status_code == 404
    escape = client.get("/api/fonts/file/..%2F..%2F/CLAUDE.md")
    assert escape.status_code in (400, 404), "a font path escaped the font directory"


# --------------------------------------------------------- format previews

def test_format_preview_matches_the_renderer():
    """The preview must come from the same code the panel uses, or it lies."""
    from app.backend.sensors import stub

    snap = stub.snapshot(0.0)
    for spec in ("{value:.0f}{unit}", "{value:.2f}", "CPU {value:.0f}%", "{value}"):
        got = client.get("/api/format",
                         params={"spec": spec, "path": "cpu.percent"}).json()
        assert got["text"] == snap.reading("cpu.percent").formatted(spec), spec
        assert got["bound"] is True


def test_a_numeric_format_on_a_text_reading_is_called_out():
    """It silently falls back, so a mistake looks like a working panel."""
    got = client.get("/api/format",
                     params={"spec": "{value:.0f}", "path": "uptime.formatted"}).json()
    assert got["text"] == "3d 07:00"
    assert "does not apply" in got["note"], "the silent fallback was not reported"


def test_an_unbound_format_is_shown_as_plain_text():
    got = client.get("/api/format", params={"spec": "just words"}).json()
    assert got["text"] == "just words"
    assert got["bound"] is False


def test_a_working_format_is_not_called_out():
    for path, spec in [("cpu.percent", "{value:.0f}%"),
                       ("uptime.formatted", "{value}"),
                       ("uptime.seconds", "{value:.0f}")]:
        got = client.get("/api/format", params={"spec": spec, "path": path}).json()
        assert got["note"] == "", f"{path} with {spec} was wrongly flagged: {got}"


# ------------------------------------------- readings this machine cannot give

def test_the_sensor_list_says_which_readings_this_machine_cannot_give():
    """The editor previews with stub sensors, which invent a value for every
    path. Without this, a panel bound to a sensor the machine cannot read looks
    finished in the editor and shows 0 on the glass."""
    got = client.get("/api/sensors").json()
    assert "unavailable" in got
    by_path = {e["path"]: e for e in got["paths"]}

    if got["live_error"]:
        pytest.skip(f"live sensors unavailable here: {got['live_error']}")

    # Every path must carry the flag, not just the unavailable ones, or the
    # editor cannot tell "fine" from "not asked".
    assert all("unavailable" in e for e in got["paths"])
    for path in got["unavailable"]:
        assert by_path[path]["unavailable"] is True


def test_there_is_no_project_wide_name_for_a_reading_only_a_source_has(
        tmp_path, monkeypatch):
    """cpu.temperature used to be offered as a binding with an invented value,
    and read 0 on the glass for anyone without a hardware monitor.

    There is no such name now. A processor temperature arrives under the path
    of whichever source reads it, /coretemp1/temperature/max, and simply is not
    in the list until one is set up. The same goes for the weather and for
    exchange rates, which no machine can read by itself.
    """
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "settings.json"))
    render.clear_live_cache()
    got = client.get("/api/sensors").json()
    render.clear_live_cache()
    if got["live_error"]:
        pytest.skip(f"live sensors unavailable here: {got['live_error']}")
    offered = {p["path"] for p in got["paths"]}
    for gone in ("cpu.temperature", "cpu.fan_speed", "cpu.power",
                 "system.temperature", "weather.temperature", "fx.usd"):
        assert gone not in offered, (
            f"{gone} is offered as a binding, but nothing can supply it")


def test_the_picker_says_which_sources_could_be_added(tmp_path, monkeypatch):
    """Otherwise the list of readings looks like all there is."""
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "settings.json"))
    render.clear_live_cache()
    got = client.get("/api/sensors").json()
    render.clear_live_cache()
    actions = [o["action"] for o in got["offers"]]
    assert any("Exchange rates" in a for a in actions)
    assert any("Weather" in a for a in actions)
    # Every offer names a source, except the one line that opens the full list.
    nameless = [o["action"] for o in got["offers"] if not o["kind"]]
    assert nameless == ["Find a source in the full list"], "an offer with no connector"


def test_a_stub_value_is_still_offered_for_an_unavailable_reading():
    """Flagging it must not stop you designing against it: the invented value
    is what makes the gauge look right while you place it."""
    got = client.get("/api/sensors").json()
    if got["live_error"] or not got["unavailable"]:
        pytest.skip("nothing unavailable here")
    by_path = {e["path"]: e for e in got["paths"]}
    first = got["unavailable"][0]
    assert by_path[first]["value"] or by_path[first]["text"], \
        "an unavailable reading lost its preview value"


# --------------------------------------- previewing a reading nothing supplies

def _one_bar(bind):
    return {"meta": {"name": "t"}, "canvas": {"size": '3.5"', "orientation": "portrait"},
            "layers": [{"type": "bar", "id": "b", "at": {"x": 10, "y": 10},
                        "size": {"w": 300, "h": 40}, "bind": bind,
                        "min": 0, "max": 100}]}


def test_the_canvas_moves_a_reading_nothing_supplies():
    """The rates panel stayed at 0 under Play: the canvas draws through
    /api/frame, which was still on the bare stub while the other previews had
    been given values. A bar bound to a reading no source supplies has to
    move between two phases."""
    import base64

    from app.backend.model.panel import Panel

    render.clear_live_cache()
    panel = Panel.model_validate(_one_bar("/nothing1/level")).model_dump(mode="json")
    a = client.post("/api/frame", json={"panel": panel, "phase": 0.0}).json()
    b = client.post("/api/frame", json={"panel": panel, "phase": 3.0}).json()
    key = "png" if "png" in a else "image"
    assert a[key] != b[key], "the bar did not move, so the preview has no value for it"


def test_a_missing_reading_previews_within_its_layer_s_range():
    from types import SimpleNamespace

    from app.backend.sensors import stub

    # A reading with no sample to stand in for it: any JSON endpoint's own
    # field. One with a sample previews as the sample instead.
    path = "/json1/tank/level"
    layers = [SimpleNamespace(bind=path, min=50.0, max=60.0)]
    for phase in (0.0, 1.7, 9.3):
        snap = stub.fill_missing(stub.snapshot(phase), layers, phase, {})
        assert 50.0 <= snap.reading(path).value <= 60.0
    assert len(snap.histories[path]) > 10, "a graph would have nothing to draw"


def test_a_connected_reading_previews_near_its_real_value():
    """So a design is judged against real magnitudes: a rate of 0.0155 must
    not preview as 50."""
    from types import SimpleNamespace

    from app.backend.sensors import stub

    layers = [SimpleNamespace(bind="/fx1/USD", min=0.0, max=100.0)]
    live = {"/fx1/USD": {"value": 0.0155, "text": None, "unit": " USD"}}
    for phase in (0.0, 1.7, 9.3):
        r = stub.fill_missing(stub.snapshot(phase), layers, phase, live).reading("/fx1/USD")
        assert abs(r.value - 0.0155) <= 0.0155 * 0.05
        assert r.unit == " USD"


def test_a_word_reading_previews_as_its_word():
    from types import SimpleNamespace

    from app.backend.sensors import stub

    live = {"/weather1/conditions": {"value": 3.0, "text": "overcast", "unit": ""}}
    snap = stub.fill_missing(stub.snapshot(0.0), [SimpleNamespace(bind="/weather1/conditions")],
                             0.0, live)
    assert snap.reading("/weather1/conditions").text == "overcast"


def test_the_editor_s_files_are_never_used_stale():
    """A stale module next to a fresh one broke the live format box."""
    for path in ("/", "/js/props.js", "/js/controls.js", "/css/app.css"):
        r = client.get(path)
        assert r.status_code == 200
        assert r.headers.get("cache-control") == "no-cache", path


@pytest.mark.parametrize("value,expected", [
    (20.86993164742477, "20.87"), (20.0, "20"), (-1.299, "-1.3"),
    (0.0157, "0.016"), (1234.5, "1234.5"), (0.0, "0"),
])
def test_a_bare_value_is_written_tidily(value, expected):
    """A bare {value} printed every digit Python had: 20.86993164742477."""
    from app.backend.sensors.base import Reading

    assert Reading(value=value).formatted("{value}") == expected


def test_a_format_that_asks_for_precision_gets_it():
    from app.backend.sensors.base import Reading

    assert Reading(value=0.31214).formatted("{value:,.4f}") == "0.3121"
    assert Reading(value=96412.5).formatted("{value:,.0f}") == "96,412"
