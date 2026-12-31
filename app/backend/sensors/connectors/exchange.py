"""Exchange rates, from the Frankfurter service.

Chosen over the other free rate services because it needs no account and no
key, does not require an attribution line on the panel, and is open source, so
a self-hosted copy answers the same paths if the public one ever stops.

The rates come from central bank reference rates, which are published once a
day on working days. That shapes the whole connector: asking every few seconds
would send thousands of requests a day to a public service to be told the same
number, so an answer is kept and reused for an hour, and a weekend shows
Friday's rates because there are no others to show.

A panel wanting a live trading price needs a market data feed, which is not
this. These are the daily reference rates.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .base import Probe, Sensor, open_url

ENDPOINT = "https://api.frankfurter.dev/v1"
TIMEOUT = 8.0
# Reference rates change once a day, so anything shorter re-asks a public
# service for a number that cannot have moved.
CACHE_FOR = 3600.0
DEFAULT_BASE = "USD"
DEFAULT_SYMBOLS = ("USD", "GBP", "JPY")
# Enough for every currency the service publishes, with room to spare. It was
# 12, chosen when the page offered a fixed grid of twelve to tick; the page now
# ticks whatever came back, so the cap only has to stop a pathological URL.
MAX_SYMBOLS = 64


@dataclass
class ExchangeConnector:
    """Daily reference rates for one base currency against several others."""

    # "GBP: USD, EUR, JPY" - the base first, then what to show it against.
    base: str = f"{DEFAULT_BASE}: {', '.join(DEFAULT_SYMBOLS)}"
    timeout: float = TIMEOUT
    endpoint: str = ENDPOINT
    cache_for: float = CACHE_FOR
    _cache: tuple[float, dict] | None = field(default=None, repr=False)

    def _parse(self) -> tuple[str, tuple[str, ...]] | None:
        """Split "GBP: USD, EUR" into a base and what to compare it against.

        Accepts a bare "GBP" too, because a base currency on its own is a
        reasonable thing to type and the defaults cover the rest.
        """
        raw = (self.base or "").strip().upper()
        if not raw:
            return None
        head, _, tail = raw.partition(":")
        if not tail:
            # "GBP USD EUR" and "GBP,USD,EUR" both read as base-then-symbols.
            parts = [p for p in head.replace(",", " ").split() if p]
            if not parts:
                return None
            head, rest = parts[0], parts[1:]
        else:
            rest = [p for p in tail.replace(",", " ").split() if p]
        head = head.strip()
        if len(head) != 3 or not head.isalpha():
            return None
        symbols = tuple(dict.fromkeys(
            p for p in rest if len(p) == 3 and p.isalpha() and p != head))
        # A bare base means every rate the service publishes against it. The
        # readings to keep are ticked on the settings page like any other
        # source's, so a curated short list here would only hide most of the
        # choices before anyone saw them.
        return head, symbols[:MAX_SYMBOLS]

    def _fetch(self, base: str, symbols: tuple[str, ...]) -> dict:
        if self._cache is not None:
            at, doc = self._cache
            if time.monotonic() - at < self.cache_for and doc.get("base") == base:
                # Asking for everything is not answered from a cached subset.
                if symbols and all(s in doc.get("rates", {}) for s in symbols):
                    return doc
                if not symbols and doc.get("all"):
                    return doc
        fields = {"base": base}
        if symbols:
            fields["symbols"] = ",".join(symbols)
        query = urllib.parse.urlencode(fields)
        url = f"{self.endpoint.rstrip('/')}/latest?{query}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with open_url(req, timeout=self.timeout) as r:
            doc = json.loads(r.read().decode("utf-8", "replace"))
        doc["all"] = not symbols
        self._cache = (time.monotonic(), doc)
        return doc

    def probe(self) -> Probe:
        parsed = self._parse()
        if parsed is None:
            return Probe(detail="Give a base currency and what to show it "
                                "against, for example: GBP: USD, EUR, JPY")
        base, symbols = parsed

        try:
            doc = self._fetch(base, symbols)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:140]
            except Exception:
                pass
            if e.code in (400, 404) and base:
                return Probe(detail=f"{base} was not accepted as a currency. "
                                    f"Use a three-letter code such as GBP. {body}")
            return Probe(detail=f"The rates service answered {e.code}. {body}")
        except Exception as e:
            return Probe(detail=f"Could not reach the rates service: {e}")

        rates = doc.get("rates") or {}
        if not rates:
            return Probe(detail=f"No rates came back for {base}. Check the "
                                f"currency codes are three letters each.")

        when = doc.get("date", "")
        sensors = [
            # A number, with the currency as its unit, and no text. It had the
            # caption "1 GBP = 1.96 AUD" as its text, and a reading with text is
            # formatted as text, so {value:.4g} could not apply and the panel
            # printed the whole caption in a column made for a number.
            Sensor(id=f"/fx/{code}", name=f"1 {base} in {code}", kind="Exchange rate",
                   value=float(value), unit=f" {code}", where=base)
            for code, value in sorted(rates.items())
            if isinstance(value, (int, float))
        ]
        sensors.append(Sensor(id="/fx/base", name="Base currency",
                              kind="Currency", value=0.0, where=base, text=base))
        sensors.append(Sensor(id="/fx/date", name="Rates dated",
                              kind="Currency", value=0.0, where=base, text=when))
        missing = [s for s in symbols if s not in rates]
        note = f" {', '.join(missing)} not available." if missing else ""
        return Probe(ok=True, sensors=sensors,
                     detail=f"Reference rates for {base} on {when}: "
                            f"{len(rates)} currencies.{note} Published once a "
                            f"day, so a weekend shows Friday's rates.")

    def suggested(self) -> dict[str, str]:
        """Which reading fills which path, which for currencies is mechanical.

        A rate has no wording to guess from: USD is the dollar and nothing
        else, so the usual scoring would only be a slower way to get here.
        """
        parsed = self._parse()
        if parsed is None:
            return {}
        _, symbols = parsed
        out = {f"fx.{code.lower()}": f"/fx/{code}" for code in symbols
               if f"fx.{code.lower()}" in FX_PATHS}
        out["fx.base"] = "/fx/base"
        out["fx.date"] = "/fx/date"
        return out


# The currencies a panel can bind to. A fixed list, because a panel's layers
# name their reading when it is saved and a path that appears only once a
# particular connector is configured would leave the picker different on every
# machine. These are the ones the service has always carried.
# Every currency the rates service publishes, as its own /currencies lists
# them. All of them, because any of them can be the base: the list to tick is
# whatever comes back against it, but the base has to be chosen first, from
# here. It was the twelve a fixed grid of checkboxes once showed, which left
# eighteen currencies impossible to use as a base.
FX_NAMES = {
    "AUD": "Australian Dollar", "BRL": "Brazilian Real",
    "CAD": "Canadian Dollar", "CHF": "Swiss Franc",
    "CNY": "Chinese Renminbi Yuan", "CZK": "Czech Koruna",
    "DKK": "Danish Krone", "EUR": "Euro", "GBP": "British Pound",
    "HKD": "Hong Kong Dollar", "HUF": "Hungarian Forint",
    "IDR": "Indonesian Rupiah", "ILS": "Israeli New Shekel",
    "INR": "Indian Rupee", "ISK": "Icelandic Kr\u00f3na", "JPY": "Japanese Yen",
    "KRW": "South Korean Won", "MXN": "Mexican Peso",
    "MYR": "Malaysian Ringgit", "NOK": "Norwegian Krone",
    "NZD": "New Zealand Dollar", "PHP": "Philippine Peso",
    "PLN": "Polish Z\u0142oty", "RON": "Romanian Leu", "SEK": "Swedish Krona",
    "SGD": "Singapore Dollar", "THB": "Thai Baht", "TRY": "Turkish Lira",
    "USD": "United States Dollar", "ZAR": "South African Rand",
}
FX_CODES = tuple(FX_NAMES)
FX_PATHS = tuple(f"fx.{c.lower()}" for c in FX_CODES)
# What the settings page shows as a list to tick. Only these, because a panel
# binds to fx.<code> and a currency with no such path could be ticked and then
# never appear anywhere.
FX_CHOICES = tuple({"code": c, "name": n} for c, n in FX_NAMES.items())
