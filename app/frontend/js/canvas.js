/** The stage: a rendered preview from the backend, plus a transparent overlay
 *  of hit boxes for selection, dragging and resizing.
 *
 *  The overlay NEVER draws panel content. Everything you see is the PNG from
 *  /api/frame, produced by the same compositor the device runtime uses. The
 *  boxes exist only to catch the mouse. */
import { api } from "./api.js";
import { state, emit, select, mutate, checkpoint, layer } from "./store.js";

const preview = document.getElementById("preview");
const overlay = document.getElementById("overlay");
const viewport = document.getElementById("viewport");
const statusEl = document.getElementById("status");
const timingEl = document.getElementById("timing");

let zoom = 1;
let pending = null;
let inFlight = false;
let queued = false;

export function setZoom(z) {
  zoom = z;
  applyZoom();
  drawOverlay();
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
    const r = await api.frame(state.panel, state.phase);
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
  for (const b of state.bounds) {
    if (!b.visible) continue;
    const el = document.createElement("div");
    el.className = "box" + (b.id === state.selected ? " sel" : "");
    el.style.left = `${b.x * zoom}px`;
    el.style.top = `${b.y * zoom}px`;
    el.style.width = `${Math.max(b.w, 4) * zoom}px`;
    el.style.height = `${Math.max(b.h, 4) * zoom}px`;
    el.dataset.id = b.id;
    el.title = `${b.id} (${b.type})`;
    if (b.id === state.selected && b.resize !== "none") {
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

// ---------------------------------------------------------------- dragging

overlay.addEventListener("pointerdown", (e) => {
  const boxEl = e.target.closest(".box");
  if (!boxEl) return;
  const id = boxEl.dataset.id;
  select(id);
  drawOverlay();

  const b = state.bounds.find((x) => x.id === id);
  const lyr = layer(id);
  if (!lyr || !b) return;

  const corner = e.target.dataset.corner;
  const start = { mx: e.clientX, my: e.clientY, box: { ...b }, layer: JSON.parse(JSON.stringify(lyr)) };
  checkpoint();                     // one undo entry for the whole gesture
  overlay.setPointerCapture(e.pointerId);

  const move = (ev) => {
    const dx = (ev.clientX - start.mx) / zoom;
    const dy = (ev.clientY - start.my) / zoom;
    mutate((p) => {
      const L = p.layers.find((x) => x.id === id);
      if (!corner) {
        L.at.x = round(start.layer.at.x + dx);
        L.at.y = round(start.layer.at.y + dy);
      } else {
        applyResize(L, start, corner, dx, dy, b);
      }
    }, { transient: true });
    requestRender(60);
  };

  const up = (ev) => {
    overlay.releasePointerCapture(ev.pointerId);
    overlay.removeEventListener("pointermove", move);
    overlay.removeEventListener("pointerup", up);
    requestRender(0);
  };
  overlay.addEventListener("pointermove", move);
  overlay.addEventListener("pointerup", up);
  e.preventDefault();
});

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

// clicking empty stage clears selection
document.getElementById("stage").addEventListener("pointerdown", (e) => {
  if (e.target.id === "stage") { select(null); drawOverlay(); }
});
