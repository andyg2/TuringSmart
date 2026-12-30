"""Where the editor reads its own files from, and where it writes the user's.

Running from source both are the repository. Frozen into the editor exe they
split: the program's files (the page, the examples, the fonts) are unpacked
into a temporary folder that vanishes on exit, while panels, pictures,
settings and built apps must survive, so they go to Documents\\TuringSmart.
The launcher sets the environment variables below before anything imports
this; tests can set them too.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]


def _resources() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else _REPO


RESOURCES = Path(os.environ.get("TURINGSMART_RESOURCES") or _resources())
DATA = Path(os.environ.get("TURINGSMART_HOME") or _REPO)

FRONTEND = RESOURCES / "app" / "frontend"
EXAMPLES = RESOURCES / "examples"
PANELS = DATA / "panels"
LIBRARY = DATA / "library"
BUILT = DATA / os.environ.get("TURINGSMART_BUILT", "dist")
PLAYER = RESOURCES / "player" / "TuringSmartPlayer.exe"
