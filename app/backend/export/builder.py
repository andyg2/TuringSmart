"""Build a standalone executable for one panel.

Only what the panel actually uses is embedded: its document, its images, and
the specific font files it references, not the whole 9 MB font library. The
result needs no sidecar files.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ...backend.model.layers import ImageLayer, RadialLayer, TextLayer
from ...backend.model.panel import Panel
from ..render import paint

ROOT = Path(__file__).resolve().parents[3]
DIST = ROOT / "dist"
_SAFE_NAME = re.compile(r"[^A-Za-z0-9 _-]")


def safe_name(name: str) -> str:
    cleaned = _SAFE_NAME.sub("", name).strip() or "Panel"
    return cleaned[:48]


def referenced_fonts(panel: Panel) -> set[str]:
    """Font paths the panel actually uses, relative to assets/fonts."""
    fonts: set[str] = set()
    for layer in panel.layers:
        if isinstance(layer, TextLayer):
            fonts.add(layer.font)
        if isinstance(layer, RadialLayer) and layer.text is not None:
            fonts.add(layer.text.font)
    return fonts


def referenced_images(panel: Panel) -> set[str]:
    """Image sources that can be embedded.

    A slideshow pointing at a folder is deliberately left out: the whole point
    of a picture frame is adding photos without rebuilding, and a holiday folder
    would make the exe enormous. Those stay as a path the runtime reads at
    startup, which is the one case where the exe is not fully self-contained.
    """
    out: set[str] = set()
    for layer in panel.layers:
        if not isinstance(layer, ImageLayer):
            continue
        if Path(layer.source).is_absolute() or layer.interval > 0:
            continue
        out.add(layer.source)
    return out


def external_sources(panel: Panel) -> list[str]:
    """Sources the exe will read from disk rather than carry inside itself."""
    return sorted({layer.source for layer in panel.layers
                   if isinstance(layer, ImageLayer)
                   and (Path(layer.source).is_absolute() or layer.interval > 0)})


@dataclass
class BuildResult:
    exe: Path
    size: int
    seconds: float
    fonts: list[str]
    images: list[str]
    log_tail: str
    external: list[str] = field(default_factory=list)


def _write_icon(path: Path) -> None:
    from runtime.tray import make_icon
    make_icon(size=256).save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])


def build(panel: Panel, name: str, *, source_dir: Path, console: bool = False,
          onefile: bool = True) -> BuildResult:
    """Stage the panel and run PyInstaller. Returns the finished exe."""
    exe_name = safe_name(name)
    started = time.monotonic()
    staging = Path(tempfile.mkdtemp(prefix="turingsmart-build-"))
    try:
        panel_dir = staging / "panel"
        fonts_dir = staging / "assets" / "fonts"
        panel_dir.mkdir(parents=True)
        fonts_dir.mkdir(parents=True)

        (panel_dir / "panel.yaml").write_text(panel.to_yaml(), encoding="utf-8")

        images = sorted(referenced_images(panel))
        for rel in images:
            src = (Path(source_dir) / rel).resolve()
            if not src.is_file():
                raise FileNotFoundError(f"image layer references missing file: {rel}")
            dest = panel_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)

        fonts = sorted(referenced_fonts(panel))
        for rel in fonts:
            src = (paint.FONT_DIR / rel).resolve()
            if not src.is_file():
                raise FileNotFoundError(f"panel references missing font: {rel}")
            dest = fonts_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)

        entry = staging / "run_panel.py"
        entry.write_text("from runtime.main import main\n\nif __name__ == '__main__':\n    main()\n",
                         encoding="utf-8")
        icon = staging / "icon.ico"
        _write_icon(icon)

        sep = ";" if sys.platform == "win32" else ":"
        cmd = [
            sys.executable, "-m", "PyInstaller", str(entry),
            "--name", exe_name,
            "--noconfirm", "--clean", "--log-level", "WARN",
            "--paths", str(ROOT),
            "--distpath", str(DIST),
            "--workpath", str(staging / "build"),
            "--specpath", str(staging),
            "--icon", str(icon),
            # skia-python imports numpy lazily, so PyInstaller cannot see it.
            # Without this the exe builds happily and dies on first run.
            "--hidden-import", "numpy",
            "--hidden-import", "pystray._win32",
            "--add-data", f"{panel_dir}{sep}panel",
            "--add-data", f"{staging / 'assets'}{sep}assets",
            "--exclude-module", "tkinter",
            "--exclude-module", "unittest",
            "--exclude-module", "pytest",
            "--exclude-module", "fastapi",
            "--exclude-module", "uvicorn",
            "--exclude-module", "starlette",
        ]
        cmd.append("--onefile" if onefile else "--onedir")
        cmd.append("--console" if console else "--windowed")

        DIST.mkdir(exist_ok=True)
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-25:])
        exe = DIST / f"{exe_name}.exe"
        if proc.returncode != 0 or not exe.is_file():
            raise RuntimeError(f"PyInstaller failed (exit {proc.returncode}):\n{tail}")

        return BuildResult(exe=exe, size=exe.stat().st_size,
                           seconds=round(time.monotonic() - started, 1),
                           fonts=fonts, images=images, log_tail=tail,
                           external=external_sources(panel))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
