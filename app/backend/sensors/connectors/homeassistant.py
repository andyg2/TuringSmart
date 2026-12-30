"""Home Assistant, which has usually already done the hard part.

Reaching an odd device directly - a water level float, a weather station, an
energy meter - means learning its protocol. Home Assistant has learned them
all, and presents whatever it has found as one flat list of entities with a
state and a unit. So one connector here reaches everything that installation
can see, which is the cheapest breadth available to this project.

What it asks of the user is a long-lived access token, made in their own
profile page. That is sent as a bearer token and nothing else is stored.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .base import Probe, Sensor, parse_number, open_url

TIMEOUT = 4.0

# States that are words rather than readings. A panel binds to numbers, and
# "unavailable" parsed as a number is either an error or, worse, a zero.
NOT_A_READING = {"unknown", "unavailable", "none", "", "null"}


@dataclass
class HomeAssistantConnector:
    """Reads /api/states from a Home Assistant installation."""

    base: str = "http://homeassistant.local:8123"
    token: str = ""
    timeout: float = TIMEOUT
    # Entities whose state is a word, not a number, are skipped by default.
    # They are not readings, and a panel cannot bind to them.
    numeric_only: bool = True
    _warnings: list[str] = field(default_factory=list)

    def _url(self) -> str:
        base = self.base.strip().rstrip("/")
        if not base:
            return ""
        if not base.startswith(("http://", "https://")):
            base = f"http://{base}"
        # Accept a bare host, the UI root, or the endpoint itself: people paste
        # whichever of the three is in front of them.
        if base.endswith("/api/states"):
            return base
        if base.endswith("/api"):
            return f"{base}/states"
        return f"{base}/api/states"

    def probe(self) -> Probe:
        url = self._url()
        if not url:
            return Probe(detail="Give the address of your Home Assistant, for "
                                "example http://homeassistant.local:8123")
        if not self.token.strip():
            return Probe(detail="Needs a long-lived access token. In Home "
                                "Assistant: your profile, Security, at the "
                                "bottom, Create token.")

        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {self.token.strip()}",
            "Content-Type": "application/json",
        })
        try:
            with open_url(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                return Probe(permission=True,
                             detail="Home Assistant refused the token. It may have "
                                    "been revoked, or copied with a character missing.")
            return Probe(detail=f"Home Assistant answered {e.code} at {url}.")
        except Exception as e:
            return Probe(detail=f"Could not reach {url}: {e}")

        if not isinstance(data, list):
            return Probe(detail=f"{url} did not return a list of entities. Is that "
                                f"the address of a Home Assistant?")

        sensors = self._entities(data)
        if not sensors:
            return Probe(detail=f"Home Assistant answered with {len(data)} entities "
                                f"but none of them hold a number.")
        return Probe(ok=True, sensors=sensors,
                     detail=f"Home Assistant at {url}: {len(sensors)} readings "
                            f"from {len(data)} entities.")

    def _entities(self, data: list) -> list[Sensor]:
        out: list[Sensor] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            entity = item.get("entity_id")
            if not entity:
                continue
            attrs = item.get("attributes") or {}
            state = item.get("state")
            text = "" if state is None else str(state)
            if text.strip().lower() in NOT_A_READING:
                continue
            value = parse_number(text)
            if value is None and self.numeric_only:
                continue
            out.append(Sensor(
                id=f"/hass/{entity}",
                name=str(attrs.get("friendly_name") or entity),
                # device_class is what Home Assistant calls the quantity -
                # temperature, humidity, power - which is exactly the word the
                # mapper looks for, so it is worth more than the domain prefix.
                kind=str(attrs.get("device_class") or entity.split(".", 1)[0]),
                value=value if value is not None else 0.0,
                unit=self._unit(attrs),
                where=self._area(attrs, entity),
            ))
        return out

    @staticmethod
    def _unit(attrs: dict) -> str:
        unit = attrs.get("unit_of_measurement")
        if not unit:
            return ""
        unit = str(unit).replace("\u00b0", "")
        return unit if unit.startswith((" ", "%")) else f" {unit}"

    @staticmethod
    def _area(attrs: dict, entity: str) -> str:
        """Where the reading comes from, for the mapper and for the settings list.

        Home Assistant does not put the area in the state object, so the domain
        is the honest answer: `sensor.garden_water_level` is grouped under
        `sensor`, and the friendly name carries the rest.
        """
        return str(attrs.get("area") or entity.split(".", 1)[0] or "home assistant")
