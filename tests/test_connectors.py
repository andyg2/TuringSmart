"""Reading sensors from something the user installed themselves.

Nothing that reads hardware directly is bundled here, so these cover the parts
that must be right for someone else's monitor to be usable: parsing its display
strings, walking its tree, and choosing which of several similar sensors fills a
binding. Choosing wrongly is the dangerous failure, because a motherboard probe
reads like a plausible CPU temperature and nobody notices.

Tested against a captured data.json shape, not a live LibreHardwareMonitor.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app.backend.sensors.connectors import auto_map, build
from app.backend.sensors.connectors.base import Sensor, parse_number, parse_unit
from app.backend.sensors.connectors.jsonhttp import JsonHttpConnector, _flatten
from app.backend.sensors.connectors.lhm import WebConnector, _walk
from app.backend.sensors.connectors.mapping import score

FIXTURE = Path(__file__).parent / "fixtures" / "lhm_data.json"


@pytest.fixture(scope="module")
def tree():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def sensors(tree):
    out: list[Sensor] = []
    _walk(tree, "", out)
    return out


# ------------------------------------------------------------------ parsing

@pytest.mark.parametrize("text,expected", [
    ("58,4 \u00b0C", 58.4),      # comma decimal: the monitor follows the locale
    ("58.4 \u00b0C", 58.4),
    ("1114 RPM", 1114.0),
    ("4653,2 MHz", 4653.2),
    ("-12,5 \u00b0C", -12.5),
    ("23,8 %", 23.8),
    (76.5, 76.5),
    ("", None),
    ("n/a", None),
    (None, None),
])
def test_display_strings_parse_whatever_the_separator(text, expected):
    """A comma decimal read as a thousands separator turns 41.0 into 410."""
    assert parse_number(text) == expected


def test_a_missing_reading_is_none_not_zero():
    """A sensor reporting nothing and one reading zero are different things,
    and only one of them belongs on a panel."""
    assert parse_number("") is None
    assert parse_number("0,0 \u00b0C") == 0.0


@pytest.mark.parametrize("text,unit", [
    ("58,4 \u00b0C", " C"),      # the degree sign is dropped: fonts lack it
    ("1114 RPM", " RPM"),
    ("23,8 %", "%"),
    ("4653,2 MHz", " MHz"),
    ("1,375 V", " V"),
    ("76,5 W", " W"),
])
def test_units_come_through_without_the_degree_sign(text, unit):
    assert parse_unit(text) == unit


# --------------------------------------------------------------- the tree

def test_every_sensor_in_the_tree_is_found(sensors):
    """Sensors sit several levels down. A non-recursive read misses most."""
    assert len(sensors) == 10
    assert {s.name for s in sensors} >= {
        "Core (Tctl/Tdie)", "CPU Fan", "GPU Core", "Motherboard", "Package"}


def test_a_sensor_with_no_value_is_skipped(sensors):
    """The fixture's GPU Fan reports nothing. Reading it as 0 RPM would put a
    dead fan on the panel."""
    assert not any(s.id == "/gpu-nvidia/0/fan/0" for s in sensors)


def test_each_sensor_knows_its_hardware(sensors):
    """Several sensors share a name, so the hardware is what tells them apart."""
    by_name = {s.name: s for s in sensors}
    assert by_name["Core (Tctl/Tdie)"].where == "AMD Ryzen 7 5800X"
    assert by_name["CPU Fan"].where == "Nuvoton NCT6798D"
    assert by_name["GPU Core"].where == "NVIDIA GeForce RTX 3070"


# -------------------------------------------------------------- the mapping

def test_cpu_temperature_picks_the_package_sensor(sensors):
    """Tctl/Tdie is the package. A per-CCD reading is a real temperature but
    not the one a gauge labelled CPU should show."""
    picked = auto_map(sensors)["cpu.temperature"]
    assert picked["name"] == "Core (Tctl/Tdie)"
    assert picked["value"] == 58.4


def test_cpu_temperature_is_never_the_motherboard(sensors):
    """The failure that matters: a believable wrong number nobody notices."""
    picked = auto_map(sensors)["cpu.temperature"]
    assert "motherboard" not in picked["name"].lower()
    assert picked["where"] == "AMD Ryzen 7 5800X"


def test_the_cpu_fan_is_not_a_case_fan(sensors):
    assert auto_map(sensors)["cpu.fan_speed"]["name"] == "CPU Fan"


def test_gpu_and_cpu_temperatures_do_not_get_swapped(sensors):
    m = auto_map(sensors)
    assert m["gpu.temperature"]["where"].startswith("NVIDIA")
    assert m["cpu.temperature"]["where"].startswith("AMD")


def test_every_guess_offers_the_other_sensors_of_its_kind(sensors):
    """The guess is a suggestion. With no alternatives there is no way to
    correct it, which makes the settings page pointless."""
    m = auto_map(sensors)
    alts = {a["name"] for a in m["cpu.temperature"]["alternatives"]}
    assert "CCD1 (Tdie)" in alts
    assert "Motherboard" in alts
    assert all(a["sensor_id"] != m["cpu.temperature"]["sensor_id"]
               for a in m["cpu.temperature"]["alternatives"])


def test_a_sensor_of_the_wrong_kind_scores_negative():
    fan = Sensor(id="/f/0", name="CPU Fan", kind="Fan", value=1200)
    from app.backend.sensors.connectors.mapping import TARGETS

    assert score(fan, TARGETS["cpu.temperature"]) < 0


def test_nothing_is_mapped_from_an_empty_sensor_list():
    assert auto_map([]) == {}


# ----------------------------------------------------------- over the wire

class _Handler(BaseHTTPRequestHandler):
    payload = b"{}"

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *a):
        pass


@pytest.fixture
def served(tree):
    """A stand-in for the monitor's web server, serving the real data shape."""
    _Handler.payload = json.dumps(tree).encode("utf-8")
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/data.json"
    srv.shutdown()


def test_a_reachable_monitor_reports_its_sensors(served):
    probe = WebConnector(served).probe()
    assert probe.ok, probe.detail
    assert len(probe.sensors) == 10


def test_an_unreachable_monitor_says_what_to_check():
    """This is the normal state while someone is setting one up, so the message
    has to be the useful part."""
    probe = WebConnector("http://127.0.0.1:9/data.json").probe()
    assert not probe.ok
    assert "web server" in probe.detail.lower()
    assert probe.sensors == []


def test_a_monitor_serving_nonsense_does_not_raise(served):
    _Handler.payload = b"not json at all"
    probe = WebConnector(served).probe()
    assert not probe.ok
    assert "json" in probe.detail.lower()


# ------------------------------------------------------- any json over http

def test_json_over_http_names_numbers_by_their_path():
    out: list[Sensor] = []
    _flatten({"cpu": {"package": {"temp_c": 58.4}}, "fans": [900, 1100]}, "", out)
    ids = {s.id: s.value for s in out}
    assert ids["cpu.package.temp_c"] == 58.4
    assert ids["fans.0"] == 900
    assert ids["fans.1"] == 1100


def test_json_over_http_ignores_values_that_are_not_numbers():
    out: list[Sensor] = []
    _flatten({"name": "andy-rig", "up": True, "temp": 41.0}, "", out)
    assert [s.id for s in out] == ["temp"]


def test_json_over_http_stops_rather_than_recursing_forever():
    deep: dict = {"v": 1.0}
    for _ in range(40):
        deep = {"n": deep}
    out: list[Sensor] = []
    _flatten(deep, "", out)
    assert out == []          # deeper than the limit, so nothing is taken


def test_an_empty_address_is_refused_without_a_request():
    probe = JsonHttpConnector("").probe()
    assert not probe.ok
    assert "address" in probe.detail.lower()


def test_an_unknown_connector_kind_is_refused():
    with pytest.raises(ValueError):
        build({"kind": "nope"})
