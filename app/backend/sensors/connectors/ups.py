"""A UPS, through Network UPS Tools or apcupsd.

Both are daemons that already talk to the UPS over USB or serial and answer
questions about it on a TCP port, so nothing here touches the UPS itself and
nothing needs a driver. NUT listens on 3493 and speaks lines of text; apcupsd's
network information server listens on 3551 and speaks length-prefixed records.
The two describe the same things in different words, so both are turned into
one set of readings, and a panel built against one works against the other.

Both daemons listen only on localhost until told otherwise. A UPS attached to
another machine needs LISTEN in upsd.conf, or NISIP in apcupsd.conf, changed
first, and the details below say so because that is nearly always the problem.
"""
from __future__ import annotations

import re
import socket
import struct
from dataclasses import dataclass

from .base import Probe, Sensor, parse_number, parse_unit

TIMEOUT = 4.0
NUT_PORT = 3493
APCUPSD_PORT = 3551
MAX_LINES = 4000         # a real UPS has a few hundred variables at most
MAX_LINE = 4096

# Readings both daemons provide, under the names each gives them.
# (reading, NUT variable, apcupsd key, name, kind, unit)
COMMON = (
    ("battery_charge", "battery.charge", "BCHARGE", "Battery charge", "Battery", "%"),
    ("load", "ups.load", "LOADPCT", "Load", "Load", "%"),
    ("input_voltage", "input.voltage", "LINEV", "Input voltage", "Voltage", " V"),
    ("output_voltage", "output.voltage", "OUTPUTV", "Output voltage", "Voltage", " V"),
    ("battery_voltage", "battery.voltage", "BATTV", "Battery voltage", "Voltage", " V"),
)

# apcupsd writes its status as words. NUT's flags are the common language here
# because they are the finer grained of the two.
APC_FLAGS = {
    "ONLINE": "OL", "ONBATT": "OB", "LOWBATT": "LB", "CHARGING": "CHRG",
    "DISCHARGING": "DISCHRG", "REPLACEBATT": "RB", "OVERLOAD": "OVER",
    "CAL": "CAL", "BOOST": "BOOST", "TRIM": "TRIM", "SHUTTING DOWN": "FSD",
}

# A NUT value is a bare number; an apcupsd one is a number and a unit word,
# "230.0 Volts". Anything else, a date or a serial number, is not a reading,
# however much parse_number could find a number in it.
_NUMERIC = re.compile(r"^\s*[-+]?\d+(?:[.,]\d+)?\s*[A-Za-z%]*\s*$")
_VAR = re.compile(r'^VAR\s+(\S+)\s+(\S+)\s+"(.*)"\s*$')


class UpsError(Exception):
    """A refusal from the daemon, already worded for the settings page."""


@dataclass(slots=True)
class Address:
    protocol: str        # "nut" or "apcupsd"
    host: str
    port: int
    ups: str = ""        # NUT only: which UPS, when upsd has several


def parse_address(base: str) -> Address:
    """Read any of the ways people write a UPS address.

    nut://host:3493/ups, host:3493/ups, host/ups, ups@host, apcupsd://host:3551
    and host:3551. Port 3551 means apcupsd whatever the scheme, because nothing
    else listens there.
    """
    raw = (base or "").strip() or "localhost"
    protocol = ""
    low = raw.lower()
    for scheme, name in (("nut://", "nut"), ("apcupsd://", "apcupsd"),
                         ("apc://", "apcupsd"), ("tcp://", "")):
        if low.startswith(scheme):
            raw, protocol = raw[len(scheme):], name
            break
    hostport, _, ups = raw.partition("/")
    # upsc writes a UPS as ups@host[:port], so people paste it that way.
    if "@" in hostport and not ups:
        ups, _, hostport = hostport.partition("@")
    ups = ups.strip().strip("/")
    hostport = hostport.strip()
    port = 0
    if hostport.startswith("["):
        host, _, rest = hostport[1:].partition("]")
        rest = rest.lstrip(":")
        port = int(rest) if rest.isdigit() else 0
    elif hostport.count(":") == 1:
        host, _, rest = hostport.partition(":")
        port = int(rest) if rest.isdigit() else 0
    else:
        host = hostport
    host = host or "localhost"
    if not protocol:
        protocol = "apcupsd" if port == APCUPSD_PORT else "nut"
    if not port:
        port = APCUPSD_PORT if protocol == "apcupsd" else NUT_PORT
    return Address(protocol=protocol, host=host, port=port, ups=ups)


# ------------------------------------------------------------------- status

def status_of(flags: list[str], raw: str) -> tuple[str, float]:
    """A status word for the panel, and 1 on mains or 0 on battery.

    Low battery outranks everything, because it is the one that means the
    machine is about to go off. Charging is only worth saying while on mains.
    """
    found = set(flags)
    value = 1.0 if "OL" in found else 0.0
    if "LB" in found:
        return "low battery", value
    if "OB" in found:
        return "on battery", value
    if "OL" in found and "CHRG" in found:
        return "charging", value
    if "OL" in found:
        return "on mains", value
    return raw.strip().lower(), value


def nut_flags(raw: str) -> list[str]:
    return raw.upper().split()


def apc_flags(raw: str) -> list[str]:
    text = " " + raw.upper().strip() + " "
    flags = []
    # Longest first, so "SHUTTING DOWN" is read before any shorter word in it.
    for word in sorted(APC_FLAGS, key=len, reverse=True):
        if f" {word} " in text:
            flags.append(APC_FLAGS[word])
            text = text.replace(f" {word} ", " ")
    return flags


# ------------------------------------------------------------ the two wires

def _connect(address: Address, timeout: float) -> socket.socket:
    return socket.create_connection((address.host, address.port), timeout=timeout)


class _Lines:
    def __init__(self, sock: socket.socket):
        self._file = sock.makefile("rb")

    def next(self) -> str:
        line = self._file.readline(MAX_LINE)
        if not line:
            raise ConnectionError("the server closed the connection")
        return line.decode("utf-8", "replace").rstrip("\r\n")


def _nut_error(line: str, address: Address, ups: str) -> UpsError:
    code = line[4:].strip().split()[0] if len(line) > 4 else ""
    where = f"{address.host}:{address.port}"
    if code == "ACCESS-DENIED":
        return UpsError(f"NUT at {where} refused this machine (ACCESS-DENIED). "
                        f"Check LISTEN in upsd.conf and any firewall or access "
                        f"rules on that machine.")
    if code == "UNKNOWN-UPS":
        return UpsError(f"NUT at {where} has no UPS called {ups!r}. Leave the "
                        f"name off to use the first one it has.")
    if code == "DATA-STALE":
        return UpsError(f"NUT at {where} has lost touch with the UPS "
                        f"(DATA-STALE). Check the UPS cable and the NUT driver.")
    if code == "DRIVER-NOT-CONNECTED":
        return UpsError(f"NUT at {where} is running, but its driver for the UPS "
                        f"is not. Start it with upsdrvctl start.")
    return UpsError(f"NUT at {where} answered {line.strip()!r}.")


def _nut_list(sock: socket.socket, lines: _Lines, command: str, address: Address,
              ups: str) -> list[str]:
    sock.sendall(f"{command}\n".encode())
    first = lines.next()
    if first.startswith("ERR"):
        raise _nut_error(first, address, ups)
    if not first.startswith("BEGIN LIST"):
        raise UpsError(f"{address.host}:{address.port} did not answer like NUT "
                       f"does. Is this the right port?")
    body: list[str] = []
    end = "END " + first[len("BEGIN "):]
    for _ in range(MAX_LINES):
        line = lines.next()
        if line == end or line.startswith("END LIST"):
            return body
        body.append(line)
    raise UpsError(f"NUT at {address.host}:{address.port} sent far more than any "
                   f"UPS has, so the reply was abandoned.")


def _unquote(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def read_nut(address: Address, timeout: float) -> tuple[str, dict[str, str]]:
    """The UPS's name and every variable upsd knows for it."""
    with _connect(address, timeout) as sock:
        lines = _Lines(sock)
        ups = address.ups
        if not ups:
            listed = _nut_list(sock, lines, "LIST UPS", address, "")
            names = [line.split()[1] for line in listed
                     if line.startswith("UPS ") and len(line.split()) > 1]
            if not names:
                raise UpsError(f"NUT at {address.host}:{address.port} answered, "
                               f"but has no UPS set up in ups.conf.")
            ups = names[0]
        variables: dict[str, str] = {}
        for line in _nut_list(sock, lines, f"LIST VAR {ups}", address, ups):
            m = _VAR.match(line)
            if m:
                variables[m.group(2)] = _unquote(m.group(3))
        try:
            sock.sendall(b"LOGOUT\n")
        except OSError:
            pass      # leaving politely is a courtesy, not part of the answer
        return ups, variables


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("the server closed the connection")
        data += chunk
    return data


def read_apcupsd(address: Address, timeout: float) -> dict[str, str]:
    """Every KEY : value line of apcupsd's status report."""
    with _connect(address, timeout) as sock:
        sock.sendall(struct.pack(">H", 6) + b"status")
        values: dict[str, str] = {}
        for _ in range(MAX_LINES):
            (size,) = struct.unpack(">H", _recv_exact(sock, 2))
            if size == 0:
                return values
            record = _recv_exact(sock, size).decode("utf-8", "replace")
            key, sep, value = record.partition(":")
            if sep:
                values[key.strip().upper()] = value.strip()
        raise UpsError(f"apcupsd at {address.host}:{address.port} sent far more "
                       f"than a status report, so the reply was abandoned.")


# ------------------------------------------------------------- the readings

def _number(text: str | None) -> float | None:
    if text is None or not _NUMERIC.match(text):
        return None
    return parse_number(text)


def readings(protocol: str, values: dict[str, str], where: str) -> list[Sensor]:
    """The same readings whichever daemon answered.

    A reading the UPS does not report is left out rather than shown as zero:
    a cheap UPS with no output voltage sensor is not supplying 0 V.
    """
    nut = protocol == "nut"
    sensors: list[Sensor] = []
    for key, nut_var, apc_key, name, kind, unit in COMMON:
        n = _number(values.get(nut_var if nut else apc_key))
        if n is not None:
            sensors.append(Sensor(id=f"/ups/{key}", name=name, kind=kind,
                                  value=n, unit=unit, where=where))

    runtime = _number(values.get("battery.runtime" if nut else "TIMELEFT"))
    if runtime is not None:
        # NUT counts seconds and apcupsd minutes. Minutes is what a person
        # reading a panel wants to know: how long until it goes off.
        minutes = runtime / 60.0 if nut else runtime
        sensors.append(Sensor(id="/ups/runtime_minutes", name="Runtime left",
                              kind="Time", value=round(minutes, 1), unit=" min",
                              where=where))

    raw_status = values.get("ups.status" if nut else "STATUS")
    if raw_status is not None:
        flags = nut_flags(raw_status) if nut else apc_flags(raw_status)
        text, value = status_of(flags, raw_status)
        sensors.append(Sensor(id="/ups/status", name="Status", kind="Status",
                              value=value, where=where, text=text))

    if nut:
        model = values.get("ups.model") or values.get("device.model") or ""
        maker = values.get("ups.mfr") or values.get("device.mfr") or ""
        if maker and model and not model.lower().startswith(maker.lower()):
            model = f"{maker} {model}"
    else:
        model = values.get("MODEL", "")
    if model.strip():
        sensors.append(Sensor(id="/ups/model", name="Model", kind="Model",
                              value=0.0, where=where, text=model.strip()))

    # Everything else a UPS offers, so a panel can show the one reading this
    # list did not think of: temperature, frequency, a battery's age in days.
    used = {c[1] if nut else c[2] for c in COMMON}
    used |= {"battery.runtime", "ups.status"} if nut else {"TIMELEFT", "STATUS"}
    for key in sorted(values):
        if key in used:
            continue
        n = _number(values[key])
        if n is None:
            continue
        sensors.append(Sensor(id=f"/ups/raw/{key if nut else key.lower()}",
                              name=key, kind="Reading", value=n,
                              unit=parse_unit(values[key]), where=where))
    return sensors


@dataclass
class UpsConnector:
    """A UPS, read from NUT or apcupsd on this machine or another."""

    base: str = "localhost:3493"
    timeout: float = TIMEOUT

    def probe(self) -> Probe:
        try:
            address = parse_address(self.base)
        except Exception:
            return Probe(detail="Give the UPS server's address, for example "
                                "localhost:3493 for NUT or localhost:3551 for apcupsd.")
        where = f"{address.host}:{address.port}"
        daemon = "NUT" if address.protocol == "nut" else "apcupsd"
        try:
            if address.protocol == "nut":
                ups, values = read_nut(address, self.timeout)
                label = ups
            else:
                values = read_apcupsd(address, self.timeout)
                label = values.get("UPSNAME") or "apcupsd"
        except UpsError as e:
            return Probe(detail=str(e))
        except ConnectionRefusedError:
            config = "LISTEN in upsd.conf" if daemon == "NUT" else "NISIP in apcupsd.conf"
            return Probe(detail=f"Nothing is answering at {where}. Is {daemon} "
                                f"running? On another machine it also needs "
                                f"{config} set to listen beyond localhost.")
        except (TimeoutError, socket.timeout):
            return Probe(detail=f"No answer from {where} within "
                                f"{self.timeout:.0f}s. Check the address and "
                                f"any firewall between here and there.")
        except socket.gaierror:
            return Probe(detail=f"Cannot find a machine called {address.host}.")
        except Exception as e:
            return Probe(detail=f"Could not read the UPS at {where}: {e}")

        sensors = readings(address.protocol, values, label)
        if not sensors:
            return Probe(detail=f"{daemon} at {where} answered, but reported "
                                f"nothing about the UPS.")
        return Probe(ok=True, sensors=sensors,
                     detail=f"{daemon} at {where}, UPS {label}: "
                            f"{len(sensors)} readings.")
