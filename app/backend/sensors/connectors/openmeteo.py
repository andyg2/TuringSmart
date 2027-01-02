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
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .base import Probe, Sensor, open_url

ENDPOINT = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 6.0

CURRENT = ("temperature_2m", "apparent_temperature", "relative_humidity_2m",
           "weather_code", "wind_speed_10m", "surface_pressure",
           "precipitation", "cloud_cover",
           "wind_direction_10m", "wind_gusts_10m", "pressure_msl", "rain",
           "showers", "snowfall", "is_day")

# One value a day, for today and the days after it.
DAILY = ("weather_code", "temperature_2m_max", "temperature_2m_min", "sunrise",
         "sunset", "daylight_duration", "uv_index_max", "precipitation_sum",
         "precipitation_probability_max", "wind_speed_10m_max")
DAYS = 5

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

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
    "wind_direction_10m": "°", "wind_gusts_10m": " km/h", "pressure_msl": " hPa",
    "rain": " mm", "showers": " mm", "snowfall": " cm",
}

NAMES = {
    "temperature_2m": "Temperature", "apparent_temperature": "Feels like",
    "relative_humidity_2m": "Humidity", "wind_speed_10m": "Wind speed",
    "surface_pressure": "Pressure", "precipitation": "Precipitation",
    "cloud_cover": "Cloud cover", "weather_code": "Conditions",
    "wind_direction_10m": "Wind direction", "wind_gusts_10m": "Wind gusts",
    "pressure_msl": "Pressure at sea level", "rain": "Rain", "showers": "Showers",
    "snowfall": "Snowfall",
}


def _clock(stamp) -> str | None:
    """The time of day in "2027-01-02T08:05", which is how a sunrise arrives."""
    text = str(stamp or "")
    return text[11:16] if len(text) >= 16 and text[10] == "T" else None


def _day_name(stamp) -> str | None:
    import datetime
    try:
        return datetime.date.fromisoformat(str(stamp)[:10]).strftime("%a")
    except ValueError:
        return None


def daily_sensors(daily: dict) -> list[Sensor]:
    """Today's outlook and the days after it, from the daily block.

    Today is `today_*`; the days after are `day1_*` (tomorrow) onwards, each
    with the weekday it is, so a forecast strip can label itself.
    """
    out: list[Sensor] = []

    def at(key, i):
        values = daily.get(key)
        return values[i] if isinstance(values, list) and i < len(values) else None

    def number(sid, name, kind, key, i, unit, scale=1.0):
        raw = at(key, i)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            out.append(Sensor(id=sid, name=name, kind=kind, value=round(raw * scale, 1),
                              unit=unit, where="open-meteo"))

    def word(sid, name, text, value=1.0):
        if text:
            out.append(Sensor(id=sid, name=name, kind="description", value=float(value),
                              unit="", where="open-meteo", text=text))

    days = daily.get("time") if isinstance(daily.get("time"), list) else []
    for i in range(min(len(days), DAYS)):
        tag, label = ("today", "Today") if i == 0 else (f"day{i}", f"In {i} day" + ("s" if i > 1 else ""))
        if i == 1:
            label = "Tomorrow"
        if i:
            word(f"/weather/{tag}_name", f"{label}: which day", _day_name(days[i]))
        code = at("weather_code", i)
        if isinstance(code, (int, float)):
            word(f"/weather/{tag}_conditions", f"{label}: conditions",
                 WMO.get(int(code), f"code {int(code)}"), code)
        number(f"/weather/{tag}_max", f"{label}: high", "temperature", "temperature_2m_max", i, " C")
        number(f"/weather/{tag}_min", f"{label}: low", "temperature", "temperature_2m_min", i, " C")
        number(f"/weather/{tag}_rain_chance", f"{label}: chance of rain", "chance",
               "precipitation_probability_max", i, "%")
        number(f"/weather/{tag}_precipitation", f"{label}: rain and snow", "precipitation",
               "precipitation_sum", i, " mm")
        number(f"/weather/{tag}_wind_max", f"{label}: strongest wind", "wind",
               "wind_speed_10m_max", i, " km/h")
        number(f"/weather/{tag}_uv", f"{label}: UV index", "uv", "uv_index_max", i, "")
        if i < 2:
            word(f"/weather/{tag}_sunrise", f"{label}: sunrise", _clock(at("sunrise", i)))
            word(f"/weather/{tag}_sunset", f"{label}: sunset", _clock(at("sunset", i)))
        if i == 0:
            number("/weather/today_daylight_hours", "Today: hours of daylight", "daylight",
                   "daylight_duration", i, " h", 1 / 3600)
    return out


@dataclass
class OpenMeteoConnector:
    """Current conditions for one place. `base` is "latitude,longitude"."""

    base: str = ""
    timeout: float = TIMEOUT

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
            "current": ",".join(CURRENT), "daily": ",".join(DAILY),
            "forecast_days": str(DAYS), "timezone": "auto",
        })
        try:
            with open_url(url, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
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
            if key == "is_day":
                sensors.append(Sensor(
                    id="/weather/day_or_night", name="Day or night", kind="description",
                    value=float(bool(raw)), unit="", where="open-meteo",
                    text="day" if raw else "night"))
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if key == "wind_direction_10m":
                sensors.append(Sensor(
                    id="/weather/wind_from", name="Wind from", kind="description",
                    value=value, unit="", where="open-meteo",
                    text=COMPASS[int((value % 360) / 45 + 0.5) % 8]))
            sensors.append(Sensor(
                id=f"/weather/{key}", name=NAMES.get(key, key),
                # The quantity, which is what the mapper matches on. Without it
                # "Feels like" would never be recognised as a temperature.
                kind=self._kind(key), value=value,
                unit=UNITS.get(key, ""), where="open-meteo"))

        sensors.extend(daily_sensors(data.get("daily") or {}))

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
