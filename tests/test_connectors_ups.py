"""The UPS connector, against stand-ins for NUT and apcupsd.

Both stand-ins speak just enough of each protocol to say what the connector
does with a given answer: NUT's lines of text, apcupsd's length-prefixed
records, and the refusals each can give.
"""
from __future__ import annotations

import importlib
import socket
import socketserver
import struct
import sys
import threading

import pytest

from app.backend.sensors.connectors.ups import (
    UpsConnector, apc_flags, parse_address, status_of,
)

NUT_VARS = {
    "battery.charge": "87",
    "battery.runtime": "1530",
    "battery.voltage": "13.5",
    "input.voltage": "231.0",
    "output.voltage": "230.0",
    "ups.load": "23",
    "ups.status": "OL CHRG",
    "ups.mfr": "Eaton",
    "ups.model": "5E 850i",
    "ups.temperature": "31.5",
    "ups.serial": "G123 \"A\"",
    "ups.mfr.date": "2020/01/01",
}


class _Nut(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _nut_server(upses: dict[str, dict[str, str]], deny: bool = False):
    seen: list[str] = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            for raw in self.rfile:
                line = raw.decode().strip()
                seen.append(line)
                if deny:
                    self.wfile.write(b"ERR ACCESS-DENIED\n")
                    continue
                if line == "LIST UPS":
                    body = "".join(f'UPS {n} "a UPS"\n' for n in upses)
                    self.wfile.write(f"BEGIN LIST UPS\n{body}END LIST UPS\n".encode())
                elif line.startswith("LIST VAR "):
                    name = line.split()[2]
                    if name not in upses:
                        self.wfile.write(b"ERR UNKNOWN-UPS\n")
                        continue
                    body = "".join(
                        'VAR {} {} "{}"\n'.format(name, k, v.replace('"', '\\"'))
                        for k, v in upses[name].items())
                    self.wfile.write(f"BEGIN LIST VAR {name}\n{body}"
                                     f"END LIST VAR {name}\n".encode())
                elif line == "LOGOUT":
                    self.wfile.write(b"OK Goodbye\n")
                    return

    server = _Nut(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


APC_STATUS = {
    "APC": "001,036,0877",
    "UPSNAME": "office",
    "MODEL": "Back-UPS RS 900G",
    "STATUS": "ONBATT",
    "LINEV": "0.0 Volts",
    "LOADPCT": "15.0 Percent",
    "BCHARGE": "64.0 Percent",
    "TIMELEFT": "22.5 Minutes",
    "BATTV": "26.2 Volts",
    "ITEMP": "29.2 C",
    "DATE": "2027-01-01 10:00:00 +0800",
}


def _apc_server(status: dict[str, str]):
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            head = self.request.recv(2)
            (size,) = struct.unpack(">H", head)
            assert self.request.recv(size) == b"status"
            for key, value in status.items():
                record = f"{key:<9}: {value}\n".encode()
                self.request.sendall(struct.pack(">H", len(record)) + record)
            self.request.sendall(struct.pack(">H", 0))

    server = _Nut(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def servers():
    made = []
    yield made
    for s in made:
        s.shutdown()
        s.server_close()


def _readings(probe) -> dict:
    return {s.id: s for s in probe.sensors}


def test_nut_is_read_and_normalised(servers):
    server, seen = _nut_server({"eaton": NUT_VARS})
    servers.append(server)
    probe = UpsConnector(f"127.0.0.1:{server.server_address[1]}").probe()
    assert probe.ok, probe.detail
    r = _readings(probe)
    assert r["/ups/battery_charge"].value == 87 and r["/ups/battery_charge"].unit == "%"
    assert r["/ups/runtime_minutes"].value == 25.5
    assert r["/ups/load"].value == 23
    assert r["/ups/input_voltage"].value == 231.0 and r["/ups/input_voltage"].unit == " V"
    assert r["/ups/output_voltage"].value == 230.0
    assert r["/ups/battery_voltage"].value == 13.5
    assert r["/ups/status"].text == "charging" and r["/ups/status"].value == 1
    assert r["/ups/model"].text == "Eaton 5E 850i"
    assert "eaton" in probe.detail
    # The first UPS was found by asking, then the connection was closed politely.
    assert seen[0] == "LIST UPS" and seen[-1] == "LOGOUT"


def test_every_other_numeric_nut_variable_is_passed_through(servers):
    server, _ = _nut_server({"eaton": NUT_VARS})
    servers.append(server)
    r = _readings(UpsConnector(f"nut://127.0.0.1:{server.server_address[1]}/eaton").probe())
    assert r["/ups/raw/ups.temperature"].value == 31.5
    # A serial number or a date is not a reading, whatever digits are in it.
    assert "/ups/raw/ups.serial" not in r
    assert "/ups/raw/ups.mfr.date" not in r
    # Nor is anything already read under its proper name shown twice.
    assert "/ups/raw/battery.charge" not in r


def test_a_named_ups_is_asked_for_directly(servers):
    server, seen = _nut_server({"first": {"ups.status": "OL"}, "second": NUT_VARS})
    servers.append(server)
    probe = UpsConnector(f"127.0.0.1:{server.server_address[1]}/second").probe()
    assert _readings(probe)["/ups/battery_charge"].value == 87
    assert seen[0] == "LIST VAR second"


def test_an_unknown_ups_says_so(servers):
    server, _ = _nut_server({"eaton": NUT_VARS})
    servers.append(server)
    probe = UpsConnector(f"127.0.0.1:{server.server_address[1]}/nosuch").probe()
    assert not probe.ok
    assert "no UPS called 'nosuch'" in probe.detail


def test_access_denied_says_where_to_look(servers):
    server, _ = _nut_server({"eaton": NUT_VARS}, deny=True)
    servers.append(server)
    probe = UpsConnector(f"127.0.0.1:{server.server_address[1]}").probe()
    assert not probe.ok
    assert "ACCESS-DENIED" in probe.detail and "upsd.conf" in probe.detail


def test_a_nut_with_no_ups_set_up_says_so(servers):
    server, _ = _nut_server({})
    servers.append(server)
    probe = UpsConnector(f"127.0.0.1:{server.server_address[1]}").probe()
    assert not probe.ok and "ups.conf" in probe.detail


def test_apcupsd_is_read_into_the_same_readings(servers):
    server = _apc_server(APC_STATUS)
    servers.append(server)
    probe = UpsConnector(f"apcupsd://127.0.0.1:{server.server_address[1]}").probe()
    assert probe.ok, probe.detail
    r = _readings(probe)
    assert r["/ups/battery_charge"].value == 64.0
    assert r["/ups/runtime_minutes"].value == 22.5
    assert r["/ups/load"].value == 15.0
    assert r["/ups/input_voltage"].value == 0.0
    assert r["/ups/battery_voltage"].value == 26.2
    assert r["/ups/status"].text == "on battery" and r["/ups/status"].value == 0
    assert r["/ups/model"].text == "Back-UPS RS 900G"
    assert r["/ups/raw/itemp"].value == 29.2
    assert "/ups/raw/date" not in r
    assert "/ups/output_voltage" not in r, "a reading the UPS lacks is not zero"
    assert "office" in probe.detail


def test_a_refused_connection_says_what_to_check():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    probe = UpsConnector(f"127.0.0.1:{port}").probe()
    assert not probe.ok
    assert "Is NUT running" in probe.detail and "LISTEN" in probe.detail


@pytest.mark.parametrize("given, wanted", [
    ("nut://nas:3493/eaton", ("nut", "nas", 3493, "eaton")),
    ("nas:3493/eaton", ("nut", "nas", 3493, "eaton")),
    ("nas/eaton", ("nut", "nas", 3493, "eaton")),
    ("eaton@nas:3494", ("nut", "nas", 3494, "eaton")),
    ("nas", ("nut", "nas", 3493, "")),
    ("", ("nut", "localhost", 3493, "")),
    ("apcupsd://nas", ("apcupsd", "nas", 3551, "")),
    ("apcupsd://nas:3551", ("apcupsd", "nas", 3551, "")),
    ("nas:3551", ("apcupsd", "nas", 3551, "")),
])
def test_an_address_is_read_however_it_was_written(given, wanted):
    a = parse_address(given)
    assert (a.protocol, a.host, a.port, a.ups) == wanted


@pytest.mark.parametrize("flags, raw, wanted", [
    (["OL"], "OL", ("on mains", 1.0)),
    (["OL", "CHRG"], "OL CHRG", ("charging", 1.0)),
    (["OB", "DISCHRG"], "OB DISCHRG", ("on battery", 0.0)),
    (["OB", "DISCHRG", "LB"], "OB DISCHRG LB", ("low battery", 0.0)),
    (["BYPASS"], "BYPASS", ("bypass", 0.0)),
])
def test_status_words(flags, raw, wanted):
    assert status_of(flags, raw) == wanted


def test_apcupsd_status_words_become_flags():
    assert apc_flags("ONLINE") == ["OL"]
    assert sorted(apc_flags("ONLINE LOWBATT")) == ["LB", "OL"]
    assert status_of(apc_flags("ONLINE LOWBATT"), "ONLINE LOWBATT") == ("low battery", 1.0)
    assert apc_flags("ONBATT DISCHARGING") == ["DISCHRG", "OB"] or \
        sorted(apc_flags("ONBATT DISCHARGING")) == ["DISCHRG", "OB"]
    assert "CHRG" not in apc_flags("ONBATT DISCHARGING")


def test_imports_without_windows(monkeypatch):
    import ctypes

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    monkeypatch.delattr(ctypes, "windll", raising=False)
    name = "app.backend.sensors.connectors.ups"
    sys.modules.pop(name, None)
    importlib.import_module(name)
