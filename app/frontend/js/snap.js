/** Choosing which alignment guide a drag lands on.
 *
 *  Kept apart from canvas.js, which cannot be loaded outside a browser, so the
 *  rule can be tested as the arithmetic it is rather than by dragging a real
 *  layer a real number of pixels and inferring which guide won.
 */
export const SNAP_PX = 4;     // in panel pixels, so the pull is the same at any zoom
export const TIE_PX = 1.2;    // distances within this of each other count as equal

// Distances come from a drag divided by the zoom, so they carry floating-point
// tails. Without slack the two comparisons below disagree at exactly TIE_PX
// apart - 1.5 - 1.2 lands on 0.30000000000000004, which is greater than 0.3 -
// and the tie-break silently never runs for the case it exists for.
const EPS = 1e-9;

/** Best offset to add so that one of `mine` lands on a target.
 *
 *  Nearest first, then heaviest. Picking purely by distance let a stray layer
 *  edge a fraction nearer win over the centre of the screen, which is the wrong
 *  answer even though it is the closer one. Weight breaks ties: the canvas
 *  edges and centre outrank any one layer, and a line several layers already
 *  share outranks one only a single layer sits on.
 */
export function bestSnap(mine, targets) {
  let best = null;
  for (const m of mine) {
    for (const t of targets) {
      const delta = t.at - m;
      const dist = Math.abs(delta);
      if (dist > SNAP_PX) continue;
      const cand = { delta, at: t.at, kind: t.kind, weight: t.weight, dist };
      if (!best) { best = cand; continue; }
      const closer = dist < best.dist - TIE_PX - EPS;
      const tied = Math.abs(dist - best.dist) <= TIE_PX + EPS;
      if (closer || (tied && t.weight > best.weight)) best = cand;
    }
  }
  return best;
}

/** Weights for the lines worth snapping to.
 *
 *  The canvas centre is worth most: landing a layer in the middle of the screen
 *  is nearly always what was meant. A layer's own centre is worth a little more
 *  than its edges for the same reason. Shared lines accumulate, so a row of
 *  four pulls harder than a stray caption.
 */
export const WEIGHT = {
  canvasEdge: 6,
  canvasCentre: 8,
  layerEdge: 1,
  layerCentre: 1.5,
};

/** Collect targets, merging ones at the same position so weight accumulates. */
export function collectTargets(canvas, boxes, exceptIds = []) {
  const [cw, ch] = canvas;
  const xs = new Map();
  const ys = new Map();
  const add = (map, at, weight, kind) => {
    const key = Math.round(at * 10) / 10;
    const cur = map.get(key);
    if (cur) { cur.weight += weight; if (kind === "canvas") cur.kind = kind; }
    else map.set(key, { at: key, weight, kind });
  };

  add(xs, 0, WEIGHT.canvasEdge, "canvas");
  add(xs, cw / 2, WEIGHT.canvasCentre, "canvas");
  add(xs, cw, WEIGHT.canvasEdge, "canvas");
  add(ys, 0, WEIGHT.canvasEdge, "canvas");
  add(ys, ch / 2, WEIGHT.canvasCentre, "canvas");
  add(ys, ch, WEIGHT.canvasEdge, "canvas");

  for (const b of boxes) {
    if (exceptIds.includes(b.id) || !b.visible) continue;
    add(xs, b.x, WEIGHT.layerEdge, "layer");
    add(xs, b.x + b.w / 2, WEIGHT.layerCentre, "layer");
    add(xs, b.x + b.w, WEIGHT.layerEdge, "layer");
    add(ys, b.y, WEIGHT.layerEdge, "layer");
    add(ys, b.y + b.h / 2, WEIGHT.layerCentre, "layer");
    add(ys, b.y + b.h, WEIGHT.layerEdge, "layer");
  }
  return { xs: [...xs.values()], ys: [...ys.values()] };
}
