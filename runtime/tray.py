"""System tray presence for the exported runtime.

The exe is windowless, so the tray icon is the only interface: it reports what
the panel is doing and provides the clean way out.
"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw


def make_icon(accent: tuple[int, int, int] = (255, 140, 0), size: int = 64) -> Image.Image:
    """A gauge arc on a dark rounded square, legible at tray size."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = size * 0.06
    d.rounded_rectangle([pad, pad, size - pad, size - pad],
                        radius=size * 0.22, fill=(18, 24, 38, 255))
    m = size * 0.26
    box = [m, m, size - m, size - m]
    d.arc(box, 130, 410, fill=(45, 52, 66, 255), width=int(size * 0.11))
    d.arc(box, 130, 130 + 280 * 0.7, fill=(*accent, 255), width=int(size * 0.11))
    return img


def run_tray(runner, *, title: str, on_quit) -> None:
    """Block on the tray icon until the user quits.

    pystray must own the main thread on Windows, so the panel loop runs in a
    worker and this call is what keeps the process alive.
    """
    import pystray

    def status(_item) -> str:
        return runner.stats.summary()

    def quit_now(icon, _item) -> None:
        on_quit()
        icon.stop()

    def restart(_icon, _item) -> None:
        runner.stop()
        runner.stats.error = None
        runner.start()

    menu = pystray.Menu(
        pystray.MenuItem(title, None, enabled=False),
        pystray.MenuItem(status, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Reconnect", restart),
        pystray.MenuItem("Quit", quit_now),
    )
    icon = pystray.Icon("turingsmart", make_icon(), title, menu)
    icon.run()
