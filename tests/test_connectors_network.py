"""The connectors that reach other machines.

Each is served by a stand-in rather than the real thing, so the tests say what
the code does with a given answer, not whether a Home Assistant happens to be
running. Open-Meteo is the exception and is reached for real, marked so it can
be skipped: it needs no account, and a weather connector that has never spoken
to the weather service is not worth much as a test.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.backend.sensors.connectors.glances import GlancesConnector
from app.backend.sensors.connectors.homeassistant import HomeAssistantConnector
from app.backend.sensors.connectors.prometheus import PrometheusConnector


class _Stand:
    """A tiny HTTP server that answers from a routing table."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.seen: list[tuple[str, dict]] = []
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stand.seen.append((self.path, dict(self.headers)))
                for prefix, (status, body) in stand.routes.items():
                    if self.path.startswith(prefix):
                        payload = json.dumps(body).encode()
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return
                self.send_error(404)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stand():
    made = []

    def make(routes):
        s = _Stand(routes)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


# ------------------------------------------------------------ home assistant

HASS_STATES = [
    {"entity_id": "sensor.garden_water_level", "state": "72.4",
     "attributes": {"friendly_name": "Garden water level",
                    "unit_of_measurement": "%", "device_class": "moisture"}},
    {"entity_id": "sensor.outside_temperature", "state": "8.1",
     "attributes": {"friendly_name": "Outside temperature",
                    "unit_of_measurement": "\u00b0C", "device_class": "temperature"}},
    {"entity_id": "sensor.outside_humidity", "state": "81",
     "attributes": {"friendly_name": "Outside humidity",
                    "unit_of_measurement": "%", "device_class": "humidity"}},
    {"entity_id": "sensor.rain_gauge", "state": "unavailable",
     "attributes": {"friendly_name": "Rain gauge", "unit_of_measurement": "mm"}},
    {"entity_id": "binary_sensor.front_door", "state": "off",
     "attributes": {"friendly_name": "Front door"}},
]


def test_home_assistant_reads_its_entities(stand):
    s = stand({"/api/states": (200, HASS_STATES)})
    probe = HomeAssistantConnector(base=s.url, token="abc").probe()
    assert probe.ok, probe.detail
    names = {x.name for x in probe.sensors}
    assert "Garden water level" in names
    assert "Outside temperature" in names


def test_the_token_is_sent_as_a_bearer_token(stand):
    """Sending the bare token is the usual mistake and fails with a 401."""
    s = stand({"/api/states": (200, HASS_STATES)})
    HomeAssistantConnector(base=s.url, token="secret-token").probe()
    _, headers = s.seen[0]
    assert headers.get("Authorization") == "Bearer secret-token"


def test_an_entity_with_no_reading_is_not_read_as_zero(stand):
    """"unavailable" parsed as a number would put a confident 0 mm of rain on
    the panel, which looks like a dry day rather than a broken sensor."""
    s = stand({"/api/states": (200, HASS_STATES)})
    probe = HomeAssistantConnector(base=s.url, token="abc").probe()
    assert "Rain gauge" not in {x.name for x in probe.sensors}
    assert "Front door" not in {x.name for x in probe.sensors}


def test_the_degree_sign_is_stripped_from_a_unit(stand):
    s = stand({"/api/states": (200, HASS_STATES)})
    probe = HomeAssistantConnector(base=s.url, token="abc").probe()
    temp = next(x for x in probe.sensors if x.name == "Outside temperature")
    assert temp.unit == " C"
    assert temp.value == 8.1


def test_a_rejected_token_says_so_rather_than_timing_out(stand):
    s = stand({"/api/states": (401, {"message": "Unauthorized"})})
    probe = HomeAssistantConnector(base=s.url, token="stale").probe()
    assert not probe.ok
    assert probe.permission
    assert "token" in probe.detail.lower()


def test_home_assistant_without_a_token_asks_for_one():
    probe = HomeAssistantConnector(base="http://example.invalid").probe()
    assert not probe.ok
    assert "token" in probe.detail.lower()


@pytest.mark.parametrize("given, wanted", [
    ("homeassistant.local:8123", "http://homeassistant.local:8123/api/states"),
    ("http://ha:8123", "http://ha:8123/api/states"),
    ("http://ha:8123/", "http://ha:8123/api/states"),
    ("http://ha:8123/api", "http://ha:8123/api/states"),
    ("http://ha:8123/api/states", "http://ha:8123/api/states"),
])
def test_whatever_part_of_the_address_was_pasted_works(given, wanted):
    assert HomeAssistantConnector(base=given)._url() == wanted


# ---------------------------------------------------------------- prometheus

PROM_OK = {
    "status": "success",
    "data": {"resultType": "vector", "result": [
        {"metric": {"__name__": "node_hwmon_temp_celsius", "chip": "k10temp",
                    "sensor": "temp1", "instance": "pi:9100"},
         "value": [1735600000.0, "47.5"]},
        {"metric": {"__name__": "node_load1", "instance": "pi:9100"},
         "value": [1735600000.0, "0.42"]},
        {"metric": {"__name__": "node_hwmon_fan_rpm", "instance": "pi:9100"},
         "value": [1735600000.0, "NaN"]},
    ]},
}


def test_prometheus_reads_a_vector(stand):
    s = stand({"/api/v1/query": (200, PROM_OK)})
    probe = PrometheusConnector(base=s.url).probe()
    assert probe.ok, probe.detail
    assert len(probe.sensors) == 2, "the NaN should have been dropped"


def test_a_not_a_number_sample_is_dropped(stand):
    """float("NaN") succeeds, and a NaN reaches the renderer as a hole in a
    chart rather than as an error."""
    s = stand({"/api/v1/query": (200, PROM_OK)})
    names = {x.kind for x in PrometheusConnector(base=s.url).probe().sensors}
    assert "node_hwmon_fan_rpm" not in names


def test_the_unit_comes_from_the_metric_name(stand):
    s = stand({"/api/v1/query": (200, PROM_OK)})
    temp = next(x for x in PrometheusConnector(base=s.url).probe().sensors
                if x.kind == "node_hwmon_temp_celsius")
    assert temp.unit == " C"
    assert temp.value == 47.5
    assert temp.where == "pi:9100"


def test_a_series_id_does_not_depend_on_label_order():
    """Prometheus promises no label order. An id that reshuffles would unbind
    whatever the panel was showing, silently."""
    a = PrometheusConnector._label_key({"b": "2", "a": "1"})
    b = PrometheusConnector._label_key({"a": "1", "b": "2"})
    assert a == b == "{a=1,b=2}"


def test_a_range_query_is_refused_with_the_reason(stand):
    s = stand({"/api/v1/query": (200, {"status": "success",
                                       "data": {"resultType": "matrix", "result": []}})})
    probe = PrometheusConnector(base=s.url).probe()
    assert not probe.ok
    assert "[5m]" in probe.detail, "did not say what to change"


def test_prometheus_explains_a_bad_query(stand):
    s = stand({"/api/v1/query": (400, {"status": "error",
                                       "error": "parse error: unexpected )"})})
    probe = PrometheusConnector(base=s.url, query="node_load1)").probe()
    assert not probe.ok
    assert "parse error" in probe.detail


# ------------------------------------------------------------------- glances

GLANCES_ALL = {
    "system": {"hostname": "nas"},
    "cpu": {"total": 12.5, "user": 8.0, "system": 3.0, "idle": 87.5},
    "mem": {"percent": 41.0, "used": 3 * 1024**3, "total": 8 * 1024**3},
    "load": {"min1": 0.4, "min5": 0.3, "min15": 0.2},
    "sensors": [{"label": "Package id 0", "value": 51, "unit": "C"},
                {"label": "Chassis fan", "value": 980, "unit": "R"}],
    "fs": [{"mnt_point": "/", "percent": 63.0, "used": 120 * 1024**3,
            "free": 70 * 1024**3, "size": 190 * 1024**3}],
    "network": [{"interface_name": "eth0", "bytes_recv_rate_per_sec": 2_500_000,
                 "bytes_sent_rate_per_sec": 300_000}],
}


def test_glances_reads_another_machine(stand):
    s = stand({"/api/4/all": (200, GLANCES_ALL)})
    probe = GlancesConnector(base=s.url).probe()
    assert probe.ok, probe.detail
    assert all(x.where == "nas" for x in probe.sensors), "readings lost their host"


def test_glances_tries_the_newest_api_first(stand):
    """A v5 server and a v4 server answer different paths. Pinning one breaks
    on upgrade, which is not something a panel should do by itself."""
    s = stand({"/api/5/all": (200, GLANCES_ALL)})
    assert GlancesConnector(base=s.url).probe().ok
    assert s.seen[0][0] == "/api/5/all"


def test_glances_falls_back_to_an_older_api(stand):
    s = stand({"/api/3/all": (200, GLANCES_ALL)})
    probe = GlancesConnector(base=s.url).probe()
    assert probe.ok, probe.detail
    assert "Glances 3" in probe.detail


def test_bytes_are_turned_into_the_units_a_panel_shows(stand):
    s = stand({"/api/4/all": (200, GLANCES_ALL)})
    by_id = {x.id: x for x in GlancesConnector(base=s.url).probe().sensors}
    # Glances reports bytes. Memory is shown in MB and disks in GB, which is
    # how a panel labels them; 8 GiB is 8192 MB, not 8.
    assert by_id["/glances/mem/total"].value == 8192.0
    assert by_id["/glances/mem/total"].unit == " MB"
    assert by_id["/glances/fs//size"].value == 190.0
    assert by_id["/glances/fs//size"].unit == " GB"
    assert by_id["/glances/net/eth0/down"].value == 2.5


def test_an_unreachable_glances_does_not_wait_three_times(stand):
    """Three versions, but a refused connection is refused for all of them."""
    import time

    t0 = time.perf_counter()
    probe = GlancesConnector(base="http://127.0.0.1:1", timeout=2.0).probe()
    assert not probe.ok
    assert time.perf_counter() - t0 < 3.0, "sat out a timeout per version"


# ---------------------------------------------------------------- open-meteo

OPEN_METEO = pytest.mark.skipif(
    __import__("os").environ.get("NO_NETWORK") == "1",
    reason="needs the internet; set NO_NETWORK=1 to skip")


@pytest.fixture(scope="module")
def london():
    """A real call to Open-Meteo, for a place that is not the user's own.

    Reached for real because a weather connector that has only ever been shown
    a saved response proves nothing about the service it depends on. London
    rather than here, because there is no reason for a test to tell a third
    party where this machine is.
    """
    from app.backend.sensors.connectors.openmeteo import OpenMeteoConnector

    probe = OpenMeteoConnector(base="51.5072, -0.1276").probe()
    if not probe.ok:
        pytest.skip(f"Open-Meteo unreachable: {probe.detail}")
    return probe


@OPEN_METEO
def test_open_meteo_answers_without_an_account(london):
    """The reason this service was chosen over the ones wanting a key."""
    assert london.ok
    assert len(london.sensors) >= 6


@OPEN_METEO
@OPEN_METEO
@OPEN_METEO
def test_conditions_come_back_as_words(london):
    """weather_code is a number. A panel showing "61" instead of "light rain"
    is the whole reason Sensor carries text."""
    conditions = next(s for s in london.sensors if s.id == "/weather/conditions")
    assert conditions.text
    assert not conditions.text.isdigit()


@OPEN_METEO
def test_the_readings_are_plausible(london):
    by_id = {s.id: s for s in london.sensors}
    assert -60 < by_id["/weather/temperature_2m"].value < 60
    assert 0 <= by_id["/weather/relative_humidity_2m"].value <= 100
    assert by_id["/weather/temperature_2m"].unit == " C"


@pytest.mark.parametrize("given, wanted", [
    ("51.5, -0.13", (51.5, -0.13)),
    ("51.5,-0.13", (51.5, -0.13)),
    ("51.5 -0.13", (51.5, -0.13)),
    ("51.5/-0.13", (51.5, -0.13)),
    ("  51.5 , -0.13  ", (51.5, -0.13)),
])
def test_coordinates_are_accepted_however_they_were_pasted(given, wanted):
    from app.backend.sensors.connectors.openmeteo import OpenMeteoConnector

    assert OpenMeteoConnector(base=given)._coords() == wanted


@pytest.mark.parametrize("bad", ["", "nonsense", "51.5", "200, 0", "0, 999", "a, b"])
def test_coordinates_that_cannot_be_right_are_refused(bad):
    """Out of range reaches the service and comes back as an error from a
    stranger, which is a worse way to learn you typed it wrong."""
    from app.backend.sensors.connectors.openmeteo import OpenMeteoConnector

    c = OpenMeteoConnector(base=bad)
    assert c._coords() is None
    probe = c.probe()
    assert not probe.ok
    assert "latitude" in probe.detail.lower()


# ---------------------------------------------------------------------- mqtt

def test_a_bare_number_payload_is_one_reading():
    from app.backend.sensors.connectors.mqtt import _readings

    assert list(_readings("home/tank/level", "72.4")) == [
        ("home/tank/level", 72.4, "", "")]


def test_a_json_payload_becomes_one_reading_per_field():
    """ESPHome and Tasmota publish an object per device, so without this a
    panel could bind to the device but not to the quantity."""
    from app.backend.sensors.connectors.mqtt import _readings

    out = dict((t, v) for t, v, _, _ in _readings(
        "tele/plug/SENSOR", '{"ENERGY":{"Power":41,"Voltage":239}}'))
    assert out == {"tele/plug/SENSOR/ENERGY/Power": 41.0,
                   "tele/plug/SENSOR/ENERGY/Voltage": 239.0}


def test_a_word_payload_is_kept_as_a_word():
    """"ON", "closed", a mode name: not numbers, but a panel may show them."""
    from app.backend.sensors.connectors.mqtt import _readings

    topic, value, _, text = next(iter(_readings("switch/state", "ON")))
    assert text == "ON"
    assert value == 0.0


def test_a_boolean_is_not_read_as_a_number():
    """In Python True is 1. A door reading 1 looks like a measurement."""
    from app.backend.sensors.connectors.mqtt import _readings

    out = list(_readings("door", '{"open": true, "battery": 94}'))
    assert [t for t, *_ in out] == ["door/battery"]


@pytest.mark.parametrize("topic, kind", [
    ("home/garden/water_level", "Level"),
    ("weather/outside/temperature", "Temperature"),
    ("sensors/rain_gauge/rain", "Rain"),
    ("plug/power", "Power"),
    ("something/else", "Reading"),
])
def test_the_topic_is_the_only_hint_mqtt_gives(topic, kind):
    """MQTT carries a topic and some bytes. There is no unit and no type, so
    the words people put in topics are all there is to go on."""
    from app.backend.sensors.connectors.mqtt import _kind_of

    assert _kind_of(topic) == kind


@pytest.mark.parametrize("given, wanted", [
    ("localhost:1883", ("localhost", 1883)),
    ("mqtt://broker.lan:8883", ("broker.lan", 8883)),
    ("broker.lan", ("broker.lan", 1883)),
    ("tcp://broker.lan:1883/", ("broker.lan", 1883)),
])
def test_a_broker_address_is_read_however_it_was_written(given, wanted):
    from app.backend.sensors.connectors.mqtt import MqttConnector

    assert MqttConnector(base=given)._address() == wanted


# ------------------------------------------------------------ exchange rates

FRANKFURTER = {"amount": 1.0, "base": "GBP", "date": "2026-12-30",
               "rates": {"EUR": 1.1984, "JPY": 206.39, "USD": 1.2699}}


def test_exchange_rates_are_read(stand):
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    probe = ExchangeConnector(base="GBP: USD, EUR, JPY",
                              endpoint=s.url).probe()
    assert probe.ok, probe.detail
    by_id = {x.id: x for x in probe.sensors}
    assert by_id["/fx/USD"].value == 1.2699
    assert by_id["/fx/base"].text == "GBP"
    assert by_id["/fx/date"].text == "2026-12-30"


def test_a_rate_says_what_it_means(stand):
    """"1.2699" alone is ambiguous: it could be either direction."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    usd = next(x for x in ExchangeConnector(base="GBP: USD", endpoint=s.url)
               .probe().sensors if x.id == "/fx/USD")
    assert usd.text == "1 GBP = 1.2699 USD"


def test_the_detail_says_the_rates_are_a_day_old(stand):
    """Someone looking at a Sunday panel needs to know why it has not moved."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    detail = ExchangeConnector(base="GBP: USD", endpoint=s.url).probe().detail
    assert "once a day" in detail
    assert "2026-12-30" in detail


def test_rates_are_not_re_fetched_every_few_seconds(stand):
    """A reference rate changes once a day. Asking a free public service for it
    every refresh would be thousands of requests to be told the same number."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    c = ExchangeConnector(base="GBP: USD, EUR, JPY", endpoint=s.url)
    for _ in range(5):
        assert c.probe().ok
    assert len(s.seen) == 1, f"asked the service {len(s.seen)} times"


def test_a_changed_currency_list_is_not_served_from_the_cache(stand):
    """Caching must not mean a currency you just added never appears."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    c = ExchangeConnector(base="GBP: USD", endpoint=s.url)
    c.probe()
    c.base = "GBP: USD, EUR, JPY, PHP"
    c.probe()
    assert len(s.seen) == 2


def test_the_mapping_is_named_rather_than_guessed(stand):
    """USD is the dollar and nothing else, so scoring words would only be a
    slower way to the same answer."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    c = ExchangeConnector(base="GBP: USD, EUR, PHP")
    assert c.suggested() == {"fx.usd": "/fx/USD", "fx.eur": "/fx/EUR",
                             "fx.php": "/fx/PHP", "fx.base": "/fx/base",
                             "fx.date": "/fx/date"}


@pytest.mark.parametrize("given, wanted", [
    ("GBP: USD, EUR, JPY", ("GBP", ("USD", "EUR", "JPY"))),
    ("gbp,usd,php", ("GBP", ("USD", "PHP"))),
    ("GBP USD EUR", ("GBP", ("USD", "EUR"))),
    ("  gbp : usd ", ("GBP", ("USD",))),
])
def test_currencies_are_read_however_they_were_typed(given, wanted):
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    assert ExchangeConnector(base=given)._parse() == wanted


def test_a_base_currency_is_not_listed_against_itself():
    """1 GBP = 1 GBP is a row that tells nobody anything, and typing a bare
    currency code used to produce one."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    base, symbols = ExchangeConnector(base="GBP")._parse()
    assert base == "GBP"
    assert "GBP" not in symbols


@pytest.mark.parametrize("bad", ["", "   ", "nonsense", "GB: USD", "12: USD"])
def test_something_that_is_not_a_currency_code_is_refused(bad):
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    c = ExchangeConnector(base=bad)
    assert c._parse() is None
    probe = c.probe()
    assert not probe.ok
    assert "currency" in probe.detail.lower()


def test_an_unknown_currency_is_explained(stand):
    s = stand({"/latest": (400, {"message": "not a valid currency"})})
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    probe = ExchangeConnector(base="XXX: USD", endpoint=s.url).probe()
    assert not probe.ok
    assert "XXX" in probe.detail


@OPEN_METEO
def test_the_real_rates_service_answers_without_an_account():
    """Reached for real, like the weather: a rates connector that has only ever
    seen a saved response proves nothing about the service it depends on."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    probe = ExchangeConnector(base="GBP: USD, EUR, JPY").probe()
    if not probe.ok:
        pytest.skip(f"rates service unreachable: {probe.detail}")
    by_id = {x.id: x for x in probe.sensors}
    # Wide bounds on purpose: this asserts the number is a plausible exchange
    # rate, not what the rate happens to be today.
    assert 0.5 < by_id["/fx/USD"].value < 3.0
    assert by_id["/fx/base"].text == "GBP"
    assert by_id["/fx/date"].text.count("-") == 2


# ---------------------------------------------------------------- open-meteo

OPEN_METEO = pytest.mark.skipif(
    __import__("os").environ.get("NO_NETWORK") == "1",
    reason="needs the internet; set NO_NETWORK=1 to skip")


@pytest.fixture(scope="module")
def london():
    """A real call to Open-Meteo, for a place that is not the user's own.

    Reached for real because a weather connector that has only ever been shown
    a saved response proves nothing about the service it depends on. London
    rather than here, because there is no reason for a test to tell a third
    party where this machine is.
    """
    from app.backend.sensors.connectors.openmeteo import OpenMeteoConnector

    probe = OpenMeteoConnector(base="51.5072, -0.1276").probe()
    if not probe.ok:
        pytest.skip(f"Open-Meteo unreachable: {probe.detail}")
    return probe


@OPEN_METEO
def test_open_meteo_answers_without_an_account(london):
    """The reason this service was chosen over the ones wanting a key."""
    assert london.ok
    assert len(london.sensors) >= 6


@OPEN_METEO
@OPEN_METEO
@OPEN_METEO
def test_conditions_come_back_as_words(london):
    """weather_code is a number. A panel showing "61" instead of "light rain"
    is the whole reason Sensor carries text."""
    conditions = next(s for s in london.sensors if s.id == "/weather/conditions")
    assert conditions.text
    assert not conditions.text.isdigit()


@OPEN_METEO
def test_the_readings_are_plausible(london):
    by_id = {s.id: s for s in london.sensors}
    assert -60 < by_id["/weather/temperature_2m"].value < 60
    assert 0 <= by_id["/weather/relative_humidity_2m"].value <= 100
    assert by_id["/weather/temperature_2m"].unit == " C"


@pytest.mark.parametrize("given, wanted", [
    ("51.5, -0.13", (51.5, -0.13)),
    ("51.5,-0.13", (51.5, -0.13)),
    ("51.5 -0.13", (51.5, -0.13)),
    ("51.5/-0.13", (51.5, -0.13)),
    ("  51.5 , -0.13  ", (51.5, -0.13)),
])
def test_coordinates_are_accepted_however_they_were_pasted(given, wanted):
    from app.backend.sensors.connectors.openmeteo import OpenMeteoConnector

    assert OpenMeteoConnector(base=given)._coords() == wanted


@pytest.mark.parametrize("bad", ["", "nonsense", "51.5", "200, 0", "0, 999", "a, b"])
def test_coordinates_that_cannot_be_right_are_refused(bad):
    """Out of range reaches the service and comes back as an error from a
    stranger, which is a worse way to learn you typed it wrong."""
    from app.backend.sensors.connectors.openmeteo import OpenMeteoConnector

    c = OpenMeteoConnector(base=bad)
    assert c._coords() is None
    probe = c.probe()
    assert not probe.ok
    assert "latitude" in probe.detail.lower()


# ---------------------------------------------------------------------- mqtt

def test_a_bare_number_payload_is_one_reading():
    from app.backend.sensors.connectors.mqtt import _readings

    assert list(_readings("home/tank/level", "72.4")) == [
        ("home/tank/level", 72.4, "", "")]


def test_a_json_payload_becomes_one_reading_per_field():
    """ESPHome and Tasmota publish an object per device, so without this a
    panel could bind to the device but not to the quantity."""
    from app.backend.sensors.connectors.mqtt import _readings

    out = dict((t, v) for t, v, _, _ in _readings(
        "tele/plug/SENSOR", '{"ENERGY":{"Power":41,"Voltage":239}}'))
    assert out == {"tele/plug/SENSOR/ENERGY/Power": 41.0,
                   "tele/plug/SENSOR/ENERGY/Voltage": 239.0}


def test_a_word_payload_is_kept_as_a_word():
    """"ON", "closed", a mode name: not numbers, but a panel may show them."""
    from app.backend.sensors.connectors.mqtt import _readings

    topic, value, _, text = next(iter(_readings("switch/state", "ON")))
    assert text == "ON"
    assert value == 0.0


def test_a_boolean_is_not_read_as_a_number():
    """In Python True is 1. A door reading 1 looks like a measurement."""
    from app.backend.sensors.connectors.mqtt import _readings

    out = list(_readings("door", '{"open": true, "battery": 94}'))
    assert [t for t, *_ in out] == ["door/battery"]


@pytest.mark.parametrize("topic, kind", [
    ("home/garden/water_level", "Level"),
    ("weather/outside/temperature", "Temperature"),
    ("sensors/rain_gauge/rain", "Rain"),
    ("plug/power", "Power"),
    ("something/else", "Reading"),
])
def test_the_topic_is_the_only_hint_mqtt_gives(topic, kind):
    """MQTT carries a topic and some bytes. There is no unit and no type, so
    the words people put in topics are all there is to go on."""
    from app.backend.sensors.connectors.mqtt import _kind_of

    assert _kind_of(topic) == kind


@pytest.mark.parametrize("given, wanted", [
    ("localhost:1883", ("localhost", 1883)),
    ("mqtt://broker.lan:8883", ("broker.lan", 8883)),
    ("broker.lan", ("broker.lan", 1883)),
    ("tcp://broker.lan:1883/", ("broker.lan", 1883)),
])
def test_a_broker_address_is_read_however_it_was_written(given, wanted):
    from app.backend.sensors.connectors.mqtt import MqttConnector

    assert MqttConnector(base=given)._address() == wanted


# ------------------------------------------------------------ exchange rates

FRANKFURTER = {"amount": 1.0, "base": "GBP", "date": "2026-12-30",
               "rates": {"EUR": 1.1984, "JPY": 206.39, "USD": 1.2699}}


def test_exchange_rates_are_read(stand):
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    probe = ExchangeConnector(base="GBP: USD, EUR, JPY",
                              endpoint=s.url).probe()
    assert probe.ok, probe.detail
    by_id = {x.id: x for x in probe.sensors}
    assert by_id["/fx/USD"].value == 1.2699
    assert by_id["/fx/base"].text == "GBP"
    assert by_id["/fx/date"].text == "2026-12-30"


def test_a_rate_says_what_it_means(stand):
    """"1.2699" alone is ambiguous: it could be either direction."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    usd = next(x for x in ExchangeConnector(base="GBP: USD", endpoint=s.url)
               .probe().sensors if x.id == "/fx/USD")
    assert usd.text == "1 GBP = 1.2699 USD"


def test_the_detail_says_the_rates_are_a_day_old(stand):
    """Someone looking at a Sunday panel needs to know why it has not moved."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    detail = ExchangeConnector(base="GBP: USD", endpoint=s.url).probe().detail
    assert "once a day" in detail
    assert "2026-12-30" in detail


def test_rates_are_not_re_fetched_every_few_seconds(stand):
    """A reference rate changes once a day. Asking a free public service for it
    every refresh would be thousands of requests to be told the same number."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    c = ExchangeConnector(base="GBP: USD, EUR, JPY", endpoint=s.url)
    for _ in range(5):
        assert c.probe().ok
    assert len(s.seen) == 1, f"asked the service {len(s.seen)} times"


def test_a_changed_currency_list_is_not_served_from_the_cache(stand):
    """Caching must not mean a currency you just added never appears."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    s = stand({"/latest": (200, FRANKFURTER)})
    c = ExchangeConnector(base="GBP: USD", endpoint=s.url)
    c.probe()
    c.base = "GBP: USD, EUR, JPY, PHP"
    c.probe()
    assert len(s.seen) == 2


def test_the_mapping_is_named_rather_than_guessed(stand):
    """USD is the dollar and nothing else, so scoring words would only be a
    slower way to the same answer."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    c = ExchangeConnector(base="GBP: USD, EUR, PHP")
    assert c.suggested() == {"fx.usd": "/fx/USD", "fx.eur": "/fx/EUR",
                             "fx.php": "/fx/PHP", "fx.base": "/fx/base",
                             "fx.date": "/fx/date"}


@pytest.mark.parametrize("given, wanted", [
    ("GBP: USD, EUR, JPY", ("GBP", ("USD", "EUR", "JPY"))),
    ("gbp,usd,php", ("GBP", ("USD", "PHP"))),
    ("GBP USD EUR", ("GBP", ("USD", "EUR"))),
    ("  gbp : usd ", ("GBP", ("USD",))),
])
def test_currencies_are_read_however_they_were_typed(given, wanted):
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    assert ExchangeConnector(base=given)._parse() == wanted


def test_a_base_currency_is_not_listed_against_itself():
    """1 GBP = 1 GBP is a row that tells nobody anything, and typing a bare
    currency code used to produce one."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    base, symbols = ExchangeConnector(base="GBP")._parse()
    assert base == "GBP"
    assert "GBP" not in symbols


@pytest.mark.parametrize("bad", ["", "   ", "nonsense", "GB: USD", "12: USD"])
def test_something_that_is_not_a_currency_code_is_refused(bad):
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    c = ExchangeConnector(base=bad)
    assert c._parse() is None
    probe = c.probe()
    assert not probe.ok
    assert "currency" in probe.detail.lower()


def test_an_unknown_currency_is_explained(stand):
    s = stand({"/latest": (400, {"message": "not a valid currency"})})
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    probe = ExchangeConnector(base="XXX: USD", endpoint=s.url).probe()
    assert not probe.ok
    assert "XXX" in probe.detail


@OPEN_METEO
def test_the_real_rates_service_answers_without_an_account():
    """Reached for real, like the weather: a rates connector that has only ever
    seen a saved response proves nothing about the service it depends on."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    probe = ExchangeConnector(base="GBP: USD, EUR, JPY").probe()
    if not probe.ok:
        pytest.skip(f"rates service unreachable: {probe.detail}")
    by_id = {x.id: x for x in probe.sensors}
    # Wide bounds on purpose: this asserts the number is a plausible exchange
    # rate, not what the rate happens to be today.
    assert 0.5 < by_id["/fx/USD"].value < 3.0
    assert by_id["/fx/base"].text == "GBP"
    assert by_id["/fx/date"].text.count("-") == 2




# ------------------------------------------ rates: the list to tick is uniform

def test_every_published_currency_can_be_the_base():
    """The base is chosen from a list before anything is fetched. That list was
    the twelve a fixed grid once showed, which left eighteen of the service's
    currencies impossible to use as a base."""
    from app.backend.sensors.connectors.exchange import FX_NAMES, ExchangeConnector

    assert len(FX_NAMES) >= 30
    for code in FX_NAMES:
        parsed = ExchangeConnector(base=code)._parse()
        assert parsed is not None, f"{code} was refused as a base"
        assert parsed[0] == code


def test_a_bare_base_asks_for_every_rate():
    """The readings to keep are ticked on the settings page like any other
    source's, so the source has to offer all of them first. A bare base used to
    fall back to a short curated list."""
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    base, symbols = ExchangeConnector(base="GBP")._parse()
    assert base == "GBP"
    assert symbols == (), "a bare base was narrowed to a curated list"


def test_a_bare_base_returns_every_rate_live():
    from app.backend.sensors.connectors.exchange import ExchangeConnector

    probe = ExchangeConnector(base="GBP").probe()
    if not probe.ok:
        pytest.skip(f"rates service unreachable: {probe.detail}")
    rates = [s for s in probe.sensors if len(s.id) == len("/fx/USD")]
    assert len(rates) >= 25, f"only {len(rates)} rates came back"
    assert not any(s.id == "/fx/GBP" for s in rates), "the base was listed against itself"
