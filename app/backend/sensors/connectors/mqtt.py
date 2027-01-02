"""MQTT, the protocol the sensors themselves actually speak.

A water level float, a rain gauge, an ESPHome board or a Tasmota plug does not
serve HTTP. It connects to a broker and publishes. So this is the connector for
reaching a device directly rather than through something that has already
collected it.

It is the one connector that does not fit the poll-on-demand shape of the
others. Nothing can be requested from MQTT: messages arrive when the device
feels like sending, which for a water level may be once a minute and for a
rain gauge once an hour. So a subscription is held open in the background and
the last value seen on each topic is kept; a probe reports that cache rather
than going and asking.

That has a consequence worth stating: a topic nothing has published to since
this started is invisible here, however real it is. A device that reports
hourly takes up to an hour to appear.

paho-mqtt is an optional dependency. The exe builder only bundles it when a
saved connector needs it, so a panel reading a temperature over HTTP does not
carry an MQTT client it will never call.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import ClassVar

from .base import Probe, Sensor, parse_number

CONNECT_TIMEOUT = 5.0
# How long to listen before giving up on a quiet broker. Retained messages
# arrive at once, so most of what is there lands in well under a second.
LISTEN = 1.5
MAX_TOPICS = 400
STALE_AFTER = 3600.0

# A payload is a number only when it is one, with at most a short unit after
# it: "21.5", "58,4 %", "1114 RPM". parse_number alone finds a number anywhere,
# which read the timestamp "2027-01-02T14:30:00" as 2027, an address as
# 192.168 and a version as 1.2, each looking like a measurement.
_NUMERIC = re.compile(r"\s*[-+]?(?:\d+(?:[.,]\d+)?|[.,]\d+)\s*[^\d\s]{0,8}\s*")


def _number(raw: object) -> float | None:
    if isinstance(raw, str) and not _NUMERIC.fullmatch(raw):
        return None
    return parse_number(raw)


@dataclass
class _Cached:
    value: float
    unit: str
    text: str
    at: float


class _Session:
    """One held-open subscription, shared by every probe of the same broker.

    Reconnecting per probe would mean missing every retained message after the
    first, and a broker is not something to connect to four times a minute.
    """

    def __init__(self, host: str, port: int, topic: str, username: str, password: str):
        self.host, self.port, self.topic = host, port, topic
        self.username, self.password = username, password
        self.values: dict[str, _Cached] = {}
        self.error: str = ""
        self.connected = False
        self._lock = threading.Lock()
        self._client = None
        self._started = 0.0

    def start(self) -> None:
        import paho.mqtt.client as paho

        # CallbackAPIVersion arrived in paho 2.0 and is required there, while
        # 1.x rejects it. Both are in the wild, so the client is made whichever
        # way the installed version wants rather than pinning a version.
        try:
            client = paho.Client(paho.CallbackAPIVersion.VERSION1)
        except (AttributeError, TypeError):
            client = paho.Client()

        if self.username:
            client.username_pw_set(self.username, self.password or None)
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.connect(self.host, self.port, keepalive=60)
        client.loop_start()
        self._client = client
        self._started = time.monotonic()

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
            self._client = None

    def _on_connect(self, client, userdata, flags, rc, *args):
        if rc == 0:
            self.connected = True
            client.subscribe(self.topic, qos=0)
            return
        self.error = {
            1: "the broker refused the protocol version",
            2: "the broker rejected the client id",
            3: "the broker is unavailable",
            4: "the username or password was wrong",
            5: "the broker refused this client",
        }.get(rc, f"the broker refused the connection (code {rc})")

    def _on_message(self, client, userdata, msg):
        raw = msg.payload.decode("utf-8", "replace").strip()
        with self._lock:
            if len(self.values) >= MAX_TOPICS and msg.topic not in self.values:
                return
            for topic, value, unit, text in _readings(msg.topic, raw):
                self.values[topic] = _Cached(value, unit, text, time.monotonic())

    def snapshot(self) -> dict[str, _Cached]:
        with self._lock:
            now = time.monotonic()
            return {k: v for k, v in self.values.items()
                    if now - v.at < STALE_AFTER}


def _readings(topic: str, raw: str):
    """Turn one message into readings.

    A payload is either a bare number, which is one reading, or JSON, which is
    usually several: ESPHome and Tasmota both publish an object per device with
    a field per quantity. Those are flattened into one reading per field so a
    panel can bind to the one it wants.
    """
    number = _number(raw)
    if number is not None and not raw.startswith(("{", "[")):
        yield topic, number, "", ""
        return
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError):
        # Not a number and not JSON: still worth keeping as a word, since a
        # panel may want to show "ON", "closed" or a mode name.
        yield topic, 0.0, "", raw[:64]
        return
    if isinstance(doc, bool):
        # A bare true or false is a word, as it is inside an object: in Python
        # True is 1, and a door reading 1 looks like a measurement.
        yield topic, 0.0, "", raw.strip()[:64]
        return
    if isinstance(doc, (int, float)):
        yield topic, float(doc), "", ""
        return
    if isinstance(doc, str):
        # A quoted word, which some bridges send for every state.
        n = _number(doc)
        if n is not None:
            yield topic, n, "", ""
        elif doc and len(doc) <= 64:
            yield topic, 0.0, "", doc
        return
    if not isinstance(doc, dict):
        return
    for key, value in _flatten(doc):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            yield f"{topic}/{key}", float(value), "", ""
        elif isinstance(value, str) and len(value) <= 64:
            n = _number(value)
            if n is not None:
                yield f"{topic}/{key}", n, "", ""
            else:
                yield f"{topic}/{key}", 0.0, "", value


def _flatten(doc: dict, prefix: str = "", depth: int = 0):
    if depth > 4:
        return
    for key, value in doc.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from _flatten(value, f"{name}/", depth + 1)
        else:
            yield name, value


@dataclass
class MqttConnector:
    """Reads whatever has been published to a broker since this started."""

    base: str = "localhost:1883"
    topic: str = "#"
    username: str = ""
    password: str = ""
    timeout: float = CONNECT_TIMEOUT
    _session: object = field(default=None, repr=False)

    # One session per broker, process-wide. A probe from the editor and the
    # runtime's own refresh must not each open their own subscription.
    # ClassVar, so the dataclass leaves these alone: they are shared state,
    # not per-connector settings.
    _sessions: ClassVar[dict] = {}
    _sessions_lock: ClassVar[threading.Lock] = threading.Lock()

    def _address(self) -> tuple[str, int]:
        raw = (self.base or "").strip()
        for scheme in ("mqtt://", "tcp://", "http://"):
            if raw.startswith(scheme):
                raw = raw[len(scheme):]
        raw = raw.rstrip("/")
        if ":" in raw:
            host, _, port = raw.rpartition(":")
            try:
                return host or "localhost", int(port)
            except ValueError:
                return raw, 1883
        return raw or "localhost", 1883

    def probe(self) -> Probe:
        try:
            import paho.mqtt.client  # noqa: F401
        except ImportError:
            return Probe(detail="Needs the paho-mqtt package, which is not "
                                "installed. Run: pip install paho-mqtt")

        host, port = self._address()
        if not host:
            return Probe(detail="Give the address of your MQTT broker, for "
                                "example localhost:1883")

        # The password is part of the key: a session kept after a wrong one
        # would otherwise go on reporting it wrong after it was corrected.
        key = (host, port, self.topic, self.username, self.password)
        with MqttConnector._sessions_lock:
            session = MqttConnector._sessions.get(key)
            if session is None:
                session = _Session(host, port, self.topic or "#",
                                   self.username, self.password)
                try:
                    session.start()
                except Exception as e:
                    return Probe(detail=f"Could not reach the broker at "
                                        f"{host}:{port}: {e}")
                MqttConnector._sessions[key] = session

        deadline = time.monotonic() + min(self.timeout, LISTEN + 2.0)
        while time.monotonic() < deadline:
            if session.error:
                return Probe(permission="password" in session.error or
                                        "refused this client" in session.error,
                             detail=f"MQTT: {session.error}.")
            if session.connected and session.snapshot():
                break
            time.sleep(0.05)

        if session.error:
            return Probe(detail=f"MQTT: {session.error}.")
        if not session.connected:
            return Probe(detail=f"No answer from the broker at {host}:{port} "
                                f"within {self.timeout:.0f}s.")

        values = session.snapshot()
        if not values:
            return Probe(detail=f"Connected to {host}:{port}, but nothing has "
                                f"been published to {self.topic or '#'} yet. A "
                                f"device that reports hourly takes that long to "
                                f"appear here.")

        sensors = [
            Sensor(id=f"/mqtt/{topic}", name=topic.rsplit("/", 2)[-1] or topic,
                   kind=_kind_of(topic), value=c.value, unit=c.unit,
                   where=topic.split("/", 1)[0], text=c.text or None)
            for topic, c in sorted(values.items())
        ]
        return Probe(ok=True, sensors=sensors,
                     detail=f"MQTT at {host}:{port}: {len(sensors)} topics seen "
                            f"since connecting.")


def _kind_of(topic: str) -> str:
    """Guess the quantity from the topic, which is all MQTT gives us.

    There is no unit and no type in the protocol: a topic and some bytes is the
    whole of it. So the words people put in topics are the only hint there is.
    """
    low = topic.lower()
    for word, kind in (("temperature", "Temperature"), ("temp", "Temperature"),
                       ("humidity", "Humidity"), ("level", "Level"),
                       ("pressure", "Pressure"), ("power", "Power"),
                       ("watt", "Power"), ("voltage", "Voltage"),
                       ("current", "Current"), ("rpm", "Fan"), ("fan", "Fan"),
                       ("battery", "Battery"), ("rain", "Rain"),
                       ("wind", "Wind"), ("co2", "CO2"), ("pm25", "Air")):
        if word in low:
            return kind
    return "Reading"
