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

from ..model.layers import ImageLayer
from ..model.panel import SIZES, Panel
from ..render.compositor import Compositor, is_dynamic
from ..render.paint import FONT_DIR
from ..sensors import connectors, stub
from ..device.rev_a import BYTES_PER_SECOND, FrameStreamer, command

COMMAND = command(0, 0, 0, 0, 0)
MS_PER_RECT = 0.174      # fitted to the panel; see millis() in cost()
MS_PER_UPDATE = 14.9

router = APIRouter(prefix="/api", tags=["render"])

from ..paths import DATA as ROOT, EXAMPLES  # ROOT: where library/x.png resolves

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


def _preview(panel: Panel, phase: float, *, live_clock: bool = True):
    """The readings a preview draws: the stub, plus every bound reading it lacks.

    A reading from a source is drawn moving around the value the source last
    returned, if it is connected, and within its layer's range if not, so a
    panel built on sources previews with something in it. The live readings
    are taken from the cache as they stand and never refreshed from here:
    refreshing means asking every source, and doing that from inside Play
    would stall a frame every half minute.
    """
    from ..sensors import timers

    snap = stub.snapshot(phase, live_clock=live_clock)
    # Timers before the fill, so a layer bound to one is drawn from the real
    # arithmetic rather than given an invented value like a missing reading.
    timers.apply(snap, panel.timers, stub.clock(phase, live_clock).astimezone())
    return stub.fill_missing(snap, panel.layers, phase, _live_cache.get("live"),
                             extra=tuple(p for p in [panel.pages.bind] if p))


@router.post("/render", responses={200: {"content": {"image/png": {}}}})
def render_panel(req: RenderRequest) -> Response:
    """Composite a panel and return it as a PNG."""
    try:
        comp = _compositor(req.panel)
        snap = _preview(req.panel, req.phase, live_clock=req.live_clock)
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


# Reading the real sensors costs a moment and the answer barely changes, so it
# is read once and reused. What matters to the editor is not the value but
# whether this machine can supply one at all.
_live_cache: dict = {"at": 0.0, "live": {}, "unavailable": set(), "error": None}
LIVE_TTL = 30.0


def clear_live_cache() -> None:
    """Forget what the sensors last said. For tests, and after settings change."""
    _live_cache.update(at=0.0, live={}, unavailable=set(), error=None)


def _live_readings() -> dict:
    """What the real sensors report here, and what they cannot report at all.

    The editor previews with stub sensors, which fabricate a plausible value for
    every path. That is right for designing against, and wrong as the only
    thing you ever see: a panel bound to a sensor this machine cannot provide
    looks perfect in the editor and reads 0 on the glass. CPU temperature is
    the usual one, since psutil cannot read it on Windows at all.
    """
    if time.monotonic() - _live_cache["at"] < LIVE_TTL and _live_cache["live"]:
        return _live_cache
    try:
        from ..sensors.live import LiveSensors

        sensors = LiveSensors()
        snap = sensors.snapshot()
        _live_cache.update(
            at=time.monotonic(),
            live={p: {"value": snap.reading(p).value, "text": snap.reading(p).text,
                      "unit": snap.reading(p).unit}
                  for p in snap.paths()},
            unavailable=set(sensors.unavailable), error=None)
    except Exception as e:
        # Never let a sensor library take the editor down; the picker simply
        # stops saying which readings are unavailable.
        _live_cache.update(at=time.monotonic(), error=f"{type(e).__name__}: {e}")
    return _live_cache


@router.get("/sensors")
def list_sensors(phase: float = 0.0) -> dict:
    """Every binding path with its stub value, and whether this machine has it."""
    snap = stub.snapshot(phase)
    live = _live_readings()
    out = []
    for p in snap.paths():
        r = snap.reading(p)
        entry = {"path": p, "value": r.value, "unit": r.unit, "text": r.text,
                 "has_history": p in snap.histories}
        if not live["error"]:
            entry["unavailable"] = p in live["unavailable"]
            here = live["live"].get(p)
            if here is not None:
                entry["live"] = here["text"] if here["text"] else here["value"]
        # What would have to be connected for this reading to be real. The
        # picker hides a reading nothing is behind yet and offers this instead,
        # so nobody binds a layer to a number that will be 0 on the glass.
        out.append(entry)

    # Readings a source supplies, which the stub knows nothing about: they
    # exist only because something real is behind them, under that source's own
    # path, so they are listed only while that is still true.
    known = {e["path"] for e in out}
    for path, here in sorted(live["live"].items()):
        if path in known or path in live["unavailable"]:
            continue
        out.append({"path": path,
                    "value": here["value"], "unit": "", "text": here["text"],
                    "has_history": False, "unavailable": False,
                    "live": here["text"] if here["text"] else here["value"]})

    # One line per source that could be added, so the picker says where more
    # readings come from rather than leaving the list looking like all there
    # is. A source already set up is still offered: a second one of the same
    # kind is the point of numbering them, and three weather sources is how a
    # panel shows three towns.
    from .. import settings as _store

    have: dict[str, int] = {}
    for c in (_store.load().get("connectors") or []):
        if c.get("kind"):
            have[c["kind"]] = have.get(c["kind"], 0) + 1
    offers = [
        {"kind": kind,
         # What this kind calls its readings, so the editor can work out which
         # source a dead binding like /weather2/temperature_2m was waiting on.
         "source": connectors.source_name(kind),
         "action": (f"Add another {info['label']}" if have.get(kind)
                    else f"Add {info['label']}"),
         "have": have.get(kind, 0),
         "paths": [], "groups": ["add"], "connected": bool(have.get(kind)),
         # Sources from spec files run to dozens, so the picker lists one only
         # once it is connected. Every offer still travels, because a dead
         # binding like /pihole1/... is matched to its kind through them.
         "listed": kind in connectors.BUILT_IN or bool(have.get(kind))}
        for kind, info in connectors.available_kinds().items()
    ]
    offers.append({"kind": "", "source": "", "have": 0, "paths": [], "groups": ["add"],
                   "connected": False, "listed": True,
                   "action": "Find a source in the full list"})

    # One run per heading. The readings found only in the live snapshot were
    # appended after the stub's, so net.* appeared twice in the picker with a
    # NETWORK heading over each half. Readings this machine takes for itself
    # stay first; a source's own readings follow, grouped by source.
    out.sort(key=lambda e: (e["path"].startswith("/"), e["path"]))

    return {"paths": out,
            "live_error": live["error"],
            "offers": sorted(offers, key=lambda o: o["action"]),
            "unavailable": sorted(live["unavailable"])}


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


class CostRequest(BaseModel):
    panel: dict
    phase: float = 0.0
    ticks: int = Field(default=6, ge=2, le=30)


@router.post("/cost")
def cost(req: CostRequest) -> dict:
    """What this panel costs to keep on the screen, without needing the screen.

    The display is only updated where the picture changed, so a panel's running
    cost is set by how much of it moves rather than by how complicated it is. A
    blurred glow is the expensive case: it spreads one changing value over a
    wide area, and every pixel of that area is retransmitted. Showing the number
    while you design is the only way that trade-off is visible before you have
    built the whole thing.
    """
    panel = Panel.model_validate(req.panel)
    comp = _compositor(panel)

    class Sink:
        """Counts what a real push would send, and writes nothing anywhere."""

        def __init__(self) -> None:
            self.rects = 0
            self.bytes = 0

        def blit_many(self, rects, src) -> int:
            n = sum(w * h * 2 + len(COMMAND) for _, _, w, h in rects)
            self.rects += len(rects)
            self.bytes += n
            return n

    sink = Sink()
    streamer = FrameStreamer(sink)
    t0 = time.perf_counter()
    # Deliberately not the live clock: asked twice about the same panel this
    # must give the same answer, or the figure it reports cannot be compared
    # with anything, including itself a second later.
    streamer.update(comp.frame(_preview(panel, req.phase, live_clock=False)))
    full_bytes, full_rects = sink.bytes, sink.rects

    ticks = []
    for i in range(1, req.ticks + 1):
        sink.rects = sink.bytes = 0
        streamer.update(comp.frame(_preview(panel, req.phase + i, live_clock=False)))
        ticks.append((sink.rects, sink.bytes))
    composite_ms = (time.perf_counter() - t0) * 1000 / (req.ticks + 1)

    # A slideshow spends almost nothing between pictures and a whole frame when
    # one changes, so sampling a few seconds says "free" about a panel that is
    # not. Cross one interval deliberately and report that separately.
    periodic = None
    intervals = [L.interval for L in panel.layers
                 if isinstance(L, ImageLayer) and L.interval > 0]
    if intervals:
        step = min(intervals)
        sink.rects = sink.bytes = 0
        streamer.update(comp.frame(
            _preview(panel, req.phase + req.ticks + step, live_clock=False)))
        periodic = {"seconds": step, "bytes": sink.bytes, "rects": sink.rects}

    per_tick = sorted(b for _, b in ticks)
    median = per_tick[len(per_tick) // 2]
    worst = per_tick[-1]
    rects = sorted(r for r, _ in ticks)[len(ticks) // 2]

    def millis(n: int, r: int) -> float:
        """Time on the wire, fitted to measurements from the panel itself.

        Bytes at the measured link rate, plus a cost per rectangle (each needs
        its own command, and the device parses it) and a fixed cost per update
        (the flush and the turnaround). Fitted against three real panels of
        very different shapes: 10 KB/67 rects, 21 KB/113, 76 KB/382. Within 3%
        on all three, which is as good as this needs to be, since it exists to
        tell cheap from expensive rather than to predict a stopwatch.
        """
        return n / BYTES_PER_SECOND * 1000 + r * MS_PER_RECT + MS_PER_UPDATE

    return {
        "full": {"bytes": full_bytes, "rects": full_rects,
                 "ms": round(millis(full_bytes, full_rects), 1)},
        "tick": {"bytes": median, "rects": rects, "ms": round(millis(median, rects), 1)},
        "worst": {"bytes": worst, "ms": round(millis(worst, rects), 1)},
        "periodic": None if periodic is None else {
            **periodic, "ms": round(millis(periodic["bytes"], periodic["rects"]), 1)},
        "composite_ms": round(composite_ms, 1),
        "share_of_full": round(median / full_bytes, 3) if full_bytes else 0.0,
    }


@router.get("/format")
def preview_format(spec: str, path: str | None = None, phase: float = 0.0) -> dict:
    """What a format string produces, using the same code the renderer uses.

    The format field is the one place in the editor where you cannot tell what
    you will get without running it: `{value:.1f}{unit}` is not self-evident,
    and a spec that fails falls back to the bare value rather than erroring, so
    a mistake looks like a working panel showing the wrong thing. This lets the
    editor show the answer beside the field.
    """
    from types import SimpleNamespace

    snap = stub.snapshot(phase)
    if path:
        # A source's reading, /fx1/USD, is not in the stub. Without this the
        # field said "not bound" beside a layer that plainly is.
        stub.fill_missing(snap, [SimpleNamespace(bind=path)], phase,
                          _live_cache.get("live"))
    reading = snap.reading(path) if path else None
    if reading is None or path not in set(snap.paths()):
        return {"text": spec, "bound": False,
                "note": "not bound to a reading, so the text is used as it is"}
    out = reading.formatted(spec)
    # formatted() swallows a bad spec and returns the bare value. Say so, since
    # silently showing something close to right is the trap here.
    fell_back = out == str(reading.text if reading.text is not None else reading.value)
    return {"text": out, "bound": True,
            "note": "this spec does not apply to that reading, so it is being ignored"
                    if fell_back and "{" in spec and spec != "{value}" else ""}


@router.get("/fonts/file/{family}/{face}")
def font_file(family: str, face: str) -> Response:
    """Serve a font file so the editor can preview a face in its own typeface.

    Names are resolved against the font directory and re-checked afterwards: a
    family or face containing a traversal lands outside it and is refused.
    """
    from ..safety import plain_name

    if not (plain_name(family) and plain_name(face)):
        raise HTTPException(400, "not a font in the font directory")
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
    from ..safety import plain_name

    # Before resolve(): on Windows resolving \\host\share already contacts it.
    if not plain_name(name):
        raise HTTPException(400, "not an example panel")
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
                 "description": "", "layers": 0, "size": None, "category": ""}
        try:
            panel = Panel.from_yaml(path.read_text(encoding="utf-8"))
            entry.update(
                name=(panel.meta.name if panel.meta else None) or entry["name"],
                description=(panel.meta.description if panel.meta else "") or "",
                category=(panel.meta.category if panel.meta else "") or "",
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
    img = Compositor(panel, base_dir=ROOT).frame(_preview(panel, phase))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "WEBP", quality=82)
    return Response(buf.getvalue(), media_type="image/webp",
                    headers={"Cache-Control": "max-age=30"})


@router.get("/examples/{name}")
def get_example(name: str) -> dict:
    path = _safe_example(name)
    return {"name": name, "panel": Panel.from_yaml(path.read_text(encoding="utf-8")).model_dump(mode="json")}
