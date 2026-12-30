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
