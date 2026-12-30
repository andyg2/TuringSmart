/** Single source of truth for the editor. Mutations go through here so the
 *  canvas, layer tree and property panel stay in step, and undo keeps working. */

const listeners = new Set();
const UNDO_LIMIT = 60;

export const state = {
  panel: null,
  name: "",
  selected: null,   // layer id
  phase: 0,
  bounds: [],
  canvas: [320, 480],
  dirty: false,
};

let undoStack = [];
let redoStack = [];

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function emit(what = "all") {
  for (const fn of listeners) fn(what);
}

const clone = (o) => JSON.parse(JSON.stringify(o));

/** Record the current panel so the next change can be undone. */
export function checkpoint() {
  if (!state.panel) return;
  undoStack.push(clone(state.panel));
  if (undoStack.length > UNDO_LIMIT) undoStack.shift();
  redoStack = [];
}

export function undo() {
  if (!undoStack.length) return false;
  redoStack.push(clone(state.panel));
  state.panel = undoStack.pop();
  state.dirty = true;
  if (!layer(state.selected)) state.selected = null;
  emit("panel");
  return true;
}

export function redo() {
  if (!redoStack.length) return false;
  undoStack.push(clone(state.panel));
  state.panel = redoStack.pop();
  state.dirty = true;
  if (!layer(state.selected)) state.selected = null;
  emit("panel");
  return true;
}

export function setPanel(panel, name = state.name) {
  state.panel = panel;
  state.name = name;
  state.selected = null;
  state.dirty = false;
  undoStack = [];
  redoStack = [];
  emit("panel");
}

export const layer = (id) => state.panel?.layers.find((l) => l.id === id) ?? null;
export const selectedLayer = () => layer(state.selected);

export function select(id) {
  if (state.selected === id) return;
  state.selected = id;
  emit("selection");
}

/** Apply a change to the panel. Pass transient:true during a drag so the undo
 *  stack gets one entry for the whole gesture rather than one per mouse move. */
export function mutate(fn, { transient = false } = {}) {
  if (!transient) checkpoint();
  fn(state.panel);
  state.dirty = true;
  emit("panel");
}

export function uniqueId(base) {
  const ids = new Set(state.panel.layers.map((l) => l.id));
  if (!ids.has(base)) return base;
  let n = 2;
  while (ids.has(`${base}-${n}`)) n += 1;
  return `${base}-${n}`;
}
