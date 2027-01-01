/** Single source of truth for the editor. Mutations go through here so the
 *  canvas, layer tree and property panel stay in step, and undo keeps working. */

const listeners = new Set();
const UNDO_LIMIT = 60;

export const state = {
  panel: null,
  name: "",
  selected: null,   // the layer the property panel shows: the last one clicked
  selection: [],    // every selected layer id, including `selected`
  phase: 0,
  bounds: [],
  canvas: [320, 480],
  dirty: false,
  page: 0,          // a page held while editing; 0 lets the panel take turns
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

/** Drop selected ids that the panel no longer has.
 *
 *  Undo can take a layer away while it is selected, and a stale id would then
 *  be aligned or nudged as if it were still there.
 */
function pruneSelection() {
  state.selection = state.selection.filter((id) => layer(id));
  if (!layer(state.selected)) state.selected = state.selection.at(-1) ?? null;
}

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
  pruneSelection();
  emit("panel");
  return true;
}

export function redo() {
  if (!redoStack.length) return false;
  undoStack.push(clone(state.panel));
  state.panel = redoStack.pop();
  state.dirty = true;
  pruneSelection();
  emit("panel");
  return true;
}

export function setPanel(panel, name = state.name) {
  state.panel = panel;
  state.name = name;
  state.selected = null;
  state.selection = [];
  state.dirty = false;
  undoStack = [];
  redoStack = [];
  emit("panel");
}

export const layer = (id) => state.panel?.layers.find((l) => l.id === id) ?? null;
export const selectedLayer = () => layer(state.selected);

/** Every selected layer, in paint order.
 *
 *  Paint order rather than click order, because the things done to a group -
 *  aligning, distributing, nudging - read better when they follow the stack
 *  the user already sees in the layer list. Clicking three things in a
 *  different order should not distribute them differently.
 */
export function selectedLayers() {
  if (!state.panel) return [];
  return state.panel.layers.filter((l) => state.selection.includes(l.id));
}

export const isSelected = (id) => state.selection.includes(id);

/** Select a layer.
 *
 *  `add` toggles one in or out of the selection, for ctrl/shift clicking.
 *  `state.selected` stays the last one touched, since the property panel can
 *  only show one layer and that should be the one just clicked.
 */
export function select(id, { add = false } = {}) {
  if (id === null) {
    if (!state.selection.length && state.selected === null) return;
    state.selection = [];
    state.selected = null;
    emit("selection");
    return;
  }
  if (add) {
    if (state.selection.includes(id)) {
      state.selection = state.selection.filter((x) => x !== id);
      // Dropping the shown layer promotes another, so the panel is never blank
      // while things are still selected.
      if (state.selected === id) state.selected = state.selection.at(-1) ?? null;
    } else {
      state.selection = [...state.selection, id];
      state.selected = id;
    }
    emit("selection");
    return;
  }
  if (state.selected === id && state.selection.length === 1) return;
  state.selection = [id];
  state.selected = id;
  emit("selection");
}

/** Select exactly these, for Select All and for a marquee. */
export function selectMany(ids) {
  state.selection = [...ids];
  state.selected = ids.at(-1) ?? null;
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
