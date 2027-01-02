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

from ..paths import BUILT as DIST, PLAYER, RESOURCES as ROOT
_SAFE_NAME = re.compile(r"[^A-Za-z0-9 _-]")



IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")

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


def _is_slideshow(layer: ImageLayer, source_dir: Path) -> bool:
    """A folder of photos, which is read at runtime rather than embedded."""
    if layer.interval > 0:
        return True
    path = Path(layer.source)
    if not path.is_absolute():
        path = Path(source_dir) / path
    return path.is_dir()


def plan_images(panel: Panel, source_dir: Path) -> tuple[Panel, dict[str, str], list[str]]:
    """Decide what the exe carries and rewrite the panel to match.

    A single picture is embedded wherever it lives, including outside the repo,
    so the exe stays self-contained. A folder of photos is not: the whole point
    of a picture frame is adding photos without rebuilding, and a holiday folder
    would make the exe enormous, so it stays a path read at startup.

    Returns the rewritten panel, a map of absolute source -> path inside the
    bundle, and the sources left outside it.
    """
    copied: dict[str, str] = {}
    external: list[str] = []
    taken: set[str] = set()
    doc = panel.model_copy(deep=True)

    for layer in doc.layers:
        if not isinstance(layer, ImageLayer):
            continue
        if _is_slideshow(layer, source_dir):
            external.append(layer.source)
            continue
        src = Path(layer.source)
        if not src.is_absolute():
            src = Path(source_dir) / src
        src = src.resolve()
        # Only pictures go into an app that will be copied to other machines.
        # A panel naming some other file, a key or a document, must not get
        # it embedded and handed on.
        if src.suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError(f"{layer.source} is not a picture, so it will not be built in")
        if str(src) in copied:
            layer.source = copied[str(src)]
            continue
        # Two photos from different folders can share a basename, so number
        # the second rather than letting it quietly replace the first.
        stem, suffix = src.stem, src.suffix
        name = f"{stem}{suffix}"
        n = 2
        while name.lower() in taken:
            name = f"{stem}-{n}{suffix}"
            n += 1
        taken.add(name.lower())
        rel = f"images/{name}"
        copied[str(src)] = rel
        layer.source = rel

    return doc, copied, sorted(set(external))


def referenced_images(panel: Panel, source_dir: Path = Path(".")) -> set[str]:
    """Sources that will be embedded, as they appear in the original panel."""
    return {layer.source for layer in panel.layers
            if isinstance(layer, ImageLayer) and not _is_slideshow(layer, source_dir)}


def external_sources(panel: Panel, source_dir: Path = Path(".")) -> list[str]:
    """Sources the exe will read from disk rather than carry inside itself."""
    return sorted({layer.source for layer in panel.layers
                   if isinstance(layer, ImageLayer) and _is_slideshow(layer, source_dir)})


@dataclass
class BuildResult:
    exe: Path
    size: int
    seconds: float
    fonts: list[str]
    images: list[str]
    log_tail: str
    external: list[str] = field(default_factory=list)
    # What became of the sources' passwords and tokens: "none", "locked" to
    # this Windows account, or "readable" because the person chose that.
    credentials: str = "none"


def _enabled_kinds() -> list[str]:
    """The connector kinds this build will actually use."""
    from .. import settings as store

    return [c.get("kind") for c in (store.load().get("connectors") or [])
            if c.get("enabled", True) and c.get("kind")]


def _connector_imports() -> list[str]:
    """Hidden imports for the connectors this build uses, and nothing else.

    A connector's dependency is only bundled when a saved connector needs it.
    Carrying an MQTT client in an exe that reads a temperature over HTTP makes
    the build bigger, slower to start and more interesting to antivirus, for a
    package that is never imported.

    PyInstaller cannot work this out for itself: a connector is chosen from a
    settings file at runtime, so nothing in the source imports it directly.
    """
    from ..sensors import connectors as C

    args: list[str] = []
    for module in C.requirements_for(_enabled_kinds()):
        args += ["--hidden-import", module]
        # paho.mqtt.client is reached by attribute from the package, which a
        # static scan does not follow.
        if module == "paho.mqtt":
            args += ["--hidden-import", "paho.mqtt.client"]
        # winrt's projections load their native parts through winrt.runtime,
        # which nothing imports by name.
        if module.startswith("winrt."):
            args += ["--hidden-import", "winrt.runtime",
                     "--hidden-import", "winrt.windows.foundation.collections"]
    return args


def unused_connector_modules() -> list[str]:
    """Dependencies of connectors this build does not use.

    Named so they can be excluded outright rather than merely left unimported:
    PyInstaller will pull a package in if anything at all reaches it, and a
    stray import somewhere should not silently re-add what was deliberately
    left out.
    """
    from ..sensors import connectors as C

    used = set(C.requirements_for(_enabled_kinds()))
    everything = set(C.requirements_for(C.KINDS))
    return sorted(everything - used)


def _stage_settings(target: Path, panel: Panel, readable_credentials: bool = False) -> str:
    """Copy in the settings of the sources this panel shows readings from.

    Only those: a source the panel never shows would still be read by the
    built app, and its address and any token would travel inside the exe.
    `monitor_path` is remembered for the settings page and is of no use to a
    built app, which never launches anything.
    """
    import json

    from .. import settings as store
    from ..sensors import connectors as C

    from .. import vault

    data = store.load()
    used = C.sources_for(data.get("connectors") or [], panel.bound_paths())
    secrets = any(vault.get_field(c, f) or (c.get("sealed") or {}).get(f)
                  for c in used for f in vault.secret_names(c))
    if secrets and not readable_credentials and not vault.available():
        raise RuntimeError("passwords and tokens cannot be locked to this account here; "
                           "choose to include them readable, or remove them first")
    out = []
    for c in used:
        # Locked to someone else: passed on as it is.
        c = store.restore_sealed(c)
        if C.is_spec(c) and not isinstance(c.get("spec_doc"), dict):
            # The app has no specs folder, so it carries the spec it was
            # built with, and reads exactly that.
            from ..sensors import specs

            spec = specs.get(c.get("kind") or "")
            if spec is None:
                raise RuntimeError(f"the spec for {c.get('kind')} is no longer installed")
            c["spec_doc"] = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
        # By default every secret travels locked to this Windows account, so
        # a copy of the exe is no copy of the credentials.
        out.append(c if readable_credentials else vault.protect_entry(c))
    target.write_text(json.dumps(
        {"connectors": out, "monitor_path": ""}, indent=2),
        encoding="utf-8")
    if not secrets:
        return "none"
    return "readable" if readable_credentials else "locked"


def _write_icon(path: Path) -> None:
    from runtime.tray import make_icon
    make_icon(size=256).save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])


def player_available() -> bool:
    return PLAYER.is_file()


def build(panel: Panel, name: str, *, source_dir: Path, console: bool = False,
          onefile: bool = True, readable_credentials: bool = False) -> BuildResult:
    """Build the app: from the bundled player when there is one, else PyInstaller.

    The frozen editor always has a player and cannot run PyInstaller. Running
    from source there is usually no player, and PyInstaller builds an exe
    carrying only the connectors this panel uses.
    """
    if player_available() and (not console or getattr(sys, "frozen", False)):
        return build_from_player(panel, name, source_dir=source_dir,
                                 readable_credentials=readable_credentials)
    return build_with_pyinstaller(panel, name, source_dir=source_dir,
                                  console=console, onefile=onefile,
                                  readable_credentials=readable_credentials)


def _stage(panel: Panel, staging: Path, source_dir: Path,
           readable_credentials: bool = False) -> tuple[list[str], list[str], list[str], str]:
    """Write panel/, assets/fonts/ and settings.json into staging."""
    panel_dir = staging / "panel"
    fonts_dir = staging / "assets" / "fonts"
    panel_dir.mkdir(parents=True, exist_ok=True)
    fonts_dir.mkdir(parents=True, exist_ok=True)

    embedded, copied, external = plan_images(panel, Path(source_dir))
    (panel_dir / "panel.yaml").write_text(embedded.to_yaml(), encoding="utf-8")

    images = sorted(copied.values())
    for abs_src, rel in sorted(copied.items()):
        src = Path(abs_src)
        if not src.is_file():
            raise FileNotFoundError(f"image layer references missing file: {abs_src}")
        dest = panel_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    fonts = sorted(referenced_fonts(panel))
    font_root = paint.FONT_DIR.resolve()
    for rel in fonts:
        src = (paint.FONT_DIR / rel).resolve()
        # Confined twice: the panel model refuses such a path already, and
        # this keeps a copy from reaching outside the build folder anyway.
        if not src.is_relative_to(font_root):
            raise ValueError(f"font {rel} is not in the font folder")
        if not src.is_file():
            raise FileNotFoundError(f"panel references missing font: {rel}")
        dest = fonts_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    credentials = _stage_settings(staging / "settings.json", panel, readable_credentials)
    return fonts, images, external, credentials


def build_from_player(panel: Panel, name: str, *, source_dir: Path,
                      player: Path | None = None,
                      readable_credentials: bool = False) -> BuildResult:
    """Copy the prebuilt player and append the panel to it. Takes a second."""
    import io
    import zipfile

    from runtime.bundle import append_payload

    player = Path(player or PLAYER)
    exe_name = safe_name(name)
    started = time.monotonic()
    staging = Path(tempfile.mkdtemp(prefix="turingsmart-build-"))
    try:
        fonts, images, external, credentials = _stage(panel, staging, source_dir,
                                                      readable_credentials)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(staging.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(staging).as_posix())
        DIST.mkdir(parents=True, exist_ok=True)
        exe = DIST / f"{exe_name}.exe"
        tmp = exe.with_suffix(".exe.part")
        shutil.copyfile(player, tmp)
        append_payload(tmp, buf.getvalue())
        tmp.replace(exe)
        return BuildResult(exe=exe, size=exe.stat().st_size,
                           seconds=round(time.monotonic() - started, 1),
                           fonts=fonts, images=images, log_tail="built from the player",
                           external=external, credentials=credentials)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def build_with_pyinstaller(panel: Panel, name: str, *, source_dir: Path, console: bool = False,
                           onefile: bool = True,
                           readable_credentials: bool = False) -> BuildResult:
    """Stage the panel and run PyInstaller. Returns the finished exe."""
    exe_name = safe_name(name)
    started = time.monotonic()
    staging = Path(tempfile.mkdtemp(prefix="turingsmart-build-"))
    try:
        panel_dir = staging / "panel"
        fonts_dir = staging / "assets" / "fonts"
        panel_dir.mkdir(parents=True)
        fonts_dir.mkdir(parents=True)

        embedded, copied, external = plan_images(panel, Path(source_dir))
        (panel_dir / "panel.yaml").write_text(embedded.to_yaml(), encoding="utf-8")

        images = sorted(copied.values())
        for abs_src, rel in sorted(copied.items()):
            src = Path(abs_src)
            if not src.is_file():
                raise FileNotFoundError(f"image layer references missing file: {abs_src}")
            dest = panel_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)

        fonts = sorted(referenced_fonts(panel))
        font_root = paint.FONT_DIR.resolve()
        for rel in fonts:
            src = (paint.FONT_DIR / rel).resolve()
            # Confined twice: the panel model refuses such a path already, and
            # this keeps a copy from reaching outside the build folder anyway.
            if not src.is_relative_to(font_root):
                raise ValueError(f"font {rel} is not in the font folder")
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
        credentials = _stage_settings(staging / "settings.json", panel, readable_credentials)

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
            *_connector_imports(),
            # Timers and calendars need the time zone database, which Python
            # on Windows does not have: it comes as data files in the tzdata
            # package, read through importlib.resources, so a scan of the
            # imports misses it. The QR encoder is imported inside a function,
            # which a scan does find, but it is named so a build never
            # depends on that.
            "--collect-data", "tzdata", "--hidden-import", "tzdata",
            "--hidden-import", "segno",
            "--add-data", f"{panel_dir}{sep}panel",
            "--add-data", f"{staging / 'assets'}{sep}assets",
            # The connector settings travel with the build, so a panel reading
            # CPU temperature still reads it once exported. Without this the
            # exe would quietly fall back to zero, which is exactly the failure
            # the settings page exists to prevent.
            "--add-data", f"{staging / 'settings.json'}{sep}.",
            *[a for m in unused_connector_modules()
              for a in ("--exclude-module", m)],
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
                           external=external, credentials=credentials)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
