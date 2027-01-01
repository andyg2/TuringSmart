/** The stage: a rendered preview from the backend, plus a transparent overlay
 *  of hit boxes for selection, dragging and resizing.
 *
 *  The overlay NEVER draws panel content. Everything you see is the PNG from
 *  /api/frame, produced by the same compositor the device runtime uses. The
 *  boxes exist only to catch the mouse. */
import { api } from "./api.js";
import { state, emit, select, selectMany, mutate, checkpoint, layer, isSelected,
         selectedLayers } from "./store.js";
import { remember, recallNumber } from "./prefs.js";
import { bestSnap, collectTargets } from "./snap.js";
import { invalidBindings } from "./controls.js";

const preview = document.getElementById("preview");
const overlay = document.getElementById("overlay");
const viewport = document.getElementById("viewport");
const statusEl = document.getElementById("status");
const timingEl = document.getElementById("timing");

export const ZOOM_MIN = 0.25;
export const ZOOM_MAX = 6;

let zoom = recallNumber("zoom", 1, ZOOM_MIN, ZOOM_MAX);
let pending = null;
let inFlight = false;
let queued = false;

export const getZoom = () => zoom;

export function setZoom(z, { remember: save = true } = {}) {
  // Rounded, because zooming is multiplicative: twenty notches of 1.1 leave a
  // tail of floating-point noise that then gets stored and read back forever.
  zoom = Math.round(Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z)) * 1000) / 1000;
  if (save) remember("zoom", zoom);
  applyZoom();
  drawOverlay();
  emit("zoom");
}

/** Zoom about a point, so the pixel under the cursor stays under the cursor.
 *
 *  Zooming about the centre instead sends whatever you were looking at off the
 *  edge, and you then have to find it again by scrolling, which is most of the
 *  reason a zoom slider was tiresome.
 */
export function zoomAt(factor, clientX, clientY) {
  const stage = document.getElementById("stage");
  const before = stage.getBoundingClientRect();
  const px = (clientX - before.left + stage.scrollLeft) / zoom;
  const py = (clientY - before.top + stage.scrollTop) / zoom;
  setZoom(zoom * factor);
  const after = stage.getBoundingClientRect();
  stage.scrollLeft = px * zoom - (clientX - after.left);
  stage.scrollTop = py * zoom - (clientY - after.top);
}

function applyZoom() {
  const [w, h] = state.canvas;
  viewport.style.width = `${w * zoom}px`;
  viewport.style.height = `${h * zoom}px`;
  preview.style.width = `${w * zoom}px`;
  preview.style.height = `${h * zoom}px`;
}

/** Debounced render. Coalesces bursts of edits into one request, and never
 *  runs two at once, so dragging cannot flood the backend. */
export function requestRender(delay = 120) {
  clearTimeout(pending);
  pending = setTimeout(doRender, delay);
}

async function doRender() {
  if (!state.panel) return;
  if (inFlight) { queued = true; return; }
  inFlight = true;
  try {
    // A layer on one page is edited on that page: selecting it shows it,
    // rather than leaving it to come round in turn.
    const sel = state.panel.layers.find((l) => l.id === state.selected);
    const page = (sel && sel.page) || state.page || 0;
    const r = await api.frame(state.panel, state.phase, true, page);
    preview.src = r.png;
    state.bounds = r.bounds;
    state.canvas = r.canvas;
    applyZoom();
    drawOverlay();
    statusEl.textContent = state.dirty ? "unsaved changes" : "ready";
    statusEl.style.color = "";
    timingEl.textContent =
      `${r.canvas[0]}x${r.canvas[1]} · composited ${r.render_ms} ms · ${r.bounds.length} layers`;
  } catch (e) {
    statusEl.textContent = e.message;
    statusEl.style.color = "var(--danger)";
  } finally {
    inFlight = false;
    if (queued) { queued = false; doRender(); }
  }
}

function drawOverlay() {
  overlay.innerHTML = "";
  const dead = invalidBindings(state.panel);
  for (const b of state.bounds) {
    if (!b.visible) continue;
    // On another page, or hidden by its condition: nothing there to click,
    // unless it is the one being edited.
    if (b.shown === false && b.id !== state.selected) continue;
    const el = document.createElement("div");
    const picked = isSelected(b.id);
    el.className = "box" + (picked ? " sel" : "")
                 + (picked && b.id !== state.selected ? " also" : "")
                 + (dead.has(b.id) ? " dead" : "");
    el.style.left = `${b.x * zoom}px`;
    el.style.top = `${b.y * zoom}px`;
    el.style.width = `${Math.max(b.w, 4) * zoom}px`;
    el.style.height = `${Math.max(b.h, 4) * zoom}px`;
    el.dataset.id = b.id;
    el.title = dead.has(b.id)
      ? `${b.id} (${b.type})\n${dead.get(b.id)}: shows 0 on the screen`
      : `${b.id} (${b.type})`;
    // Handles only on the shown layer: resizing a group by a corner means
    // deciding whether that scales or stretches, and neither is implemented,
    // so offering the handle would promise something that does not happen.
    if (b.id === state.selected && state.selection.length === 1 && b.resize !== "none") {
      for (const c of ["nw", "ne", "sw", "se"]) {
        const hd = document.createElement("div");
        hd.className = `handle ${c}`;
        hd.dataset.corner = c;
        el.appendChild(hd);
      }
    }
    overlay.appendChild(el);
  }
}

export function refreshOverlay() { drawOverlay(); }

// ---------------------------------------------------------------- snapping
/** Lining things up by eye at 100% zoom on a 320px canvas is guesswork, and
 *  being one pixel out is visible on the real panel. So a drag looks for edges
 *  and centres worth snapping to, shows the ones it used, and gets out of the
 *  way when Alt is held. */
const snapTargets = (exceptIds) =>
  collectTargets(state.canvas, state.bounds, exceptIds);

// Guides live in their own layer: drawOverlay() wipes the overlay on every
// render, and a drag re-renders constantly, so anything put there vanishes.
const guideLayer = document.createElement("div");
guideLayer.className = "guides";
overlay.parentElement.appendChild(guideLayer);

function showGuides(vertical, horizontal) {
  guideLayer.textContent = "";
  const add = (cls, pos) => {
    const g = document.createElement("div");
    g.className = `guide ${cls}`;
    if (cls === "v") g.style.left = `${pos * zoom}px`;
    else g.style.top = `${pos * zoom}px`;
    guideLayer.appendChild(g);
  };
  if (vertical != null) add("v", vertical);
  if (horizontal != null) add("h", horizontal);
}

function clearGuides() {
  guideLayer.textContent = "";
}

// ---------------------------------------------------------------- dragging

overlay.addEventListener("pointerdown", (e) => {
  const boxEl = e.target.closest(".box");
  if (!boxEl) return;
  const id = boxEl.dataset.id;
  const addToSelection = e.shiftKey || e.ctrlKey || e.metaKey;

  // Dragging a group must not collapse it to one layer. Clicking a layer that
  // is already part of the selection keeps the selection and moves all of it;
  // only a plain click on something outside it starts again.
  if (addToSelection) select(id, { add: true });
  else if (!isSelected(id)) select(id);
  drawOverlay();
  // A red layer reads 0 on the glass. Clicking it is nearly always the start
  // of fixing that, so take the properties straight to its reading.
  if (boxEl.classList.contains("dead") && !addToSelection) {
    document.dispatchEvent(new CustomEvent("turingsmart:reveal-binding", { detail: { id } }));
  }
  if (!isSelected(id)) return;        // shift-clicked it off: nothing to drag

  const b = state.bounds.find((x) => x.id === id);
  const lyr = layer(id);
  if (!lyr || !b) return;

  const corner = e.target.dataset.corner;
  const group = corner ? [lyr] : selectedLayers();
  const start = {
    mx: e.clientX,
    my: e.clientY,
    box: { ...b },
    layer: JSON.parse(JSON.stringify(lyr)),
    // Where each moving layer began, so every move is measured from the start
    // of the gesture. Accumulating deltas frame by frame drifts, and a snap
    // applied to an already-snapped position compounds.
    at: Object.fromEntries(group.map((l) => [l.id, { x: l.at.x, y: l.at.y }])),
    // The selection's outer edges, which is what a group snaps by: the user is
    // lining up the block they can see, not whichever layer they grabbed.
    bbox: groupBox(group.map((l) => l.id)),
  };
  checkpoint();                     // one undo entry for the whole gesture
  overlay.setPointerCapture(e.pointerId);

  const movingIds = group.map((l) => l.id);
  const targets = snapTargets(movingIds);

  const move = (ev) => {
    let dx = (ev.clientX - start.mx) / zoom;
    let dy = (ev.clientY - start.my) / zoom;
    let gx = null, gy = null;

    // Alt holds the drag free, for the times when "nearly aligned" is the point.
    if (!corner && !ev.altKey && start.bbox) {
      const left = start.bbox.x + dx, top = start.bbox.y + dy;
      const sx = bestSnap([left, left + start.bbox.w / 2, left + start.bbox.w], targets.xs);
      const sy = bestSnap([top, top + start.bbox.h / 2, top + start.bbox.h], targets.ys);
      if (sx) { dx += sx.delta; gx = sx.at; }
      if (sy) { dy += sy.delta; gy = sy.at; }
    }
    showGuides(gx, gy);

    mutate((p) => {
      if (corner) {
        applyResize(p.layers.find((x) => x.id === id), start, corner, dx, dy, b);
        return;
      }
      for (const [lid, from] of Object.entries(start.at)) {
        const L = p.layers.find((x) => x.id === lid);
        if (!L) continue;
        L.at.x = round(from.x + dx);
        L.at.y = round(from.y + dy);
      }
    }, { transient: true });
    requestRender(60);
  };

  const up = (ev) => {
    overlay.releasePointerCapture(ev.pointerId);
    overlay.removeEventListener("pointermove", move);
    overlay.removeEventListener("pointerup", up);
    clearGuides();
    requestRender(0);
  };
  overlay.addEventListener("pointermove", move);
  overlay.addEventListener("pointerup", up);
  e.preventDefault();
});

/** The outer edges of a set of layers, from what the backend measured. */
export function groupBox(ids) {
  const boxes = state.bounds.filter((b) => ids.includes(b.id) && b.visible);
  if (!boxes.length) return null;
  const x = Math.min(...boxes.map((b) => b.x));
  const y = Math.min(...boxes.map((b) => b.y));
  const r = Math.max(...boxes.map((b) => b.x + b.w));
  const bt = Math.max(...boxes.map((b) => b.y + b.h));
  return { x, y, w: r - x, h: bt - y };
}

const round = (v) => Math.round(v * 10) / 10;

/** Turn a dragged corner back into layer properties.
 *  Anchor factors come from the backend (b.fx/b.fy), so placement rules are
 *  never duplicated here. */
function applyResize(L, start, corner, dx, dy, b) {
  const west = corner.includes("w");
  const north = corner.includes("n");

  if (b.resize === "radius") {
    // Radials are anchored at their centre: grow by whichever axis moved most.
    const delta = (west ? -dx : dx) + (north ? -dy : dy);
    L.radius = Math.max(4, round(start.layer.radius + delta / 2));
    return;
  }
  if (b.resize === "square") {
    const delta = Math.max(west ? -dx : dx, north ? -dy : dy);
    L.size = Math.max(16, round(start.layer.size + delta));
    return;
  }
  if (b.resize === "font") {
    const delta = (west ? -dx : dx);
    L.size = Math.max(4, round(start.layer.size + delta / 2));
    return;
  }
  const nw = Math.max(2, start.box.w + (west ? -dx : dx));
  const nh = Math.max(2, start.box.h + (north ? -dy : dy));
  const nx = west ? start.box.x + (start.box.w - nw) : start.box.x;
  const ny = north ? start.box.y + (start.box.h - nh) : start.box.y;
  L.size.w = round(nw);
  L.size.h = round(nh);
  L.at.x = round(nx + nw * b.fx);
  L.at.y = round(ny + nh * b.fy);
}

// ------------------------------------------------------------- wheel zoom
/** The wheel zooms; the zoom slider is gone.
 *
 *  Plain wheel rather than ctrl+wheel, because the stage is a fixed canvas a
 *  few hundred pixels tall: there is nothing to scroll through, so scrolling
 *  was never the more useful thing for the wheel to do. Shift+wheel still pans
 *  sideways for a zoomed-in landscape panel, where there genuinely is more
 *  width than fits.
 */
const stage = document.getElementById("stage");

stage.addEventListener("wheel", (e) => {
  if (e.shiftKey) return;                       // leave the pan alone
  e.preventDefault();
  // A trackpad sends many small deltas and a mouse a few large ones, so step by
  // a fixed ratio per notch rather than by the delta, or a trackpad crawls.
  const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
  zoomAt(factor, e.clientX, e.clientY);
}, { passive: false });

// ---------------------------------------------------------------- marquee
/** Drag on empty stage to select everything the rectangle touches.
 *
 *  Touches rather than encloses: on a 320px canvas a bar or a dial is often
 *  wider than the gap you have to drag in, and requiring full enclosure means
 *  starting the drag off-canvas, which is not always possible.
 */
const marquee = document.createElement("div");
marquee.className = "marquee hidden";
overlay.parentElement.appendChild(marquee);

stage.addEventListener("pointerdown", (e) => {
  if (e.target !== stage && e.target !== overlay && e.target !== preview) return;
  const add = e.shiftKey || e.ctrlKey || e.metaKey;
  const rect = overlay.getBoundingClientRect();
  const from = { x: (e.clientX - rect.left) / zoom, y: (e.clientY - rect.top) / zoom };
  const was = [...state.selection];
  let dragged = false;

  const move = (ev) => {
    const x2 = (ev.clientX - rect.left) / zoom;
    const y2 = (ev.clientY - rect.top) / zoom;
    if (!dragged && Math.hypot(x2 - from.x, y2 - from.y) < 3) return;
    dragged = true;
    const box = {
      x: Math.min(from.x, x2), y: Math.min(from.y, y2),
      w: Math.abs(x2 - from.x), h: Math.abs(y2 - from.y),
    };
    marquee.className = "marquee";
    marquee.style.left = `${box.x * zoom}px`;
    marquee.style.top = `${box.y * zoom}px`;
    marquee.style.width = `${box.w * zoom}px`;
    marquee.style.height = `${box.h * zoom}px`;
    const hit = state.bounds.filter((b) => b.visible
      && b.x < box.x + box.w && b.x + b.w > box.x
      && b.y < box.y + box.h && b.y + b.h > box.y).map((b) => b.id);
    selectMany(add ? [...new Set([...was, ...hit])] : hit);
    drawOverlay();
  };

  const up = () => {
    stage.removeEventListener("pointermove", move);
    stage.removeEventListener("pointerup", up);
    marquee.className = "marquee hidden";
    // A click that never became a drag is a click on nothing, which clears.
    if (!dragged && !add) { select(null); drawOverlay(); }
  };
  stage.addEventListener("pointermove", move);
  stage.addEventListener("pointerup", up);
});
