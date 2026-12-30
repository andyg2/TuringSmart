"""Compose a panel into a full RGBA frame with Skia.

The whole frame is always composited. Working out what changed and sending only
that is the transport layer's job, not this module's. Keeping them separate is
what gives us real alpha and removes ghosting.
"""
from __future__ import annotations

import functools
import random
from pathlib import Path

import numpy as np
import skia
from PIL import Image, ImageEnhance, ImageFilter

from ..model.layers import (BarLayer, ImageLayer, Layer, LineGraphLayer, RadialLayer,
                            RectLayer, TextLayer, TextSpec)
from ..model.geometry import Size
from ..model.panel import Panel
from ..sensors.base import Snapshot
from . import paint as P
from .paint import parse_color


def _rect(x: float, y: float, w: float, h: float) -> skia.Rect:
    return skia.Rect.MakeXYWH(x, y, w, h)


_FX = {"left": 0.0, "top-left": 0.0, "bottom-left": 0.0,
       "top": 0.5, "center": 0.5, "bottom": 0.5,
       "right": 1.0, "top-right": 1.0, "bottom-right": 1.0}
_FY = {"top-left": 0.0, "top": 0.0, "top-right": 0.0,
       "left": 0.5, "center": 0.5, "right": 0.5,
       "bottom-left": 1.0, "bottom": 1.0, "bottom-right": 1.0}


def text_box(s: str, x: float, y: float, anchor: str, fnt) -> tuple[float, float, float, float]:
    """Box a string occupies, and the baseline to draw it at.

    Returns (left, top, width, height). Measuring and drawing share this so a
    hit box can never drift from the pixels.
    """
    w = fnt.measureText(s)
    m = fnt.getMetrics()
    ascent, descent = -m.fAscent, m.fDescent
    h = ascent + descent
    return x - w * _FX.get(anchor, 0.0), y - h * _FY.get(anchor, 0.0), w, h


def _draw_text(canvas, s: str, x: float, y: float, anchor: str, fnt, pnt) -> None:
    """Place text by its box, not its baseline, so anchors behave predictably."""
    left, top, _, _ = text_box(s, x, y, anchor, fnt)
    canvas.drawString(s, left, top - fnt.getMetrics().fAscent, fnt, pnt)


def _draw_rect(canvas, layer: RectLayer, snap, base) -> None:
    x, y = layer.at.top_left(layer.size.w, layer.size.h)
    r = _rect(x, y, layer.size.w, layer.size.h)
    if layer.fill is not None:
        p = P.with_shadow(P.fill_paint(layer.fill, r), layer.shadow)
        canvas.drawRoundRect(r, layer.radius, layer.radius, p)
    if layer.stroke is not None:
        canvas.drawRoundRect(r, layer.radius, layer.radius, P.stroke_paint(layer.stroke, r))


PICTURE_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")


@functools.lru_cache(maxsize=64)
def _folder_pictures(folder: str, stamp: float) -> tuple[str, ...]:
    """Pictures in a folder, sorted. `stamp` is the folder mtime, so adding a
    photo invalidates the cache without us polling the disk every frame."""
    d = Path(folder)
    return tuple(sorted(str(p) for p in d.iterdir()
                        if p.is_file() and p.suffix.lower() in PICTURE_TYPES))


def pictures_for(layer: ImageLayer, base: Path) -> tuple[str, ...]:
    """Every picture this layer can show. One entry for a plain file source."""
    if not layer.source.strip():
        # An empty source would resolve to the base directory, which is a real
        # folder, and the layer would quietly show whatever happens to be in it.
        return ()
    src = (base / layer.source).resolve() if not Path(layer.source).is_absolute() \
        else Path(layer.source)
    if src.is_dir():
        try:
            return _folder_pictures(str(src), src.stat().st_mtime)
        except OSError:
            return ()
    if layer.interval > 0 and not src.exists():
        # A slideshow whose folder is gone: report it as a folder, not as one
        # missing file, which is what the user actually needs to hear.
        return ()
    return (str(src),)


def current_picture(layer: ImageLayer, snap, base: Path) -> str | None:
    """Which picture is showing at this moment."""
    shots = pictures_for(layer, base)
    if not shots:
        return None
    if len(shots) == 1 or layer.interval <= 0:
        return shots[0]
    step = int(getattr(snap, "at", 0.0) // layer.interval)
    if layer.order == "shuffle":
        # Deterministic: the same folder always yields the same running order,
        # so a restart does not replay the pictures you just watched.
        order = list(shots)
        random.Random(hash(shots)).shuffle(order)
        shots = tuple(order)
    return shots[step % len(shots)]


@functools.lru_cache(maxsize=16)
def _vignette_mask(w: int, h: int, strength: float) -> Image.Image:
    """A radial darkening mask, strongest in the corners.

    Built from the normalised distance to centre so it stays round-ish on a
    non-square box rather than tracking the aspect ratio into an oval.
    """
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx - (w - 1) / 2) / max(w / 2, 1)
    ny = (yy - (h - 1) / 2) / max(h / 2, 1)
    d = np.sqrt(nx * nx + ny * ny) / np.sqrt(2.0)      # 0 centre, 1 corner
    shade = 1.0 - strength * np.clip(d, 0, 1) ** 2
    return Image.fromarray((np.clip(shade, 0, 1) * 255).astype(np.uint8), "L")


def _apply_adjust(img: Image.Image, blur: float, brightness: float, contrast: float,
                  saturation: float, vignette: float, tint: str | None) -> Image.Image:
    """The darkroom, in the order a darkroom would do it.

    Blur first, so it works on the real pixels rather than on tinted ones;
    tone next; then tint and vignette, which are things laid over the result.
    """
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    if brightness != 1.0:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if contrast != 1.0:
        img = ImageEnhance.Contrast(img).enhance(contrast)
    if saturation != 1.0:
        img = ImageEnhance.Color(img).enhance(saturation)
    if tint is not None:
        r, g, b, a = parse_color(tint)
        if a > 0:
            wash = Image.new("RGBA", img.size, (r, g, b, a))
            img = Image.alpha_composite(img, wash)
    if vignette > 0:
        shade = _vignette_mask(img.width, img.height, vignette)
        rgb = Image.composite(img.convert("RGB"),
                              Image.new("RGB", img.size, (0, 0, 0)), shade)
        img = Image.merge("RGBA", (*rgb.split(), img.split()[3]))
    return img


@functools.lru_cache(maxsize=24)
def _fitted(path: str, stamp: float, tw: int, th: int, fit: str,
            fx: float, fy: float, adjust: tuple = ()) -> tuple[bytes, int, int]:
    """Decode, scale and crop once. Decoding a camera JPEG every frame would
    cost more than the whole rest of the composite."""
    img = Image.open(path).convert("RGBA")
    if fit == "stretch":
        img = img.resize((tw, th), Image.LANCZOS)
    elif fit in ("cover", "contain"):
        scale = (max if fit == "cover" else min)(tw / img.width, th / img.height)
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                         Image.LANCZOS)
        if fit == "cover":
            # Crop toward the focal point rather than always the centre, so a
            # landscape photo on a portrait panel can keep faces in frame.
            left = (img.width - tw) * fx
            top = (img.height - th) * fy
            left = min(max(0, round(left)), max(0, img.width - tw))
            top = min(max(0, round(top)), max(0, img.height - th))
            img = img.crop((left, top, left + tw, top + th))
    if adjust:
        img = _apply_adjust(img, *adjust)
    return img.tobytes(), img.width, img.height


def _draw_missing(canvas, layer: ImageLayer, note: str) -> None:
    """Draw a placeholder where a picture should be.

    A missing picture must not take the whole panel down with it. In the editor
    this says what is wrong exactly where the problem is, which beats a message
    under the stage; in an exported app it means the clock and the gauges keep
    working while one photo is missing.
    """
    w = layer.size.w if layer.size else 120.0
    h = layer.size.h if layer.size else 90.0
    x, y = layer.at.top_left(w, h)
    box = _rect(x, y, w, h)

    back = skia.Paint(Color=skia.Color(32, 20, 20, 255), AntiAlias=True)
    canvas.drawRoundRect(box, layer.radius, layer.radius, back)
    edge = skia.Paint(Color=skia.Color(190, 80, 80, 255), AntiAlias=True,
                      Style=skia.Paint.kStroke_Style, StrokeWidth=1.0)
    canvas.drawRoundRect(box, layer.radius, layer.radius, edge)

    canvas.save()
    canvas.clipRect(box)
    hatch = skia.Paint(Color=skia.Color(190, 80, 80, 60), AntiAlias=True, StrokeWidth=1.0)
    step = 10
    for i in range(int(-h), int(w) + 1, step):
        canvas.drawLine(x + i, y + h, x + i + h, y, hatch)

    fnt = P.fallback_font(min(11.0, max(7.0, h / 7)))
    ink = skia.Paint(Color=skia.Color(255, 190, 190, 255), AntiAlias=True)
    for n, line in enumerate(note.split("\n")[:3]):
        tw = fnt.measureText(line) or 1.0
        canvas.drawString(line, x + max(2.0, (w - tw) / 2),
                          y + h / 2 + (n - 0.5) * (fnt.getSize() + 2), fnt, ink)
    canvas.restore()


def _draw_image(canvas, layer: ImageLayer, snap, base: Path) -> None:
    path = current_picture(layer, snap, base)
    if path is None:
        _draw_missing(canvas, layer, f"no pictures in\n{Path(layer.source).name or '(no source)'}")
        return
    try:
        stamp = Path(path).stat().st_mtime
    except OSError:
        _draw_missing(canvas, layer, f"missing\n{Path(path).name}")
        return
    if layer.size is not None:
        tw, th = int(layer.size.w), int(layer.size.h)
    else:
        with Image.open(path) as probe:
            tw, th = probe.width, probe.height
    adjust = () if layer.adjust.is_identity() else layer.adjust.key()
    try:
        raw, iw, ih = _fitted(path, stamp, tw, th, layer.fit, *layer.focus, adjust)
    except (OSError, ValueError):
        # A file that exists but is not a picture, or is truncated.
        _draw_missing(canvas, layer, f"unreadable\n{Path(path).name}")
        return
    img = Image.frombytes("RGBA", (iw, ih), raw)

    x, y = layer.at.top_left(img.width, img.height)
    if layer.fit == "contain" and layer.background is not None and layer.size is not None:
        bx, by = layer.at.top_left(tw, th)
        box = _rect(bx, by, tw, th)
        canvas.drawRoundRect(box, layer.radius, layer.radius,
                             P.fill_paint(layer.background, box))
        x = bx + (tw - img.width) / 2
        y = by + (th - img.height) / 2
    ski = skia.Image.frombytes(img.tobytes(), (img.width, img.height), skia.kRGBA_8888_ColorType)
    if layer.radius > 0:
        canvas.save()
        canvas.clipRRect(skia.RRect.MakeRectXY(_rect(x, y, img.width, img.height),
                                               layer.radius, layer.radius), doAntiAlias=True)
        canvas.drawImage(ski, x, y)
        canvas.restore()
    else:
        canvas.drawImage(ski, x, y)


def _draw_text_layer(canvas, layer: TextLayer, snap: Snapshot, base) -> None:
    s = snap.text(layer.bind, layer.format) if layer.bind else (layer.text or "")
    fnt = P.font(layer.font, layer.size)
    w, h = fnt.measureText(s) or 1.0, layer.size
    x, y = layer.at.x, layer.at.y
    p = P.with_shadow(P.fill_paint(layer.fill, _rect(x - w / 2, y - h / 2, w, h)), layer.shadow)
    _draw_text(canvas, s, x, y, layer.at.anchor, fnt, p)


def _draw_bar(canvas, layer: BarLayer, snap: Snapshot, base) -> None:
    x, y = layer.at.top_left(layer.size.w, layer.size.h)
    w, h = layer.size.w, layer.size.h
    outer = _rect(x, y, w, h)
    if layer.track is not None:
        canvas.drawRoundRect(outer, layer.radius, layer.radius, P.fill_paint(layer.track, outer))
    f = layer.fraction(snap.value(layer.bind))
    if f <= 0:
        return
    if layer.direction in ("right", "left"):
        fw = w * f
        fr = _rect(x if layer.direction == "right" else x + w - fw, y, fw, h)
    else:
        fh = h * f
        fr = _rect(x, y + h - fh if layer.direction == "up" else y, w, fh)
    # Gradient stops map across the whole bar, not the filled part, so colour
    # at a given value stays put as the bar grows.
    p = P.with_shadow(P.fill_paint(layer.fill, outer), layer.shadow)
    canvas.save()
    canvas.clipRect(fr, doAntiAlias=True)
    canvas.drawRoundRect(outer, layer.radius, layer.radius, p)
    canvas.restore()


def _arc(oval: skia.Rect, start: float, sweep: float) -> skia.Path:
    path = skia.Path()
    path.addArc(oval, start, sweep)
    return path


def _draw_radial(canvas, layer: RadialLayer, snap: Snapshot, base) -> None:
    cx, cy, r = layer.at.x, layer.at.y, layer.radius
    oval = skia.Rect.MakeLTRB(cx - r, cy - r, cx + r, cy + r)
    f = layer.fraction(snap.value(layer.bind))

    def arc_paint(fill, shadow=None):
        p = P.fill_paint(fill, oval)
        p.setStyle(skia.Paint.kStroke_Style)
        p.setStrokeWidth(layer.thickness)
        p.setStrokeCap(P.cap_style(layer.cap))
        return P.with_shadow(p, shadow)

    # Accumulate every segment into two paths and draw each with ONE paint.
    # Drawing per segment rebuilds the gradient shader each time, and a shadow
    # filter per segment forces an offscreen layer per segment: together that
    # cost 70 ms on a 26 segment gauge. One path, one paint, one pass.
    lit_path, track_path = skia.Path(), skia.Path()
    if layer.segments > 0:
        step = layer.sweep / layer.segments
        lit = round(layer.segments * f)
        for i in range(layer.segments):
            sw = step - layer.gap
            if sw <= 0:
                continue
            (lit_path if i < lit else track_path).addArc(
                oval, layer.start + i * step + layer.gap / 2, sw)
    else:
        track_path.addArc(oval, layer.start, layer.sweep)
        if f > 0:
            lit_path.addArc(oval, layer.start, layer.sweep * f)

    if layer.track is not None and not track_path.isEmpty():
        canvas.drawPath(track_path, arc_paint(layer.track))
    if not lit_path.isEmpty():
        canvas.drawPath(lit_path, arc_paint(layer.fill, layer.shadow))

    if layer.text is not None:
        spec: TextSpec = layer.text
        s = snap.text(layer.bind, spec.format)
        fnt = P.font(spec.font, spec.size)
        p = P.fill_paint(spec.fill, oval)
        _draw_text(canvas, s, cx + spec.offset[0], cy + spec.offset[1], "center", fnt, p)


def _draw_linegraph(canvas, layer: LineGraphLayer, snap: Snapshot, base) -> None:
    x, y = layer.at.top_left(layer.size.w, layer.size.h)
    w, h = layer.size.w, layer.size.h
    box = _rect(x, y, w, h)
    hist = snap.history(layer.bind, layer.history)
    lo, hi = (min(hist), max(hist)) if layer.autoscale else (layer.min, layer.max)
    if hi == lo:
        hi = lo + 1.0
    step = w / max(1, len(hist) - 1)
    pts = [(x + i * step, y + h - (max(lo, min(hi, v)) - lo) / (hi - lo) * h)
           for i, v in enumerate(hist)]

    if layer.under is not None:
        area = skia.Path()
        area.moveTo(pts[0][0], y + h)
        for px, py in pts:
            area.lineTo(px, py)
        area.lineTo(pts[-1][0], y + h)
        area.close()
        canvas.drawPath(area, P.fill_paint(layer.under, box))

    if layer.baseline is not None:
        bp = skia.Paint(AntiAlias=True, Color=P.color(layer.baseline), StrokeWidth=1,
                        Style=skia.Paint.kStroke_Style)
        canvas.drawLine(x, y + h, x + w, y + h, bp)

    line = skia.Path()
    line.moveTo(*pts[0])
    for px, py in pts[1:]:
        line.lineTo(px, py)
    canvas.drawPath(line, P.stroke_paint(layer.stroke, box))


_DISPATCH = {
    RectLayer: _draw_rect, ImageLayer: _draw_image, TextLayer: _draw_text_layer,
    BarLayer: _draw_bar, RadialLayer: _draw_radial, LineGraphLayer: _draw_linegraph,
}


def layer_bounds(layer: Layer, snap: Snapshot, base_dir: Path) -> tuple[float, float, float, float]:
    """Axis-aligned box a layer occupies, as (x, y, w, h).

    Lives in the backend on purpose: the browser must not reimplement placement.
    """
    if isinstance(layer, TextLayer):
        s = snap.text(layer.bind, layer.format) if layer.bind else (layer.text or "")
        fnt = P.font(layer.font, layer.size)
        return text_box(s or " ", layer.at.x, layer.at.y, layer.at.anchor, fnt)
    if isinstance(layer, RadialLayer):
        r = layer.radius + layer.thickness / 2
        return layer.at.x - r, layer.at.y - r, r * 2, r * 2
    if isinstance(layer, ImageLayer):
        if layer.size is not None:
            w, h = layer.size.w, layer.size.h
        else:
            path = current_picture(layer, snap, Path(base_dir))
            if path:
                with Image.open(path) as im:
                    w, h = im.width, im.height
            else:
                w = h = 32.0
        x, y = layer.at.top_left(w, h)
        return x, y, w, h
    size = getattr(layer, "size", None)
    if size is not None:
        x, y = layer.at.top_left(size.w, size.h)
        return x, y, size.w, size.h
    return layer.at.x, layer.at.y, 0.0, 0.0


def is_dynamic(layer: Layer) -> bool:
    """True when a layer's appearance can change between frames.

    A slideshow counts even though it reads no sensor: baking it into the
    cached static base would freeze it on its first picture.
    """
    if getattr(layer, "bind", None) is not None:
        return True
    return isinstance(layer, ImageLayer) and layer.interval > 0


class Compositor:
    """Renders frames for one panel, caching everything that cannot change.

    A full-canvas linear gradient costs about 16 ms to rasterise against 0.15 ms
    for a solid fill, and static labels and panels cost real time too. None of it
    changes between frames, so the background and every static layer are baked
    once into a base image and blitted in a fraction of a millisecond.
    """

    def __init__(self, panel: Panel, *, base_dir: Path | str = ".") -> None:
        self.panel = panel
        self.base_dir = Path(base_dir)
        self.width, self.height = panel.canvas.resolve()
        self._base: skia.Image | None = None

    def invalidate(self) -> None:
        """Drop the cached static layers. Call after editing the panel."""
        self._base = None

    def _draw_layer(self, canvas, layer: Layer) -> None:
        draw = _DISPATCH[type(layer)]
        if layer.opacity < 1.0:
            canvas.saveLayerAlpha(None, int(layer.opacity * 255))
            draw(canvas, layer, _EMPTY, self.base_dir)
            canvas.restore()
        else:
            draw(canvas, layer, _EMPTY, self.base_dir)

    def _build_base(self) -> skia.Image:
        surface = skia.Surface(self.width, self.height)
        with surface as canvas:
            canvas.clear(skia.Color(0, 0, 0, 0))
            if self.panel.canvas.background is not None:
                full = _rect(0, 0, self.width, self.height)
                canvas.drawRect(full, P.fill_paint(self.panel.canvas.background, full))
            for layer in self.panel.layers:
                if layer.visible and not is_dynamic(layer):
                    self._draw_layer(canvas, layer)
        return surface.makeImageSnapshot()

    def bounds(self, snap: Snapshot) -> list[dict]:
        """Hit boxes for every layer, in paint order.

        Carries the anchor factors so the editor can turn a dragged box back
        into an anchored point without reimplementing placement, and a `resize`
        hint saying which dimension a handle should drive.
        """
        out = []
        for layer in self.panel.layers:
            x, y, w, h = layer_bounds(layer, snap, self.base_dir)
            if isinstance(layer, RadialLayer):
                fx = fy = 0.5
                resize = "radius"
            else:
                fx, fy = _FX.get(layer.at.anchor, 0.0), _FY.get(layer.at.anchor, 0.0)
                # TextLayer.size is a FONT SIZE (a float), not a Size box. Test
                # for the box type, or text layers get box handles that write
                # size.w onto a number and corrupt the layer.
                if isinstance(getattr(layer, "size", None), Size):
                    resize = "size"
                elif isinstance(layer, TextLayer):
                    resize = "font"
                else:
                    resize = "none"
            out.append({"id": layer.id, "type": layer.type, "visible": layer.visible,
                        "dynamic": is_dynamic(layer), "resize": resize,
                        "fx": fx, "fy": fy,
                        "x": round(x, 2), "y": round(y, 2),
                        "w": round(w, 2), "h": round(h, 2)})
        return out

    def frame(self, snap: Snapshot) -> Image.Image:
        """Composite one frame as an RGBA PIL image."""
        if self._base is None:
            self._base = self._build_base()
        surface = skia.Surface(self.width, self.height)
        with surface as canvas:
            canvas.drawImage(self._base, 0, 0)
            for layer in self.panel.layers:
                if not layer.visible or not is_dynamic(layer):
                    continue
                draw = _DISPATCH[type(layer)]
                if layer.opacity < 1.0:
                    canvas.saveLayerAlpha(None, int(layer.opacity * 255))
                    draw(canvas, layer, snap, self.base_dir)
                    canvas.restore()
                else:
                    draw(canvas, layer, snap, self.base_dir)
        # colorType is mandatory: bare toarray() returns native BGRA, which
        # silently swaps red and blue. See tests/test_channel_order.py.
        return Image.fromarray(
            surface.toarray(colorType=skia.kRGBA_8888_ColorType), "RGBA")


_EMPTY = Snapshot()


def render(panel: Panel, snap: Snapshot, *, base_dir: Path | str = ".") -> Image.Image:
    """One-shot render. Prefer Compositor when rendering repeatedly."""
    return Compositor(panel, base_dir=base_dir).frame(snap)
