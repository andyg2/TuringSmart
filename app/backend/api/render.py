"""Render endpoints.

The browser posts a panel document and gets back a PNG produced by the same
compositor the exported runtime uses. There is deliberately no second renderer.
"""
from __future__ import annotations

import io
import json
import time
from collections import OrderedDict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from ..model.panel import SIZES, Panel
from ..render.compositor import Compositor, is_dynamic
from ..render.paint import FONT_DIR
from ..sensors import stub

router = APIRouter(prefix="/api", tags=["render"])

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "examples"

# Compositors cache their static layers, so reuse one per distinct panel.
_CACHE: "OrderedDict[str, Compositor]" = OrderedDict()
_CACHE_MAX = 8


def _compositor(panel: Panel) -> Compositor:
    key = json.dumps(panel.model_dump(mode="json"), sort_keys=True)
    hit = _CACHE.pop(key, None)
    if hit is not None:
        _CACHE[key] = hit
        return hit
    comp = Compositor(panel, base_dir=EXAMPLES)
    _CACHE[key] = comp
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return comp


class RenderRequest(BaseModel):
    panel: Panel
    phase: float = Field(default=0.0, description="advances the stub sensor animation")
    live_clock: bool = True


@router.post("/render", responses={200: {"content": {"image/png": {}}}})
def render_panel(req: RenderRequest) -> Response:
    """Composite a panel and return it as a PNG."""
    try:
        comp = _compositor(req.panel)
        snap = stub.snapshot(req.phase, live_clock=req.live_clock)
        t0 = time.perf_counter()
        img = comp.frame(snap)
        ms = (time.perf_counter() - t0) * 1000
    except FileNotFoundError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    w, h = comp.width, comp.height
    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={
            "X-Render-Ms": f"{ms:.1f}",
            "X-Canvas": f"{w}x{h}",
            "X-Dynamic-Layers": str(sum(1 for lyr in req.panel.layers if is_dynamic(lyr))),
            "Cache-Control": "no-store",
        },
    )


@router.get("/sensors")
def list_sensors(phase: float = 0.0) -> dict:
    """Every binding path with its current stub value, for the editor's picker."""
    snap = stub.snapshot(phase)
    return {
        "paths": [
            {"path": p, "value": snap.reading(p).value, "unit": snap.reading(p).unit,
             "text": snap.reading(p).text, "has_history": p in snap.histories}
            for p in snap.paths()
        ]
    }


@router.get("/fonts")
def list_fonts() -> dict:
    """Font families available to panels, with their preview images if present."""
    families = []
    for family in sorted(d for d in FONT_DIR.iterdir() if d.is_dir()):
        faces = sorted(f.name for f in family.iterdir()
                       if f.suffix.lower() in (".ttf", ".otf"))
        if faces:
            families.append({"family": family.name, "faces": faces,
                             "paths": [f"{family.name}/{f}" for f in faces]})
    return {"families": families}


@router.get("/sizes")
def list_sizes() -> dict:
    return {"sizes": [
        {"size": s, "landscape": [w, h], "portrait": [min(w, h), max(w, h)]}
        for s, (w, h) in SIZES.items()
    ]}


@router.get("/examples")
def list_examples() -> dict:
    return {"examples": sorted(p.name for p in EXAMPLES.glob("*.panel.yaml"))}


@router.get("/examples/{name}")
def get_example(name: str) -> dict:
    path = EXAMPLES / name
    if not path.is_file() or path.suffix != ".yaml":
        raise HTTPException(status_code=404, detail=f"no example named {name!r}")
    return {"name": name, "panel": Panel.from_yaml(path.read_text(encoding="utf-8")).model_dump(mode="json")}
