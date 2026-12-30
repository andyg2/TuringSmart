"""Editor endpoints: one-shot frames, panel storage, and device push."""
from __future__ import annotations

import base64
import io
import re
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..model.panel import Panel
from ..sensors import stub
from .render import EXAMPLES, ROOT, _compositor

router = APIRouter(prefix="/api", tags=["editor"])

PANELS = ROOT / "panels"
PANELS.mkdir(exist_ok=True)

_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,62}$")


def _panel_path(name: str) -> Path:
    """Resolve a panel name to a path, refusing anything that escapes PANELS."""
    if not _SAFE.match(name):
        raise HTTPException(status_code=400, detail=f"invalid panel name {name!r}")
    path = (PANELS / f"{name}.panel.yaml").resolve()
    if path.parent != PANELS.resolve():
        raise HTTPException(status_code=400, detail="invalid panel name")
    return path


class FrameRequest(BaseModel):
    panel: Panel
    phase: float = 0.0
    live_clock: bool = True
    want_bounds: bool = True


@router.post("/frame")
def frame(req: FrameRequest) -> dict:
    """A rendered PNG plus every layer's hit box, in one round trip.

    Bounds come from the backend so the browser never reimplements placement.
    """
    try:
        comp = _compositor(req.panel)
        snap = stub.snapshot(req.phase, live_clock=req.live_clock)
        t0 = time.perf_counter()
        img = comp.frame(snap)
        ms = (time.perf_counter() - t0) * 1000
        bounds = comp.bounds(snap) if req.want_bounds else []
    except FileNotFoundError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return {
        "png": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii"),
        "bounds": bounds,
        "render_ms": round(ms, 1),
        "canvas": [comp.width, comp.height],
    }


class SaveRequest(BaseModel):
    panel: Panel


@router.get("/panels")
def list_panels() -> dict:
    return {"panels": sorted(p.name[: -len(".panel.yaml")] for p in PANELS.glob("*.panel.yaml"))}


@router.get("/panels/{name}")
def load_panel(name: str) -> dict:
    path = _panel_path(name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"no panel named {name!r}")
    return {"name": name,
            "panel": Panel.from_yaml(path.read_text(encoding="utf-8")).model_dump(mode="json")}


@router.put("/panels/{name}")
def save_panel(name: str, req: SaveRequest) -> dict:
    path = _panel_path(name)
    path.write_text(req.panel.to_yaml(), encoding="utf-8")
    return {"name": name, "path": str(path), "bytes": path.stat().st_size}


@router.delete("/panels/{name}")
def delete_panel(name: str) -> dict:
    path = _panel_path(name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"no panel named {name!r}")
    path.unlink()
    return {"deleted": name}


@router.get("/device")
def device_status() -> dict:
    """Connection state, plus the transport settings this process actually loaded.

    The settings are reported because a stale server has twice looked like a
    hardware fault: the code on disk was correct while the running process
    still held the old driver.
    """
    from ..device.rev_a import DeviceNotFound, FrameStreamer, find_port
    transport = {"tile": FrameStreamer.TILE, "grow": FrameStreamer.GROW,
                 "gap": FrameStreamer.GAP, "started": _STARTED}
    try:
        return {"connected": True, "port": find_port(), "transport": transport}
    except DeviceNotFound as e:
        return {"connected": False, "detail": str(e), "transport": transport}


class PushRequest(BaseModel):
    panel: Panel
    phase: float = 0.0
    brightness: int = Field(default=50, ge=0, le=100)
    force_full: bool = False


# A push reuses the open connection, so the second and later pushes send only
# what changed: roughly 70 ms instead of 1.3 s. The connection is dropped after
# a short idle period, because holding the COM port would stop an exported exe
# (or the stock app) from using the panel while the editor sits open.
IDLE_CLOSE = 20.0
_STARTED = time.strftime('%H:%M:%S')
_dev_lock = threading.Lock()
_dev: dict = {"display": None, "streamer": None, "size": None, "used": 0.0}


def _release_device() -> None:
    display = _dev.get("display")
    if display is not None:
        try:
            display.close()
        except Exception:
            pass
    _dev.update(display=None, streamer=None, size=None)


def _reap_idle() -> None:
    if _dev["display"] is not None and time.monotonic() - _dev["used"] > IDLE_CLOSE:
        _release_device()


def _acquire(size: tuple[int, int], brightness: int, dither: bool = True):
    """Open, or reuse, the panel connection. Returns (display, streamer)."""
    from ..device.rev_a import Display, FrameStreamer
    _reap_idle()
    if _dev["display"] is not None and _dev["size"] != size:
        _release_device()   # canvas changed; the device needs reconfiguring
    if _dev["display"] is None:
        display = Display(size[0], size[1], brightness=brightness)
        _dev.update(display=display, streamer=FrameStreamer(display, dither=dither),
                    size=size)
    else:
        _dev["display"].set_brightness(brightness)
    _dev["used"] = time.monotonic()
    return _dev["display"], _dev["streamer"]


@router.post("/device/push")
def push(req: PushRequest) -> dict:
    """Send the panel to the screen, transmitting only what changed."""
    from ..device.rev_a import DeviceNotFound
    comp = _compositor(req.panel)
    img = comp.frame(stub.snapshot(req.phase))
    size = (comp.width, comp.height)
    with _dev_lock:
        try:
            t0 = time.perf_counter()
            _, streamer = _acquire(size, req.brightness, req.panel.canvas.dither)
            if req.force_full:
                # Repaint every pixel. Distinguishes an artefact caused by stale
                # incremental state, which this clears, from one that is in the
                # rendering itself, which it will not.
                streamer.reset()
            rects, sent = streamer.update(img)
            ms = (time.perf_counter() - t0) * 1000
        except DeviceNotFound as e:
            _release_device()
            raise HTTPException(status_code=503, detail=str(e)) from e
        except Exception as e:
            # The cable may have been pulled. Drop the connection so the next
            # push reconnects and redraws whole, rather than diffing against a
            # frame the device no longer holds.
            _release_device()
            raise HTTPException(status_code=502, detail=f"device error: {e}") from e
    return {"bytes": sent, "rects": rects, "ms": round(ms, 1),
            "kbps": round(sent / ms, 1) if ms else 0.0,
            "full": rects <= 1 and sent > 100_000}


@router.post("/device/release")
def release_device() -> dict:
    """Let go of the COM port, so an exported exe can take over."""
    with _dev_lock:
        _release_device()
    return {"released": True}
