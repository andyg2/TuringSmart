"""Choosing which of a source's readings to collect, and naming them.

Two rules sit behind this file. A reading nothing is behind yet must not be
offered as a binding: a panel bound to one looks finished in the editor and
reads 0 on the glass, with nothing anywhere to say why. And a reading picked
out of someone's own JSON has to get a name that tells it apart from its
neighbours, because two readings quietly sharing one is one of them replacing
the other on the panel.
"""
from __future__ import annotations

import os
import tempfile

import pytest

from app.backend.sensors import connectors as C
from app.backend.sensors import stub


@pytest.fixture
def isolated_settings(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("TURINGSMART_SETTINGS", os.path.join(d, "settings.json"))
    from app.backend import settings as store
    return store


@pytest.fixture
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from app.backend.api import render
    from app.backend.main import app

    def make(connectors):
        isolated_settings.save({"monitor_path": "", "connectors": connectors})
        render._live_cache.update(at=0.0, live={}, unavailable=set(), error=None)
        return TestClient(app).get("/api/sensors").json()

    return make


# ------------------------------------------- a reading belongs to its source

@pytest.mark.parametrize("kind, instance, sensor_id, wanted", [
    ("open-meteo", 1, "/weather/relative_humidity_2m",
     "/weather1/relative_humidity_2m"),
    ("open-meteo", 2, "/weather/temperature_2m", "/weather2/temperature_2m"),
    ("exchange-rates", 1, "/fx/USD", "/fx1/USD"),
    ("coretemp", 1, "/coretemp/temperature/max", "/coretemp1/temperature/max"),
    ("json-http", 1, "data.result.metrics.house[0].temp.value[1]",
     "/json1/data.result.metrics.house[0].temp.value[1]"),
])
def test_a_reading_keeps_the_name_its_source_gave_it(kind, instance, sensor_id,
                                                     wanted):
    """No project-wide name stands in for it. There was one, and three weather
    sources would have had to fight over a single weather.temperature."""
    assert C.binding_path(kind, instance, sensor_id) == wanted


def test_two_sources_of_a_kind_never_share_a_path():
    """The whole reason paths carry a number: the weather in three towns is
    three sources on one panel."""
    a = C.binding_path("open-meteo", 1, "/weather/temperature_2m")
    b = C.binding_path("open-meteo", 2, "/weather/temperature_2m")
    assert a != b


def test_numbers_only_go_up():
    """Renumbering on removal would turn weather2 into weather1, so a panel
    binding /weather2/... would silently start showing a different town. Taking
    the free number 1 for a new source is the same trap: it inherits every
    layer bound to /weather1/..."""
    have = [{"kind": "open-meteo", "instance": 1},
            {"kind": "open-meteo", "instance": 2}]
    assert C.next_instance("open-meteo", have) == 3
    assert C.next_instance("open-meteo", have[1:]) == 3, "reused a freed number"


def test_the_count_starts_again_when_every_source_of_a_kind_is_gone():
    """Safe: those bindings have nothing behind them either way."""
    assert C.next_instance("open-meteo", []) == 1
    assert C.next_instance("open-meteo", [{"kind": "exchange-rates", "instance": 4}]) == 1


def test_a_path_is_not_doubled_up_when_the_source_already_named_itself():
    """Open-Meteo calls its readings /weather/..., so the number goes inside
    rather than producing /weather1/weather/..."""
    assert C.binding_path("open-meteo", 1, "/weather/temperature_2m") \
        == "/weather1/temperature_2m"


# --------------------------------------- not offering what nothing is behind

def test_a_reading_only_a_source_can_take_is_not_offered(client):
    """It was. The stub had a plausible value for every exchange rate and for
    the processor's temperature, so the editor called them available and a
    panel bound to one read 0 on the glass with no warning anywhere."""
    offered = {e["path"] for e in client([])["paths"]}
    for gone in ("fx.usd", "fx.base", "weather.temperature", "weather.humidity",
                 "cpu.temperature", "cpu.fan_speed", "cpu.power",
                 "system.temperature"):
        assert gone not in offered, f"{gone} was offered with nothing behind it"


def test_the_readings_this_machine_takes_for_itself_are_still_offered(client):
    """Only the ones needing a source went. Removing the rest would leave the
    editor with nothing to design against."""
    offered = {e["path"] for e in client([])["paths"]}
    for kept in ("cpu.percent", "memory.virtual.percent", "disk.percent",
                 "gpu.temperature", "date.hour", "uptime.formatted"):
        assert kept in offered, f"{kept} is this machine's own reading"


def test_a_reading_nothing_can_fill_is_still_flagged(client):
    """gpu.fps is unavailable and always will be, and that is not a source's
    fault. It stays in the list, flagged, because a panel can still be
    designed against it."""
    paths = {e["path"]: e for e in client([])["paths"]}
    assert paths["gpu.fps"]["unavailable"]


def test_a_source_s_readings_appear_once_it_works(client):
    got = client([{"kind": "exchange", "enabled": True, "url": "GBP: USD, PHP",
                   "instance": 1,
                   "mapping": {"/fx1/USD": "/fx/USD", "/fx1/PHP": "/fx/PHP"}}])
    paths = {e["path"]: e for e in got["paths"]}
    assert "/fx1/USD" in paths
    assert not paths["/fx1/USD"]["unavailable"]
    assert "/fx1/EUR" not in paths, "a rate nobody collects was offered anyway"


def test_a_source_s_readings_disappear_with_it(client):
    """They exist only because something real is behind them."""
    client([{"kind": "exchange", "enabled": True, "url": "GBP: USD",
             "instance": 1, "mapping": {"/fx1/USD": "/fx/USD"}}])
    after = client([])
    assert "/fx1/USD" not in {e["path"] for e in after["paths"]}


def test_a_switched_off_source_takes_its_readings_with_it(client):
    got = client([{"kind": "exchange", "enabled": False, "url": "GBP: USD",
                   "instance": 1, "mapping": {"/fx1/USD": "/fx/USD"}}])
    assert "/fx1/USD" not in {e["path"] for e in got["paths"]}


# ---------------------------------------------------------- what is offered

def test_the_picker_says_which_sources_could_be_added(client):
    """Otherwise the list of readings looks like all there is."""
    actions = [o["action"] for o in client([])["offers"]]
    assert any("Exchange rates" in a for a in actions)
    assert any("Weather" in a for a in actions)


def test_a_second_source_of_a_kind_is_still_offered(client):
    """Adding a second is the point of numbering them."""
    got = client([{"kind": "open-meteo", "enabled": True, "url": "51.5,-0.13",
                   "instance": 1, "mapping": {}}])
    weather = [o for o in got["offers"] if o["kind"] == "open-meteo"]
    assert weather, "a second weather source was not offered"
    assert "another" in weather[0]["action"].lower()
    assert weather[0]["have"] == 1


def test_every_offer_names_a_connector(client):
    """Except the one that opens the full list, which names none on purpose."""
    offers = client([])["offers"]
    assert [o for o in offers if not o["kind"]] == [
        o for o in offers if o["action"] == "Find a source in the full list"]
    for offer in offers:
        assert offer["action"]


def test_a_source_from_a_spec_is_listed_in_the_picker_once_connected(client):
    """Dozens of them would bury the picker; matching a dead binding still works."""
    offers = {o["kind"]: o for o in client([])["offers"]}
    assert "pihole" in offers and offers["pihole"]["source"] == "pihole"
    assert offers["pihole"]["listed"] is False and offers["open-meteo"]["listed"] is True
    offers = {o["kind"]: o for o in client([{"kind": "pihole", "enabled": True, "instance": 1,
                                              "values": {"host": "pi"}, "mapping": {}}])["offers"]}
    assert offers["pihole"]["listed"] is True


def test_a_source_lists_everything_it_found_under_the_paths_it_will_use(
        isolated_settings):
    """What the page shows as a list to tick."""
    from fastapi.testclient import TestClient

    from app.backend.main import app

    r = TestClient(app).post("/api/settings/test",
                             json={"kind": "exchange-rates",
                                   "values": {"base": "GBP"}}).json()
    if not r.get("ok"):
        pytest.skip(f"rates service unreachable: {r.get('detail')}")
    assert r["found"], "nothing was offered to tick"
    assert r["instance"] >= 1
    for f in r["found"]:
        assert f["source"]
        assert f["path"].startswith(f"/fx{r['instance']}/")
    assert len({f["path"] for f in r["found"]}) == len(r["found"])
