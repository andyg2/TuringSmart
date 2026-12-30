"""The distributable editor: the appended-panel format, building from a
player, and the launcher's own self-check."""
from __future__ import annotations

import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from runtime import bundle

ROOT = Path(__file__).resolve().parents[1]


def test_a_payload_round_trips(tmp_path):
    exe = tmp_path / "player.exe"
    exe.write_bytes(b"MZ" + os.urandom(5000))
    assert bundle.read_payload(exe) is None
    bundle.append_payload(exe, b"PK-zip-bytes")
    assert bundle.read_payload(exe) == b"PK-zip-bytes"


def test_a_damaged_trailer_is_no_payload(tmp_path):
    exe = tmp_path / "player.exe"
    exe.write_bytes(b"MZ" + (10**12).to_bytes(8, "little") + bundle.MAGIC)
    assert bundle.read_payload(exe) is None


def test_building_from_a_player_appends_the_whole_panel(tmp_path, monkeypatch):
    from app.backend.export import builder
    from app.backend.model.panel import Panel

    monkeypatch.setattr(builder, "DIST", tmp_path / "out")
    monkeypatch.setenv("TURINGSMART_SETTINGS", str(tmp_path / "settings.json"))
    player = tmp_path / "TuringSmartPlayer.exe"
    player.write_bytes(b"MZ" + b"\0" * 4096)
    panel = Panel.from_yaml((ROOT / "examples" / "minimal.panel.yaml").read_text(encoding="utf-8"))

    r = builder.build_from_player(panel, "Mine", source_dir=ROOT / "examples", player=player)

    assert r.exe.name == "Mine.exe" and r.exe.read_bytes().startswith(player.read_bytes())
    names = zipfile.ZipFile(io.BytesIO(bundle.read_payload(r.exe))).namelist()
    assert "panel/panel.yaml" in names and "settings.json" in names
    assert any(n.startswith("assets/fonts/") for n in names)
    assert len([n for n in names if n.startswith("assets/fonts/")]) == len(r.fonts)


def test_unpacking_never_writes_outside_the_bundle(tmp_path, monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("panel/panel.yaml", "x")
        z.writestr("../escaped.txt", "no")
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"MZ")
    bundle.append_payload(exe, buf.getvalue())
    root = tmp_path / "meipass"
    root.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(root), raising=False)
    assert bundle.unpack_payload()
    assert (root / "panel" / "panel.yaml").read_text() == "x"
    assert not (tmp_path / "escaped.txt").exists()


def test_the_launcher_starts_serves_and_stops(tmp_path):
    """The same check CI runs against the frozen exe, run from source."""
    env = {**os.environ, "TURINGSMART_HOME": str(tmp_path),
           "TURINGSMART_SETTINGS": str(tmp_path / "settings.json")}
    p = subprocess.run([sys.executable, "-m", "app.launcher", "--check", "--port", "8797",
                        "--log", str(tmp_path / "check.log")],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    log = (tmp_path / "check.log").read_text(encoding="utf-8")
    assert p.returncode == 0, log
    assert "self-check passed" in log
