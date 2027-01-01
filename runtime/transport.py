"""Two ways to reach the panel, and the rule for choosing between them.

Only one process can hold the COM port. That makes the editor and an exported
app rivals for it, and the usual result of two programs wanting one serial port
is that neither draws anything and both report a confusing error.

So they do not compete. **Whenever the editor is running, it owns the port**,
and the app sends its frames to the editor instead, which blits them. When the
editor is not running, the app takes the port directly. Nothing has to be
coordinated or agreed: both sides work it out from whether the editor answers.

That gives the behaviour you want in both directions:

- Start the app while the editor is open: it routes through the editor and the
  panel shows the app, live, without the editor having to be closed.
- Close the editor: the app notices within a couple of seconds and takes the
  port itself.
- Open the editor while the app is running: the app notices, lets go of the
  port, and routes through it instead.

The cost of routing through the editor is a PNG over the loopback, some tens of
kilobytes for a panel, which at a frame a second is nothing. The diffing still
happens at the editor, so the transmission to the glass stays incremental.
"""
from __future__ import annotations

import io
import json
import time
import urllib.error
import urllib.request
from typing import Protocol

from PIL import Image

from app.backend.device.rev_a import Display, FrameStreamer

DEFAULT_EDITOR = "http://127.0.0.1:8765"

# How long to wait for the editor to answer. Generous enough not to misjudge a
# busy machine, short enough that a dead editor does not stall a frame.
PROBE_TIMEOUT = 0.8
SEND_TIMEOUT = 6.0

# How often to ask whether the other side has appeared or gone. The switch then
# costs at most this long, which is well inside the second that matters here.
PROBE_EVERY = 1.5

# An editor that answers but will not take frames must not trap us. An older
# build has no frame endpoint at all, and one whose panel is unplugged cannot
# draw; in both cases the editor is up, so probing it would say "use the
# editor" forever while nothing reaches the glass. After a refusal we ignore
# that editor for a while and take the port ourselves.
EDITOR_COOLDOWN = 30.0
_shunned: dict[str, float] = {}


def shun_editor(base: str, seconds: float = EDITOR_COOLDOWN) -> None:
    """Stop choosing this editor for a while; it answers but cannot draw."""
    _shunned[base.rstrip("/")] = time.monotonic() + seconds


def editor_is_shunned(base: str) -> bool:
    until = _shunned.get(base.rstrip("/"))
    if until is None:
        return False
    if time.monotonic() >= until:
        del _shunned[base.rstrip("/")]
        return False
    return True


class Transport(Protocol):
    """Somewhere to put a frame."""

    name: str

    def update(self, img: Image.Image) -> tuple[int, int]: ...
    def close(self) -> None: ...


class DirectTransport:
    """Straight down the wire to the panel."""

    name = "the panel"
    via_editor = False

    def __init__(self, width: int, height: int, *, brightness: int, dither: bool):
        self.display = Display(width, height, brightness=brightness)
        self.streamer = FrameStreamer(self.display, dither=dither)

    @property
    def brightness(self) -> int:
        return self.display.brightness

    def set_brightness(self, percent: int) -> None:
        self.display.set_brightness(percent)

    def update(self, img: Image.Image) -> tuple[int, int]:
        return self.streamer.update(img)

    def close(self) -> None:
        try:
            self.display.close()
        except Exception:
            pass


class EditorUnavailable(RuntimeError):
    """The editor did not answer, so its transport cannot be used."""


class ApiTransport:
    """Through the running editor, which holds the port."""

    via_editor = True

    def __init__(self, base: str, *, panel_name: str, brightness: int, dither: bool):
        self.base = base.rstrip("/")
        self.name = f"the editor at {self.base}"
        self.panel_name = panel_name
        self.brightness = brightness
        self.dither = dither

    def set_brightness(self, percent: int) -> None:
        # Carried on the next frame: the editor sets it as it blits.
        self.brightness = max(0, min(100, int(percent)))

    def update(self, img: Image.Image) -> tuple[int, int]:
        buf = io.BytesIO()
        # Compress level 1: the frame goes over the loopback, so spending CPU to
        # shrink it further would cost more time than it saves.
        img.convert("RGB").save(buf, format="PNG", compress_level=1)
        req = urllib.request.Request(
            f"{self.base}/api/device/frame", data=buf.getvalue(), method="POST",
            headers={"Content-Type": "image/png",
                     "X-Panel-Name": self.panel_name[:60],
                     "X-Brightness": str(self.brightness),
                     "X-Dither": "1" if self.dither else "0"})
        try:
            with urllib.request.urlopen(req, timeout=SEND_TIMEOUT) as r:
                out = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            # The editor answered but would not draw: an older build with no
            # frame endpoint, or one whose own panel is unreachable. Either way
            # it is not a route to the glass, so stop choosing it for a while
            # rather than asking it again every second forever.
            detail = e.read()[:300].decode("utf-8", "replace")
            shun_editor(self.base)
            raise EditorUnavailable(
                f"the editor would not take the frame ({e.code}): {detail}") from e
        except Exception as e:
            raise EditorUnavailable(f"the editor stopped answering: {e}") from e
        return int(out.get("rects", 0)), int(out.get("bytes", 0))

    def close(self) -> None:
        pass


def editor_is_up(base: str = DEFAULT_EDITOR, timeout: float = PROBE_TIMEOUT) -> bool:
    """Is an editor answering on this address?

    Deliberately asks for the health endpoint rather than the device: an editor
    with no panel plugged in is still the owner of the port, and still the one
    the app should be talking to.
    """
    try:
        with urllib.request.urlopen(f"{base.rstrip('/')}/api/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def open_transport(width: int, height: int, *, brightness: int, dither: bool,
                   panel_name: str, editor: str = DEFAULT_EDITOR,
                   prefer_direct: bool = False) -> Transport:
    """Pick a way to the panel, preferring the editor when it is running.

    `prefer_direct` reverses the preference: the port is tried first and the
    editor used only if it cannot be had. That is the right choice for an app
    running on its own machine with no one editing, and it is what the
    `--direct` flag and the ini file select.
    """
    order = ["direct", "editor"] if prefer_direct else ["editor", "direct"]
    failures: dict[str, Exception] = {}
    for choice in order:
        try:
            if choice == "editor":
                if editor_is_shunned(editor):
                    raise EditorUnavailable(
                        f"{editor} answered but would not draw; not using it yet")
                if not editor_is_up(editor):
                    raise EditorUnavailable(f"no editor answering at {editor}")
                return ApiTransport(editor, panel_name=panel_name,
                                    brightness=brightness, dither=dither)
            return DirectTransport(width, height, brightness=brightness, dither=dither)
        except Exception as e:
            failures[choice] = e

    # Both routes failed. Report the panel's own error rather than the
    # editor's: "no display found, check the USB cable" is something a person
    # can act on, where "no editor answering" is usually just true and beside
    # the point. The editor's error is only the headline when it is all there
    # is.
    raise failures.get("direct") or failures.get("editor") or \
        RuntimeError("no transport available")
