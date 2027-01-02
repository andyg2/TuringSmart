"""Entry point for an exported TuringSmart panel.

Everything is embedded: the panel document, its images, and only the fonts it
actually uses. No sidecar files are required. An optional TuringSmart.ini beside
the exe can override the defaults.
"""
from __future__ import annotations

import argparse
import configparser
import sys
from pathlib import Path

from app.backend.model.panel import Panel
from app.backend.render import paint

from . import bundle
from .loop import PanelRunner
from .transport import DEFAULT_EDITOR
from .tray import run_tray

DEFAULTS = {"brightness": 50, "interval": 1.0, "editor": DEFAULT_EDITOR,
            "prefer_direct": False}


def fatal(message: str) -> None:
    """Report and exit. A windowed exe has no console to print to."""
    if sys.platform == "win32" and bundle.is_frozen():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "TuringSmart", 0x10)
    else:
        print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def read_config(explicit: str | None) -> dict:
    """Overrides from TuringSmart.ini beside the exe, if present."""
    cfg = dict(DEFAULTS)
    path = Path(explicit) if explicit else (
        Path(sys.executable).parent if bundle.is_frozen() else Path.cwd()) / "TuringSmart.ini"
    if not path.is_file():
        return cfg
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
        section = parser["turingsmart"] if parser.has_section("turingsmart") else parser["DEFAULT"]
        if "brightness" in section:
            cfg["brightness"] = max(0, min(100, section.getint("brightness")))
        if "interval" in section:
            cfg["interval"] = max(0.1, section.getfloat("interval"))
        if "editor" in section:
            cfg["editor"] = section["editor"].strip()
        if "direct" in section:
            cfg["prefer_direct"] = section.getboolean("direct")
    except (configparser.Error, ValueError, KeyError) as e:
        fatal(f"could not read {path}:\n\n{e}")
    return cfg


def probe_and_exit() -> None:
    """Say what this machine can read, and where the settings came from."""
    import time

    from app.backend import settings as store
    from app.backend.sensors.live import LiveSensors

    try:
        panel = Panel.from_yaml(bundle.panel_file().read_text(encoding="utf-8"))
        print(f"panel: {(panel.meta.name if panel.meta else None) or 'unnamed'}, "
              f"{len(panel.layers)} layers")
    except Exception as e:
        print(f"panel: none embedded ({e})")
    print(f"settings: {store.path()}")
    data = store.load()
    conns = data.get("connectors") or []
    if not conns:
        print("connectors: none configured")
    for c in conns:
        state = "on" if c.get("enabled", True) else "off"
        print(f"connector: {c.get('kind')} {c.get('url')} ({state}), "
              f"{len(c.get('mapping') or {})} readings mapped")

    sensors = LiveSensors()
    time.sleep(1.1)        # cpu_percent needs a gap to measure against
    snap = sensors.snapshot()
    if sensors._extra_error:
        print(f"connector problem: {sensors._extra_error}")
    print()
    print(f"{'reading':<28} {'value':>12}   state")
    for path in snap.paths():
        r = snap.reading(path)
        shown = r.text if r.text is not None else f"{r.value:.1f}{r.unit}"
        state = "not available here" if path in sensors.unavailable else ""
        if path in sensors._extra:
            state = "from the connector"
        print(f"{path:<28} {shown:>12}   {state}")
    raise SystemExit(0)


def main(argv: list[str] | None = None) -> None:
    # First, before settings or the panel are read: an app built by the frozen
    # editor carries them appended to the exe rather than inside its archive.
    bundle.unpack_payload()
    ap = argparse.ArgumentParser(prog="TuringSmart", add_help=True)
    ap.add_argument("--config", help="path to a TuringSmart.ini")
    ap.add_argument("--brightness", type=int, help="0-100")
    ap.add_argument("--interval", type=float, help="seconds between updates")
    ap.add_argument("--frames", type=int, metavar="N",
                    help="draw N frames and exit, instead of running in the tray")
    # Only one program can hold the COM port, so when the editor is running it
    # owns the panel and this app sends its frames through it. That is what
    # lets you watch a build run without closing the editor first.
    ap.add_argument("--editor", metavar="URL",
                    help=f"the editor to route through (default {DEFAULT_EDITOR})")
    # Worth having in the built app rather than only in the editor: once an exe
    # is on another machine, "why is this gauge zero" has to be answerable
    # there, without a Python install to poke at it with.
    ap.add_argument("--probe", action="store_true",
                    help="print what this machine can read, and exit")
    route = ap.add_mutually_exclusive_group()
    route.add_argument("--direct", action="store_true",
                       help="take the panel directly, using the editor only if "
                            "the port is already held")
    route.add_argument("--no-editor", action="store_true",
                       help="never route through an editor, even if one is running")
    ap.add_argument("--log", metavar="FILE",
                    help="write output here; the exe has no console to print to")
    args = ap.parse_args(argv)
    if args.log:
        sys.stdout = sys.stderr = open(args.log, "w", encoding="utf-8", buffering=1)

    cfg = read_config(args.config)
    if args.brightness is not None:
        cfg["brightness"] = max(0, min(100, args.brightness))
    if args.interval is not None:
        cfg["interval"] = max(0.1, args.interval)
    if args.editor:
        cfg["editor"] = args.editor
    if args.direct:
        cfg["prefer_direct"] = True

    if args.probe:
        probe_and_exit()

    paint.set_asset_dir(bundle.asset_dir())
    try:
        panel = Panel.from_yaml(bundle.panel_file().read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        if bundle.is_frozen():
            # Most likely the bare player, run by double-clicking it.
            fatal("This is the TuringSmart player: the template the editor builds "
                  "panel programs from. It has no panel of its own, so there is "
                  "nothing to show.\n\nOpen TuringSmart Editor and use Build EXE "
                  "to make a program for your panel.")
        fatal(f"This build has no panel embedded.\n\n{e}")
    except Exception as e:
        fatal(f"The embedded panel could not be read.\n\n{type(e).__name__}: {e}")

    # Secrets saved by someone else cannot be unlocked here. Ask for them
    # once, before any source signs in with a blank one. Never fatal: a
    # panel with one source unanswered still shows the rest.
    if not args.frames:
        try:
            from runtime import credentials

            credentials.ensure()
        except Exception:
            pass

    runner = PanelRunner(panel, bundle.panel_dir(),
                         interval=cfg["interval"], brightness=cfg["brightness"],
                         max_frames=args.frames,
                         editor=cfg.get("editor", DEFAULT_EDITOR),
                         prefer_direct=cfg.get("prefer_direct", False),
                         allow_editor=not args.no_editor)

    if args.frames:
        runner.start()
        runner.wait(timeout=30 + args.frames * cfg["interval"])
        runner.stop()
        if runner.stats.error:
            fatal(runner.stats.error)
        if runner.stats.frames < args.frames:
            fatal(runner.stats.detail or "the panel could not be reached")
        print(runner.stats.summary())
        return

    runner.start()
    # Only a genuinely fatal problem stops us here. A missing display is not
    # one: the loop waits for it, and the tray says so, so plugging the panel
    # in after launching still works.
    runner.wait(timeout=2.0)
    if runner.stats.error:
        fatal(runner.stats.error)

    try:
        run_tray(runner, title=f"TuringSmart - {panel.meta.name or 'panel'}",
                 on_quit=runner.stop)
    finally:
        runner.stop()


if __name__ == "__main__":
    main()
