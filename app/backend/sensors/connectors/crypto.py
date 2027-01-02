"""Cryptocurrency prices, from Coinbase's public market data.

Coinbase Exchange publishes 24 hour statistics for every product it trades with
no account and no key: opening price, last price, high, low and volume. One
request per coin, so the coins are fetched side by side rather than one after
another, or a list of ten would take ten round trips to draw.

Unlike the exchange rates source these are live trading prices, moving by the
second. The cache is still worth having: a panel refreshing every few seconds
would otherwise ask once per coin per refresh, and a public service rations
that.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .base import Probe, Sensor, open_url

ENDPOINT = "https://api.exchange.coinbase.com"
TIMEOUT = 8.0
DEFAULT_QUOTE = "USD"
# Enough for a panel's worth of coins. Each is a request, so a pasted list of
# a hundred would be a hundred requests every refresh.
MAX_COINS = 12

_CODE = re.compile(r"^[A-Z0-9]{2,10}$")
_QUOTE = re.compile(r"^[A-Z]{3,5}$")


class _Unusable(Exception):
    """The list of coins cannot be read; the message says why."""


def parse_coins(raw: str) -> tuple[list[str], str]:
    """ "BTC, ETH in EUR" into coin codes and the currency to price them in.

    Also accepts "BTC ETH" (in US dollars) and Coinbase's own "btc-usd" form,
    since that is what a Coinbase page shows. One currency per source: a panel
    reading /crypto/BTC has to know what it is priced in, and a second currency
    is a second source.
    """
    text = (raw or "").strip().upper()
    if not text:
        raise _Unusable("empty")
    parts = re.split(r"\s+IN\s+", text, maxsplit=1)
    head = parts[0]
    quote = parts[1].strip() if len(parts) > 1 else ""
    coins: list[str] = []
    pair_quotes: set[str] = set()
    for token in filter(None, re.split(r"[\s,;/]+", head)):
        coin, _, pq = token.partition("-")
        if pq:
            pair_quotes.add(pq)
        if _CODE.match(coin) and coin not in coins:
            coins.append(coin)
    if quote and pair_quotes - {quote}:
        raise _Unusable("two currencies")
    if not quote:
        if len(pair_quotes) > 1:
            raise _Unusable("two currencies")
        quote = next(iter(pair_quotes), DEFAULT_QUOTE)
    if not _QUOTE.match(quote):
        raise _Unusable("quote")
    coins = [c for c in coins if c != quote]
    if not coins:
        raise _Unusable("empty")
    return coins[:MAX_COINS], quote


@dataclass
class CryptoConnector:
    """Last price and 24 hour range for a few coins, in one currency."""

    base: str = f"BTC, ETH in {DEFAULT_QUOTE}"
    endpoint: str = ENDPOINT
    timeout: float = TIMEOUT

    def _stats(self, coin: str, quote: str) -> dict | str:
        """One coin's statistics, or a short reason it has none."""
        product = urllib.parse.quote(f"{coin}-{quote}")
        url = f"{self.endpoint.rstrip('/')}/products/{product}/stats"
        # Coinbase refuses a request with no User-Agent at all.
        req = urllib.request.Request(url, headers={
            "User-Agent": "TuringSmart", "Accept": "application/json"})
        try:
            with open_url(req, timeout=self.timeout) as r:
                doc = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return "not traded"
            if e.code == 429:
                return "rate limited"
            return f"answered {e.code}"
        except Exception as e:
            return f"unreachable ({getattr(e, 'reason', None) or e})"
        if not isinstance(doc, dict):
            return "no prices"
        try:
            last = float(doc["last"])
        except (KeyError, TypeError, ValueError):
            return "no prices"
        out = {"last": last}
        for key in ("open", "high", "low", "volume", "volume_30day"):
            try:
                out[key] = float(doc[key])
            except (KeyError, TypeError, ValueError):
                pass
        return out

    def probe(self) -> Probe:
        try:
            coins, quote = parse_coins(self.base)
        except _Unusable as e:
            if str(e) == "two currencies":
                return Probe(detail="Use one currency to price them all in, for "
                                    "example BTC, ETH in EUR. Add a second source "
                                    "for a second currency.")
            return Probe(detail="Give the coins to show and what to price them "
                                "in, for example: BTC, ETH, SOL in USD")

        with ThreadPoolExecutor(max_workers=min(6, len(coins))) as pool:
            results = list(pool.map(lambda c: self._stats(c, quote), coins))

        sensors: list[Sensor] = []
        failed: list[str] = []
        reasons: set[str] = set()
        for coin, stats in zip(coins, results):
            if isinstance(stats, str):
                failed.append(coin)
                reasons.add(stats)
                continue
            where = f"{coin}-{quote}"
            last = stats["last"]
            sensors.append(Sensor(id=f"/crypto/{coin}", name=f"{coin} in {quote}",
                                  kind="Price", value=last, unit=f" {quote}",
                                  where=where))
            opened = stats.get("open")
            if opened:
                sensors.append(Sensor(id=f"/crypto/{coin}_change",
                                      name=f"{coin} change in 24 hours",
                                      kind="Change", value=(last - opened) / opened * 100,
                                      unit="%", where=where))
            if opened:
                sensors.append(Sensor(id=f"/crypto/{coin}_move",
                                      name=f"{coin} move in 24 hours", kind="Change",
                                      value=last - opened, unit=f" {quote}", where=where))
                sensors.append(Sensor(id=f"/crypto/{coin}_open",
                                      name=f"{coin} 24 hours ago", kind="Price",
                                      value=opened, unit=f" {quote}", where=where))
                sensors.append(Sensor(id=f"/crypto/{coin}_direction",
                                      name=f"{coin} direction", kind="Change",
                                      value=1.0 if last > opened else -1.0 if last < opened else 0.0,
                                      where=where,
                                      text="up" if last > opened else "down" if last < opened else "flat"))
            if stats.get("high") and stats.get("low") and stats["high"] > stats["low"]:
                # Where the price sits between the day's low and high, for a bar.
                sensors.append(Sensor(id=f"/crypto/{coin}_range_percent",
                                      name=f"{coin} place in the 24 hour range", kind="Change",
                                      value=round((last - stats["low"]) / (stats["high"] - stats["low"]) * 100, 1),
                                      unit="%", where=where))
            for key, label, unit in (("volume", "traded in 24 hours", f" {coin}"),
                                     ("volume_30day", "traded in 30 days", f" {coin}")):
                if key in stats:
                    sensors.append(Sensor(id=f"/crypto/{coin}_{key}", name=f"{coin} {label}",
                                          kind="Volume", value=stats[key], unit=unit, where=where))
            for key, label in (("high", "24 hour high"), ("low", "24 hour low")):
                if key in stats:
                    sensors.append(Sensor(id=f"/crypto/{coin}_{key}",
                                          name=f"{coin} {label}", kind="Price",
                                          value=stats[key], unit=f" {quote}",
                                          where=where))

        if not sensors:
            if reasons == {"not traded"}:
                return Probe(detail=f"Coinbase does not trade "
                                    f"{', '.join(coins)} against {quote}. Check the "
                                    f"codes, for example BTC, ETH in USD.")
            return Probe(detail=f"Could not read prices from Coinbase: "
                                f"{'; '.join(sorted(reasons))}. Check this machine "
                                f"is online.")
        priced = [c for c in coins if c not in failed]
        detail = f"Coinbase prices in {quote} for {', '.join(priced)}."
        if failed:
            detail += (f" {', '.join(failed)} not available "
                       f"({'; '.join(sorted(reasons))}).")
        return Probe(ok=True, sensors=sensors, detail=detail)
