/** Right-click menu for the stage.
 *
 *  The items change with how many layers are selected, and anything that cannot
 *  apply is shown disabled with the reason rather than hidden: a menu whose
 *  contents move around between right-clicks is hard to learn, and "Distribute
 *  needs three" teaches the rule where a missing item teaches nothing.
 */
import { state, select, selectMany, selectedLayers } from "./store.js";
import { align, distribute, centreOnCanvas } from "./align.js";
import * as canvas from "./canvas.js";
import * as layers from "./layers.js";

let menu = null;
let notify = () => {};

export function initContextMenu(toast) {
  notify = toast;
  menu = document.createElement("div");
  menu.className = "ctx hidden";
  document.body.appendChild(menu);

  const stage = document.getElementById("stage");
  stage.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const boxEl = e.target.closest(".box");
    // Right-clicking a layer outside the selection selects it first, so the
    // menu always acts on what was clicked rather than on something elsewhere.
    if (boxEl && !state.selection.includes(boxEl.dataset.id)) select(boxEl.dataset.id);
    canvas.refreshOverlay();
    open(e.clientX, e.clientY);
  });

  document.addEventListener("pointerdown", (e) => {
    if (menu && !menu.contains(e.target)) close();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  window.addEventListener("blur", close);
}

function close() {
  if (menu) menu.className = "ctx hidden";
}

function run(fn, singular, plural) {
  const n = fn();
  close();
  if (!n) notify("already in place", "ok");
  else notify(n === 1 ? singular : plural.replace("{n}", n), "ok");
  canvas.requestRender(0);
}

function items() {
  const count = state.selection.length;
  const many = count > 1;
  const enough = count >= 3;
  const lone = count === 1
    ? "with one layer selected this aligns to the canvas"
    : "";

  return [
    { label: "Align left", on: count >= 1, why: lone,
      go: () => run(() => align("left"), "moved 1 layer", "aligned {n} layers") },
    { label: "Align centre", on: count >= 1, why: lone,
      go: () => run(() => align("centre-h"), "moved 1 layer", "aligned {n} layers") },
    { label: "Align right", on: count >= 1, why: lone,
      go: () => run(() => align("right"), "moved 1 layer", "aligned {n} layers") },
    { sep: true },
    { label: "Align top", on: count >= 1, why: lone,
      go: () => run(() => align("top"), "moved 1 layer", "aligned {n} layers") },
    { label: "Align middle", on: count >= 1, why: lone,
      go: () => run(() => align("centre-v"), "moved 1 layer", "aligned {n} layers") },
    { label: "Align bottom", on: count >= 1, why: lone,
      go: () => run(() => align("bottom"), "moved 1 layer", "aligned {n} layers") },
    { sep: true },
    { label: "Space out across", on: enough, why: "needs three or more layers",
      go: () => run(() => distribute("h"), "moved 1 layer", "spaced {n} layers evenly") },
    { label: "Space out down", on: enough, why: "needs three or more layers",
      go: () => run(() => distribute("v"), "moved 1 layer", "spaced {n} layers evenly") },
    { sep: true },
    { label: "Centre on screen", on: count >= 1,
      go: () => run(() => centreOnCanvas("both"), "centred it", "centred {n} layers") },
    { sep: true },
    { label: many ? "Duplicate layers" : "Duplicate layer", on: count === 1,
      why: many ? "one at a time" : "nothing selected",
      go: () => { layers.duplicateLayer(); close(); } },
    { label: many ? `Delete ${state.selection.length} layers` : "Delete layer",
      on: count >= 1, danger: true,
      go: () => { layers.deleteSelected(); close(); } },
    { sep: true },
    { label: "Select all", on: !!state.panel?.layers.length,
      go: () => {
        selectMany(state.panel.layers.map((l) => l.id));
        canvas.refreshOverlay();
        close();
      } },
  ];
}

function open(x, y) {
  menu.textContent = "";
  const count = state.selection.length;
  const head = document.createElement("div");
  head.className = "ctx-head";
  head.textContent = count === 0 ? "Nothing selected"
    : count === 1 ? selectedLayers()[0]?.id ?? "1 layer"
    : `${count} layers selected`;
  menu.appendChild(head);

  for (const item of items()) {
    if (item.sep) {
      const hr = document.createElement("div");
      hr.className = "ctx-sep";
      menu.appendChild(hr);
      continue;
    }
    const b = document.createElement("button");
    b.className = "ctx-item" + (item.danger ? " danger" : "");
    b.textContent = item.label;
    b.disabled = !item.on;
    if (!item.on && item.why) b.title = item.why;
    else if (item.on && item.why) b.title = item.why;
    b.addEventListener("click", item.go);
    menu.appendChild(b);
  }

  // Shown off-screen first so it can be measured, then placed so it never hangs
  // off the window: a menu opened near the bottom edge is otherwise unreachable.
  menu.className = "ctx";
  menu.style.left = "-9999px";
  menu.style.top = "-9999px";
  const r = menu.getBoundingClientRect();
  const left = Math.min(x, window.innerWidth - r.width - 8);
  const top = Math.min(y, window.innerHeight - r.height - 8);
  menu.style.left = `${Math.max(4, left)}px`;
  menu.style.top = `${Math.max(4, top)}px`;
}
