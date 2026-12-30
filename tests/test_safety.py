"""The checks on what arrives from outside: other web pages, panel files from
someone else, and the replies of data sources."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.backend.main import app
from app.backend.model.panel import Panel
from app.backend.safety import format_problem, is_remote_path, plain_name, relative_inside
from app.backend.sensors.base import Reading
from tests.test_connectors_network import stand  # noqa: F401  (the fixture)

client = TestClient(app)


def _panel(**layer):
    base = {"type": "text", "id": "t", "at": {"x": 0, "y": 0}, "text": "x"}
    return {"canvas": {"size": '3.5"'}, "layers": [{**base, **layer}]}


# ------------------------------------------------------------ other web pages

def test_a_request_for_another_host_is_refused():
    """DNS rebinding: the attacker's page points its own domain at 127.0.0.1."""
    r = client.get("/api/settings", headers={"host": "evil.example:8765"})
    assert r.status_code == 421


def test_a_change_sent_from_another_site_is_refused():
    r = client.post("/api/settings/test", headers={"origin": "http://evil.example"},
                    json={"kind": "json-http", "url": "http://127.0.0.1:1/"})
    assert r.status_code == 403


def test_the_editor_s_own_page_can_still_make_changes():
    r = client.post("/api/settings/test", headers={"origin": "http://testserver"},
                    json={"kind": "json-http", "url": "http://127.0.0.1:1/"})
    assert r.status_code == 200


def test_an_oversized_request_is_refused_before_it_is_read():
    r = client.post("/api/frame", content=b"{}",
                    headers={"content-length": str(200 * 1024 * 1024),
                             "content-type": "application/json"})
    assert r.status_code == 413


# ------------------------------------------------------------------ names

@pytest.mark.parametrize("name", [
    "..\\..\\x.panel.yaml", "../x.panel.yaml", "\\\\evil\\s\\x.panel.yaml",
    "C:x.panel.yaml", "a/b.panel.yaml"])
def test_an_example_name_cannot_leave_the_examples_folder(name):
    """Refused before the filesystem sees it: resolving \\\\host\\share already
    contacts the host, and Windows offers it the login's password hash."""
    assert not plain_name(name)
    assert client.get(f"/api/examples/{name}").status_code in (400, 404)


def test_an_ordinary_example_still_opens():
    assert client.get("/api/examples/minimal.panel.yaml").status_code == 200


def test_a_font_family_cannot_name_a_share():
    r = client.get("/api/fonts/file/%5C%5Cevil%5Cs/x.ttf")
    assert r.status_code in (400, 404)


# ------------------------------------------------------ panels from elsewhere

@pytest.mark.parametrize("font", ["../../secret.ttf", "C:/Windows/Fonts/x.ttf",
                                  "\\\\evil\\s\\x.ttf", "roboto/notes.txt"])
def test_a_panel_cannot_name_a_font_outside_the_font_folder(font):
    with pytest.raises(Exception):
        Panel.model_validate(_panel(font=font))


@pytest.mark.parametrize("source", ["\\\\evil\\share\\a.png", "//evil/share/a.png",
                                    "http://evil.example/a.png"])
def test_a_panel_cannot_draw_a_picture_from_the_network(source):
    with pytest.raises(Exception):
        Panel.model_validate({"canvas": {"size": '3.5"'}, "layers": [
            {"type": "image", "id": "i", "at": {"x": 0, "y": 0}, "source": source}]})


def test_a_local_picture_is_still_fine():
    Panel.model_validate({"canvas": {"size": '3.5"'}, "layers": [
        {"type": "image", "id": "i", "at": {"x": 0, "y": 0}, "source": "D:/Photos/cat.jpg"}]})


@pytest.mark.parametrize("bad", [
    {"canvas": {"width": 100000, "height": 100000}},
    {"layers": [{"type": "linegraph", "id": "g", "at": {"x": 0, "y": 0},
                 "size": {"w": 10, "h": 10}, "bind": "cpu.percent",
                 "stroke": {"width": 1, "fill": "#fff"}, "history": 10**9}]},
    {"layers": [{"type": "radial", "id": "r", "at": {"x": 0, "y": 0}, "radius": 10,
                 "thickness": 2, "bind": "cpu.percent", "segments": 10**9}]},
])
def test_a_panel_cannot_ask_for_gigabytes(bad):
    doc = {"canvas": {"size": '3.5"'}, "layers": []}
    doc.update(bad)
    with pytest.raises(Exception):
        Panel.model_validate(doc)


# ---------------------------------------------------------------- formats

@pytest.mark.parametrize("spec", ["{value:>500000000}", "{value.__class__}",
                                  "{value:{unit}}", "{0}", "x" * 300])
def test_a_dangerous_format_is_refused(spec):
    assert format_problem(spec)


@pytest.mark.parametrize("spec", ["{value:.0f}{unit}", "{value:>8.2f}", "{text}",
                                  "CPU {value:.1f} %", "{value:,.0f}"])
def test_ordinary_formats_are_fine(spec):
    assert format_problem(spec) is None


def test_a_huge_width_draws_the_plain_value_at_once():
    t0 = time.perf_counter()
    assert Reading(value=4.0).formatted("{value:>500000000}") == "4.0"
    assert time.perf_counter() - t0 < 0.1


def test_the_format_preview_does_not_build_a_huge_string():
    r = client.get("/api/format", params={"spec": "{value:>500000000}", "path": "cpu.percent"})
    assert r.status_code == 200 and len(r.text) < 1000


# ------------------------------------------------------------- data sources

def test_a_source_address_cannot_read_a_local_file(tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text('{"password": 1234}')
    from app.backend.sensors.connectors.jsonhttp import JsonHttpConnector

    probe = JsonHttpConnector(url=secret.as_uri()).probe()
    assert not probe.ok
    assert all("1234" not in str(s.value) for s in probe.sensors)


def test_a_huge_reply_is_refused(stand):
    from app.backend.sensors.connectors.jsonhttp import JsonHttpConnector

    s = stand({"/big": (200, {"x": "y" * (9 * 1024 * 1024)})})
    probe = JsonHttpConnector(url=s.url + "/big").probe()
    assert not probe.ok


def test_path_helpers():
    assert is_remote_path("\\\\host\\share") and is_remote_path("https://x")
    assert not is_remote_path("C:/a.png") and not is_remote_path("library/a.png")
    assert relative_inside("roboto/Roboto.ttf")
    assert not relative_inside("../x") and not relative_inside("C:/x") and not relative_inside("/x")
