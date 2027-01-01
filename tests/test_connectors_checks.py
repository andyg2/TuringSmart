"""The status checks: is each target up, how quickly, and what went wrong.

Everything is served from this machine: a small web server that answers 200 or
500, a socket that listens, a port nothing listens on, and a socket that
accepts and then says nothing, which is what a hung web server looks like.
"""
from __future__ import annotations

import importlib
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.backend.sensors.connectors.checks import (
    MAX_TARGETS, CheckConnector, parse_targets, slug, summary,
)


def _readings(probe) -> dict:
    return {s.id: s for s in probe.sensors}


@pytest.fixture
def web():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code = 500 if self.path.startswith("/broken") else 200
            self.send_response(code)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def listening():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(64)
    yield s.getsockname()[1]
    s.close()


@pytest.fixture
def silent():
    """Accepts connections and never answers them."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)
    held = []
    stop = threading.Event()

    def accept():
        s.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(s.accept()[0])
            except OSError:
                pass

    threading.Thread(target=accept, daemon=True).start()
    yield s.getsockname()[1]
    stop.set()
    for c in held:
        c.close()
    s.close()


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_a_page_that_answers_is_up_and_a_server_error_is_down(web):
    probe = CheckConnector(f"Site={web}/, Broken={web}/broken").probe()
    r = _readings(probe)
    assert probe.ok
    assert r["/check/site/up"].value == 1 and r["/check/site/up"].text == "up"
    assert r["/check/site/status"].value == 200
    assert r["/check/site/ms"].value > 0
    assert r["/check/broken/up"].value == 0 and r["/check/broken/up"].text == "down"
    assert r["/check/broken/status"].value == 500
    assert r["/check/broken/ms"].value == 0


def test_a_listening_port_is_up_and_a_closed_one_is_refused(listening):
    closed = _closed_port()
    # Windows retries a refused connection for about two seconds before
    # giving up, so the timeout here leaves room for that.
    probe = CheckConnector(f"open=127.0.0.1:{listening}, shut=127.0.0.1:{closed}",
                           timeout=4.0).probe()
    r = _readings(probe)
    assert r["/check/open/up"].value == 1
    assert r["/check/open/status"].text == "open"
    assert r["/check/shut/up"].value == 0
    assert r["/check/shut/status"].text == "refused"
    assert r["/check/shut/ms"].value == 0


def test_a_server_that_never_answers_is_a_timeout(silent):
    started = time.perf_counter()
    probe = CheckConnector(f"Hung=http://127.0.0.1:{silent}/", timeout=0.5).probe()
    assert time.perf_counter() - started < 3
    r = _readings(probe)
    assert r["/check/hung/up"].value == 0
    assert r["/check/hung/status"].text == "timeout"


def test_everything_down_is_still_a_reading_not_a_failure(silent):
    """A status wall must go red when everything is down, not vanish."""
    probe = CheckConnector(f"a=http://127.0.0.1:{silent}/, b=http://127.0.0.1:{silent}/x",
                           timeout=0.5).probe()
    assert probe.ok
    r = _readings(probe)
    assert r["/check/down_count"].value == 2
    assert r["/check/summary"].text == "2 of 2 down: a, b"


def test_targets_are_named_with_and_without_a_prefix():
    targets = parse_targets("NAS=192.168.1.10:445\nhttps://Example.COM/status?a=b, "
                            "router.local, [::1]:22, printer.lan:9100")
    names = [t.name for t in targets]
    assert names == ["nas", "example_com", "router_local", "1", "printer_lan"]
    nas, site, router, v6, printer = targets
    assert (nas.host, nas.port, nas.label) == ("192.168.1.10", 445, "NAS")
    assert site.url == "https://Example.COM/status?a=b"
    assert (router.host, router.port) == ("router.local", 443)
    assert (v6.host, v6.port) == ("::1", 22)
    assert printer.port == 9100


def test_two_targets_on_one_host_do_not_share_readings():
    names = [t.name for t in parse_targets("nas:22, nas:445, nas:80")]
    assert names == ["nas", "nas_2", "nas_3"]


def test_the_name_is_made_safe_for_a_binding_path():
    assert slug("My NAS (upstairs)") == "my_nas__upstairs"
    assert slug("192.168.1.10") == "192_168_1_10"
    assert slug("***") == "target"


def test_the_summary_reads_like_a_sentence():
    assert summary([], 5) == "all 5 up"
    assert summary(["nas", "printer"], 5) == "2 of 5 down: nas, printer"
    assert summary([], 1) == "up"
    assert summary(["nas"], 1) == "down: nas"


def test_the_totals_add_up(web, listening):
    closed = _closed_port()
    probe = CheckConnector(f"{web}/, 127.0.0.1:{listening}, gone=127.0.0.1:{closed}",
                           timeout=4.0).probe()
    r = _readings(probe)
    assert r["/check/total"].value == 3
    assert r["/check/up_count"].value == 2
    assert r["/check/down_count"].value == 1
    assert r["/check/summary"].text == "1 of 3 down: gone"
    assert "2 of 3 up" in probe.detail


def test_no_targets_is_refused_with_an_example():
    for base in ("", " , ,", "http://", "host:notaport"):
        probe = CheckConnector(base).probe()
        assert not probe.ok
        assert "for example" in probe.detail


def test_only_so_many_targets_are_checked(listening):
    base = ", ".join(f"t{i}=127.0.0.1:{listening}" for i in range(MAX_TARGETS + 6))
    probe = CheckConnector(base).probe()
    r = _readings(probe)
    assert r["/check/total"].value == MAX_TARGETS
    assert f"/check/t{MAX_TARGETS - 1}/up" in r
    assert f"/check/t{MAX_TARGETS}/up" not in r
    assert "6 more were left out" in probe.detail


def test_targets_are_checked_at_once_not_one_after_another(silent):
    base = ", ".join(f"h{i}=http://127.0.0.1:{silent}/{i}" for i in range(6))
    started = time.perf_counter()
    CheckConnector(base, timeout=0.5).probe()
    assert time.perf_counter() - started < 2.5


def test_an_address_that_is_not_the_web_is_not_fetched():
    """Only http and https go through open_url; a file:// must not read a file."""
    assert parse_targets("file:///c:/windows/win.ini") == [] or \
        all(not t.url for t in parse_targets("file:///c:/windows/win.ini"))


def test_imports_without_windows(monkeypatch):
    import ctypes

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    monkeypatch.delattr(ctypes, "windll", raising=False)
    name = "app.backend.sensors.connectors.checks"
    sys.modules.pop(name, None)
    importlib.import_module(name)
