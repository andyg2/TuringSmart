"""Real weather, from Open-Meteo.

The four weather readings have always been invented by the stub, so a panel
bound to them showed a plausible number that meant nothing. This makes them
real. Open-Meteo needs no account and no key, which is the whole reason it was
chosen: a connector that asks for a signup is one most people will not finish.

What it does need is a latitude and longitude, which it sends to a third party.
That is the point of a weather service and cannot be avoided, but it is the
only connector here that leaves the machine, so the settings page says so.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .base import Probe, Sensor, open_url

ENDPOINT = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 6.0
# Open-Meteo recomputes current conditions every 15 minutes, so asking more
# often than this only repeats the same answer and spends its free quota.
CACHE_FOR = 600.0

CURRENT = ("temperature_2m", "apparent_temperature", "relative_humidity_2m",
           "weather_code", "wind_speed_10m", "surface_pressure",
           "precipitation", "cloud_cover")

# What the WMO code in weather_code means, condensed to what fits on a panel.
# The full table separates drizzle from light rain and so on; at 320 pixels
# wide those distinctions cost more room than they are worth.
WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "showers", 81: "showers", 82: "heavy showers",
    85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorm", 96: "thunderstorm, hail", 99: "thunderstorm, hail",
}

UNITS = {
    "temperature_2m": " C", "apparent_temperature": " C",
    "relative_humidity_2m": "%", "wind_speed_10m": " km/h",
    "surface_pressure": " hPa", "precipitation": " mm", "cloud_cover": "%",
}

NAMES = {
    "temperature_2m": "Temperature", "apparent_temperature": "Feels like",
    "relative_humidity_2m": "Humidity", "wind_speed_10m": "Wind speed",
    "surface_pressure": "Pressure", "precipitation": "Precipitation",
    "cloud_cover": "Cloud cover", "weather_code": "Conditions",
}


@dataclass
class OpenMeteoConnector:
    """Current conditions for one place. `base` is "latitude,longitude"."""

    base: str = ""
    timeout: float = TIMEOUT
    _cache: tuple[float, str, dict] | None = field(default=None, repr=False)

    def _coords(self) -> tuple[float, float] | None:
        raw = (self.base or "").strip()
        if not raw:
            return None
        # Accept "51.5, -0.13", "51.5 -0.13" and "51.5/-0.13": people paste
        # coordinates in whatever shape the map they copied them from used.
        for sep in (",", "/", " "):
            if sep in raw:
                left, _, right = raw.partition(sep)
                try:
                    lat, lon = float(left.strip()), float(right.strip())
                except ValueError:
                    return None
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    return lat, lon
                return None
        return None

    def probe(self) -> Probe:
        coords = self._coords()
        if coords is None:
            return Probe(detail="Give a latitude and longitude, for example "
                                "51.5, -0.13. Right-click a map to read them off.")
        lat, lon = coords
        url = f"{ENDPOINT}?" + urllib.parse.urlencode({
            "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
            "current": ",".join(CURRENT), "timezone": "auto",
        })
        cached = self._cache
        try:
            if cached and cached[1] == url and time.monotonic() - cached[0] < CACHE_FOR:
                data = cached[2]
            else:
                with open_url(url, timeout=self.timeout) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                if data.get("current"):
                    self._cache = (time.monotonic(), url, data)
        except urllib.error.HTTPError as e:
            reason = ""
            try:
                reason = json.loads(e.read().decode("utf-8", "replace")).get("reason", "")
            except Exception:
                pass
            return Probe(detail=f"Open-Meteo answered {e.code}"
                                + (f": {reason}" if reason else "."))
        except Exception as e:
            return Probe(detail=f"Could not reach Open-Meteo: {e}. This is the one "
                                f"connector that needs the internet.")

        current = data.get("current") or {}
        if not current:
            return Probe(detail="Open-Meteo answered without any current conditions.")

        sensors: list[Sensor] = []
        for key in CURRENT:
            if key not in current:
                continue
            raw = current[key]
            if key == "weather_code":
                code = int(raw) if isinstance(raw, (int, float)) else -1
                sensors.append(Sensor(
                    id="/weather/conditions", name=NAMES[key], kind="description",
                    value=float(code), unit="", where="open-meteo",
                    text=WMO.get(code, f"code {code}")))
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            sensors.append(Sensor(
                id=f"/weather/{key}", name=NAMES.get(key, key),
                # The quantity, which is what the mapper matches on. Without it
                # "Feels like" would never be recognised as a temperature.
                kind=self._kind(key), value=value,
                unit=UNITS.get(key, ""), where="open-meteo"))

        place = data.get("timezone") or f"{lat:.2f}, {lon:.2f}"
        return Probe(ok=True, sensors=sensors,
                     detail=f"Open-Meteo for {place}: {len(sensors)} readings. "
                            f"No account needed; the coordinates do leave this machine.")

    @staticmethod
    def _kind(key: str) -> str:
        if "temperature" in key:
            return "temperature"
        if "humidity" in key:
            return "humidity"
        if "wind" in key:
            return "wind"
        if "pressure" in key:
            return "pressure"
        return key
