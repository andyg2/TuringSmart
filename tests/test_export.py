"""Export: asset discovery, name safety and the build job endpoint.

Running PyInstaller takes half a minute, so these cover everything up to the
subprocess call. The build itself is exercised by hand against real hardware.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backend.export.builder import referenced_fonts, referenced_images, safe_name
from app.backend.main import app
from app.backend.model.panel import Panel

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


@pytest.fixture(scope="module")
def demo() -> Panel:
    return Panel.from_yaml((ROOT / "examples" / "demo.panel.yaml").read_text(encoding="utf-8"))


def test_only_referenced_fonts_are_collected(demo):
    """The whole 9 MB font library must not end up in every exe."""
    fonts = referenced_fonts(demo)
    assert fonts == {"jetbrains-mono/JetBrainsMono-Bold.ttf"}


def test_referenced_fonts_include_radial_centre_text():
    panel = Panel.from_yaml("""
canvas: {size: '3.5"'}
layers:
  - {type: radial, id: g, at: {x: 10, y: 10}, bind: cpu.percent,
     radius: 30, thickness: 8,
     text: {format: '{value}', font: roboto/Roboto-Regular.ttf}}
  - {type: text, id: t, at: {x: 0, y: 0}, text: hi, font: inter/Inter-Bold.ttf}
""")
    assert referenced_fonts(panel) == {
        "roboto/Roboto-Regular.ttf", "inter/Inter-Bold.ttf"}


def test_referenced_images(demo):
    assert referenced_images(demo) == set()


@pytest.mark.parametrize("raw,expected", [
    ("My Panel", "My Panel"),
    ("../../evil", "evil"),
    ("a/b\\c", "abc"),
    ("", "Panel"),
    ("   ", "Panel"),
    ("Rig <2024>", "Rig 2024"),
])
def test_exe_names_are_safe(raw, expected):
    assert safe_name(raw) == expected


def test_long_names_are_truncated():
    assert len(safe_name("x" * 200)) == 48


def test_export_status_starts_idle_or_finished():
    body = client.get("/api/export").json()
    assert body["state"] in {"idle", "done", "failed", "running"}


def test_export_rejects_an_invalid_panel():
    r = client.post("/api/export", json={"panel": {"layers": "nonsense"}, "name": "X"})
    assert r.status_code == 422
