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


# ------------------------------------------------- naming what was discovered

def test_a_buried_reading_is_named_from_the_end_of_its_path():
    """The end of the path says what the reading is. The front says where the
    API keeps it, which is nobody's business when picking a binding."""
    got = C.name_discovered(["data.result.metrics.house[0].temp.value[1]"])
    assert got["data.result.metrics.house[0].temp.value[1]"] == "custom.value1"


def test_readings_that_would_share_a_name_all_lengthen_together():
    """Not just the later ones. Two temperatures from two rooms are told apart
    by the room, and that only works if both names mention it: "value1" beside
    "house1_temp_value1" reads as two different quantities."""
    srcs = ["data.metrics.house[0].temp.value[1]",
            "data.metrics.house[1].temp.value[1]"]
    got = C.name_discovered(srcs)
    assert got[srcs[0]] == "custom.house0_temp_value1"
    assert got[srcs[1]] == "custom.house1_temp_value1"


def test_every_discovered_reading_gets_its_own_name():
    """A collision is one reading silently replacing another on the panel."""
    srcs = [f"a.b.house[{i}].room[{j}].temp"
            for i in range(4) for j in range(4)] + ["temp", "x.temp"]
    got = C.name_discovered(srcs)
    assert len(set(got.values())) == len(srcs)


def test_the_same_reading_twice_does_not_produce_one_name():
    got = C.name_discovered(["a.temp", "a.temp"])
    assert len(got) == 1, "a repeated source is one reading, not two"


def test_a_name_is_usable_as_a_binding():
    """It ends up typed into a panel file, so it cannot carry brackets or
    spaces that the file format would then have to quote."""
    srcs = ["weird key/with stuff[2].value-here", "UPPER.Case"]
    for name in C.name_discovered(srcs).values():
        assert name.startswith("custom.")
        assert all(c.isalnum() or c in "._" for c in name), name
        assert name == name.lower()


# --------------------------------------- not offering what nothing is behind

def test_exchange_rates_are_not_offered_before_a_connector_works(client):
    """They were. The stub had a plausible value for every rate and the live
    sensors never mentioned them, so the editor called them available and a
    panel bound to one read 0 on the glass with no warning anywhere."""
    paths = {e["path"]: e for e in client([])["paths"]}
    for p in stub.CONNECTOR_ONLY:
        assert paths[p].get("needs"), f"{p} was offered with nothing behind it"


def test_what_a_reading_is_waiting_on_is_named(client):
    paths = {e["path"]: e for e in client([])["paths"]}
    assert paths["fx.usd"]["needs"]["kind"] == "exchange"
    assert paths["weather.humidity"]["needs"]["kind"] == "open-meteo"
    assert "monitor" in paths["cpu.temperature"]["needs"]["action"].lower()


def test_a_reading_nothing_can_fill_is_not_blamed_on_a_connector(client):
    """gpu.fps is unavailable and always will be. Offering to connect
    something would be a promise this cannot keep."""
    paths = {e["path"]: e for e in client([])["paths"]}
    assert paths["gpu.fps"]["unavailable"]
    assert "needs" not in paths["gpu.fps"]


def test_the_readings_a_working_connector_supplies_are_offered(client):
    got = client([{"kind": "exchange", "enabled": True, "url": "GBP: USD, PHP",
                   "mapping": {"fx.usd": "/fx/USD", "fx.php": "/fx/PHP"}}])
    paths = {e["path"]: e for e in got["paths"]}
    assert "needs" not in paths["fx.usd"], "a working reading was still hidden"
    assert "needs" not in paths["fx.php"]
    assert paths["fx.eur"]["needs"], "a rate nobody collects was still offered"


def test_a_reading_picked_out_of_json_becomes_bindable(client):
    """The whole point of ticking one: it has to turn up in the picker."""
    got = client([{"kind": "exchange", "enabled": True, "url": "GBP: USD",
                   "mapping": {"custom.my_rate": "/fx/USD"}}])
    paths = {e["path"]: e for e in got["paths"]}
    assert "custom.my_rate" in paths
    assert not paths["custom.my_rate"]["unavailable"]


def test_a_custom_reading_disappears_with_its_connector(client):
    """It exists only because something real is behind it."""
    client([{"kind": "exchange", "enabled": True, "url": "GBP: USD",
             "mapping": {"custom.my_rate": "/fx/USD"}}])
    after = client([])
    assert "custom.my_rate" not in {e["path"] for e in after["paths"]}


def test_a_switched_off_connector_takes_its_readings_with_it(client):
    got = client([{"kind": "exchange", "enabled": False, "url": "GBP: USD",
                   "mapping": {"fx.usd": "/fx/USD"}}])
    paths = {e["path"]: e for e in got["paths"]}
    assert paths["fx.usd"]["needs"]


# ---------------------------------------------------------- what is offered

def test_hidden_readings_are_summarised_by_one_offer_each(client):
    got = client([])
    by_action = {o["action"]: o for o in got["offers"]}
    assert "Add the exchange rates connector" in by_action
    assert "Add a weather connector" in by_action
    rates = by_action["Add the exchange rates connector"]
    assert rates["kind"] == "exchange"
    assert len(rates["paths"]) == len(
        [p for p in stub.CONNECTOR_ONLY if p.startswith("fx.")])


def test_an_offer_does_not_tell_you_to_add_what_you_already_have(client):
    """Telling someone to add the exchange rates connector while they are
    looking at one is how a page loses their trust."""
    got = client([{"kind": "exchange", "enabled": True, "url": "GBP: USD",
                   "mapping": {"fx.usd": "/fx/USD"}}])
    actions = [o["action"] for o in got["offers"]]
    assert "Add the exchange rates connector" not in actions
    assert "Collect more of these" in actions


def test_every_offer_covers_at_least_one_reading(client):
    """An offer covering nothing is a line that cannot be acted on."""
    for offer in client([])["offers"]:
        assert offer["paths"]
        assert offer["groups"]


def test_a_source_lists_everything_it_found_with_a_name_each(isolated_settings):
    """What the page shows as a list to tick."""
    from fastapi.testclient import TestClient

    from app.backend.main import app

    r = TestClient(app).post("/api/settings/test",
                             json={"kind": "exchange",
                                   "url": "GBP: USD, EUR"}).json()
    if not r.get("ok"):
        pytest.skip(f"rates service unreachable: {r.get('detail')}")
    assert r["found"], "nothing was offered to tick"
    for f in r["found"]:
        assert f["source"] and f["path"].startswith("custom.")
    assert len({f["path"] for f in r["found"]}) == len(r["found"])
