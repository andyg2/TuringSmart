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

from ..model.layers import (BarLayer, ImageLayer, Layer, LineGraphLayer, QrLayer,
                            RadialLayer, RectLayer, TextLayer, TextSpec)
from ..model.style import SolidFill
from ..safety import is_remote_path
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


def bound_picture(layer: ImageLayer, snap) -> str | None:
    """The picture a reading names, if it is one this machine can safely open.

    The reading comes from a source, and a source such as MQTT or any JSON
    endpoint can say whatever it likes. So the same rule as a typed source
    holds: a file on this machine, never a share, which Windows would offer
    the login's password hash to just for being opened.
    """
    reading = snap.reading(layer.bind) if layer.bind else None
    shown = (reading.text or "").strip() if reading else ""
    if not shown or is_remote_path(shown):
        return None
    path = Path(shown)
    if not path.is_absolute() or path.suffix.lower() not in PICTURE_TYPES:
        return None
    return str(path) if path.is_file() else None


def current_picture(layer: ImageLayer, snap, base: Path) -> str | None:
    """Which picture is showing at this moment."""
    if layer.bind:
        return bound_picture(layer, snap)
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
        if layer.bind:
            _draw_missing(canvas, layer, f"waiting for a picture\nfrom {layer.bind}")
        else:
            _draw_missing(canvas, layer,
                          f"no pictures in\n{Path(layer.source).name or '(no source)'}")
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


ELLIPSIS = "..."
SCROLL_GAP = 0.6          # of the box width, between the end of a line and its repeat


def _break_word(word: str, width: float, fnt) -> list[str]:
    """A word too long for the box, cut where it overflows."""
    out, cur = [], ""
    for ch in word:
        if cur and fnt.measureText(cur + ch) > width:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    return out + ([cur] if cur else [])


def wrap_lines(s: str, width: float, fnt, max_lines: int = 0) -> list[str]:
    """Greedy word wrap into a box, ending in ... when lines run out.

    Greedy is what people expect from a sign, and it is stable: adding a word
    at the end never moves the words before it, so a message being updated
    does not reflow and cost a full redraw.
    """
    lines: list[str] = []
    for para in s.split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}" if cur else word
            if fnt.measureText(trial) <= width:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            if fnt.measureText(word) > width:
                *whole, cur = _break_word(word, width, fnt)
                lines.extend(whole)
            else:
                cur = word
        lines.append(cur)
    if max_lines and len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and fnt.measureText(last + ELLIPSIS) > width:
            last = last[:-1]
        lines = lines[:max_lines - 1] + [last.rstrip() + ELLIPSIS]
    return lines


def _text_string(layer: TextLayer, snap) -> str:
    return snap.text(layer.bind, layer.format) if layer.bind else (layer.text or "")


def text_block(layer: TextLayer, snap) -> tuple[list[str], float, float, float, float, float]:
    """(lines, left, top, width, height, line height) of a text layer.

    One line, as before, when the layer has no width. Measuring and drawing
    share this, so the editor's box is always where the pixels are.
    """
    s = _text_string(layer, snap)
    fnt = P.font(layer.font, layer.size)
    if layer.width is None:
        left, top, w, h = text_box(s or " ", layer.at.x, layer.at.y, layer.at.anchor, fnt)
        return [s], left, top, w, h, h
    m = fnt.getMetrics()
    natural = -m.fAscent + m.fDescent
    lh = max(natural, layer.size * layer.line_height)
    if layer.scroll > 0:
        lines = [" ".join(s.split())]
    else:
        lines = wrap_lines(s, layer.width, fnt, layer.max_lines)
    h = lh * max(1, len(lines))
    left, top = layer.at.top_left(layer.width, h)
    return lines, left, top, layer.width, h, lh


def _draw_text_layer(canvas, layer: TextLayer, snap: Snapshot, base) -> None:
    fnt = P.font(layer.font, layer.size)
    if layer.width is None:
        s = _text_string(layer, snap)
        w, h = fnt.measureText(s) or 1.0, layer.size
        x, y = layer.at.x, layer.at.y
        p = P.with_shadow(P.fill_paint(layer.fill, _rect(x - w / 2, y - h / 2, w, h)),
                          layer.shadow)
        _draw_text(canvas, s, x, y, layer.at.anchor, fnt, p)
        return

    lines, left, top, w, h, lh = text_block(layer, snap)
    box = _rect(left, top, w, h)
    p = P.with_shadow(P.fill_paint(layer.fill, box), layer.shadow)
    m = fnt.getMetrics()
    ascent, descent = -m.fAscent, m.fDescent
    pad = (lh - ascent - descent) / 2

    if layer.scroll > 0 and lines and fnt.measureText(lines[0]) > w:
        line = lines[0]
        tw = fnt.measureText(line)
        loop = tw + w * SCROLL_GAP
        shift = (getattr(snap, "at", 0.0) * layer.scroll) % loop
        canvas.save()
        canvas.clipRect(box)
        baseline = top + pad + ascent
        canvas.drawString(line, left - shift, baseline, fnt, p)
        canvas.drawString(line, left - shift + loop, baseline, fnt, p)
        canvas.restore()
        return

    factor = {"left": 0.0, "center": 0.5, "right": 1.0}[layer.align]
    for i, line in enumerate(lines):
        lw = fnt.measureText(line)
        canvas.drawString(line, left + (w - lw) * factor, top + i * lh + pad + ascent, fnt, p)


@functools.lru_cache(maxsize=32)
def qr_matrix(text: str) -> tuple[tuple[bool, ...], ...]:
    """The modules of a QR code for this text, made once per text."""
    import segno

    code = segno.make(text, error="m", micro=False)
    return tuple(tuple(bool(v) for v in row) for row in code.matrix)


def _qr_text(layer: QrLayer, snap) -> str:
    return snap.text(layer.bind, layer.format) if layer.bind else (layer.text or "")


def _draw_qr(canvas, layer: QrLayer, snap: Snapshot, base) -> None:
    x, y = layer.at.top_left(layer.size, layer.size)
    box = _rect(x, y, layer.size, layer.size)
    if layer.background is not None:
        canvas.drawRoundRect(box, layer.radius, layer.radius,
                             skia.Paint(AntiAlias=True, Color=P.color(layer.background)))
    text = _qr_text(layer, snap)
    if not text:
        return
    try:
        rows = qr_matrix(text)
    except Exception:
        return                  # too long for any QR code: leave the square empty
    n = len(rows) + 2 * layer.border
    # Whole pixels per module when there is room, so the edges are sharp: a
    # blurred module boundary is what makes a phone camera hesitate.
    cell = layer.size / n
    if cell >= 1:
        cell = float(int(cell))
    off_x = x + (layer.size - cell * n) / 2 + layer.border * cell
    off_y = y + (layer.size - cell * n) / 2 + layer.border * cell
    path = skia.Path()
    for r, row in enumerate(rows):
        for c, dark in enumerate(row):
            if dark:
                path.addRect(_rect(off_x + c * cell, off_y + r * cell, cell, cell))
    canvas.drawPath(path, skia.Paint(AntiAlias=False, Color=P.color(layer.fill)))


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
    QrLayer: _draw_qr,
}


def styled(layer: Layer, snap: Snapshot) -> Layer | None:
    """The layer as this snapshot shows it, or None when it is hidden.

    A condition can hide it outright, and the first style rule that holds can
    hide it or give it a different fill. The panel itself is never changed:
    a copy carries the rule's colour, so the next frame starts from the layer
    as saved.
    """
    if layer.show_when is not None and not layer.show_when.holds(
            snap, getattr(layer, "bind", None)):
        return None
    rule = layer.rule_for(snap) if layer.rules else None
    if rule is None:
        return layer
    if rule.hide:
        return None
    if rule.fill is None:
        return layer
    if isinstance(layer, LineGraphLayer):
        return layer.model_copy(update={"stroke": layer.stroke.model_copy(
            update={"fill": rule.fill})})
    if isinstance(layer, QrLayer):
        if isinstance(rule.fill, SolidFill):
            return layer.model_copy(update={"fill": rule.fill.color})
        return layer
    if hasattr(layer, "fill"):
        return layer.model_copy(update={"fill": rule.fill})
    return layer


def layer_bounds(layer: Layer, snap: Snapshot, base_dir: Path) -> tuple[float, float, float, float]:
    """Axis-aligned box a layer occupies, as (x, y, w, h).

    Lives in the backend on purpose: the browser must not reimplement placement.
    """
    if isinstance(layer, TextLayer):
        _, left, top, w, h, _ = text_block(layer, snap)
        return left, top, w, h
    if isinstance(layer, QrLayer):
        x, y = layer.at.top_left(layer.size, layer.size)
        return x, y, layer.size, layer.size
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
    if layer.reads_readings():
        return True
    if isinstance(layer, TextLayer) and layer.scroll > 0 and layer.width is not None:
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
        # What follows the base, in paint order: a changing layer, or a run of
        # fixed layers baked into one transparent image. See _build_base.
        self._after: list = []

    def invalidate(self) -> None:
        """Drop the cached static layers. Call after editing the panel."""
        self._base = None
        self._after = []

    def _dynamic(self, layer: Layer) -> bool:
        """is_dynamic, plus a layer on one page of several, which comes and goes."""
        return is_dynamic(layer) or (layer.page > 0 and self.panel.page_count() > 1)

    def _draw_layer(self, canvas, layer: Layer) -> None:
        draw = _DISPATCH[type(layer)]
        if layer.opacity < 1.0:
            canvas.saveLayerAlpha(None, int(layer.opacity * 255))
            draw(canvas, layer, _EMPTY, self.base_dir)
            canvas.restore()
        else:
            draw(canvas, layer, _EMPTY, self.base_dir)

    def _bake(self, layers, background: bool = False) -> skia.Image:
        surface = skia.Surface(self.width, self.height)
        with surface as canvas:
            canvas.clear(skia.Color(0, 0, 0, 0))
            if background and self.panel.canvas.background is not None:
                full = _rect(0, 0, self.width, self.height)
                canvas.drawRect(full, P.fill_paint(self.panel.canvas.background, full))
            for layer in layers:
                self._draw_layer(canvas, layer)
        return surface.makeImageSnapshot()

    def _build_base(self) -> skia.Image:
        """Bake the fixed layers, keeping the order they are stacked in.

        Only the fixed layers below the first changing one go into the base.
        Each later run of fixed layers is baked into an image of its own and
        drawn in its place. Baking every fixed layer into the base put a label
        under the tile it was written on as soon as the tile changed colour
        with a rule: the tile was drawn each frame, on top, and the label
        vanished.
        """
        head: list = []
        after: list = []
        run: list = []
        for layer in self.panel.layers:
            if not layer.visible:
                continue
            if self._dynamic(layer):
                if run:
                    after.append(self._bake(run))
                    run = []
                after.append(layer)
            elif after:
                run.append(layer)
            else:
                head.append(layer)
        if run:
            after.append(self._bake(run))
        self._after = after
        return self._bake(head, background=True)

    def bounds(self, snap: Snapshot, page: int | None = None) -> list[dict]:
        """Hit boxes for every layer, in paint order.

        Carries the anchor factors so the editor can turn a dragged box back
        into an anchored point without reimplementing placement, and a `resize`
        hint saying which dimension a handle should drive.
        """
        out = []
        showing = page or self.panel.page_at(snap)
        for layer in self.panel.layers:
            x, y, w, h = layer_bounds(layer, snap, self.base_dir)
            # Whether it is drawn in this frame: on another page, or hidden by
            # a condition, it is still a layer but not a box to click on.
            shown = (not layer.page or layer.page == showing) and \
                styled(layer, snap) is not None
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
                elif isinstance(layer, QrLayer):
                    resize = "square"
                else:
                    resize = "none"
            out.append({"id": layer.id, "type": layer.type, "visible": layer.visible,
                        "page": layer.page, "shown": shown,
                        "dynamic": is_dynamic(layer), "resize": resize,
                        "fx": fx, "fy": fy,
                        "x": round(x, 2), "y": round(y, 2),
                        "w": round(w, 2), "h": round(h, 2)})
        return out

    def frame(self, snap: Snapshot, page: int | None = None) -> Image.Image:
        """Composite one frame as an RGBA PIL image.

        `page` holds one page for the editor; left out, the panel decides.
        """
        if self._base is None:
            self._base = self._build_base()
        page = page or self.panel.page_at(snap)
        surface = skia.Surface(self.width, self.height)
        with surface as canvas:
            canvas.drawImage(self._base, 0, 0)
            for layer in self._after:
                if isinstance(layer, skia.Image):
                    canvas.drawImage(layer, 0, 0)
                    continue
                if layer.page and layer.page != page:
                    continue
                layer = styled(layer, snap)
                if layer is None:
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
