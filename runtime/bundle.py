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


# ------------------------------------------------------------------ payload
#
# The editor, once frozen into its own exe, cannot run PyInstaller. So it
# carries one prebuilt "player" (this runtime, with no panel in it) and builds
# an app by copying the player and appending the panel to the end of the copy:
#
#     [player exe][zip: panel/, assets/fonts/, settings.json][length:8][MAGIC]
#
# PyInstaller's bootloader finds its own archive by searching back from the end
# of the file, the same way a code-signing certificate can follow it, so the
# appended zip does not disturb it. At start-up the player unpacks the zip into
# its own temporary folder, where everything else already looks.

MAGIC = b"TURINGSMARTPANEL"          # 16 bytes
_TRAILER = 8 + len(MAGIC)
MAX_PAYLOAD = 512 * 1024 * 1024


def read_payload(exe: Path) -> bytes | None:
    """The zip appended to an exe, or None when there is none."""
    try:
        with open(exe, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            if size < _TRAILER:
                return None
            f.seek(size - _TRAILER)
            trailer = f.read(_TRAILER)
            if trailer[8:] != MAGIC:
                return None
            n = int.from_bytes(trailer[:8], "little")
            if not 0 < n <= min(MAX_PAYLOAD, size - _TRAILER):
                return None
            f.seek(size - _TRAILER - n)
            return f.read(n)
    except OSError:
        return None


def append_payload(exe: Path, zip_bytes: bytes) -> None:
    with open(exe, "ab") as f:
        f.write(zip_bytes)
        f.write(len(zip_bytes).to_bytes(8, "little"))
        f.write(MAGIC)


def unpack_payload() -> bool:
    """Unpack an appended panel into the bundle folder. True if there was one.

    Only names inside the folder are written: the zip was made by the editor,
    but an exe can be edited after it was built.
    """
    if not is_frozen():
        return False
    data = read_payload(Path(sys.executable))
    if not data:
        return False
    import io
    import zipfile

    root = bundle_dir().resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            target = (root / info.filename).resolve()
            if not target.is_relative_to(root) or info.is_dir():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(info))
    return True
