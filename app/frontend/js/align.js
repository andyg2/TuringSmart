/** Lining up and spacing out several layers at once.
 *
 *  Every layer is positioned by an anchor point, which may be its centre, a
 *  corner or an edge, and the anchor differs between layers. So aligning is not
 *  a matter of setting x to the same number: it works on the rendered boxes the
 *  backend measured, works out how far each one has to travel, and moves the
 *  anchor by that much. A text layer anchored centre and a rectangle anchored
 *  top-left then genuinely end up flush, which setting both x values to 0 would
 *  not achieve.
 */
import { state, mutate, selectedLayers } from "./store.js";

const round = (v) => Math.round(v * 10) / 10;

const box = (id) => state.bounds.find((b) => b.id === id) ?? null;

/** The boxes of everything selected, with their layers, in paint order. */
function picked() {
  return selectedLayers()
    .map((l) => ({ layer: l, box: box(l.id) }))
    .filter((p) => p.box);
}

/** Move each selected layer by however far its own box has to travel. */
function shift(moves) {
  if (!moves.length) return;
  mutate((p) => {
    for (const { id, dx, dy } of moves) {
      const L = p.layers.find((x) => x.id === id);
      if (!L?.at) continue;
      if (dx) L.at.x = round(L.at.x + dx);
      if (dy) L.at.y = round(L.at.y + dy);
    }
  });
}

/** The extent everything is lined up against.
 *
 *  With two or more layers selected it is their shared outer edge, so the group
 *  keeps its position on the canvas. With one, there is nothing to align to but
 *  the canvas, and aligning a lone layer to itself would do nothing at all, so
 *  the canvas is used instead and "align left" means "to the left edge".
 */
function extent(items) {
  if (items.length > 1) {
    return {
      left: Math.min(...items.map((i) => i.box.x)),
      right: Math.max(...items.map((i) => i.box.x + i.box.w)),
      top: Math.min(...items.map((i) => i.box.y)),
      bottom: Math.max(...items.map((i) => i.box.y + i.box.h)),
    };
  }
  const [cw, ch] = state.canvas;
  return { left: 0, right: cw, top: 0, bottom: ch };
}

export function align(edge) {
  const items = picked();
  if (!items.length) return 0;
  const e = extent(items);
  const moves = items.map(({ layer: L, box: b }) => {
    switch (edge) {
      case "left":   return { id: L.id, dx: e.left - b.x, dy: 0 };
      case "right":  return { id: L.id, dx: e.right - (b.x + b.w), dy: 0 };
      case "top":    return { id: L.id, dx: 0, dy: e.top - b.y };
      case "bottom": return { id: L.id, dx: 0, dy: e.bottom - (b.y + b.h) };
      case "centre-h":
        return { id: L.id, dx: (e.left + e.right) / 2 - (b.x + b.w / 2), dy: 0 };
      case "centre-v":
        return { id: L.id, dx: 0, dy: (e.top + e.bottom) / 2 - (b.y + b.h / 2) };
      default: return { id: L.id, dx: 0, dy: 0 };
    }
  }).filter((m) => m.dx || m.dy);
  shift(moves);
  return moves.length;
}

/** Equal gaps between layers, which is not the same as equal centres.
 *
 *  Spacing centres evenly looks wrong when the layers are different sizes: a
 *  wide bar beside a narrow label ends up with visibly unequal gaps even though
 *  the centres are a fixed distance apart. So the gaps are what gets shared out.
 *  The outermost two never move, since they define the span being filled.
 */
export function distribute(axis) {
  const items = picked();
  if (items.length < 3) return 0;      // two layers already have one gap
  const horizontal = axis === "h";
  const sorted = [...items].sort((a, b) =>
    horizontal ? a.box.x - b.box.x : a.box.y - b.box.y);

  const size = (i) => (horizontal ? i.box.w : i.box.h);
  const pos = (i) => (horizontal ? i.box.x : i.box.y);
  const first = sorted[0];
  const last = sorted.at(-1);
  const span = (pos(last) + size(last)) - pos(first);
  const used = sorted.reduce((t, i) => t + size(i), 0);
  const gap = (span - used) / (sorted.length - 1);

  const moves = [];
  let cursor = pos(first) + size(first) + gap;
  for (const item of sorted.slice(1, -1)) {
    const delta = cursor - pos(item);
    moves.push(horizontal
      ? { id: item.layer.id, dx: delta, dy: 0 }
      : { id: item.layer.id, dx: 0, dy: delta });
    cursor += size(item) + gap;
  }
  const real = moves.filter((m) => Math.abs(m.dx) > 0.05 || Math.abs(m.dy) > 0.05);
  shift(real);
  return real.length;
}

/** Centre the selection on the canvas without changing its internal layout. */
export function centreOnCanvas(axis) {
  const items = picked();
  if (!items.length) return 0;
  const [cw, ch] = state.canvas;
  const left = Math.min(...items.map((i) => i.box.x));
  const right = Math.max(...items.map((i) => i.box.x + i.box.w));
  const top = Math.min(...items.map((i) => i.box.y));
  const bottom = Math.max(...items.map((i) => i.box.y + i.box.h));
  const dx = axis !== "v" ? cw / 2 - (left + right) / 2 : 0;
  const dy = axis !== "h" ? ch / 2 - (top + bottom) / 2 : 0;
  if (!dx && !dy) return 0;
  shift(items.map((i) => ({ id: i.layer.id, dx, dy })));
  return items.length;
}
