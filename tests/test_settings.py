"""Saving connector settings, and the live sensors honouring them.

Every test points TURINGSMART_SETTINGS at a temporary file: reading the real
one made a test pass or fail depending on whether a monitor happened to be
configured on the machine running it.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backend import settings as store
from app.backend.api import render
from app.backend.main import app

client = TestClient(app)
FIXTURE = Path(__file__).parent / "fixtures" / "lhm_data.json"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "settings.json"))
    render.clear_live_cache()
    yield
    render.clear_live_cache()


class _Handler(BaseHTTPRequestHandler):
    payload = FIXTURE.read_bytes()

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *a):
        pass


@pytest.fixture
def monitor():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/data.json"
    srv.shutdown()


# ------------------------------------------------------------------ storage

def test_missing_settings_read_as_defaults():
    assert store.load()["connectors"] == []


def test_a_corrupt_settings_file_does_not_stop_the_editor():
    """It would leave no way to fix the setting that broke it."""
    store.path().write_text("{ not json", encoding="utf-8")
    data = store.load()
    assert data["connectors"] == []
    assert "could not be read" in data["error"]


def test_saving_replaces_the_file_atomically():
    store.save({"connectors": [{"kind": "lhm-web", "url": "http://x/", "mapping": {}}]})
    assert json.loads(store.path().read_text(encoding="utf-8"))["connectors"]
    assert not list(store.path().parent.glob("*.tmp")), "a temporary file was left behind"


def test_unknown_keys_are_not_kept():
    saved = store.save({"connectors": [], "monitor_path": "", "surprise": 1})
    assert "surprise" not in saved


# -------------------------------------------------------------------- api

def test_the_settings_endpoint_lists_the_kinds_of_connector():
    got = client.get("/api/settings").json()
    assert "lhm-web" in got["kinds"]
    assert "cpu.temperature" in got["targets"]


def test_testing_a_connector_suggests_a_mapping(monitor):
    got = client.post("/api/settings/test",
                      json={"kind": "lhm-web", "url": monitor}).json()
    assert got["ok"], got["detail"]
    assert got["suggested"]["cpu.temperature"]["name"] == "Core (Tctl/Tdie)"


def test_testing_a_connector_does_not_save_it(monitor):
    client.post("/api/settings/test", json={"kind": "lhm-web", "url": monitor})
    assert store.load()["connectors"] == [], \
        "a test wrote settings, so a failed setup would be saved as working"


def test_an_unreachable_connector_reports_rather_than_failing():
    got = client.post("/api/settings/test",
                      json={"kind": "lhm-web", "url": "http://127.0.0.1:9/data.json"})
    assert got.status_code == 200, "setting one up must not look like a server error"
    assert got.json()["ok"] is False


def test_saving_a_connector_round_trips(monitor):
    body = {"connectors": [{"kind": "lhm-web", "url": monitor, "enabled": True,
                            "mapping": {"cpu.temperature": {
                                "sensor_id": "/amdcpu/0/temperature/0", "unit": " C"}}}],
            "monitor_path": ""}
    assert client.put("/api/settings", json=body).status_code == 200
    assert client.get("/api/settings").json()["connectors"][0]["url"] == monitor


# ---------------------------------------------------- what reaches a panel

def _configure(monitor, path="cpu.temperature", sensor="/amdcpu/0/temperature/0"):
    store.save({"connectors": [{"kind": "lhm-web", "url": monitor, "enabled": True,
                                "mapping": {path: {"sensor_id": sensor, "unit": " C"}}}],
                "monitor_path": ""})


def test_a_configured_connector_fills_the_reading(monitor):
    """The whole point: cpu.temperature stops being zero."""
    import time

    from app.backend.sensors.live import LiveSensors

    _configure(monitor)
    sensors = LiveSensors()
    time.sleep(1.05)
    snap = sensors.snapshot()
    assert snap.reading("cpu.temperature").value == 58.4
    assert snap.reading("cpu.temperature").unit == " C"


def test_a_filled_reading_stops_being_reported_unavailable(monitor):
    """Otherwise the editor would go on warning about a panel that now works."""
    import time

    from app.backend.sensors.live import LiveSensors

    _configure(monitor)
    sensors = LiveSensors()
    time.sleep(1.05)
    sensors.snapshot()
    assert "cpu.temperature" not in sensors.unavailable


def test_a_disabled_connector_is_not_read(monitor):
    import time

    from app.backend.sensors.live import LiveSensors

    store.save({"connectors": [{"kind": "lhm-web", "url": monitor, "enabled": False,
                                "mapping": {"cpu.temperature": {
                                    "sensor_id": "/amdcpu/0/temperature/0"}}}]})
    sensors = LiveSensors()
    time.sleep(1.05)
    snap = sensors.snapshot()
    assert snap.reading("cpu.temperature").value == 0.0


def test_a_monitor_that_goes_away_does_not_take_the_runtime_down():
    """A monitor gets closed. The panel must keep drawing."""
    import time

    from app.backend.sensors.live import LiveSensors

    _configure("http://127.0.0.1:9/data.json")
    sensors = LiveSensors()
    time.sleep(1.05)
    snap = sensors.snapshot()                 # must not raise
    assert snap.reading("cpu.temperature").value == 0.0
    assert sensors._extra_error


def test_a_mapping_naming_a_sensor_that_is_gone_is_ignored(monitor):
    """Hardware changes. A stale sensor id must not become a zero reading that
    looks like a working connector."""
    import time

    from app.backend.sensors.live import LiveSensors

    _configure(monitor, sensor="/amdcpu/0/temperature/99")
    sensors = LiveSensors()
    time.sleep(1.05)
    sensors.snapshot()
    assert "cpu.temperature" in sensors.unavailable


def test_the_editor_reports_a_filled_reading_as_available(monitor):
    _configure(monitor)
    render.clear_live_cache()
    got = client.get("/api/sensors").json()
    if got["live_error"]:
        pytest.skip(got["live_error"])
    assert "cpu.temperature" not in got["unavailable"]
    entry = next(e for e in got["paths"] if e["path"] == "cpu.temperature")
    assert entry["live"] == 58.4


# -------------------------------------------------- recommending a connector

def test_the_recommend_endpoint_reports_options_and_what_is_installed():
    got = client.get("/api/settings/recommend").json()
    assert {o["kind"] for o in got["options"]} >= {"coretemp", "hwinfo", "lhm-web"}
    assert isinstance(got["installed"], list)
    for entry in got["installed"]:
        assert entry["note"], "an installed monitor was listed with no advice"
        assert entry["kind"] in ("coretemp", "hwinfo", "lhm-web")


def test_recommending_does_not_save_anything():
    """It runs when the page opens. Writing settings then would be a surprise."""
    client.get("/api/settings/recommend")
    assert store.load()["connectors"] == []


def test_the_recommendation_sweep_is_not_slow_enough_to_look_broken():
    """The page waits on this, and nothing being there is the common answer.
    Windows tries ::1 before 127.0.0.1, so one refused local connection took
    four seconds at the normal allowance, with the four probed one at a time.
    """
    import time

    t0 = time.perf_counter()
    client.get("/api/settings/recommend")
    assert time.perf_counter() - t0 < 3.0, "the sweep took long enough to look stuck"


def test_a_core_temp_connector_needs_no_address():
    """Nothing to type in: the settings page hides the address box for it."""
    got = client.get("/api/settings").json()
    assert got["kinds"]["coretemp"]["needs"] == ""
    assert got["kinds"]["lhm-web"]["needs"] == "url"
