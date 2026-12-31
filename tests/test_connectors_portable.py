"""Two promises about connectors: where they run, and what they drag along.

The runtime is meant to run on machines that are not this one - a Pi beside
the panel, an ARM box - even though the editor stays on Windows. And an exe
should carry only the packages the panel it was built for actually uses.
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile

import pytest

from app.backend.sensors import connectors as C

CONNECTOR_MODULES = [
    "base", "shm", "coretemp", "hwinfo", "lhm", "jsonhttp", "exchange",
    "homeassistant", "prometheus", "glances", "openmeteo", "mqtt",
]


@pytest.mark.parametrize("name", CONNECTOR_MODULES)
def test_every_connector_imports_without_windows(name, monkeypatch):
    """A Windows-only import at module level stops the whole runtime starting
    on a Pi, even for the connectors that would have worked there. shm.py did
    exactly this: `from ctypes import wintypes` raises off Windows.
    """
    import ctypes

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    monkeypatch.delattr(ctypes, "windll", raising=False)
    module = f"app.backend.sensors.connectors.{name}"
    sys.modules.pop(module, None)
    importlib.import_module(module)


def test_windows_only_connectors_are_not_offered_elsewhere():
    """Offering Core Temp on a Pi wastes the reader's time and makes the
    settings page look broken when it fails."""
    assert C.runs_here("coretemp", "win32")
    assert not C.runs_here("coretemp", "linux")
    assert not C.runs_here("hwinfo", "linux")
    assert not C.runs_here("lhm-wmi", "linux")


def test_the_network_connectors_run_anywhere():
    """A monitor may be Windows-only while its web server is just HTTP, so a
    panel on a Pi can still read the Windows box across the room."""
    for kind in ("lhm-web", "hass", "prometheus", "glances", "open-meteo",
                 "mqtt", "json-http"):
        assert C.runs_here(kind, "linux"), kind
        assert C.runs_here(kind, "darwin"), kind


def test_something_is_still_offered_on_a_pi():
    """If this ever empties, the runtime has quietly become Windows-only."""
    assert len(C.available_kinds("linux")) >= 5


def test_a_sweep_on_a_machine_with_no_candidates_is_not_an_error(monkeypatch):
    monkeypatch.setattr(C, "AUTO_KINDS", ("coretemp", "hwinfo"))
    monkeypatch.setattr(sys, "platform", "linux")
    assert C.recommend() == []


# ------------------------------------------------------- optional dependencies

def test_only_mqtt_needs_a_package_outside_the_standard_library():
    """Every other connector uses urllib and json, which is why they cost a
    build nothing."""
    needing = {k for k in C.KINDS if C.KINDS[k].get("requires")}
    assert needing == {"mqtt", "lhm-wmi"}


def test_a_missing_package_is_reported_rather_than_raised():
    missing = C.missing_requirement("mqtt")
    assert missing in (None, "paho.mqtt")
    if missing:
        probe = C.build({"kind": "mqtt"}).probe()
        assert not probe.ok
        assert "paho-mqtt" in probe.detail, "did not say what to install"


def test_requirements_are_gathered_without_duplicates():
    assert C.requirements_for(["mqtt", "mqtt", "glances"]) == ("paho.mqtt",)
    assert C.requirements_for(["glances", "hass"]) == ()


@pytest.fixture
def isolated_settings(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("TURINGSMART_SETTINGS", os.path.join(d, "settings.json"))
    from app.backend import settings as store
    return store


def test_a_build_without_mqtt_does_not_carry_an_mqtt_client(isolated_settings):
    """The whole point: a panel reading a temperature over HTTP should not
    ship a broker client, which costs size, startup and antivirus attention."""
    from app.backend.export import builder as B

    isolated_settings.save({"connectors": [{"kind": "coretemp", "enabled": True}],
                            "monitor_path": ""})
    assert B._connector_imports() == []
    assert "paho.mqtt" in B.unused_connector_modules()


def test_a_build_that_uses_mqtt_carries_it(isolated_settings):
    from app.backend.export import builder as B

    isolated_settings.save({"connectors": [{"kind": "mqtt", "enabled": True}],
                            "monitor_path": ""})
    args = B._connector_imports()
    assert "paho.mqtt" in args
    # Reached by attribute from the package, which a static scan does not follow.
    assert "paho.mqtt.client" in args
    assert "paho.mqtt" not in B.unused_connector_modules()


def test_a_disabled_connector_is_not_bundled(isolated_settings):
    """Switching one off in settings should take it out of the next build,
    not leave it riding along invisibly."""
    from app.backend.export import builder as B

    isolated_settings.save({"connectors": [{"kind": "mqtt", "enabled": False}],
                            "monitor_path": ""})
    assert B._connector_imports() == []
    assert "paho.mqtt" in B.unused_connector_modules()


# ------------------------------------------------- several sources at once

def test_several_sources_fill_one_snapshot(isolated_settings, monkeypatch):
    """The reason the settings page keeps a list rather than one connector.

    No single source has the processor, the weather and a sensor in the garden,
    so a panel showing all three needs several at once and the readings have to
    arrive merged.
    """
    from app.backend.sensors import connectors as C
    from app.backend.sensors.connectors.base import Probe, Sensor
    from app.backend.sensors.live import LiveSensors

    class Fake:
        def __init__(self, sensors):
            self.sensors = sensors

        def probe(self):
            return Probe(ok=True, sensors=self.sensors, detail="fake")

    sources = {
        "coretemp": Fake([Sensor(id="/c/pkg", name="CPU Package",
                                 kind="Temperature", value=44.0, unit=" C")]),
        "open-meteo": Fake([
            Sensor(id="/w/t", name="Temperature", kind="Temperature",
                   value=8.0, unit=" C"),
            Sensor(id="/w/c", name="Conditions", kind="Description",
                   value=3.0, text="overcast"),
        ]),
    }
    monkeypatch.setattr(C, "build", lambda entry: sources[entry["kind"]])
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "coretemp", "enabled": True,
         "mapping": {"cpu.temperature": "/c/pkg"}},
        {"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13",
         "mapping": {"weather.temperature": "/w/t",
                     "weather.description": "/w/c"}},
    ]})

    live = LiveSensors()
    live._refresh_extra()
    snap = live.snapshot()
    assert snap.readings["cpu.temperature"].value == 44.0
    assert snap.readings["weather.temperature"].value == 8.0
    assert snap.readings["weather.description"].text == "overcast"


def test_a_switched_off_source_stops_being_read(isolated_settings, monkeypatch):
    """The switch in the list has to reach the readings, or turning a source
    off would look like it worked while the panel carried on using it."""
    from app.backend.sensors import connectors as C
    from app.backend.sensors.connectors.base import Probe, Sensor
    from app.backend.sensors.live import LiveSensors

    class Fake:
        def probe(self):
            return Probe(ok=True, detail="fake", sensors=[
                Sensor(id="/c/pkg", name="CPU Package", kind="Temperature",
                       value=44.0, unit=" C")])

    monkeypatch.setattr(C, "build", lambda entry: Fake())
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "coretemp", "enabled": False,
         "mapping": {"cpu.temperature": "/c/pkg"}}]})

    live = LiveSensors()
    live._refresh_extra()
    snap = live.snapshot()
    reading = snap.readings.get("cpu.temperature")
    assert reading is None or reading.value != 44.0


def test_one_broken_source_does_not_stop_the_others(isolated_settings, monkeypatch):
    """A weather service that is down should not cost the panel its CPU
    temperature, which is read from this machine and still perfectly fine."""
    from app.backend.sensors import connectors as C
    from app.backend.sensors.connectors.base import Probe, Sensor
    from app.backend.sensors.live import LiveSensors

    class Working:
        def probe(self):
            return Probe(ok=True, detail="fake", sensors=[
                Sensor(id="/c/pkg", name="CPU Package", kind="Temperature",
                       value=44.0, unit=" C")])

    class Broken:
        def probe(self):
            raise OSError("the network is down")

    monkeypatch.setattr(C, "build", lambda entry:
                        Working() if entry["kind"] == "coretemp" else Broken())
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13",
         "mapping": {"weather.temperature": "/w/t"}},
        {"kind": "coretemp", "enabled": True,
         "mapping": {"cpu.temperature": "/c/pkg"}},
    ]})

    live = LiveSensors()
    live._refresh_extra()
    snap = live.snapshot()
    assert snap.readings["cpu.temperature"].value == 44.0


def test_exchange_rates_need_nothing_installed():
    """Eleven of the twelve connectors use nothing but urllib and json. Only
    MQTT and WMI cost a build anything."""
    assert C.requirements_for(["exchange"]) == ()
    assert C.runs_here("exchange", "linux")
    assert C.runs_here("exchange", "darwin")


def test_installing_a_package_does_not_put_it_in_an_exe(isolated_settings):
    """Installing paho in the editor is for testing a broker from the settings
    page. What reaches a build is decided by the saved connectors, not by what
    happens to be installed on the machine doing the building."""
    import importlib.util

    from app.backend.export import builder as B

    if importlib.util.find_spec("paho.mqtt") is None:
        pytest.skip("paho-mqtt is not installed here")
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "exchange", "enabled": True, "url": "GBP: USD"}]})
    assert B._connector_imports() == []
    assert "paho.mqtt" in B.unused_connector_modules()


# ------------------------------------------------- reading without stalling

def test_a_slow_source_does_not_hold_up_a_frame(isolated_settings, monkeypatch):
    """A weather service takes a second to answer. A frame that waited for it
    reached the screen late and the next one followed at once, so a 1 second
    panel ticked unevenly."""
    import time

    from app.backend.sensors import connectors as C
    from app.backend.sensors.connectors.base import Probe, Sensor
    from app.backend.sensors.live import LiveSensors

    calls = []

    class Slow:
        def probe(self):
            calls.append(1)
            if len(calls) > 1:
                time.sleep(0.6)
            return Probe(ok=True, detail="fake", sensors=[
                Sensor(id="/w/t", name="Temperature", kind="Temperature",
                       value=float(len(calls)), unit=" C")])

    monkeypatch.setattr(C, "build", lambda entry: Slow())
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13", "cache": 0,
         "mapping": {"/weather1/temperature_2m": "/w/t"}}]})

    live = LiveSensors()
    live.EXTRA_EVERY = 0.0
    first = live.snapshot()
    assert first.readings["/weather1/temperature_2m"].value == 1.0

    started = time.perf_counter()
    live.snapshot()
    assert time.perf_counter() - started < 0.3, "the frame waited for the source"

    live._extra_thread.join(5)
    assert live.snapshot().readings["/weather1/temperature_2m"].value == 2.0


def test_a_source_is_kept_between_reads(isolated_settings, monkeypatch):
    """Built afresh each time, a source forgot what it had cached, so the
    hourly exchange rates were fetched every 4 seconds."""
    from app.backend.sensors import connectors as C
    from app.backend.sensors.connectors.base import Probe
    from app.backend.sensors.live import LiveSensors

    made = []

    class Fake:
        def probe(self):
            return Probe(ok=True, detail="fake", sensors=[])

    monkeypatch.setattr(C, "build", lambda entry: made.append(1) or Fake())
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "exchange", "enabled": True, "url": "USD: EUR",
         "mapping": {"/fx1/EUR": "/fx/EUR"}}]})

    live = LiveSensors()
    for _ in range(3):
        live._extra_at = 0.0
        live._refresh_extra()
    assert len(made) == 1


def _counting_source(calls, *, ok=True):
    from app.backend.sensors.connectors.base import Probe, Sensor

    class Counting:
        def probe(self):
            calls.append(1)
            if not ok:
                return Probe(detail="the service is down")
            return Probe(ok=True, detail="fake", sensors=[
                Sensor(id="/w/t", name="Temperature", kind="Temperature",
                       value=20.0, unit=" C")])

    return Counting()


def test_a_fetched_reading_is_reused_for_its_cache_seconds(isolated_settings, monkeypatch):
    """Weather every 4 seconds is 21,000 requests a day to a free service."""
    from app.backend.sensors import connectors as C
    from app.backend.sensors.live import LiveSensors

    calls = []
    source = _counting_source(calls)
    monkeypatch.setattr(C, "build", lambda entry: source)
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13", "cache": 300,
         "mapping": {"/weather1/temperature_2m": "/w/t"}}]})

    live = LiveSensors()
    for _ in range(3):
        live._extra_at = 0.0
        live._refresh_extra()
    assert len(calls) == 1
    assert live._extra["/weather1/temperature_2m"][0] == 20.0

    # Once the cache seconds have passed it is asked again.
    for key, (at, probe) in live._read.items():
        live._read[key] = (at - 301, probe)
    live._extra_at = 0.0
    live._refresh_extra()
    assert len(calls) == 2


def test_a_source_that_is_down_is_not_asked_every_refresh(isolated_settings, monkeypatch):
    from app.backend.sensors import connectors as C
    from app.backend.sensors.live import LiveSensors

    calls = []
    source = _counting_source(calls, ok=False)
    monkeypatch.setattr(C, "build", lambda entry: source)
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13",
         "mapping": {"/weather1/temperature_2m": "/w/t"}}]})

    live = LiveSensors()
    for _ in range(3):
        live._extra_at = 0.0
        live._refresh_extra()
    assert len(calls) == 1


def test_cache_seconds_default_by_kind_and_can_be_set():
    assert C.cache_seconds({"kind": "exchange"}) == 3600
    assert C.cache_seconds({"kind": "open-meteo"}) == 900
    assert C.cache_seconds({"kind": "coretemp"}) == 0
    assert C.cache_seconds({"kind": "open-meteo", "cache": 60}) == 60
    assert C.cache_seconds({"kind": "open-meteo", "cache": None}) == 900
    assert C.cache_seconds({"kind": "open-meteo", "cache": -5}) == 0
    assert C.cache_seconds({"kind": "open-meteo", "cache": 10**9}) == C.CACHE_MAX
    assert C.cache_seconds({"kind": "open-meteo", "cache": "soon"}) == 900
    # Only what goes over a network offers the setting.
    assert "cache" in C.KINDS["exchange"] and "cache" not in C.KINDS["coretemp"]


def test_a_panel_only_reads_the_sources_it_shows(isolated_settings, monkeypatch):
    """mission-control showed no weather and fetched it every 4 seconds."""
    from app.backend.sensors import connectors as C
    from app.backend.sensors.live import LiveSensors

    built = []
    calls = []
    monkeypatch.setattr(C, "build", lambda entry: built.append(entry["kind"])
                        or _counting_source(calls))
    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13",
         "mapping": {"/weather1/temperature_2m": "/w/t"}},
        {"kind": "coretemp", "enabled": True,
         "mapping": {"/coretemp1/temperature/max": "/w/t"}}]})

    live = LiveSensors(wanted={"/coretemp1/temperature/max", "cpu.percent"})
    live._refresh_extra()
    assert built == ["coretemp"]
    assert "/weather1/temperature_2m" not in live._extra


def test_a_built_app_carries_only_the_sources_its_panel_shows(isolated_settings, tmp_path):
    """Nor their addresses and tokens, which would travel inside the exe."""
    import json

    from app.backend.export import builder as B
    from app.backend.model.panel import Panel

    isolated_settings.save({"monitor_path": "", "connectors": [
        {"kind": "hass", "enabled": True, "token": "secret",
         "mapping": {"/hass1/sensor.door": "sensor.door"}},
        {"kind": "coretemp", "enabled": True,
         "mapping": {"/coretemp1/temperature/max": "/coretemp/temperature/max"}}]})
    panel = Panel.model_validate({"canvas": {"size": '3.5"'}, "layers": [
        {"type": "text", "id": "t", "at": {"x": 0, "y": 0},
         "bind": "/coretemp1/temperature/max"}]})
    target = tmp_path / "settings.json"
    B._stage_settings(target, panel)
    kinds = [c["kind"] for c in json.loads(target.read_text())["connectors"]]
    assert kinds == ["coretemp"]
    assert "secret" not in target.read_text()


def test_a_panel_knows_every_reading_it_shows():
    from pathlib import Path

    from app.backend.model.panel import Panel

    root = Path(__file__).resolve().parents[1]
    panel = Panel.from_yaml((root / "examples" / "mission-control.panel.yaml")
                            .read_text(encoding="utf-8"))
    bound = panel.bound_paths()
    assert "cpu.percent" in bound and "/coretemp1/temperature/max" in bound
    assert not any(p.startswith(("/weather", "/fx")) for p in bound)
