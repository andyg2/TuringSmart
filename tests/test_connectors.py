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
    assert ids["fans[0]"] == 900
    assert ids["fans[1]"] == 1100


def test_a_position_in_a_list_is_written_as_a_position():
    """`fans.0` could not say whether 0 was a list position or a key called
    "0", and a dict is perfectly entitled to that key. `fans[0]` can."""
    out: list[Sensor] = []
    _flatten({"fans": [900], "counts": {"0": 7}}, "", out)
    ids = {s.id for s in out}
    assert "fans[0]" in ids
    assert "counts.0" in ids


def test_a_deeply_buried_reading_keeps_its_whole_path():
    """The shape someone's own API actually has."""
    out: list[Sensor] = []
    _flatten({"data": {"result": {"metrics": {"house": [
        {"temp": {"value": [20.5, 21.7]}}]}}}}, "", out)
    assert {s.id for s in out} == {
        "data.result.metrics.house[0].temp.value[0]",
        "data.result.metrics.house[0].temp.value[1]"}


def test_words_are_kept_but_true_and_false_are_not():
    """A status or a place name is worth showing on a panel. A boolean is not:
    in Python True is 1, so an "up" flag would read as a measurement of 1."""
    out: list[Sensor] = []
    _flatten({"name": "andy-rig", "up": True, "temp": 41.0}, "", out)
    by_id = {s.id: s for s in out}
    assert by_id["name"].text == "andy-rig"
    assert by_id["name"].value == 0.0
    assert by_id["temp"].value == 41.0
    assert "up" not in by_id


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


# ---------------------------------------------------------------- core temp

def _coretemp_running() -> bool:
    from app.backend.sensors.connectors.coretemp import _read_block

    return _read_block() is not None


coretemp_only = pytest.mark.skipif(
    not _coretemp_running(), reason="Core Temp is not running on this machine")


@coretemp_only
def test_core_temp_reads_without_elevation():
    """The reason to prefer it: nothing to configure and nothing to elevate."""
    from app.backend.sensors.connectors.coretemp import CoreTempConnector

    probe = CoreTempConnector().probe()
    assert probe.ok, probe.detail
    assert probe.sensors


@coretemp_only
def test_core_temp_offers_a_package_reading_above_the_cores():
    """A gauge labelled CPU should show the hottest core, which is what
    throttling follows, not core zero and not the average."""
    from app.backend.sensors.connectors.coretemp import CoreTempConnector

    sensors = CoreTempConnector().probe().sensors
    by_id = {s.id: s for s in sensors}
    assert "/coretemp/temperature/max" in by_id
    cores = [s.value for s in sensors
             if s.id.startswith("/coretemp/temperature/")
             and s.id.split("/")[-1].isdigit()]
    assert by_id["/coretemp/temperature/max"].value == pytest.approx(max(cores), abs=0.6)


@coretemp_only
def test_core_temp_reports_a_plausible_temperature():
    """A reading that is not plausible is worse than none: it looks right."""
    from app.backend.sensors.connectors.coretemp import CoreTempConnector

    hottest = next(s for s in CoreTempConnector().probe().sensors
                   if s.id == "/coretemp/temperature/max")
    assert 10.0 < hottest.value < 110.0, hottest.value
    assert hottest.unit == " C"


@coretemp_only
def test_the_package_sensor_is_what_gets_mapped():
    from app.backend.sensors.connectors import auto_map
    from app.backend.sensors.connectors.coretemp import CoreTempConnector

    picked = auto_map(CoreTempConnector().probe().sensors)["cpu.temperature"]
    assert picked["sensor_id"] == "/coretemp/temperature/max"


def test_core_temp_not_running_says_what_to_do():
    from app.backend.sensors.connectors.coretemp import CoreTempConnector

    probe = CoreTempConnector("NoSuchMappingObjectHere").probe()
    assert not probe.ok
    assert "not running" in probe.detail.lower()


# ------------------------------------------------------------------ hwinfo

@pytest.fixture
def hwinfo_block():
    """An HWiNFO-shaped block. Proves the reader matches the published layout;
    it cannot prove HWiNFO really emits it, since HWiNFO is not installed."""
    import mmap
    import sys

    sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
    from make_hwinfo_block import build as build_block

    blob = build_block(
        ["AMD Ryzen 5 3600", "Nuvoton NCT6798D"],
        [(1, 0, "CPU Package", "C", 58.4), (1, 0, "CPU Core #1", "C", 54.2),
         (3, 1, "CPU Fan", "RPM", 1114), (1, 1, "Motherboard", "C", 34.0),
         (7, 0, "Total CPU Usage", "%", 23.8)])
    tag = "TuringSmartTestHwinfo"
    m = mmap.mmap(-1, len(blob), tagname=tag)
    m.write(blob)
    m.flush()
    yield tag
    m.close()


def test_hwinfo_readings_are_grouped_by_their_hardware(hwinfo_block):
    from app.backend.sensors.connectors.hwinfo import HwinfoConnector

    probe = HwinfoConnector(hwinfo_block).probe()
    assert probe.ok, probe.detail
    by_name = {s.name: s for s in probe.sensors}
    assert by_name["CPU Package"].where == "AMD Ryzen 5 3600"
    assert by_name["CPU Fan"].where == "Nuvoton NCT6798D"
    assert by_name["CPU Fan"].kind == "Fan"
    assert by_name["CPU Package"].value == 58.4


def test_hwinfo_units_lose_the_degree_sign(hwinfo_block):
    from app.backend.sensors.connectors.hwinfo import HwinfoConnector

    probe = HwinfoConnector(hwinfo_block).probe()
    units = {s.name: s.unit for s in probe.sensors}
    assert units["CPU Package"] == " C"
    assert units["Total CPU Usage"] == "%"


def test_hwinfo_maps_the_package_not_the_motherboard(hwinfo_block):
    from app.backend.sensors.connectors.hwinfo import HwinfoConnector

    m = auto_map(HwinfoConnector(hwinfo_block).probe().sensors)
    assert m["cpu.temperature"]["name"] == "CPU Package"
    assert m["system.temperature"]["name"] == "Motherboard"


def test_a_block_with_the_wrong_signature_is_refused():
    """A wrong layout must fail loudly rather than produce confident nonsense."""
    import mmap

    from app.backend.sensors.connectors.hwinfo import HwinfoConnector

    tag = "TuringSmartTestBadSig"
    m = mmap.mmap(-1, 256, tagname=tag)
    m.write(b"NOPE" + b"\x00" * 252)
    m.flush()
    try:
        probe = HwinfoConnector(tag).probe()
        assert not probe.ok
        assert "signature" in probe.detail.lower()
    finally:
        m.close()


def test_hwinfo_not_running_says_what_to_switch_on():
    from app.backend.sensors.connectors.hwinfo import HwinfoConnector

    probe = HwinfoConnector("NoSuchHwinfoBlockHere").probe()
    assert not probe.ok
    assert "shared memory" in probe.detail.lower()


# -------------------------------------------------------- recommendations

def test_recommendations_put_working_connectors_first():
    from app.backend.sensors.connectors import recommend

    options = recommend()
    from app.backend.sensors.connectors import AUTO_KINDS, runs_here

    assert {o["kind"] for o in options} == {k for k in AUTO_KINDS if runs_here(k)}
    oks = [o["ok"] for o in options]
    assert oks == sorted(oks, reverse=True), "a working connector was listed below a dead one"


def test_every_recommendation_says_why_it_cannot_be_used():
    """"Not available" with no reason is not worth showing."""
    from app.backend.sensors.connectors import recommend

    for option in recommend():
        assert option["detail"], f"{option['kind']} gave no detail"


def test_a_dead_connector_claims_to_fill_nothing():
    from app.backend.sensors.connectors import recommend

    for option in recommend():
        if not option["ok"]:
            assert option["fills"] == []
