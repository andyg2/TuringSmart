"""The connectors that read a public service: earthquakes, coin prices, air
quality and the sea.

Each is served by a stand-in first, so the tests say what the code does with a
given answer. Each is then reached for real once, marked so it can be skipped
and skipping rather than failing when the service cannot be reached: a
connector that has only ever seen a saved answer proves nothing about the
service it depends on. London rather than here, for the same reason as the
weather test: there is no reason for a test to tell a third party where this
machine is.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.backend.sensors.connectors.airsea import (
    AirQualityConnector, MarineConnector, aqi_word, compass)
from app.backend.sensors.connectors.crypto import CryptoConnector, parse_coins
from app.backend.sensors.connectors.quakes import QuakeConnector, parse_area

UTC = timezone.utc
NOW = datetime(2027, 1, 6, 10, 0, tzinfo=UTC)
LONDON = "51.5, -0.13"

NETWORK = pytest.mark.skipif(
    os.environ.get("NO_NETWORK") == "1",
    reason="needs the internet; set NO_NETWORK=1 to skip")


class _Stand:
    """A tiny threaded HTTP server that answers JSON from a routing table.

    Threaded because the coin prices are asked for side by side, and a server
    answering one at a time would hide whether that works.
    """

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

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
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


def by_id(probe):
    return {s.id: s for s in probe.sensors}


# ---------------------------------------------------------------- earthquakes

def _quake(mag, place, minutes_ago, lat, lon):
    return {"type": "Feature",
            "properties": {"mag": mag, "place": place,
                           "time": int((NOW - timedelta(minutes=minutes_ago)).timestamp() * 1000)},
            "geometry": {"type": "Point", "coordinates": [lon, lat, 10.0]}}


QUAKES = {"type": "FeatureCollection", "features": [
    _quake(4.6, "10 km N of Dover", 30, 51.2, 1.3),          # about 110 km from London
    _quake(5.9, "Off the coast of Portugal", 300, 38.7, -9.5),
    _quake(None, "Being located", 5, 51.5, -0.1),
    _quake(2.1, "Near Oxford", 25 * 60, 51.75, -1.25),       # over a day old
    _quake(3.0, "North Sea", 120, 56.0, 2.0),                # about 530 km
]}


def quakes(url: str, base: str = "") -> QuakeConnector:
    return QuakeConnector(base=base, endpoint=url + "/feed.geojson",
                          now=lambda: NOW, tz=UTC)


def test_worldwide_quakes_are_counted_and_ranked(stand):
    s = stand({"/feed.geojson": (200, QUAKES)})
    probe = quakes(s.url).probe()
    assert probe.ok, probe.detail
    got = by_id(probe)
    assert got["/quakes/count_24h"].value == 3
    assert got["/quakes/latest_magnitude"].value == 4.6
    assert got["/quakes/latest_magnitude"].text == "M4.6"
    assert got["/quakes/latest_place"].text == "10 km N of Dover"
    assert got["/quakes/latest_time"].text == "09:30"
    assert got["/quakes/latest_age_minutes"].value == 30
    assert got["/quakes/largest_24h"].value == 5.9
    assert got["/quakes/largest_place"].text == "Off the coast of Portugal"
    # Distance means nothing without a place to measure from.
    assert "/quakes/latest_distance_km" not in got


def test_quakes_near_a_place_only(stand):
    s = stand({"/feed.geojson": (200, QUAKES)})
    got = by_id(quakes(s.url, f"{LONDON}, 600").probe())
    assert got["/quakes/count_24h"].value == 2
    assert got["/quakes/largest_place"].text == "10 km N of Dover"
    assert 100 < got["/quakes/latest_distance_km"].value < 130


def test_no_quake_in_range_is_good_news_not_a_fault(stand):
    s = stand({"/feed.geojson": (200, QUAKES)})
    probe = quakes(s.url, f"{LONDON}, 50").probe()
    assert probe.ok
    got = by_id(probe)
    assert got["/quakes/count_24h"].value == 0
    assert got["/quakes/latest_place"].text == ""
    assert "good news" in probe.detail


@pytest.mark.parametrize("given, wanted", [
    ("", None),
    ("51.5, -0.13", (51.5, -0.13, 500.0)),
    ("51.5 -0.13 250", (51.5, -0.13, 250.0)),
    ("51.5/-0.13, 100km", (51.5, -0.13, 100.0)),
])
def test_the_area_accepts_the_usual_shapes(given, wanted):
    assert parse_area(given) == wanted


@pytest.mark.parametrize("bad", ["nonsense", "200, 0", "51.5", "51.5, 0, -3"])
def test_an_unusable_area_asks_plainly(bad):
    probe = QuakeConnector(base=bad, endpoint="http://127.0.0.1:9").probe()
    assert not probe.ok
    assert "latitude" in probe.detail


def test_a_feed_that_is_not_quakes_says_so(stand):
    s = stand({"/feed.geojson": (200, {"hello": "world"})})
    probe = quakes(s.url).probe()
    assert not probe.ok
    assert "not a list of earthquakes" in probe.detail


@NETWORK
def test_the_real_earthquake_feed_answers_without_an_account():
    probe = QuakeConnector().probe()
    if not probe.ok:
        pytest.skip(f"earthquake feed unreachable: {probe.detail}")
    got = by_id(probe)
    # Somewhere in the world there is always a small quake in a day.
    assert got["/quakes/count_24h"].value > 0
    assert got["/quakes/latest_magnitude"].text.startswith("M")


# --------------------------------------------------------------------- coins

def _stats(open_, last, high, low):
    return {"open": str(open_), "last": str(last), "high": str(high),
            "low": str(low), "volume": "123.4"}


COINS = {
    "/products/BTC-USD/stats": (200, _stats(40000, 42000, 43000, 39000)),
    "/products/ETH-USD/stats": (200, _stats(2000, 1900, 2100, 1850)),
    "/products/BTC-EUR/stats": (200, _stats(38000, 38000, 39000, 37000)),
    "/products/NOPE-USD/stats": (404, {"message": "NotFound"}),
}


@pytest.mark.parametrize("given, wanted", [
    ("BTC, ETH in USD", (["BTC", "ETH"], "USD")),
    ("BTC ETH", (["BTC", "ETH"], "USD")),
    ("btc,eth in eur", (["BTC", "ETH"], "EUR")),
    ("btc-usd", (["BTC"], "USD")),
    ("BTC-EUR ETH-EUR", (["BTC", "ETH"], "EUR")),
    ("BTC BTC SOL", (["BTC", "SOL"], "USD")),
])
def test_coin_lists_are_read_in_the_usual_shapes(given, wanted):
    assert parse_coins(given) == wanted


def test_coins_are_capped():
    coins, _ = parse_coins(" ".join(f"C{i:02d}" for i in range(30)))
    assert len(coins) == 12


def test_coin_prices_and_their_change(stand):
    s = stand(COINS)
    probe = CryptoConnector(base="BTC, ETH in USD", endpoint=s.url).probe()
    assert probe.ok, probe.detail
    got = by_id(probe)
    assert got["/crypto/BTC"].value == 42000
    assert got["/crypto/BTC"].unit == " USD"
    assert got["/crypto/BTC_change"].value == pytest.approx(5.0)
    assert got["/crypto/BTC_change"].unit == "%"
    assert got["/crypto/ETH_change"].value == pytest.approx(-5.0)
    assert got["/crypto/ETH_high"].value == 2100
    assert got["/crypto/ETH_low"].value == 1850


def test_coinbase_is_sent_a_user_agent(stand):
    s = stand(COINS)
    CryptoConnector(base="BTC", endpoint=s.url).probe()
    _, headers = s.seen[0]
    assert headers.get("User-Agent") == "TuringSmart"


def test_another_currency_is_asked_for_by_name(stand):
    s = stand(COINS)
    probe = CryptoConnector(base="BTC in EUR", endpoint=s.url).probe()
    assert by_id(probe)["/crypto/BTC"].unit == " EUR"
    assert s.seen[0][0] == "/products/BTC-EUR/stats"


def test_one_unknown_coin_does_not_lose_the_others(stand):
    s = stand(COINS)
    probe = CryptoConnector(base="BTC, NOPE, ETH", endpoint=s.url).probe()
    assert probe.ok
    assert {"/crypto/BTC", "/crypto/ETH"} <= set(by_id(probe))
    assert "NOPE" in probe.detail


def test_only_unknown_coins_is_a_plain_failure(stand):
    s = stand(COINS)
    probe = CryptoConnector(base="NOPE", endpoint=s.url).probe()
    assert not probe.ok
    assert "does not trade NOPE" in probe.detail


def test_two_currencies_in_one_source_is_refused():
    probe = CryptoConnector(base="btc-usd, eth-eur", endpoint="http://127.0.0.1:9").probe()
    assert not probe.ok
    assert "one currency" in probe.detail


def test_coinbase_unreachable_is_a_plain_detail():
    probe = CryptoConnector(base="BTC", endpoint="http://127.0.0.1:9", timeout=1).probe()
    assert not probe.ok
    assert "Could not read prices" in probe.detail


@NETWORK
def test_the_real_coinbase_answers_without_an_account():
    probe = CryptoConnector(base="BTC in USD").probe()
    if not probe.ok:
        pytest.skip(f"Coinbase unreachable: {probe.detail}")
    # Wide bounds on purpose: a plausible price, not today's.
    assert 1000 < by_id(probe)["/crypto/BTC"].value < 10_000_000


# --------------------------------------------------------------- air quality

AIR = {"current": {"time": "2027-01-06T10:00", "european_aqi": 45, "us_aqi": 60,
                   "pm10": 18.2, "pm2_5": 11.0, "carbon_monoxide": 210.0,
                   "nitrogen_dioxide": 30.5, "ozone": 40.0, "uv_index": 1.2,
                   "dust": None}}


def test_air_quality_readings_and_their_word(stand):
    s = stand({"/v1/air-quality": (200, AIR)})
    probe = AirQualityConnector(base=LONDON, endpoint=s.url + "/v1/air-quality").probe()
    assert probe.ok, probe.detail
    got = by_id(probe)
    assert got["/air/pm2_5"].value == 11.0
    assert got["/air/pm2_5"].unit == " ug/m3"
    assert got["/air/uv_index"].unit == ""
    assert got["/air/quality"].text == "moderate"
    assert got["/air/quality"].value == 45
    # A null is nothing to report, not a reading of zero.
    assert "/air/dust" not in got
    path, _ = s.seen[0]
    assert "latitude=51.5000" in path and "european_aqi" in path


@pytest.mark.parametrize("aqi, word", [
    (0, "good"), (20, "good"), (35, "fair"), (60, "moderate"), (61, "poor"),
    (95, "very poor"), (140, "extremely poor"),
])
def test_the_european_bands(aqi, word):
    assert aqi_word(aqi) == word


def test_air_quality_with_no_coordinates_asks_for_them():
    probe = AirQualityConnector(base="").probe()
    assert not probe.ok
    assert "latitude" in probe.detail


def test_air_quality_refused_says_why(stand):
    s = stand({"/v1/air-quality": (400, {"error": True, "reason": "Latitude must be in range"})})
    probe = AirQualityConnector(base=LONDON, endpoint=s.url + "/v1/air-quality").probe()
    assert not probe.ok
    assert "Latitude must be in range" in probe.detail


@NETWORK
def test_the_real_air_quality_service_answers_without_an_account():
    probe = AirQualityConnector(base=LONDON).probe()
    if not probe.ok:
        pytest.skip(f"air quality service unreachable: {probe.detail}")
    got = by_id(probe)
    assert 0 <= got["/air/european_aqi"].value < 500
    assert got["/air/quality"].text


# ----------------------------------------------------------------------- sea

SEA = {"current": {"time": "2027-01-06T10:00", "wave_height": 1.4,
                   "wave_direction": 225, "wave_period": 7.5,
                   "wind_wave_height": 0.6, "swell_wave_height": 1.1,
                   "swell_wave_period": 9.0, "sea_surface_temperature": 9.8,
                   "ocean_current_velocity": 1.6}}
LAND = {"current": {"time": "2027-01-06T10:00", **{k: None for k in SEA["current"]
                                                   if k != "time"}}}


def test_sea_readings_and_the_compass(stand):
    s = stand({"/v1/marine": (200, SEA)})
    probe = MarineConnector(base="50.1, -5.7", endpoint=s.url + "/v1/marine").probe()
    assert probe.ok, probe.detail
    got = by_id(probe)
    assert got["/sea/wave_height"].value == 1.4
    assert got["/sea/wave_height"].unit == " m"
    assert got["/sea/sea_surface_temperature"].unit == " C"
    assert got["/sea/wave_direction_text"].text == "SW"


def test_a_point_on_land_is_not_a_flat_calm(stand):
    s = stand({"/v1/marine": (200, LAND)})
    probe = MarineConnector(base=LONDON, endpoint=s.url + "/v1/marine").probe()
    assert not probe.ok
    assert "No sea data" in probe.detail and "coast or offshore" in probe.detail


@pytest.mark.parametrize("deg, word", [
    (0, "N"), (22, "N"), (23, "NE"), (90, "E"), (180, "S"), (270, "W"),
    (337, "NW"), (338, "N"), (360, "N"), (-45, "NW"),
])
def test_compass_points(deg, word):
    assert compass(deg) == word


def test_the_sea_unreachable_is_a_plain_detail():
    probe = MarineConnector(base=LONDON, endpoint="http://127.0.0.1:9", timeout=1).probe()
    assert not probe.ok
    assert "Could not reach" in probe.detail


@NETWORK
def test_the_real_marine_service_answers_without_an_account():
    """London may be land to the marine model or the Thames estuary's nearest
    sea cell. Either answer is a real one; only no answer at all is a skip."""
    probe = MarineConnector(base=LONDON).probe()
    if not probe.ok and "No sea data" in probe.detail:
        return
    if not probe.ok:
        pytest.skip(f"marine service unreachable: {probe.detail}")
    assert probe.sensors
    # Wave heights, periods, degrees and temperatures all sit in this range.
    assert all(-5 < x.value <= 360 for x in probe.sensors)
