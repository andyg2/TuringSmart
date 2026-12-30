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
    comp = Compositor(panel, base_dir=ROOT)  # so library/x.png resolves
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


@router.get("/fonts/file/{family}/{face}")
def font_file(family: str, face: str) -> Response:
    """Serve a font file so the editor can preview a face in its own typeface.

    Names are resolved against the font directory and re-checked afterwards: a
    family or face containing a traversal lands outside it and is refused.
    """
    path = (FONT_DIR / family / face).resolve()
    if not path.is_relative_to(FONT_DIR.resolve()) or path.suffix.lower() not in (".ttf", ".otf"):
        raise HTTPException(400, "not a font in the font directory")
    if not path.is_file():
        raise HTTPException(404, f"no such font: {family}/{face}")
    kind = "font/otf" if path.suffix.lower() == ".otf" else "font/ttf"
    return Response(path.read_bytes(), media_type=kind,
                    headers={"Cache-Control": "max-age=3600"})


@router.get("/sizes")
def list_sizes() -> dict:
    return {"sizes": [
        {"size": s, "landscape": [w, h], "portrait": [min(w, h), max(w, h)]}
        for s, (w, h) in SIZES.items()
    ]}


def _safe_example(name: str) -> Path:
    path = (EXAMPLES / name).resolve()
    if not path.is_relative_to(EXAMPLES.resolve()) or path.suffix != ".yaml":
        raise HTTPException(400, "not an example panel")
    if not path.is_file():
        raise HTTPException(404, f"no example named {name!r}")
    return path


@router.get("/examples")
def list_examples() -> dict:
    """Starting points, with enough detail for a gallery to describe them."""
    out = []
    for path in sorted(EXAMPLES.glob("*.panel.yaml")):
        entry = {"file": path.name, "name": path.stem.replace(".panel", ""),
                 "description": "", "layers": 0, "size": None}
        try:
            panel = Panel.from_yaml(path.read_text(encoding="utf-8"))
            entry.update(
                name=(panel.meta.name if panel.meta else None) or entry["name"],
                description=(panel.meta.description if panel.meta else "") or "",
                layers=len(panel.layers),
                size=panel.canvas.size,
            )
        except Exception as e:                      # a broken example is worth
            entry["error"] = f"{type(e).__name__}: {e}"   # seeing, not hiding
        out.append(entry)
    return {"examples": out}


@router.get("/examples/{name}/thumb")
def example_thumb(name: str, phase: float = 3.0) -> Response:
    """A rendered preview, so the gallery shows the panel rather than its name."""
    path = _safe_example(name)
    panel = Panel.from_yaml(path.read_text(encoding="utf-8"))
    img = Compositor(panel, base_dir=ROOT).frame(stub.snapshot(phase))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "WEBP", quality=82)
    return Response(buf.getvalue(), media_type="image/webp",
                    headers={"Cache-Control": "max-age=30"})


@router.get("/examples/{name}")
def get_example(name: str) -> dict:
    path = EXAMPLES / name
    if not path.is_file() or path.suffix != ".yaml":
        raise HTTPException(status_code=404, detail=f"no example named {name!r}")
    return {"name": name, "panel": Panel.from_yaml(path.read_text(encoding="utf-8")).model_dump(mode="json")}
