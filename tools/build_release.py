"""Build the release: the player, then the editor exe that carries it.

    python tools/build_release.py [--version 1.2.3]

Output in build/release/:
    TuringSmartPlayer.exe      the runtime with no panel, which the editor's
                               Build EXE copies and appends a panel to
    TuringSmart-Editor.exe     the whole editor, self-contained

Used by .github/workflows/release.yml, and runnable locally the same way.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "release"
SEP = ";" if sys.platform == "win32" else ":"

# Imported by name at runtime (a connector is chosen from settings, uvicorn
# picks its loop and protocol), so PyInstaller's scan cannot see them.
COMMON = [
    "--hidden-import", "numpy",
    "--hidden-import", "pystray._win32",
    "--hidden-import", "paho.mqtt.client",
    "--hidden-import", "segno",
    "--hidden-import", "tzdata",
    "--collect-data", "tzdata",
    "--hidden-import", "winrt.runtime",
    "--collect-submodules", "winrt",
    "--collect-submodules", "app.backend.sensors.connectors",
    "--exclude-module", "tkinter",
    "--exclude-module", "pytest",
    "--exclude-module", "PyInstaller",
]


def run(cmd: list[str]) -> None:
    print("  $", " ".join(str(c) for c in cmd[:6]), "...", flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def write_icon(path: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from runtime.tray import make_icon
    make_icon(size=256).save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])


def set_version(version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"version must be n.n.n, not {version!r}")
    p = ROOT / "app" / "backend" / "version.py"
    s = p.read_text(encoding="utf-8")
    p.write_text(re.sub(r'VERSION = "[^"]*"', f'VERSION = "{version}"', s), encoding="utf-8")


def pyinstaller(entry: Path, name: str, work: Path, icon: Path, extra: list[str]) -> Path:
    run([sys.executable, "-m", "PyInstaller", str(entry), "--name", name,
         "--onefile", "--windowed", "--noconfirm", "--clean", "--log-level", "WARN",
         "--paths", str(ROOT), "--distpath", str(OUT), "--workpath", str(work / "build"),
         "--specpath", str(work), "--icon", str(icon), *COMMON, *extra])
    exe = OUT / f"{name}.exe"
    if not exe.is_file():
        raise SystemExit(f"{exe} was not produced")
    return exe


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", help="n.n.n to stamp into the build")
    args = ap.parse_args()
    if args.version:
        set_version(args.version)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="turingsmart-release-"))
    try:
        icon = work / "icon.ico"
        write_icon(icon)

        # 1. The player: the runtime with no panel. Every connector's code is
        #    in it, since the panels it will carry are not known yet.
        entry = work / "run_player.py"
        entry.write_text("from runtime.main import main\n\nif __name__ == '__main__':\n    main()\n",
                         encoding="utf-8")
        player = pyinstaller(entry, "TuringSmartPlayer", work, icon, [
            "--exclude-module", "fastapi", "--exclude-module", "uvicorn",
            "--exclude-module", "starlette"])

        # 2. The editor, carrying the player.
        entry = work / "run_editor.py"
        entry.write_text("from app.launcher import main\n\nif __name__ == '__main__':\n"
                         "    raise SystemExit(main())\n", encoding="utf-8")
        library = work / "library"
        library.mkdir()
        for f in (ROOT / "library").iterdir():
            if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp"):
                shutil.copy2(f, library / f.name)
        pyinstaller(entry, "TuringSmart-Editor", work, icon, [
            "--collect-submodules", "app",
            "--collect-submodules", "runtime",
            "--collect-submodules", "uvicorn",
            "--add-data", f"{ROOT / 'app' / 'frontend'}{SEP}app/frontend",
            "--add-data", f"{ROOT / 'examples'}{SEP}examples",
            "--add-data", f"{ROOT / 'specs'}{SEP}specs",
            "--add-data", f"{ROOT / 'assets' / 'fonts'}{SEP}assets/fonts",
            "--add-data", f"{library}{SEP}library",
            "--add-data", f"{player}{SEP}player",
        ])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for f in sorted(OUT.glob("*.exe")):
        print(f"  {f.name}: {f.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
