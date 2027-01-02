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
# Sources described by spec files: the ones shipped with the editor, and the
# person's own. Running from source the two roots are the same folder, so the
# person's go in a folder of their own rather than among the shipped ones.
SPECS = RESOURCES / "specs"
USER_SPECS = DATA / ("my-specs" if DATA.resolve() == RESOURCES.resolve() else "specs")


def home_id(home: Path | None = None) -> str:
    """A short fingerprint of the data folder, safe to answer over HTTP.

    Lets a starting editor tell a second copy of itself, which should just be
    shown, from a different editor on the same port, which it must not hide
    behind. A hash rather than the path, so no user name is handed out.
    """
    import hashlib

    key = str((home or DATA).resolve()).lower().encode("utf-8")
    return hashlib.sha256(key).hexdigest()[:12]
