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

from app.backend.sensors.connectors.crypto import CryptoConnector, parse_coins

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
