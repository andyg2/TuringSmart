/** Collapsible, reorderable groups in the property panel.
 *
 *  The panel grew past the height of the window, so everything below the fold
 *  needed scrolling past on every edit even when it was never touched. Sections
 *  fix that, but only if the editor remembers: having to collapse Shadow again
 *  on every layer you select would be worse than the scrolling.
 *
 *  So open/closed and the order are both remembered per section name, not per
 *  layer. Section names repeat across layer types - every layer has Position -
 *  and someone who keeps Position open wants it open on the next layer too.
 */
import { remember, recall } from "./prefs.js";

const OPEN_KEY = "sections.open";
const ORDER_KEY = "sections.order";

/** Sections start open unless they have been closed before.
 *
 *  Recording only what was closed, rather than the state of everything, means a
 *  section added by a later build appears open rather than inheriting whatever
 *  a stale record happened to say about a name it never had.
 */
function closedSet() {
  const stored = recall(OPEN_KEY, []);
  return new Set(Array.isArray(stored) ? stored : []);
}

export const isOpen = (name) => !closedSet().has(name);

function setOpen(name, open) {
  const closed = closedSet();
  if (open) closed.delete(name); else closed.add(name);
  remember(OPEN_KEY, [...closed]);
}

/** The remembered order, as a list of names. Unknown names sort to the end in
 *  the order the layer type declared them, so a new section is visible rather
 *  than buried at the top. */
function orderOf(names) {
  const stored = recall(ORDER_KEY, []);
  const known = Array.isArray(stored) ? stored.filter((n) => names.includes(n)) : [];
  const rest = names.filter((n) => !known.includes(n));
  return [...known, ...rest];
}

function rememberOrder(names) {
  const stored = recall(ORDER_KEY, []);
  const old = Array.isArray(stored) ? stored : [];
  // Names from other layer types are kept, so reordering a text layer's
  // sections does not discard what was learned about an image layer's.
  const merged = [...names, ...old.filter((n) => !names.includes(n))];
  remember(ORDER_KEY, merged);
}

/** Build one section. `body` is a function so a closed section costs nothing to
 *  leave closed: its fields are only built when it is opened. */
export function buildSection(name, fill, { onReorder } = {}) {
  const wrap = document.createElement("section");
  wrap.className = "sect" + (isOpen(name) ? "" : " shut");
  wrap.dataset.name = name;
  wrap.draggable = false;

  const head = document.createElement("div");
  head.className = "sect-head";
  head.innerHTML = '<span class="sect-grip" title="Drag to reorder">\u2630</span>'
    + '<span class="sect-caret"></span><span class="sect-name"></span>';
  head.querySelector(".sect-name").textContent = name;

  const body = document.createElement("div");
  body.className = "sect-body";

  let filled = false;
  const ensure = () => {
    if (filled) return;
    fill(body);
    filled = true;
  };
  if (isOpen(name)) ensure();

  head.addEventListener("click", (e) => {
    if (e.target.classList.contains("sect-grip")) return;
    const open = wrap.classList.contains("shut");
    if (open) ensure();
    wrap.classList.toggle("shut", !open);
    setOpen(name, open);
  });

  // Only the grip starts a drag, so dragging a slider inside a section does not
  // pick the whole section up instead.
  const grip = head.querySelector(".sect-grip");
  grip.addEventListener("pointerdown", () => { wrap.draggable = true; });
  grip.addEventListener("pointerup", () => { wrap.draggable = false; });

  wrap.addEventListener("dragstart", (e) => {
    wrap.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", name);
  });
  wrap.addEventListener("dragend", () => {
    wrap.classList.remove("dragging");
    wrap.draggable = false;
    onReorder?.();
  });

  wrap.appendChild(head);
  wrap.appendChild(body);
  return wrap;
}

/** Make a container accept sections dropped onto it. */
export function makeReorderable(host, onDone) {
  host.addEventListener("dragover", (e) => {
    const dragging = host.querySelector(".sect.dragging");
    if (!dragging) return;
    e.preventDefault();
    const after = [...host.querySelectorAll(".sect:not(.dragging)")].find((el) => {
      const r = el.getBoundingClientRect();
      return e.clientY < r.top + r.height / 2;
    });
    if (after) host.insertBefore(dragging, after);
    else host.appendChild(dragging);
  });
  host.addEventListener("drop", (e) => {
    e.preventDefault();
    const names = [...host.querySelectorAll(".sect")].map((el) => el.dataset.name);
    rememberOrder(names);
    onDone?.(names);
  });
}

/** Sort built sections into the remembered order. */
export function applyOrder(sections) {
  const names = sections.map((s) => s.dataset.name);
  const wanted = orderOf(names);
  return [...sections].sort(
    (a, b) => wanted.indexOf(a.dataset.name) - wanted.indexOf(b.dataset.name));
}

export function resetSections() {
  remember(OPEN_KEY, []);
  remember(ORDER_KEY, []);
}
