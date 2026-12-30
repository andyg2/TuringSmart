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


def test_the_export_dialog_warns_that_elevation_does_not_read_temperature():
    """The obvious hope. Left unsaid, someone ships an elevated build and is
    no better off, having paid a prompt on every launch for it."""
    html = (ROOT / "app" / "frontend" / "index.html").read_text(encoding="utf-8")
    assert 'id="export-admin"' in html
    note = html[html.index('id="export-admin-note"'):]
    note = note[:note.index("</p>")].lower()
    assert "not" in note and "driver" in note
    assert "prompt" in note, "the cost of elevation was not stated"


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
