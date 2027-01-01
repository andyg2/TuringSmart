"""Earthquakes, from the US Geological Survey's public feeds.

The USGS publishes every earthquake it knows of, worldwide, as a GeoJSON file
refreshed every minute, free and with no account or key. The "all_day" feed is
the last 24 hours, which is what a panel wants: the latest quake, the largest,
and how many.

With a place and a radius the list is narrowed here, after downloading, so the
coordinates never leave this machine: the same file is fetched whoever asks.
An empty area is good news rather than a fault, so it is reported as a working
source with a count of zero.
"""
from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone, tzinfo
from typing import Callable

from .base import Probe, Sensor, open_url
from .openmeteo import OpenMeteoConnector

ENDPOINT = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson"
TIMEOUT = 10.0
RADIUS_KM = 500.0
EARTH_KM = 6371.0


def parse_area(raw: str) -> tuple[float, float, float] | None | str:
    """ "lat, lon, radius_km" as numbers; None for worldwide; a str if unusable.

    The radius is split off here and the coordinates handed to the weather
    connector's own parser, so both accept exactly the same shapes of pasted
    coordinates.
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    parts = [p for p in re.split(r"[\s,/]+", raw) if p]
    radius = RADIUS_KM
    if len(parts) == 3:
        try:
            radius = float(parts[2].lower().removesuffix("km"))
        except ValueError:
            return "bad"
        parts = parts[:2]
    if len(parts) != 2 or radius <= 0:
        return "bad"
    coords = OpenMeteoConnector(base=f"{parts[0]}, {parts[1]}")._coords()
    if coords is None:
        return "bad"
    return coords[0], coords[1], radius


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance, which is plenty for "how far away was it"."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(a)))


@dataclass
class QuakeConnector:
    """Recent earthquakes, worldwide or near one place."""

    # "lat, lon, radius_km", or blank for the whole world.
    base: str = ""
    endpoint: str = ENDPOINT
    timeout: float = TIMEOUT
    now: Callable[[], datetime] | None = None
    # The zone the time of a quake is shown in. None means this machine's.
    tz: tzinfo | None = None

    def probe(self) -> Probe:
        area = parse_area(self.base)
        if isinstance(area, str):
            return Probe(detail="Give a latitude, longitude and radius in km, for "
                                "example 51.5, -0.13, 500, or leave it blank for "
                                "the whole world.")
        req = urllib.request.Request(self.endpoint, headers={
            "User-Agent": "TuringSmart", "Accept": "application/geo+json, application/json"})
        try:
            with open_url(req, timeout=self.timeout) as r:
                doc = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            return Probe(detail=f"The earthquake feed answered {e.code}. Try again "
                                f"in a few minutes.")
        except json.JSONDecodeError:
            return Probe(detail="The earthquake feed answered with something that "
                                "is not a list of earthquakes.")
        except Exception as e:
            reason = getattr(e, "reason", None) or e
            return Probe(detail=f"Could not reach the earthquake feed: {reason}. "
                                f"Check this machine is online.")
        features = doc.get("features") if isinstance(doc, dict) else None
        if not isinstance(features, list):
            return Probe(detail="The earthquake feed answered with something that "
                                "is not a list of earthquakes.")

        now = self.now() if self.now else datetime.now(timezone.utc)
        quakes = []
        for f in features:
            try:
                props = f.get("properties") or {}
                lon, lat = f["geometry"]["coordinates"][:2]
                mag, when = props.get("mag"), props.get("time")
                if mag is None or when is None:
                    # An event still being located has no magnitude yet, and
                    # a blank is not a magnitude of zero.
                    continue
                quake = {"mag": float(mag), "at": float(when) / 1000.0,
                         "place": str(props.get("place") or ""),
                         "km": None}
                if area is not None:
                    quake["km"] = haversine_km(area[0], area[1], float(lat), float(lon))
                    if quake["km"] > area[2]:
                        continue
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if now.timestamp() - quake["at"] <= 86400:
                quakes.append(quake)

        latest = max(quakes, key=lambda q: q["at"], default=None)
        largest = max(quakes, key=lambda q: q["mag"], default=None)

        def sensor(key: str, name: str, value: float = 0.0, text: str | None = None,
                   unit: str = "") -> Sensor:
            return Sensor(id=f"/quakes/{key}", name=name, kind="Earthquake",
                          value=value, unit=unit, where="usgs", text=text)

        def local(at: float) -> datetime:
            moment = datetime.fromtimestamp(at, timezone.utc)
            return moment.astimezone(self.tz) if self.tz else moment.astimezone()

        sensors = [
            sensor("latest_magnitude", "Latest magnitude",
                   latest["mag"] if latest else 0.0,
                   f"M{latest['mag']:.1f}" if latest else ""),
            sensor("latest_place", "Latest place", float(latest is not None),
                   latest["place"] if latest else ""),
            sensor("latest_time", "Latest time", latest["at"] if latest else 0.0,
                   f"{local(latest['at']):%H:%M}" if latest else ""),
            sensor("latest_age_minutes", "Minutes since the latest",
                   float(max(0, int((now.timestamp() - latest["at"]) // 60)))
                   if latest else 0.0, unit=" min"),
        ]
        if area is not None:
            sensors.append(sensor("latest_distance_km", "Distance to the latest",
                                  round(latest["km"], 1) if latest else 0.0,
                                  unit=" km"))
        sensors += [
            sensor("count_24h", "Earthquakes in 24 hours", float(len(quakes))),
            sensor("largest_24h", "Largest in 24 hours",
                   largest["mag"] if largest else 0.0,
                   f"M{largest['mag']:.1f}" if largest else ""),
            sensor("largest_place", "Largest place", float(largest is not None),
                   largest["place"] if largest else ""),
        ]

        where = ("worldwide" if area is None
                 else f"within {area[2]:g} km of {area[0]:.2f}, {area[1]:.2f}")
        if not quakes:
            detail = (f"No earthquakes {where} in the last 24 hours. That is good "
                      f"news, not a fault: the feed was read.")
        else:
            detail = (f"{len(quakes)} earthquakes {where} in the last 24 hours, "
                      f"the largest M{largest['mag']:.1f}.")
        return Probe(ok=True, sensors=sensors, detail=detail)
