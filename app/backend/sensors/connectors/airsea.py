"""Air quality and sea conditions, from Open-Meteo's two sister services.

Same provider as the weather, for the same reason: no account and no key. Each
is its own service with its own address, but both take a latitude and
longitude and answer with a block of current values, so they share one way of
asking and one way of reading the answer.

Like the weather, the coordinates are sent to Open-Meteo. That is unavoidable
for a service that answers about a place, and the settings page says so.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
from dataclasses import dataclass

from .base import Probe, Sensor, open_url
from .openmeteo import OpenMeteoConnector

AIR_ENDPOINT = "https://air-quality-api.open-meteo.com/v1/air-quality"
SEA_ENDPOINT = "https://marine-api.open-meteo.com/v1/marine"
TIMEOUT = 8.0

UG = " ug/m3"   # spelled out: a micro sign through a font that lacks it is a box

AIR = {
    # key: (name, unit, kind)
    "european_aqi": ("European air quality index", "", "Air quality"),
    "us_aqi": ("US air quality index", "", "Air quality"),
    "pm10": ("PM10 particles", UG, "Particles"),
    "pm2_5": ("PM2.5 particles", UG, "Particles"),
    "carbon_monoxide": ("Carbon monoxide", UG, "Gas"),
    "nitrogen_dioxide": ("Nitrogen dioxide", UG, "Gas"),
    "ozone": ("Ozone", UG, "Gas"),
    "uv_index": ("UV index", "", "UV"),
    "dust": ("Dust", UG, "Particles"),
    "sulphur_dioxide": ("Sulphur dioxide", UG, "Gas"),
    "uv_index_clear_sky": ("UV index under a clear sky", "", "UV"),
    "aerosol_optical_depth": ("Haze", "", "Particles"),
    # Europe only: elsewhere the service answers null and these are left out.
    "ammonia": ("Ammonia", UG, "Gas"),
    "alder_pollen": ("Alder pollen", " grains/m3", "Pollen"),
    "birch_pollen": ("Birch pollen", " grains/m3", "Pollen"),
    "grass_pollen": ("Grass pollen", " grains/m3", "Pollen"),
    "mugwort_pollen": ("Mugwort pollen", " grains/m3", "Pollen"),
    "olive_pollen": ("Olive pollen", " grains/m3", "Pollen"),
    "ragweed_pollen": ("Ragweed pollen", " grains/m3", "Pollen"),
}

SEA = {
    "wave_height": ("Wave height", " m", "Waves"),
    "wave_direction": ("Wave direction", " deg", "Direction"),
    "wave_period": ("Wave period", " s", "Waves"),
    "wind_wave_height": ("Wind wave height", " m", "Waves"),
    "swell_wave_height": ("Swell height", " m", "Waves"),
    "swell_wave_period": ("Swell period", " s", "Waves"),
    "sea_surface_temperature": ("Sea temperature", " C", "temperature"),
    "ocean_current_velocity": ("Current speed", " km/h", "Current"),
    "ocean_current_direction": ("Current direction", " deg", "Direction"),
    "swell_wave_direction": ("Swell direction", " deg", "Direction"),
    "wind_wave_direction": ("Wind wave direction", " deg", "Direction"),
    "wind_wave_period": ("Wind wave period", " s", "Waves"),
    "wave_peak_period": ("Peak wave period", " s", "Waves"),
    "sea_level_height_msl": ("Sea level against the mean", " m", "Tide"),
}

# The European index's own bands, upper bound inclusive. It is the index
# chosen for the word because its bands are evenly spaced and documented by
# Open-Meteo alongside the value.
AQI_BANDS = ((20, "good"), (40, "fair"), (60, "moderate"), (80, "poor"),
             (100, "very poor"))

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def coords(raw: str) -> tuple[float, float] | None:
    """The weather connector's coordinate reading, so all three accept the same
    pasted shapes and reject the same nonsense."""
    return OpenMeteoConnector(base=raw)._coords()


def uv_word(uv: float) -> str:
    """The World Health Organisation's bands for the UV index."""
    for top, word in ((3, "low"), (6, "moderate"), (8, "high"), (11, "very high")):
        if uv < top:
            return word
    return "extreme"


def pollen_word(grains: float) -> str:
    return "low" if grains < 10 else "moderate" if grains < 50 else "high"


def aqi_word(aqi: float) -> str:
    for top, word in AQI_BANDS:
        if aqi <= top:
            return word
    return "extremely poor"


def compass(degrees: float) -> str:
    return COMPASS[int((degrees % 360) / 45 + 0.5) % 8]


def _ask(endpoint: str, lat: float, lon: float, keys, timeout: float,
         service: str) -> dict | Probe:
    """The "current" block for a place, or a Probe saying why there is none."""
    url = f"{endpoint}?" + urllib.parse.urlencode({
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
        "current": ",".join(keys), "timezone": "auto",
    })
    try:
        with open_url(url, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        reason = ""
        try:
            reason = json.loads(e.read().decode("utf-8", "replace")).get("reason", "")
        except Exception:
            pass
        return Probe(detail=f"{service} answered {e.code}"
                            + (f": {reason}" if reason else "."))
    except Exception as e:
        reason = getattr(e, "reason", None) or e
        return Probe(detail=f"Could not reach {service}: {reason}. Check this "
                            f"machine is online.")
    current = data.get("current") if isinstance(data, dict) else None
    if not isinstance(current, dict):
        return Probe(detail=f"{service} answered without any current values.")
    return current


def _numbers(current: dict, table: dict, prefix: str, where: str) -> list[Sensor]:
    out = []
    for key, (name, unit, kind) in table.items():
        raw = current.get(key)
        # A null is the service having nothing for that point, not a zero.
        if raw is None or isinstance(raw, bool):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        out.append(Sensor(id=f"/{prefix}/{key}", name=name, kind=kind,
                          value=value, unit=unit, where=where))
    return out


ASK_FOR_COORDS = ("Give a latitude and longitude, for example 51.5, -0.13. "
                  "Right-click a map to read them off.")


@dataclass
class AirQualityConnector:
    """Current air quality for one place. `base` is "latitude,longitude"."""

    base: str = ""
    endpoint: str = AIR_ENDPOINT
    timeout: float = TIMEOUT

    def probe(self) -> Probe:
        place = coords(self.base)
        if place is None:
            return Probe(detail=ASK_FOR_COORDS)
        current = _ask(self.endpoint, *place, AIR, self.timeout,
                       "the Open-Meteo air quality service")
        if isinstance(current, Probe):
            return current
        sensors = _numbers(current, AIR, "air", "open-meteo air")
        if not sensors:
            return Probe(detail="No air quality data for that point. Check the "
                                "latitude and longitude are the right way round.")
        uv = next((s.value for s in sensors if s.id == "/air/uv_index"), None)
        if uv is not None:
            sensors.append(Sensor(id="/air/uv_risk", name="UV risk", kind="description",
                                  value=uv, where="open-meteo air", text=uv_word(uv)))
        pollen = [s for s in sensors if s.kind == "Pollen"]
        if pollen:
            worst = max(pollen, key=lambda s: s.value)
            sensors.append(Sensor(id="/air/pollen", name="Pollen", kind="description",
                                  value=worst.value, where="open-meteo air",
                                  text="none" if worst.value < 1 else
                                  f"{pollen_word(worst.value)}, {worst.name.split()[0].lower()}"))
        aqi = next((s.value for s in sensors if s.id == "/air/european_aqi"), None)
        if aqi is not None:
            sensors.append(Sensor(id="/air/quality", name="Air quality", kind="description",
                                  value=aqi, where="open-meteo air", text=aqi_word(aqi)))
        return Probe(ok=True, sensors=sensors,
                     detail=f"Air quality for {place[0]:.2f}, {place[1]:.2f}: "
                            f"{len(sensors)} readings. No account needed; the "
                            f"coordinates do leave this machine.")


@dataclass
class MarineConnector:
    """Current sea conditions for one point on the coast or offshore."""

    base: str = ""
    endpoint: str = SEA_ENDPOINT
    timeout: float = TIMEOUT

    def probe(self) -> Probe:
        place = coords(self.base)
        if place is None:
            return Probe(detail=ASK_FOR_COORDS)
        current = _ask(self.endpoint, *place, SEA, self.timeout,
                       "the Open-Meteo marine service")
        if isinstance(current, Probe):
            return current
        sensors = _numbers(current, SEA, "sea", "open-meteo marine")
        # Inland the service still answers, with every value null. Reporting
        # that as a working source would put a flat calm 0 m sea on the panel.
        if not sensors:
            return Probe(detail="No sea data at that point. Choose a point on the "
                                "coast or offshore: right-click the sea on a map "
                                "to read its coordinates.")
        for key, name in (("swell_wave_direction", "Swell from"),
                          ("ocean_current_direction", "Current towards")):
            found = next((s.value for s in sensors if s.id == f"/sea/{key}"), None)
            if found is not None:
                sensors.append(Sensor(id=f"/sea/{key}_text", name=name, kind="description",
                                      value=found, where="open-meteo marine",
                                      text=compass(found)))
        direction = next((s.value for s in sensors if s.id == "/sea/wave_direction"), None)
        if direction is not None:
            # Where the waves come from, as the service gives it, which is the
            # convention for wind and swell alike.
            sensors.append(Sensor(id="/sea/wave_direction_text", name="Waves from",
                                  kind="description", value=direction,
                                  where="open-meteo marine", text=compass(direction)))
        return Probe(ok=True, sensors=sensors,
                     detail=f"Sea conditions for {place[0]:.2f}, {place[1]:.2f}: "
                            f"{len(sensors)} readings. No account needed; the "
                            f"coordinates do leave this machine.")
