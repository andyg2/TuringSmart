"""The editor as a program: start the server, open the browser, sit in the tray.

This is the entry point of the editor exe, and works from source too:

    python -m app.launcher            # what the exe does
    python -m app.launcher --check    # start, answer one request, exit (CI)

Frozen, the program's own files are unpacked to a temporary folder, so
everything the user makes - panels, pictures, settings, built apps - lives in
Documents\\TuringSmart instead, which is set up here before the backend is
imported, because the backend reads these locations at import.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
REPO = Path(__file__).resolve().parents[1]
RESOURCES = Path(getattr(sys, "_MEIPASS", REPO))
DEFAULT_PORT = 8765


def _home() -> Path:
    env = os.environ.get("TURINGSMART_HOME")
    if env:
        return Path(env)
    return Path.home() / "Documents" / "TuringSmart" if FROZEN else REPO


def prepare_environment() -> Path:
    """Point the backend at the user's folder. Returns that folder."""
    home = _home()
    os.environ["TURINGSMART_HOME"] = str(home)
    if FROZEN:
        home.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("TURINGSMART_SETTINGS", str(home / "settings.json"))
        os.environ.setdefault("TURINGSMART_ASSETS", str(RESOURCES / "assets"))
        os.environ.setdefault("TURINGSMART_BUILT", "Built apps")
        for sub in ("panels", "Built apps"):
            (home / sub).mkdir(exist_ok=True)
        # The examples use a sample picture, so a first run gets the library's
        # samples. Never overwrites: the folder is the user's from then on.
        library = home / "library"
        if not library.exists():
            seed = RESOURCES / "library"
            if seed.is_dir():
                shutil.copytree(seed, library)
            else:
                library.mkdir()
    return home


def _running_editor(port: int) -> dict | None:
    """The health answer of a TuringSmart editor already on this port, if any."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            import json
            doc = json.loads(r.read())
            return doc if doc.get("service") == "turingsmart" else None
    except Exception:
        return None


def _port_free(port: int) -> bool:
    import socket
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


# Set by --check: a self-check runs unattended, and a message box would wait
# for a click that never comes.
_NO_BOXES = False


def _message(text: str, error: bool = False) -> None:
    """Tell the person. The frozen exe has no console, so a box; also logged.

    It once tested for no stdout, but output is redirected to a log file
    before anything can go wrong, so the box never appeared.
    """
    print(text, file=sys.stderr if error else sys.stdout)
    if FROZEN and sys.platform == "win32" and not _NO_BOXES:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "TuringSmart editor", 0x10 if error else 0x40)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="TuringSmart-Editor")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser")
    ap.add_argument("--no-tray", action="store_true", help="run without a tray icon")
    ap.add_argument("--check", action="store_true",
                    help="start, answer a health and a render request, then exit")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--log", metavar="FILE",
                    help="write output here; a windowed exe has no console")
    args = ap.parse_args(argv)
    if args.log or sys.stdout is None:
        log = open(args.log or (_home() / "editor.log"), "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log

    home = prepare_environment()
    from app.backend.main import app            # after the environment is set
    from app.backend.version import VERSION

    if args.version:
        print(VERSION)
        return 0

    global _NO_BOXES
    _NO_BOXES = args.check
    url = f"http://127.0.0.1:{args.port}"
    if not _port_free(args.port):
        other = _running_editor(args.port)
        if other and not args.check:
            from app.backend.paths import home_id

            if other.get("home") == home_id():
                if not args.no_browser:
                    webbrowser.open(url)        # this editor, already running: show it
                return 0
            # A different editor, such as one running from source. Opening a
            # tab to it would look like this one had started, and panel apps
            # only look for an editor on this port, so it cannot move either.
            _message(f"Another TuringSmart editor (version {other.get('version', '?')}) "
                     f"is already running on port {args.port}, using a different "
                     f"folder, so this one cannot start.\n\nClose the other editor, "
                     f"then start this one again.", error=True)
            return 1
        _message(f"Port {args.port} is in use by another program, so the editor "
                 f"cannot start.", error=True)
        return 1

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port,
                                           log_level="warning", log_config=None))
    thread = threading.Thread(target=server.run, name="server", daemon=True)
    thread.start()
    for _ in range(300):
        if server.started:
            break
        if not thread.is_alive():
            _message("The editor's server stopped while starting.", error=True)
            return 1
        time.sleep(0.05)

    if args.check:
        return _self_check(url, server, thread)

    if not args.no_browser:
        webbrowser.open(url)
    if args.no_tray:
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    else:
        _tray(url, home, server)
    server.should_exit = True
    thread.join(timeout=5)
    return 0


def _self_check(url: str, server, thread) -> int:
    """Prove the frozen program works: the page, an example, a render, a build."""
    import json

    def get(path):
        with urllib.request.urlopen(url + path, timeout=60) as r:
            return r.status, r.read()

    def post(path, doc):
        req = urllib.request.Request(url + path, data=json.dumps(doc).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read()

    ok = True
    try:
        for path in ("/api/health", "/", "/js/app.js", "/css/app.css", "/api/examples",
                     "/api/fonts", "/api/sensors"):
            status, body = get(path)
            print(f"  {status} {path} ({len(body)} bytes)")
            ok &= status == 200
        # The shipped spec files came along, and every one of them loaded.
        found = json.loads(get("/api/settings/specs")[1])
        print(f"  {len(found['specs'])} specs, {len(found['problems'])} refused")
        ok &= len(found["specs"]) > 0 and not found["problems"]
        panel = json.loads(get("/api/examples/minimal.panel.yaml")[1])["panel"]
        status, body = post("/api/frame", {"panel": panel, "phase": 1.0})
        print(f"  {status} /api/frame ({len(body)} bytes)")
        ok &= status == 200
        from app.backend.export.builder import player_available
        if player_available():
            status, _ = post("/api/export", {"panel": panel, "name": "SelfCheck"})
            job = {}
            for _ in range(120):
                job = json.loads(get("/api/export")[1])
                if job.get("state") != "running":
                    break
                time.sleep(0.5)
            print(f"  build: {job.get('state')} {job.get('exe') or job.get('error')}")
            ok &= job.get("state") == "done"
            if job.get("exe"):
                Path(job["exe"]).unlink(missing_ok=True)
        else:
            print("  build: no player bundled")
            ok &= not FROZEN
    except Exception as e:
        print(f"  FAILED: {e}")
        ok = False
    server.should_exit = True
    thread.join(timeout=5)
    print("self-check", "passed" if ok else "FAILED")
    return 0 if ok else 1


def _tray(url: str, home: Path, server) -> None:
    import pystray

    from runtime.tray import make_icon

    def open_editor(_icon, _item):
        webbrowser.open(url)

    def open_folder(_icon, _item):
        os.startfile(home)  # noqa: S606 - the user's own folder

    def quit_now(icon, _item):
        server.should_exit = True
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open editor", open_editor, default=True),
        pystray.MenuItem("Open my TuringSmart folder", open_folder),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_now),
    )
    pystray.Icon("turingsmart-editor", make_icon(), f"TuringSmart editor - {url}", menu).run()


if __name__ == "__main__":
    raise SystemExit(main())
