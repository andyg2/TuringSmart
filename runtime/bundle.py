"""Locating the panel and its assets, whether frozen into an exe or not."""
from __future__ import annotations

import sys
from pathlib import Path


def bundle_dir() -> Path:
    """Directory holding bundled data.

    PyInstaller unpacks a onefile exe into a temporary folder and points
    sys._MEIPASS at it. Running from source, this is the repository root.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def panel_dir() -> Path:
    return bundle_dir() / "panel"


def asset_dir() -> Path:
    return bundle_dir() / "assets"


def panel_file() -> Path:
    """The embedded panel document. Everything travels inside the exe."""
    d = panel_dir()
    for name in ("panel.yaml", "panel.panel.yaml"):
        if (d / name).is_file():
            return d / name
    matches = sorted(d.glob("*.yaml"))
    if not matches:
        raise FileNotFoundError(f"no panel document found in {d}")
    return matches[0]
