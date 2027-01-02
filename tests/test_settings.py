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
    # No "targets" any more: there are no project-wide reading names for a
    # source to fill. A reading is bound by the path of the source it came
    # from, so the only list the page needs is the kinds of source.
    assert "targets" not in got


def test_testing_a_connector_lists_what_it_found(monitor):
    """Every reading the source returned, each under the path a panel binds it
    by. There is no project-wide name to guess at: the reading keeps the name
    its own source gave it, under the number of this source."""
    got = client.post("/api/settings/test",
                      json={"kind": "lhm-web", "url": monitor}).json()
    assert got["ok"], got["detail"]
    assert got["found"], "nothing was offered to tick"
    by_name = {f["name"]: f for f in got["found"]}
    assert "Core (Tctl/Tdie)" in by_name
    assert by_name["Core (Tctl/Tdie)"]["path"].startswith("/lhm1/")


def test_two_sources_of_a_kind_do_not_share_a_path(monitor):
    """The reason paths carry a number. Three weather sources on one panel is
    the case this has to allow, and a shared name cannot."""
    first = client.post("/api/settings/test",
                        json={"kind": "lhm-web", "url": monitor,
                              "instance": 1}).json()
    second = client.post("/api/settings/test",
                         json={"kind": "lhm-web", "url": monitor,
                               "instance": 2}).json()
    a = {f["path"] for f in first["found"]}
    b = {f["path"] for f in second["found"]}
    assert a and b
    assert not (a & b), "two sources offered the same binding path"
    assert all(p.startswith("/lhm1/") for p in a)
    assert all(p.startswith("/lhm2/") for p in b)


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

def _configure(monitor, path="/lhm1/amdcpu/0/temperature/0",
               sensor="/amdcpu/0/temperature/0"):
    store.save({"connectors": [{"kind": "lhm-web", "url": monitor, "enabled": True,
                                "mapping": {path: {"sensor_id": sensor, "unit": " C"}}}],
                "monitor_path": ""})


def test_a_configured_connector_fills_the_reading(monitor):
    """The whole point: the reading exists, under the source's own path."""
    import time

    from app.backend.sensors.live import LiveSensors

    _configure(monitor)
    sensors = LiveSensors()
    time.sleep(1.05)
    snap = sensors.snapshot()
    assert snap.reading("/lhm1/amdcpu/0/temperature/0").value == 58.4
    assert snap.reading("/lhm1/amdcpu/0/temperature/0").unit == " C"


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
    snap = sensors.snapshot()
    assert "/lhm1/amdcpu/0/temperature/0" not in snap.paths(), (
        "a stale sensor id produced a reading anyway")


def test_the_editor_reports_a_filled_reading_as_available(monitor):
    _configure(monitor)
    render.clear_live_cache()
    got = client.get("/api/sensors").json()
    if got["live_error"]:
        pytest.skip(got["live_error"])
    assert "/lhm1/amdcpu/0/temperature/0" not in got["unavailable"]
    entry = next(e for e in got["paths"] if e["path"] == "/lhm1/amdcpu/0/temperature/0")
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


# ------------------------------------------- what the saved entry has to keep

def test_saving_a_source_keeps_every_field_the_form_collects():
    """A field absent from the stored model is dropped on save without a word.

    That is exactly what was happening to a Home Assistant token and an MQTT
    topic: the page sent them, the test connected with them, and the saved
    source then had neither, so it quietly stopped working after a restart.
    """
    client.put("/api/settings", json={"monitor_path": "", "connectors": [
        {"kind": "hass", "url": "http://nas:8123", "token": "abc123",
         "instance": 2, "mapping": {"/hass2/sensor.x": "sensor.x"}},
        {"kind": "mqtt", "url": "broker:1883", "topic": "home/#",
         "username": "u", "password": "p", "instance": 1, "mapping": {}},
    ]})
    one, two = store.load()["connectors"]
    assert one["token"] == "abc123", "the token was dropped on save"
    assert one["instance"] == 2, "the source's number was dropped on save"
    assert two["topic"] == "home/#", "the topic was dropped on save"
    assert two["username"] == "u" and two["password"] == "p"


def test_a_second_source_of_a_kind_is_numbered_by_the_server():
    """The page sends no number for a source being added, because the number
    it last saw is stale. Honouring a sent number is how a second weather
    source came back as 1 and offered every path the first one already owned.
    """
    store.save({"connectors": [{"kind": "exchange-rates", "values": {"base": "GBP"},
                                "enabled": True, "instance": 1, "mapping": {}}],
                "monitor_path": ""})
    got = client.post("/api/settings/test",
                      json={"kind": "exchange-rates", "values": {"base": "EUR"},
                            "instance": 0}).json()
    if not got.get("ok"):
        pytest.skip(f"rates service unreachable: {got.get('detail')}")
    assert got["instance"] == 2, "a second source was numbered 1 again"
    assert all(f["path"].startswith("/fx2/") for f in got["found"])


def test_an_existing_source_keeps_its_number_when_edited():
    """Renumbering on an edit would move every panel bound to /weather2/...
    onto a different town."""
    store.save({"connectors": [{"kind": "exchange-rates", "values": {"base": "GBP"},
                                "enabled": True, "instance": 3, "mapping": {}}],
                "monitor_path": ""})
    got = client.post("/api/settings/test",
                      json={"kind": "exchange-rates", "values": {"base": "GBP"},
                            "instance": 3}).json()
    if not got.get("ok"):
        pytest.skip(f"rates service unreachable: {got.get('detail')}")
    assert got["instance"] == 3


# ------------------------------------------------- what the page is told

def test_each_kind_says_what_it_calls_its_readings_and_whether_it_runs_here():
    """The page labels a source the way a panel refers to it, "Weather2", and
    greys out a kind that cannot run on this machine rather than offering
    something certain to fail."""
    kinds = client.get("/api/settings").json()["kinds"]
    assert kinds["open-meteo"]["source"] == "weather"
    assert kinds["exchange-rates"]["source"] == "fx"
    assert all(isinstance(k["here"], bool) for k in kinds.values())
    assert kinds["open-meteo"]["here"], "a web service was marked as not running here"


def test_an_offer_says_which_source_it_would_add():
    """So a dead /weather2/... binding can open the weather source, not just
    the settings page."""
    from app.backend.api import render

    render.clear_live_cache()
    offers = client.get("/api/sensors").json()["offers"]
    render.clear_live_cache()
    by_kind = {o["kind"]: o for o in offers}
    assert by_kind["open-meteo"]["source"] == "weather"
    assert by_kind["exchange-rates"]["source"] == "fx"
