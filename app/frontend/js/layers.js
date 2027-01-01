/** Layer tree: ordering, visibility, selection. Paint order is list order, so
 *  the first entry is drawn first and sits at the back. */
import { state, select, selectMany, mutate, uniqueId, selectedLayer, isSelected }
  from "./store.js";
import { pickImage } from "./library.js";

const list = document.getElementById("layer-list");

const TEMPLATES = {
  rect: () => ({ type: "rect", at: { x: 20, y: 20 }, size: { w: 120, h: 60 },
                 radius: 8, fill: "#ffffff14", stroke: { width: 1, fill: "#ffffff30" } }),
  text: () => ({ type: "text", at: { x: 30, y: 30 }, text: "Label", size: 18, fill: "#e6ebf5" }),
  bar: () => ({ type: "bar", bind: "cpu.percent", at: { x: 30, y: 30 },
                size: { w: 200, h: 10 }, radius: 5, track: "#ffffff14", fill: "#ff8c00" }),
  radial: () => ({ type: "radial", bind: "cpu.percent", at: { x: 160, y: 160 },
                   radius: 54, thickness: 12, start: 130, sweep: 280,
                   track: "#2d3442", fill: "#ff8c00",
                   text: { format: "{value:.0f}%", size: 28, fill: "#ffffff" } }),
  linegraph: () => ({ type: "linegraph", bind: "cpu.percent", at: { x: 20, y: 20 },
                      size: { w: 260, h: 60 }, history: 60, autoscale: true,
                      stroke: { width: 2, fill: "#50c8ff", cap: "round", join: "round" } }),
  qr: () => ({ type: "qr", at: { x: 100, y: 100 }, size: 120,
               text: "https://example.com", fill: "#000000", background: "#ffffff" }),
  // Sized to the canvas, because an image layer is nearly always a background.
  // The source is filled in by the picker; an empty one draws a placeholder
  // rather than a working-looking layer pointing at a file nobody has.
  image: () => ({ type: "image", at: { x: 0, y: 0 },
                  size: { w: state.canvas[0], h: state.canvas[1] },
                  source: "", fit: "cover", focus: [0.5, 0.5] }),
};

export function addLayer(kind) {
  const base = TEMPLATES[kind]();
  const l = { id: uniqueId(kind), visible: true, opacity: 1, ...base };
  mutate((p) => p.layers.push(l));
  select(l.id);

  // A picture layer is useless until it has a picture, so ask straight away
  // rather than leaving a placeholder for the user to work out.
  if (kind === "image") {
    pickImage().then((chosen) => {
      if (!chosen) return;
      mutate((p) => {
        const live = p.layers.find((x) => x.id === l.id);
        if (live) live.source = chosen.source;
      });
    });
  }
}

export function duplicateLayer() {
  const cur = selectedLayer();
  if (!cur) return;
  const copy = JSON.parse(JSON.stringify(cur));
  copy.id = uniqueId(cur.id);
  if (copy.at) { copy.at.x += 8; copy.at.y += 8; }
  mutate((p) => p.layers.splice(p.layers.indexOf(cur) + 1, 0, copy));
  select(copy.id);
}

export function deleteLayer() {
  const cur = selectedLayer();
  if (!cur) return;
  mutate((p) => { p.layers = p.layers.filter((l) => l.id !== cur.id); });
  select(null);
}

/** Delete everything selected, as one undo step.
 *
 *  One step rather than one per layer: having to press undo four times to put
 *  back a group deleted with one keystroke is not an undo of what happened.
 */
export function deleteSelected() {
  const ids = [...state.selection];
  if (!ids.length) return 0;
  mutate((p) => { p.layers = p.layers.filter((l) => !ids.includes(l.id)); });
  select(null);
  return ids.length;
}

export function moveLayer(dir) {
  const cur = selectedLayer();
  if (!cur) return;
  mutate((p) => {
    const i = p.layers.findIndex((l) => l.id === cur.id);
    const j = i + dir;
    if (j < 0 || j >= p.layers.length) return;
    [p.layers[i], p.layers[j]] = [p.layers[j], p.layers[i]];
  });
}

export function render() {
  list.innerHTML = "";
  if (!state.panel) return;
  // Show back-to-front top-down, which matches how designers think about stacks.
  [...state.panel.layers].reverse().forEach((l) => {
    const li = document.createElement("li");
    li.className = (isSelected(l.id) ? "sel " : "") +
                   (l.id === state.selected && state.selection.length > 1 ? "shown " : "") +
                   (l.visible === false ? "hidden-layer " : "") +
                   (l.bind ? "dyn" : "");
    li.draggable = true;
    li.dataset.id = l.id;
    li.innerHTML = `<span class="eye" title="toggle visibility">${l.visible === false ? "\u2715" : "\u25c9"}</span>` +
                   `<span class="nm"></span><span class="ty">${l.type}</span>`;
    li.querySelector(".nm").textContent = l.id;
    li.title = l.bind ? `${l.id} (${l.type}) - follows ${l.bind}` : `${l.id} (${l.type})`;
    li.addEventListener("click", (e) => {
      if (e.target.classList.contains("eye")) {
        mutate((p) => {
          const t = p.layers.find((x) => x.id === l.id);
          t.visible = t.visible === false;
        });
      } else if (e.shiftKey && state.selected) {
        // Shift picks the run between the last click and this one, which is how
        // every list behaves; without it, selecting eight of ten is eight clicks.
        const order = state.panel.layers.map((x) => x.id);
        const a = order.indexOf(state.selected);
        const b = order.indexOf(l.id);
        const [lo, hi] = a < b ? [a, b] : [b, a];
        selectMany(order.slice(lo, hi + 1));
      } else if (e.ctrlKey || e.metaKey) {
        select(l.id, { add: true });
      } else {
        select(l.id);
      }
    });
    list.appendChild(li);
  });
}

// ------------------------------------------------------------ drag to order
/** Paint order is list order, and the two buttons at the foot move one step at
 *  a time. Dragging a layer from the bottom of a twenty-layer stack to the top
 *  is nineteen clicks, which is why this exists. */
let dragId = null;

list.addEventListener("dragstart", (e) => {
  const li = e.target.closest("li");
  if (!li) return;
  dragId = li.dataset.id;
  li.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
  // Firefox refuses to start a drag without data on the transfer.
  e.dataTransfer.setData("text/plain", dragId);
});

list.addEventListener("dragover", (e) => {
  if (!dragId) return;
  e.preventDefault();
  const li = e.target.closest("li");
  list.querySelectorAll("li").forEach((n) => n.classList.remove("drop-above", "drop-below"));
  if (!li || li.dataset.id === dragId) return;
  const r = li.getBoundingClientRect();
  li.classList.add(e.clientY < r.top + r.height / 2 ? "drop-above" : "drop-below");
});

list.addEventListener("dragend", () => {
  dragId = null;
  list.querySelectorAll("li").forEach((n) =>
    n.classList.remove("dragging", "drop-above", "drop-below"));
});

list.addEventListener("drop", (e) => {
  e.preventDefault();
  const li = e.target.closest("li");
  const moving = dragId;
  dragId = null;
  list.querySelectorAll("li").forEach((n) =>
    n.classList.remove("dragging", "drop-above", "drop-below"));
  if (!li || !moving || li.dataset.id === moving) return;

  const r = li.getBoundingClientRect();
  const above = e.clientY < r.top + r.height / 2;
  mutate((p) => {
    const from = p.layers.findIndex((x) => x.id === moving);
    if (from < 0) return;
    const [item] = p.layers.splice(from, 1);
    let to = p.layers.findIndex((x) => x.id === li.dataset.id);
    if (to < 0) { p.layers.splice(from, 0, item); return; }
    // The list is shown reversed, so "above" in the list is later in paint order.
    p.layers.splice(above ? to + 1 : to, 0, item);
  });
  select(moving);
});
