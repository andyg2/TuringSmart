"""Editor endpoints: one-shot frames, panel storage, and device push."""
from __future__ import annotations

import base64
import io
import re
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
    from ..device.rev_a import DeviceNotFound, find_port
    try:
        return {"connected": True, "port": find_port()}
    except DeviceNotFound as e:
        return {"connected": False, "detail": str(e)}


class PushRequest(BaseModel):
    panel: Panel
    phase: float = 0.0
    brightness: int = Field(default=50, ge=0, le=100)


@router.post("/device/push")
def push(req: PushRequest) -> dict:
    """Send the panel to the screen. Full frame for now; M6 adds dirty rects."""
    from ..device.rev_a import DeviceNotFound, Display
    comp = _compositor(req.panel)
    img = comp.frame(stub.snapshot(req.phase))
    try:
        t0 = time.perf_counter()
        with Display(comp.width, comp.height, brightness=req.brightness) as d:
            sent = d.show(img)
        ms = (time.perf_counter() - t0) * 1000
    except DeviceNotFound as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:  # serial failures surface as a readable message
        raise HTTPException(status_code=502, detail=f"device error: {e}") from e
    return {"bytes": sent, "ms": round(ms, 1), "kbps": round(sent / ms, 1)}
