"""Plausible stand-ins for readings nothing supplies, for the preview only.

A panel bound to a source that is not connected still has to be judged by
eye, and it used to preview with an invented number everywhere: a message box
showing 49.8892552, a song title reading 64.7. The design could not be read
at all. So every reading a kind of source gives has a sample here, a word for
a word and a believable number for a number, keyed by the source's kind and
the reading's own name, whatever the source's number: /telegram1/last_text and
/telegram2/last_text preview the same message.

This is the preview and nothing else. The runtime never sees these; a reading
nothing supplies is 0 on the glass, and the editor marks the layer red so a
sample never passes for a real reading.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatchcase

from ..paths import EXAMPLES


@dataclass(frozen=True)
class Sample:
    value: float = 0.0
    unit: str = ""
    text: str | None = None
    # Whether the preview may move it. A measurement wobbles like a real one;
    # a count, a flag or a page number must not, or a rule such as "below 1"
    # on an up/down flag would flicker between its two colours.
    moves: bool = False


def N(value: float, unit: str = "", moves: bool = True) -> Sample:
    """A number."""
    return Sample(value=value, unit=unit, moves=moves)


def C(value: float, unit: str = "") -> Sample:
    """A number that stands still: a count, a flag, a page."""
    return Sample(value=value, unit=unit)


def W(text: str, value: float = 1.0) -> Sample:
    """A word, with the number a source puts behind it."""
    return Sample(value=value, text=text)


def _picture(name: str) -> Sample:
    return W(str((EXAMPLES / "samples" / name).resolve()))


# Keys are "kind/reading", with * matching one part of a reading's name.
# Checked in order, so a specific entry goes before the pattern covering it.
SAMPLES: dict[str, Sample] = {
    # --- Telegram
    "telegram/last_text": W("Picked up the parcel, it is on the kitchen table. The "
                            "plumber can come Thursday morning, does that work?"),
    "telegram/last_from": W("Sam"),
    "telegram/last_time": W("13:42"),
    "telegram/last_age_minutes": C(3, " min"),
    "telegram/count": C(5),
    "telegram/message2_text": W("Running ten minutes late, sorry"),
    "telegram/message3_text": W("Can you grab milk on the way home?"),
    "telegram/message4_text": W("Dinner at 7 at the usual place"),
    "telegram/message5_text": W("Happy new year!"),
    "telegram/cmd/note": W("Bins go out Tuesday night"),
    "telegram/cmd/page": C(1),
    "telegram/cmd/*": W("on"),
    # --- news feed
    "rss/feed_title": W("World news"),
    "rss/headlines": W("Markets steady as rates hold  |  Storm expected along the "
                       "coast this weekend  |  Local team through to the final  |  "
                       "New bridge opens to traffic  |  Record crowds at the festival"),
    "rss/item1_title": W("Markets steady as rates hold"),
    "rss/item2_title": W("Storm expected along the coast this weekend"),
    "rss/item3_title": W("Local team through to the final"),
    "rss/item4_title": W("New bridge opens to traffic"),
    "rss/item5_title": W("Record crowds at the festival"),
    "rss/item*_time": W("Wed 13:05"),
    "rss/item1_summary": W("Central banks left rates unchanged and markets barely moved, "
                           "with traders waiting on next week's inflation figures."),
    "rss/item*_summary": W("The full story, in a sentence or two, as the feed gives it."),
    "rss/item*_author": W("Sam Reed"), "rss/item*_topic": W("Business"),
    "rss/item*_age_minutes": C(24, " min"),
    "rss/count": C(5),
    # --- GitHub
    "github/repo": W("octo-org/weather-station"),
    "github/ci": W("passing", 1),
    "github/ci_name": W("CI"),
    "github/ci_age_minutes": C(42, " min"),
    "github/stars": C(1284),
    "github/forks": C(97),
    "github/watchers": C(31),
    "github/open_issues": C(12),
    "github/open_prs": C(4),
    "quakes/latest_depth_km": C(10.2, " km"), "quakes/largest_depth_km": C(35, " km"),
    "quakes/largest_time": W("04:12"), "quakes/largest_distance_km": C(212, " km"),
    "quakes/latest_felt": C(14), "quakes/count_m25": C(38), "quakes/count_m45": C(6),
    "quakes/tsunami": W("no", 0), "quakes/alert": W("green", 1),
    "github/description": W("Firmware and dashboard for a home weather station"),
    "github/language": W("Python"), "github/branch": W("main"),
    "github/licence": W("MIT"), "github/owner": W("octo-org"),
    "github/pushed": W("3 h ago", 180), "github/pushed_age_hours": C(3, " h"),
    "github/size_mb": C(18.4, " MB"), "github/state": W("public"),
    "github/ci_branch": W("main"), "github/ci_by": W("octocat"),
    "github/ci_commit": W("Fix the humidity reading after a restart"),
    "github/release": W("v2.4.1"), "github/release_name": W("Winter fixes"),
    "github/release_when": W("12 d ago", 17280), "github/release_age_days": C(12, " d"),
    "github/release_downloads": C(3150),
    # --- calendar
    "calendar/now_title": W("", 0),
    "calendar/now_ends_in_minutes": C(0, " min"),
    "calendar/next_title": W("Quarterly planning with the design team"),
    "calendar/next_start": W("Today 14:30"),
    "calendar/next_in_minutes": Sample(25, " min", "in 25 min"),
    "calendar/next_location": W("Room 4B / video call"),
    "calendar/today_count": C(3),
    "calendar/next2_title": W("Dentist"),
    "calendar/next2_start": W("Tomorrow 09:00"),
    "calendar/next3_title": W("Call with Sam"),
    "calendar/next3_start": W("Fri 11:00"),
    # --- earthquakes
    "quakes/latest_magnitude": Sample(4.3, "", "M4.3"),
    "quakes/latest_place": W("32 km SW of Lubang, Philippines"),
    "quakes/latest_time": W("11:18"),
    "quakes/latest_age_minutes": C(147, " min"),
    "quakes/latest_distance_km": C(118, " km"),
    "quakes/count_24h": C(3),
    "quakes/largest_24h": Sample(4.9, "", "M4.9"),
    "quakes/largest_place": W("Near the coast of Mindoro, Philippines"),
    # --- crypto, priced in US dollars
    "crypto/BTC": N(96412.5, " USD"), "crypto/BTC_change": N(2.1, "%"),
    "crypto/ETH": N(3402.18, " USD"), "crypto/ETH_change": N(-1.3, "%"),
    "crypto/SOL": N(187.4, " USD"), "crypto/SOL_change": N(4.6, "%"),
    "crypto/DOGE": N(0.3121, " USD"), "crypto/DOGE_change": N(-0.4, "%"),
    "crypto/*_change": N(0.8, "%"),
    "crypto/*_move": N(1.2, " USD"), "crypto/*_open": C(99.0, " USD"),
    "crypto/*_direction": W("up", 1), "crypto/*_range_percent": N(62, "%"),
    "crypto/*_volume_30day": C(412000), "crypto/*_volume": C(13800),
    "crypto/*_high": N(102.0, " USD"),
    "crypto/*_low": N(97.0, " USD"),
    "crypto/*": N(100.0, " USD"),
    # --- air quality
    "air/quality": W("fair", 32),
    "air/european_aqi": N(32), "air/us_aqi": N(54),
    "air/pm2_5": N(11, " ug/m3"), "air/pm10": N(19, " ug/m3"),
    "air/uv_index": N(6), "air/ozone": N(61, " ug/m3"),
    "air/nitrogen_dioxide": N(14, " ug/m3"), "air/carbon_monoxide": N(210, " ug/m3"),
    "air/dust": N(4, " ug/m3"),
    "air/sulphur_dioxide": N(3, " ug/m3"), "air/uv_index_clear_sky": N(7),
    "air/aerosol_optical_depth": N(0.18), "air/ammonia": N(2, " ug/m3"),
    "air/uv_risk": W("high", 6), "air/pollen": W("moderate, birch", 24),
    "air/birch_pollen": N(24, " grains/m3"), "air/grass_pollen": N(8, " grains/m3"),
    "air/*_pollen": C(0, " grains/m3"),
    "sea/ocean_current_direction": C(140, " deg"), "sea/ocean_current_direction_text": W("SE", 140),
    "sea/swell_wave_direction": C(240, " deg"), "sea/swell_wave_direction_text": W("SW", 240),
    "sea/wind_wave_direction": C(210, " deg"), "sea/wind_wave_period": N(4, " s"),
    "sea/wave_peak_period": N(10, " s"), "sea/sea_level_height_msl": N(0.4, " m"),
    # --- sea
    "sea/wave_height": N(1.4, " m"), "sea/wave_period": N(9, " s"),
    "sea/wave_direction": C(225), "sea/wave_direction_text": W("SW", 225),
    "sea/wind_wave_height": N(0.6, " m"), "sea/swell_wave_height": N(1.1, " m"),
    "sea/swell_wave_period": N(11, " s"), "sea/sea_surface_temperature": N(27, " C"),
    "sea/ocean_current_velocity": N(0.8, " km/h"),
    # --- status checks: the first one the status wall names is down, so the
    # preview shows both colours and the banner.
    "check/nas/up": W("down", 0),
    "check/nas/ms": C(0, " ms"),
    "check/nas/status": W("timeout", 0),
    "check/*/up": W("up", 1),
    "check/*/ms": N(18, " ms"),
    "check/*/status": C(200),
    "check/summary": W("1 of 6 down: nas"),
    "check/up_count": C(5), "check/down_count": C(1), "check/total": C(6),
    # --- UPS
    "ups/status": W("on mains", 1),
    "ups/battery_charge": C(54, "%"),
    "ups/runtime_minutes": C(31, " min"),
    "ups/load": N(23, "%"),
    "ups/input_voltage": N(230, " V"), "ups/output_voltage": N(230, " V"),
    "ups/battery_voltage": N(13.5, " V"),
    "ups/model": W("APC Back-UPS 700"),
    # --- now playing
    "media/title": W("Harvest Moon (Live at the Old Dock Sessions)"),
    "media/artist": W("The Quiet Rooms"),
    "media/album": W("Old Dock Sessions"),
    "media/app": W("Spotify"),
    "media/status": W("playing", 1),
    "media/position": Sample(92, " s", "1:32"),
    "media/duration": Sample(245, " s", "4:05"),
    "media/progress": C(38, "%"),
    "media/art": _picture("album.png"),
    # --- picture from an address
    "picture/image": _picture("beach.jpg"),
    "picture/width": C(640, " px"), "picture/height": C(300, " px"),
    "picture/age_minutes": C(1, " min"),
    # --- weather
    "weather/temperature_2m": N(18, " C"), "weather/apparent_temperature": N(17, " C"),
    "weather/relative_humidity_2m": N(64, "%"), "weather/conditions": W("partly cloudy", 2),
    "weather/wind_speed_10m": N(14, " km/h"), "weather/surface_pressure": N(1013, " hPa"),
    "weather/precipitation": N(0.2, " mm"), "weather/cloud_cover": N(40, "%"),
    "weather/wind_direction_10m": C(225, "°"), "weather/wind_from": W("SW", 225),
    "weather/wind_gusts_10m": N(27, " km/h"), "weather/pressure_msl": N(1016, " hPa"),
    "weather/rain": N(0.2, " mm"), "weather/showers": C(0, " mm"),
    "weather/snowfall": C(0, " cm"), "weather/day_or_night": W("day", 1),
    "weather/today_sunrise": W("08:05"), "weather/today_sunset": W("16:03"),
    "weather/day1_sunrise": W("08:05"), "weather/day1_sunset": W("16:04"),
    "weather/today_daylight_hours": C(7.9, " h"),
    "weather/today_conditions": W("partly cloudy", 2), "weather/day1_conditions": W("light rain", 61),
    "weather/day2_conditions": W("overcast", 3), "weather/day3_conditions": W("clear", 0),
    "weather/day4_conditions": W("showers", 80),
    "weather/day1_name": W("Sun"), "weather/day2_name": W("Mon"),
    "weather/day3_name": W("Tue"), "weather/day4_name": W("Wed"),
    "weather/today_max": C(9, " C"), "weather/today_min": C(3, " C"),
    "weather/day1_max": C(8, " C"), "weather/day1_min": C(4, " C"),
    "weather/day2_max": C(7, " C"), "weather/day2_min": C(2, " C"),
    "weather/day3_max": C(6, " C"), "weather/day3_min": C(-1, " C"),
    "weather/day4_max": C(9, " C"), "weather/day4_min": C(5, " C"),
    "weather/*_rain_chance": C(40, "%"), "weather/*_precipitation": C(1.4, " mm"),
    "weather/*_wind_max": C(22, " km/h"), "weather/*_uv": C(1),
    # --- exchange rates against the US dollar, the base the rates example uses
    "fx/base": W("USD", 0), "fx/date": W("2026-12-30", 0),
    "fx/AUD": N(1.55, " AUD"), "fx/CAD": N(1.37, " CAD"), "fx/CHF": N(0.89, " CHF"),
    "fx/CNY": N(7.29, " CNY"), "fx/EUR": N(0.93, " EUR"), "fx/GBP": N(0.79, " GBP"),
    "fx/HKD": N(7.78, " HKD"), "fx/INR": N(84.2, " INR"), "fx/JPY": N(151.8, " JPY"),
    "fx/PHP": N(58.31, " PHP"), "fx/SGD": N(1.35, " SGD"), "fx/ZAR": N(18.4, " ZAR"),
    "fx/USD": N(1.0, " USD"),
    # --- processor monitors
    "coretemp/temperature/*": N(52, " C"),
    "coretemp/clock": N(4200, " MHz"),
    "coretemp/vid": N(1.18, " V"),
    "coretemp/load/*": N(34, "%"),
    "hwinfo/*temp*": N(52, " C"),
    "lhm/*temperature*": N(52, " C"),
}

_SOURCE = re.compile(r"^/([a-z]+)\d*/(.+)$")


def sample_for(path: str) -> Sample | None:
    """The stand-in for a source reading, or None when there is no good guess."""
    m = _SOURCE.match(path or "")
    if not m:
        return None
    key = f"{m.group(1)}/{m.group(2)}"
    hit = SAMPLES.get(key)
    if hit is not None:
        return hit
    for pattern, sample in SAMPLES.items():
        if "*" in pattern and fnmatchcase(key, pattern):
            return sample
    # A source described by a spec carries its own samples.
    try:
        from .specs import sample
    except Exception:       # pragma: no cover
        return None
    return sample(m.group(1), m.group(2))
