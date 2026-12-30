"""Where connector settings live, and how they are read and written.

Kept out of the panel documents on purpose: a panel is a design and should be
shareable, while these are facts about one machine. A panel that reads CPU
temperature should open on a machine that cannot supply it, and simply say so.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = Path(os.environ.get("TURINGSMART_SETTINGS") or (ROOT / "settings.json"))


def path() -> Path:
    """Where settings live, re-read each time.

    Looked up per call rather than fixed at import, so a test can point this
    somewhere harmless. Reading the developer's own settings made one test pass
    or fail depending on whether a monitor happened to be configured.

    In an exported exe the order is: an explicit override, then a file beside
    the exe, then the copy built into it. Beside-the-exe comes first so a build
    can be moved to a machine whose monitor is on a different port without
    rebuilding, while the built-in copy means the usual case needs no files at
    all.
    """
    env = os.environ.get("TURINGSMART_SETTINGS")
    if env:
        return Path(env)

    import sys

    if getattr(sys, "frozen", False):
        beside = Path(sys.executable).resolve().parent / "TuringSmart.settings.json"
        if beside.is_file():
            return beside
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            built_in = Path(meipass) / "settings.json"
            if built_in.is_file():
                return built_in
        return beside
    return SETTINGS

DEFAULTS: dict[str, Any] = {
    "connectors": [],
    # Path to the monitor's own executable. Not used to read anything: it is
    # remembered so the settings page can offer to start it, and so there is
    # one obvious place to record where the vetted copy lives.
    "monitor_path": "",
}


def load() -> dict:
    """Current settings, falling back to defaults rather than raising.

    A corrupt settings file must not stop the editor opening: it would leave no
    way to fix the setting that broke it.
    """
    out = {**DEFAULTS, "connectors": []}
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return out
    except Exception as e:
        out["error"] = f"{path().name} could not be read, so defaults are in use: {e}"
        return out
    if isinstance(raw, dict):
        for key, value in raw.items():
            out[key] = value
    return out


def save(data: dict) -> dict:
    """Write settings, replacing the file atomically.

    Written to a temporary file and moved into place: a half-written settings
    file is the one thing here that could stop the editor starting.
    """
    keep = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(keep, fh, indent=2)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return keep
