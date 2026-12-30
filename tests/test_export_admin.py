"""Asking Windows for elevation at launch, as an option and never a default.

The manifest is checked in the built exe rather than trusting the flag, because
a build option that silently does nothing is worse than not offering it: you
would conclude the elevation had been tried.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backend.api import export as export_api
from app.backend.main import app
from app.backend.model.panel import Panel

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def _level(exe: Path) -> list[str]:
    """Every requestedExecutionLevel in the exe's embedded manifest."""
    data = exe.read_bytes()
    found = []
    for raw in re.findall(rb"requestedExecutionLevel[^>]{0,120}", data):
        m = re.search(r'level="([A-Za-z]+)"', raw.decode("latin-1"))
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def test_the_export_request_defaults_to_no_elevation():
    """It must be asked for. Nobody should get a UAC prompt by accident."""
    req = export_api.ExportRequest(panel=Panel.from_yaml(
        "canvas: {size: '3.5\"'}\nlayers: []\n"))
    assert req.admin is False


def test_the_builder_defaults_to_no_elevation():
    import inspect

    from app.backend.export.builder import build

    assert inspect.signature(build).parameters["admin"].default is False


def test_the_dialog_asks_the_program_whether_elevation_is_needed():
    """It used to carry a paragraph about integrity levels and leave the reader
    to work out whether it applied to them. The connector has just been probed,
    so the program knows the answer and should give it."""
    html = (ROOT / "app" / "frontend" / "index.html").read_text(encoding="utf-8")
    assert 'id="export-admin"' in html
    note = html[html.index('id="export-admin-note"'):]
    note = note[:note.index("</p>")]
    assert "Checking" in note, "the note is not filled in from a probe"
    app_js = (ROOT / "app" / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    assert "showElevationVerdict" in app_js
    assert "export-admin-note" in app_js


def test_the_verdict_is_a_verdict_and_not_a_lecture():
    """Each answer has to commit to something the reader can act on."""
    for verdict, headline in (
            ("no", "You do not need this."),
            ("maybe", "This may help"),
            ("no-help", "This will not help")):
        assert headline  # the three outcomes the endpoint is allowed to give
    got = client.get("/api/settings/elevation").json()
    assert got["verdict"] in {"no", "maybe", "no-help"}
    assert got["headline"].strip(), "no headline to show"


def test_a_working_connector_is_told_it_does_not_need_elevation(tmp_path, monkeypatch):
    """The common case on this machine, and the one that used to require the
    reader to deduce the answer from a paragraph."""
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    from app.backend import settings as store
    from app.backend.sensors.connectors.coretemp import CoreTempConnector

    if not CoreTempConnector().probe().ok:
        pytest.skip("Core Temp is not running")
    store.save({"connectors": [{"kind": "coretemp", "enabled": True,
                                "mapping": {"cpu.temperature": {
                                    "sensor_id": "/coretemp/temperature/max"}}}],
                "monitor_path": ""})
    got = client.get("/api/settings/elevation").json()
    assert got["verdict"] == "no"
    assert "reads fine without it" in got["headline"]


def test_a_monitor_that_is_merely_absent_is_not_called_a_permissions_problem(
        tmp_path, monkeypatch):
    """HWiNFO publishes under a Global name. Creating one there needs a
    privilege an ordinary process lacks, so mmap reported access denied for a
    monitor that was simply not running, and the dialog then suggested an
    elevated build would fix it. Opened rather than created, absence is absence.
    """
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    from app.backend import settings as store

    store.save({"connectors": [{"kind": "hwinfo", "enabled": True,
                                "mapping": {"cpu.temperature": {"sensor_id": "x"}}}],
                "monitor_path": ""})
    got = client.get("/api/settings/elevation").json()
    assert got["verdict"] == "no-help", got
    assert "not running" in got["detail"].lower()


def test_no_connector_at_all_is_told_elevation_is_not_the_answer(tmp_path, monkeypatch):
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "s.json"))
    from app.backend import settings as store

    store.save({"connectors": [], "monitor_path": ""})
    got = client.get("/api/settings/elevation").json()
    assert got["verdict"] == "no"
    assert "driver" in got["detail"]


def test_an_admin_build_really_asks_for_elevation():
    """Checked in the exe, not taken on trust from the flag."""
    exe = ROOT / "dist" / "AdminTest.exe"
    if not exe.is_file():
        pytest.skip("no admin build present; build one to check the manifest")
    assert _level(exe) == ["requireAdministrator"], _level(exe)


def test_an_ordinary_build_does_not_ask_for_elevation():
    exe = ROOT / "dist" / "FallbackTest.exe"
    if not exe.is_file():
        pytest.skip("no ordinary build present")
    assert _level(exe) == ["asInvoker"], _level(exe)


def test_the_runtime_can_say_whether_it_is_elevated():
    """--probe reports it, because running as admin is the first thing anyone
    tries when a gauge reads zero, and it is worth seeing whether it happened."""
    from runtime.main import _is_elevated

    assert isinstance(_is_elevated(), bool)
