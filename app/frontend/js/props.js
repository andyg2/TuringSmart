/** Property editor for the selected layer.
 *
 *  Fields are declared per layer type rather than generated from the schema:
 *  the panel format has enough special cases (fills that are either a colour or
 *  a gradient, bindings, anchors) that a generic form would be worse to use.
 *  The backend still validates everything, so a bad value surfaces as an error
 *  on the stage rather than silently corrupting a panel. */
import { state, mutate, checkpoint, selectedLayer } from "./store.js";
import { api } from "./api.js";
import { pickImage } from "./library.js";
import { buildSection, makeReorderable, applyOrder } from "./sections.js";
import {
  initControls, colourField, sensorField, fontField, anchorGrid, angleDial,
  gradientBar, helpIcon, HELP, presetRow, IMAGE_LOOKS, TEXT_EFFECTS,
  BAR_STYLES, DIAL_STYLES, GRAPH_STYLES, formatField,
} from "./controls.js";

const host = document.getElementById("props");
const title = document.getElementById("props-title");

let SENSORS = [];
let FONTS = [];
let onChange = () => {};

export function init({ sensors, offers, fonts, change }) {
  SENSORS = sensors; FONTS = fonts; onChange = change;
  initControls({ sensors, offers, fonts, commit, preview: onChange });
}

// ------------------------------------------------------------ path helpers
const get = (o, path) => path.split(".").reduce((a, k) => (a == null ? a : a[k]), o);
function set(o, path, v) {
  const keys = path.split(".");
  const last = keys.pop();
  let cur = o;
  for (const k of keys) { if (cur[k] == null) cur[k] = {}; cur = cur[k]; }
  if (v === undefined) delete cur[last]; else cur[last] = v;
}

function commit(path, value) {
  const id = state.selected;
  const started = gestureOpen;      // a preview already took the snapshot
  gestureOpen = false;
  mutate((p) => set(p.layers.find((l) => l.id === id), path, value),
         { transient: started });
  onChange();
}

/** For panel-wide settings, which belong to the document rather than a layer. */
function commitPanel(path, value) {
  const started = gestureOpen;
  gestureOpen = false;
  mutate((p) => set(p, path, value), { transient: started });
  onChange();
}

/** Mid-gesture preview.
 *
 *  The undo snapshot has to be taken before the first preview, not on release:
 *  by then the panel already holds a dragged value, and undo would restore to
 *  wherever the gesture happened to pass rather than where it started. So the
 *  first live change opens a gesture, every later one is transient, and the
 *  commit closes it without taking a second snapshot.
 */
let gestureOpen = false;

function beginGesture() {
  if (gestureOpen) return;
  checkpoint();
  gestureOpen = true;
}

function commitLive(path, value) {
  beginGesture();
  const id = state.selected;
  mutate((p) => set(p.layers.find((l) => l.id === id), path, value), { transient: true });
  onChange();
}

/** A live change from a text box, which must keep its focus.
 *
 *  commitLive goes through mutate, which announces the change, and that
 *  rebuilds this whole form: the box being typed in would be replaced after
 *  the first character. This writes the value into the layer and asks only
 *  for the canvas to redraw. The undo snapshot is still taken first, and the
 *  commit when the box loses focus closes the edit and redraws the form.
 */
function typeLive(path, value) {
  beginGesture();
  const L = state.panel.layers.find((l) => l.id === state.selected);
  if (!L) return;
  set(L, path, value);
  state.dirty = true;
  onChange();
}

function commitPanelLive(path, value) {
  beginGesture();
  mutate((p) => set(p, path, value), { transient: true });
  onChange();
}

// ------------------------------------------------------------ control atoms
function field(labelText, ...controls) {
  const d = document.createElement("div");
  d.className = "field";
  if (labelText) {
    const l = document.createElement("label");
    l.textContent = labelText;
    const help = helpIcon(HELP[labelText]);
    if (help) l.appendChild(help);
    d.appendChild(l);
  }
  if (controls.length > 1) {
    const row = document.createElement("div");
    row.className = "row";
    controls.forEach((c) => row.appendChild(c));
    d.appendChild(row);
  } else {
    d.appendChild(controls[0]);
  }
  return d;
}

function groupTitle(t) {
  const d = document.createElement("div");
  d.className = "group-title";
  d.textContent = t;
  return d;
}

function hint(t) {
  const d = document.createElement("p");
  d.className = "prop-hint";
  d.textContent = t;
  return d;
}

/** Opacity as a slider in percent.
 *
 *  Stored 0..1 because that is what the renderer and the panel format use, but
 *  shown 0..100 because nobody asks for an eightieth of a layer. A number box
 *  also made opacity the one property you could not set by feel, which is the
 *  property it most applies to.
 */
function percent(obj, path) {
  const row = document.createElement("div");
  row.className = "row slider-row";
  const sl = document.createElement("input");
  sl.type = "range"; sl.min = 0; sl.max = 100; sl.step = 1;
  const read = () => Math.round((get(obj, path) ?? 1) * 100);
  sl.value = read();
  const out = document.createElement("span");
  out.className = "slider-val";
  out.textContent = `${sl.value}%`;
  sl.addEventListener("input", () => {
    out.textContent = `${sl.value}%`;
    preview(path, Number(sl.value) / 100);
  });
  sl.addEventListener("change", () => commit(path, Number(sl.value) / 100));
  row.appendChild(sl);
  row.appendChild(out);
  return row;
}

function num(obj, path, { step = 1, min, max, placeholder, commit: put = commit } = {}) {
  const i = document.createElement("input");
  i.type = "number"; i.step = step;
  if (min !== undefined) i.min = min;
  if (max !== undefined) i.max = max;
  if (placeholder) i.placeholder = placeholder;
  const v = get(obj, path);
  i.value = v ?? "";
  i.addEventListener("change", () =>
    put(path, i.value === "" ? undefined : Number(i.value)));
  return i;
}

function text(obj, path, placeholder = "", { commit: put = commit } = {}) {
  const i = document.createElement("input");
  i.type = "text"; i.placeholder = placeholder;
  i.value = get(obj, path) ?? "";
  i.addEventListener("change", () => put(path, i.value === "" ? undefined : i.value));
  return i;
}

function select(obj, path, options, { allowEmpty = false } = {}) {
  const s = document.createElement("select");
  const opts = allowEmpty ? ["", ...options] : options;
  for (const o of opts) {
    const value = typeof o === "string" ? o : o.value;
    const label = typeof o === "string" ? (o || "(none)") : o.label;
    const el = document.createElement("option");
    el.value = value; el.textContent = label;
    s.appendChild(el);
  }
  s.value = get(obj, path) ?? "";
  s.addEventListener("change", () => commit(path, s.value === "" ? undefined : s.value));
  return s;
}

function bool(obj, path, labelText, { commit: put = commit, defaultOn } = {}) {
  // Most switches here are on unless switched off; a rule's "hide" is off
  // unless switched on. Which is told by the path, so callers need not say.
  if (defaultOn === undefined) defaultOn = !/\.hide$/.test(path);
  const w = document.createElement("label");
  w.className = "checkbox";
  const i = document.createElement("input");
  i.type = "checkbox";
  const v = get(obj, path);
  i.checked = defaultOn ? v !== false : v === true;
  i.addEventListener("change", () => put(path, i.checked));
  w.appendChild(i);
  w.appendChild(document.createTextNode(labelText));
  return w;
}

/** Hex colour with alpha, through the picker. */
function colour(obj, path, { optional = false, commit: put = commit } = {}) {
  const live = put === commitPanel ? commitPanelLive : commitLive;
  return colourField(get(obj, path), {
    optional,
    // Watching the panel change as you drag is most of the value of a picker.
    onLive: (hx) => live(path, hx),
    onCommit: (hx) => put(path, hx),
  });
}

/** A slider with a live readout and a reset. Sliders suit the darkroom
 *  controls because the useful move is "a bit more" rather than an exact
 *  number, but the readout keeps the value reproducible in the YAML. */
function slider(obj, path, { min = 0, max = 2, step = 0.01, fallback = 1 } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "slider-row";
  const i = document.createElement("input");
  i.type = "range";
  i.min = min; i.max = max; i.step = step;
  const current = get(obj, path);
  i.value = current ?? fallback;
  const out = document.createElement("output");
  const paint = () => { out.textContent = Number(i.value).toFixed(step < 0.1 ? 2 : 1); };
  paint();
  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "mini";
  reset.textContent = "reset";
  reset.title = `Back to ${fallback}`;
  // Input repaints the number as you drag; only change commits, so one drag is
  // one undo step and one re-render rather than a hundred.
  i.addEventListener("input", () => { paint(); commitLive(path, Number(i.value)); });
  i.addEventListener("change", () => commit(path, Number(i.value)));
  reset.addEventListener("click", () => { i.value = fallback; paint(); commit(path, fallback); });
  wrap.append(i, out, reset);
  return wrap;
}

/** Drag a dot over a thumbnail to say which part of the picture to keep.
 *  Typing two numbers for this is possible but nobody can predict the result;
 *  seeing the photo while you drag is the whole point. */
function focusPad(L) {
  const wrap = document.createElement("div");
  wrap.className = "focus-pad";
  const pic = document.createElement("img");
  const src = L.source || "";
  if (src.startsWith("library/")) pic.src = api.imageUrl(src.slice("library/".length));
  pic.alt = "";
  const dot = document.createElement("i");
  const place = () => {
    const [fx, fy] = L.focus || [0.5, 0.5];
    dot.style.left = `${fx * 100}%`;
    dot.style.top = `${fy * 100}%`;
  };
  place();

  let dragging = false;
  const move = (ev) => {
    const r = wrap.getBoundingClientRect();
    const fx = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width));
    const fy = Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height));
    dot.style.left = `${fx * 100}%`;
    dot.style.top = `${fy * 100}%`;
    return [Number(fx.toFixed(3)), Number(fy.toFixed(3))];
  };
  wrap.addEventListener("pointerdown", (ev) => {
    dragging = true;
    wrap.setPointerCapture(ev.pointerId);
    move(ev);
  });
  wrap.addEventListener("pointermove", (ev) => { if (dragging) move(ev); });
  wrap.addEventListener("pointerup", (ev) => {
    if (!dragging) return;
    dragging = false;
    commit("focus", move(ev));
  });

  if (!pic.src) {
    const note = document.createElement("span");
    note.className = "focus-note";
    note.textContent = "preview needs a library picture";
    wrap.appendChild(note);
  } else {
    wrap.appendChild(pic);
  }
  wrap.appendChild(dot);
  return wrap;
}

function sourcePicker(L) {
  const wrap = document.createElement("div");
  wrap.className = "row";
  const box = text(L, "source", "library/photo.jpg or a folder");
  const browse = document.createElement("button");
  browse.type = "button";
  browse.className = "mini";
  browse.textContent = "browse";
  browse.addEventListener("click", async () => {
    const chosen = await pickImage();
    if (!chosen) return;
    box.value = chosen.source;
    commit("source", chosen.source);
  });
  wrap.append(box, browse);
  return wrap;
}

/** A fill is either a colour string or a gradient object. */
function fillEditor(obj, path, { optional = false, commit: put = commit } = {}) {
  const wrap = document.createElement("div");
  const cur = get(obj, path);
  const kind = cur == null ? "none" : (typeof cur === "string" ? "solid" : cur.type);

  const kindSel = document.createElement("select");
  const kinds = (optional ? ["none"] : []).concat(["solid", "linear", "radial", "sweep"]);
  for (const k of kinds) {
    const o = document.createElement("option");
    o.value = k; o.textContent = k;
    kindSel.appendChild(o);
  }
  kindSel.value = kind;
  kindSel.addEventListener("change", () => {
    const k = kindSel.value;
    if (k === "none") put(path, undefined);
    else if (k === "solid") put(path, typeof cur === "string" ? cur : "#ff8c00");
    else {
      const stops = (cur && cur.stops) || [{ at: 0, color: "#ff5a00" }, { at: 1, color: "#ffc828" }];
      put(path, { type: k, stops, ...(k === "linear" ? { angle: cur?.angle ?? 0 } : {}) });
    }
  });
  wrap.appendChild(kindSel);

  if (kind === "solid") {
    const c = colour(obj, path, { commit: put });
    c.style.marginTop = "6px";
    wrap.appendChild(c);
  } else if (kind !== "none") {
    const stops = JSON.parse(JSON.stringify(cur.stops || []));
    const box = document.createElement("div");
    box.style.marginTop = "6px";
    box.appendChild(gradientBar(stops, {
      onCommit: (next) => put(`${path}.stops`,
        [...next].sort((a, b) => a.at - b.at)),
    }));
    if (kind === "linear") {
      box.appendChild(field("angle",
        angleDial(cur.angle ?? 0, null, (deg) => put(`${path}.angle`, deg))));
    }
    box.appendChild(gradientPresets(path, put));
    wrap.appendChild(box);
  }
  return wrap;
}

/** Apply a bundle of properties as one undo step.
 *
 *  A null in a preset means "remove this", which is how a style can turn off
 *  something the previous style switched on. Leaving it as null would fail
 *  validation, and leaving it alone would make the styles depend on the order
 *  you clicked them in.
 */
function applyPreset(values) {
  const id = state.selected;
  mutate((p) => {
    const L = p.layers.find((x) => x.id === id);
    if (!L) return;
    for (const [key, v] of Object.entries(values)) {
      if (v === null) delete L[key];
      else if (v && typeof v === "object" && !Array.isArray(v) && key === "adjust") {
        L.adjust = { ...L.adjust, ...v };
        for (const [k, inner] of Object.entries(v)) if (inner === null) delete L.adjust[k];
      } else {
        L[key] = JSON.parse(JSON.stringify(v));
      }
    }
  });
  onChange();
}

/** Ready-made gradients. Nobody wants to invent a four-stop ramp from nothing;
 *  starting from one that already works and nudging it is far quicker. */
const GRADIENTS = {
  ember:    [{ at: 0, color: "#ff5a00" }, { at: 1, color: "#ffc828" }],
  ice:      [{ at: 0, color: "#0ea5e9" }, { at: 1, color: "#a5f3fc" }],
  lime:     [{ at: 0, color: "#15803d" }, { at: 1, color: "#86efac" }],
  grape:    [{ at: 0, color: "#6d28d9" }, { at: 1, color: "#f0abfc" }],
  heat:     [{ at: 0, color: "#22c55e" }, { at: 0.6, color: "#fbbf24" }, { at: 1, color: "#ef4444" }],
  steel:    [{ at: 0, color: "#1e293b" }, { at: 1, color: "#94a3b8" }],
  "fade out": [{ at: 0, color: "#ff8c00" }, { at: 1, color: "#ff8c0000" }],
};

function gradientPresets(path, put = commit) {
  const row = document.createElement("div");
  row.className = "preset-row";
  for (const [name, stops] of Object.entries(GRADIENTS)) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "preset-chip";
    b.title = name;
    b.style.background =
      `linear-gradient(to right, ${stops.map((s) => `${s.color} ${s.at * 100}%`).join(", ")})`;
    b.addEventListener("click", () =>
      put(`${path}.stops`, JSON.parse(JSON.stringify(stops))));
    row.appendChild(b);
  }
  return row;
}

function bindPicker(obj, path) {
  return sensorField(get(obj, path) ?? "", (v) => commit(path, v));
}

function fontPicker(obj, path) {
  return fontField(get(obj, path) ?? "", (v) => commit(path, v));
}

const ANCHORS = ["top-left", "top", "top-right", "left", "center", "right",
                 "bottom-left", "bottom", "bottom-right"];

function strokeEditor(obj, path) {
  const w = document.createElement("div");
  const cur = get(obj, path);
  if (!cur) {
    const b = document.createElement("button");
    b.textContent = "+ add stroke";
    b.addEventListener("click", () => commit(path, { width: 1, fill: "#ffffff40" }));
    w.appendChild(b);
    return w;
  }
  w.appendChild(field("width", num(obj, `${path}.width`, { step: 0.5, min: 0.1 })));
  w.appendChild(field("colour", fillEditor(obj, `${path}.fill`)));
  w.appendChild(field("cap / join",
    select(obj, `${path}.cap`, ["butt", "round", "square"]),
    select(obj, `${path}.join`, ["miter", "round", "bevel"])));
  const rm = document.createElement("button");
  rm.className = "danger"; rm.textContent = "remove stroke";
  rm.addEventListener("click", () => commit(path, undefined));
  w.appendChild(rm);
  return w;
}

function shadowEditor(obj, path) {
  const w = document.createElement("div");
  if (!get(obj, path)) {
    const b = document.createElement("button");
    b.textContent = "+ add shadow";
    b.addEventListener("click", () => commit(path, { blur: 8, color: "#000000a0" }));
    w.appendChild(b);
    return w;
  }
  w.appendChild(field("blur", num(obj, `${path}.blur`, { step: 1, min: 0.1 })));
  w.appendChild(field("colour", colour(obj, `${path}.color`)));
  w.appendChild(field("offset x / y",
    num(obj, `${path}.dx`, { step: 1 }), num(obj, `${path}.dy`, { step: 1 })));
  const rm = document.createElement("button");
  rm.className = "danger"; rm.textContent = "remove shadow";
  rm.addEventListener("click", () => commit(path, undefined));
  w.appendChild(rm);
  return w;
}

// ------------------------------------------------------------ per-type forms
function common(L, out) {
  out.push(groupTitle("layer"));
  out.push(field("id", text(L, "id")));
  out.push(field("", bool(L, "visible", "visible")));
  out.push(field("opacity", percent(L, "opacity")));
  out.push(groupTitle("placement"));
  out.push(field("align to panel", alignRow(L)));
  if (L.type === "radial") {
    out.push(field("centre x / y", num(L, "at.x"), num(L, "at.y")));
  } else {
    out.push(field("x / y", num(L, "at.x"), num(L, "at.y")));
    out.push(field("anchor", anchorGrid(L.at?.anchor, (v) => commit("at.anchor", v))));
  }
  if (L.size && typeof L.size === "object") {
    out.push(field("width / height",
      num(L, "size.w", { min: 1 }), num(L, "size.h", { min: 1 })));
  }
}

/** Put a layer against an edge or on a centre line of the canvas.
 *
 *  Snapping while dragging gets you here too, but "exactly centred" is a thing
 *  you often want outright, and hunting for the snap with the mouse is a poor
 *  way to ask for it. The anchor decides what x,y means, so the arithmetic has
 *  to go through the bounds the backend reports rather than assume top-left. */
function alignRow(L) {
  const row = document.createElement("div");
  row.className = "look-row";
  const [cw, ch] = state.canvas;

  const place = (axis, where) => {
    const b = state.bounds.find((x) => x.id === L.id);
    if (!b) return;
    // How far the layer's box sits from its own x,y: the anchor's doing.
    const offX = b.x - (L.at.x ?? 0);
    const offY = b.y - (L.at.y ?? 0);
    if (axis === "x") {
      const target = where === "start" ? 0 : where === "mid" ? (cw - b.w) / 2 : cw - b.w;
      commit("at.x", Math.round((target - offX) * 10) / 10);
    } else {
      const target = where === "start" ? 0 : where === "mid" ? (ch - b.h) / 2 : ch - b.h;
      commit("at.y", Math.round((target - offY) * 10) / 10);
    }
  };

  for (const [label, axis, where, tip] of [
    ["left", "x", "start", "Against the left edge"],
    ["centre", "x", "mid", "Centred across the panel"],
    ["right", "x", "end", "Against the right edge"],
    ["top", "y", "start", "Against the top edge"],
    ["middle", "y", "mid", "Centred down the panel"],
    ["bottom", "y", "end", "Against the bottom edge"],
  ]) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "look-chip";
    b.textContent = label;
    b.title = tip;
    b.addEventListener("click", () => place(axis, where));
    row.appendChild(b);
  }
  return row;
}

/** When a layer is drawn: its page, a condition, and colour rules.
 *
 *  All three read the same way on purpose - a reading, then "above", "below"
 *  or "is" - so learning one is learning the others. A condition or rule
 *  with no reading of its own watches the layer's own, which is the usual
 *  case: this bar goes red when its own value is high.
 */
const COMPARISONS = [
  { value: "above", label: "is above" }, { value: "below", label: "is below" },
  { value: "equal", label: "is the same as" }, { value: "not_equal", label: "differs from" },
  { value: "at_least", label: "is at least" }, { value: "at_most", label: "is at most" },
];

/** The fields of one test: a reading, then what it is tested against. */
function testFields(obj, path, put = commit) {
  const rows = [];
  const cur = get(obj, path) || {};
  rows.push(field("reading",
    sensorField(cur.bind ?? "", (v) => put(`${path}.bind`, v || undefined))));
  rows.push(hint("Not bound: the layer's own reading."));
  rows.push(field("above / below", num(obj, `${path}.above`, { step: 1, placeholder: "any" }),
                                   num(obj, `${path}.below`, { step: 1, placeholder: "any" })));
  rows.push(field("or is exactly", text(obj, `${path}.equals`, "a word, e.g. down")));
  rows.push(field("or is not", text(obj, `${path}.not_equals`, "a word, e.g. up")));
  rows.push(field("or it", select(obj, `${path}.compare`, COMPARISONS, { allowEmpty: true })));
  if (cur.compare) {
    rows.push(field("this reading",
      sensorField(cur.than ?? "", (v) => put(`${path}.than`, v || undefined))));
  }
  return rows;
}

/** A test, and any further tests joined to it by and, or by or. */
function conditionFields(obj, path, put = commit) {
  const rows = testFields(obj, path, put);
  const also = (get(obj, path) || {}).also || [];
  also.forEach((_, i) => {
    const box = document.createElement("div");
    box.className = "rule-box also-box";
    box.appendChild(field("", select(obj, `${path}.also.${i}.join`,
      [{ value: "and", label: "and also" }, { value: "or", label: "or else" }])));
    for (const el of testFields(obj, `${path}.also.${i}`, put)) box.appendChild(el);
    const rm = document.createElement("button");
    rm.className = "danger"; rm.textContent = "remove this test";
    rm.addEventListener("click", () => {
      const next = also.filter((_, j) => j !== i);
      put(`${path}.also`, next.length ? next : undefined);
    });
    box.appendChild(rm);
    rows.push(box);
  });
  if (also.length < 8) {
    const add = document.createElement("button");
    add.textContent = "+ and / or another test";
    add.title = "Tests are taken in order: a and b, or c holds when a and b both do, or c does.";
    add.addEventListener("click", () =>
      put(`${path}.also`, [...also, { join: "and", above: 80 }]));
    rows.push(add);
  }
  return rows;
}

function whenFields(L, out) {
  out.push(groupTitle("when shown"));
  out.push(field("page", num(L, "page", { min: 0, step: 1, placeholder: "0" })));
  out.push(hint("0 is every page. Give layers pages 1, 2, 3 to make a panel that takes "
    + "turns; set how in the panel's own settings, with nothing selected."));

  if (!L.show_when) {
    const b = document.createElement("button");
    b.textContent = "+ show only when...";
    b.addEventListener("click", () =>
      commit("show_when", { ...(L.bind ? {} : { bind: "cpu.percent" }), above: 80 }));
    out.push(b);
  } else {
    out.push(hint("Drawn only while this holds."));
    for (const el of conditionFields(L, "show_when")) out.push(el);
    const rm = document.createElement("button");
    rm.className = "danger"; rm.textContent = "always show";
    rm.addEventListener("click", () => commit("show_when", undefined));
    out.push(rm);
  }

  out.push(groupTitle("colour rules"));
  out.push(hint("A different colour while a reading is high, low or says a word. "
    + "The first rule that holds wins."));
  (L.rules || []).forEach((rule, i) => {
    const box = document.createElement("div");
    box.className = "rule-box";
    const head = document.createElement("strong");
    head.textContent = `rule ${i + 1}`;
    box.appendChild(head);
    for (const el of conditionFields(L, `rules.${i}`)) box.appendChild(el);
    box.appendChild(field("then colour", colour(L, `rules.${i}.fill`, { optional: true })));
    box.appendChild(field("", bool(L, `rules.${i}.hide`, "or hide it")));
    const rm = document.createElement("button");
    rm.className = "danger"; rm.textContent = "remove rule";
    rm.addEventListener("click", () => {
      const next = (L.rules || []).filter((_, j) => j !== i);
      commit("rules", next.length ? next : undefined);
    });
    box.appendChild(rm);
    out.push(box);
  });
  const add = document.createElement("button");
  add.textContent = "+ add rule";
  add.addEventListener("click", () =>
    commit("rules", [...(L.rules || []), { above: 80, fill: "#ef4444" }]));
  out.push(add);
}

function boundFields(L, out) {
  out.push(groupTitle("data"));
  out.push(field("binding", bindPicker(L, "bind")));
  out.push(field("min / max", num(L, "min"), num(L, "max")));
}

const FORMS = {
  rect(L, out) {
    out.push(groupTitle("style"));
    out.push(field("corner radius", num(L, "radius", { min: 0 })));
    out.push(field("fill", fillEditor(L, "fill", { optional: true })));
    out.push(field("stroke", strokeEditor(L, "stroke")));
    out.push(field("shadow", shadowEditor(L, "shadow")));
  },
  image(L, out) {
    out.push(groupTitle("picture"));
    out.push(field("from a reading", bindPicker(L, "bind")));
    out.push(hint("Album art, a webcam or a radar picture: bind to a source that saves "
      + "one, such as Now playing or Picture from an address. Otherwise pick a file."));
    if (!L.bind) out.push(field("source", sourcePicker(L)));
    out.push(field("fit", select(L, "fit", ["cover", "contain", "stretch", "none"])));
    if (L.fit === "cover") {
      out.push(field("keep this part", focusPad(L)));
    }
    if (L.fit === "contain") {
      out.push(field("letterbox", fillEditor(L, "background", { optional: true })));
    }
    out.push(field("corner radius", num(L, "radius", { min: 0 })));

    out.push(groupTitle("slideshow"));
    out.push(hint("Point source at a folder to cycle through it. 0 seconds holds one picture."));
    out.push(field("seconds each", num(L, "interval", { min: 0, step: 1, placeholder: "0" })));
    if ((L.interval || 0) > 0) {
      out.push(field("order", select(L, "order", ["sequential", "shuffle"])));
    }

    out.push(groupTitle("look"));
    out.push(presetRow(IMAGE_LOOKS, (v) => applyPreset({ adjust: v }),
                       { title: "Picture look" }));
    out.push(hint("A starting point. Every one of these is just the sliders below."));

    out.push(groupTitle("adjust"));
    out.push(field("blur", slider(L, "adjust.blur",
      { min: 0, max: 60, step: 0.5, fallback: 0 })));
    out.push(field("brightness", slider(L, "adjust.brightness", { min: 0, max: 2 })));
    out.push(field("contrast", slider(L, "adjust.contrast", { min: 0, max: 2 })));
    out.push(field("saturation", slider(L, "adjust.saturation", { min: 0, max: 2 })));
    out.push(field("vignette", slider(L, "adjust.vignette",
      { min: 0, max: 1, step: 0.01, fallback: 0 })));
    out.push(field("tint", colour(L, "adjust.tint", { optional: true })));
  },
  text(L, out) {
    out.push(groupTitle("content"));
    out.push(field("binding", bindPicker(L, "bind")));
    if (L.bind) {
      out.push(field("format",
        formatField(L.format, L.bind, (v) => commit("format", v),
                    { phase: state.phase, onLive: (v) => typeLive("format", v) })));
    }
    else out.push(field("text", text(L, "text")));
    out.push(groupTitle("box"));
    out.push(field("wrap width", num(L, "width", { min: 1, placeholder: "one line" })));
    out.push(hint("Give a width for a message or a headline: the text wraps to it. "
      + "Blank is one line, however long."));
    if (L.width) {
      out.push(field("max lines / spacing",
        num(L, "max_lines", { min: 0, step: 1, placeholder: "no limit" }),
        num(L, "line_height", { min: 0.5, step: 0.1, placeholder: "1.2" })));
      out.push(field("align", select(L, "align", ["left", "center", "right"])));
      out.push(field("scroll (px a second)", num(L, "scroll", { min: 0, step: 5, placeholder: "0" })));
      out.push(hint("A scrolling line moves through its box once a frame, so how smoothly "
        + "depends on how often the panel updates. Text that fits stands still."));
    }
    out.push(groupTitle("style"));
    out.push(field("font", fontPicker(L, "font")));
    out.push(field("size", num(L, "size", { min: 1 })));
    out.push(field("fill", fillEditor(L, "fill")));
    out.push(groupTitle("effect"));
    out.push(presetRow(TEXT_EFFECTS, (v) => commit("shadow", v.shadow),
                       { title: "Text effect" }));
    out.push(field("shadow", shadowEditor(L, "shadow")));
  },
  bar(L, out) {
    boundFields(L, out);
    out.push(groupTitle("style"));
    out.push(presetRow(BAR_STYLES, applyPreset, { title: "Bar style" }));
    out.push(field("direction", select(L, "direction", ["right", "left", "up", "down"])));
    out.push(field("corner radius", num(L, "radius", { min: 0, step: 0.5 })));
    out.push(field("track", fillEditor(L, "track", { optional: true })));
    out.push(field("fill", fillEditor(L, "fill")));
    out.push(field("shadow", shadowEditor(L, "shadow")));
  },
  radial(L, out) {
    boundFields(L, out);
    out.push(groupTitle("style"));
    out.push(presetRow(DIAL_STYLES, applyPreset, { title: "Dial style" }));
    out.push(groupTitle("geometry"));
    out.push(field("radius / thickness",
      num(L, "radius", { min: 1 }), num(L, "thickness", { min: 1 })));
    out.push(field("start / sweep (deg)", num(L, "start", { step: 5 }), num(L, "sweep", { step: 5 })));
    out.push(field("segments / gap",
      num(L, "segments", { min: 0 }), num(L, "gap", { min: 0, step: 0.5 })));
    out.push(field("cap", select(L, "cap", ["butt", "round", "square"])));
    out.push(groupTitle("style"));
    out.push(field("track", fillEditor(L, "track", { optional: true })));
    out.push(field("fill", fillEditor(L, "fill")));
    out.push(field("shadow", shadowEditor(L, "shadow")));
    out.push(groupTitle("centre text"));
    if (!L.text) {
      const b = document.createElement("button");
      b.textContent = "+ add centre text";
      b.addEventListener("click", () =>
        commit("text", { format: "{value:.0f}%", size: 24, fill: "#ffffff" }));
      out.push(b);
    } else {
      out.push(field("format",
        formatField(L.text.format, L.bind, (v) => commit("text.format", v),
                    { phase: state.phase, onLive: (v) => typeLive("text.format", v) })));
      out.push(field("font", fontPicker(L, "text.font")));
      out.push(field("size", num(L, "text.size", { min: 1 })));
      out.push(field("fill", fillEditor(L, "text.fill")));
      out.push(field("offset x / y",
        num(L, "text.offset.0", { step: 1 }), num(L, "text.offset.1", { step: 1 })));
      const rm = document.createElement("button");
      rm.className = "danger"; rm.textContent = "remove centre text";
      rm.addEventListener("click", () => commit("text", undefined));
      out.push(rm);
    }
  },
  qr(L, out) {
    out.push(groupTitle("content"));
    out.push(field("binding", bindPicker(L, "bind")));
    if (L.bind) {
      out.push(field("format",
        formatField(L.format, L.bind, (v) => commit("format", v),
                    { phase: state.phase, onLive: (v) => typeLive("format", v) })));
    } else {
      out.push(field("text", text(L, "text", "https://...")));
      out.push(hint("For Wi-Fi, add the Guest Wi-Fi source in Settings and bind this "
        + "to its qr reading: the password then stays in Settings, locked, and out "
        + "of the panel."));
    }
    out.push(groupTitle("style"));
    out.push(field("size", num(L, "size", { min: 16 })));
    out.push(field("dark / light", colour(L, "fill"), colour(L, "background", { optional: true })));
    out.push(hint("Dark on light scans best. A scanner needs the quiet border round the code."));
    out.push(field("border (modules) / corner",
      num(L, "border", { min: 0, max: 10, step: 1, placeholder: "2" }),
      num(L, "radius", { min: 0 })));
  },
  linegraph(L, out) {
    boundFields(L, out);
    out.push(groupTitle("plot"));
    out.push(field("history points", num(L, "history", { min: 2 })));
    out.push(field("", bool(L, "autoscale", "autoscale to data")));
    out.push(groupTitle("style"));
    out.push(presetRow(GRAPH_STYLES, applyPreset, { title: "Graph style" }));
    out.push(field("line", strokeEditor(L, "stroke")));
    out.push(field("fill under", fillEditor(L, "under", { optional: true })));
    out.push(field("baseline", colour(L, "baseline", { optional: true })));
  },
};

/** Panel-wide settings. Shown when nothing is selected, because "nothing
 *  selected" previously meant an empty panel of wasted space, and the canvas
 *  background and dither had nowhere to live at all. */
function panelForm(P, out) {
  out.push(groupTitle("canvas"));
  out.push(field("background", fillEditor(P, "canvas.background",
    { optional: true, commit: commitPanel })));
  out.push(field("dither", bool(P, "canvas.dither", "smooth colour banding",
    { commit: commitPanel })));
  out.push(hint("The screen shows 16-bit colour. Dithering hides the steps that "
    + "appear in gradients and glows. It does nothing for photographs, so a "
    + "picture frame is better with it off."));

  pagesForm(P, out);
  brightnessForm(P, out);
  timersForm(P, out);

  out.push(groupTitle("about this panel"));
  out.push(field("name", text(P, "meta.name", "Untitled", { commit: commitPanel })));
  out.push(field("author", text(P, "meta.author", "", { commit: commitPanel })));
  out.push(field("description", text(P, "meta.description", "", { commit: commitPanel })));

  const counts = {};
  for (const l of P.layers || []) counts[l.type] = (counts[l.type] || 0) + 1;
  const summary = Object.entries(counts).map(([k, n]) => `${n} ${k}`).join(", ");
  out.push(hint(`${(P.layers || []).length} layers: ${summary || "none yet"}.`));
}

function pagesForm(P, out) {
  out.push(groupTitle("pages"));
  const count = Math.max(1, ...(P.layers || []).map((l) => l.page || 0));
  out.push(hint(count > 1
    ? `${count} pages. Layers on page 0 are on every page.`
    : "One page. Give layers a page number to make more, and they take turns."));
  out.push(field("seconds each", num(P, "pages.seconds",
    { min: 0, step: 1, placeholder: "0", commit: commitPanel })));
  out.push(field("or chosen by",
    sensorField(P.pages?.bind ?? "", (v) => commitPanel("pages.bind", v || undefined))));
  out.push(hint("A reading whose number is the page, such as a Telegram /page 2."));
  if (count > 1) {
    const pick = document.createElement("select");
    for (let i = 0; i <= count; i++) {
      const o = document.createElement("option");
      o.value = String(i);
      o.textContent = i ? `page ${i}` : "in turn";
      pick.appendChild(o);
    }
    pick.value = String(state.page || 0);
    pick.addEventListener("change", () => { state.page = Number(pick.value); onChange(); });
    out.push(field("show in the editor", pick));
  }
}

function timeBox(obj, path, put) {
  const i = document.createElement("input");
  i.type = "time";
  i.value = get(obj, path) ?? "";
  i.addEventListener("change", () => put(path, i.value || undefined));
  return i;
}

function brightnessForm(P, out) {
  out.push(groupTitle("brightness"));
  if (!P.brightness) {
    out.push(hint("The screen stays at one brightness. A schedule dims it at night, "
      + "and when nobody has touched this computer for a while."));
    const b = document.createElement("button");
    b.textContent = "+ add a brightness schedule";
    b.addEventListener("click", () => commitPanel("brightness",
      { day: 50, night: 10, night_from: "22:00", night_to: "07:00" }));
    out.push(b);
    return;
  }
  out.push(field("day / night %",
    num(P, "brightness.day", { min: 0, max: 100, commit: commitPanel }),
    num(P, "brightness.night", { min: 0, max: 100, commit: commitPanel })));
  out.push(field("night from / to",
    timeBox(P, "brightness.night_from", commitPanel),
    timeBox(P, "brightness.night_to", commitPanel)));
  out.push(field("idle min / %",
    num(P, "brightness.idle_minutes", { min: 0, placeholder: "never", commit: commitPanel }),
    num(P, "brightness.idle", { min: 0, max: 100, placeholder: "5", commit: commitPanel })));
  out.push(hint("Applied by the built app. Idle is read from Windows: no keyboard or mouse."));
  const rm = document.createElement("button");
  rm.className = "danger"; rm.textContent = "remove schedule";
  rm.addEventListener("click", () => commitPanel("brightness", undefined));
  out.push(rm);
}

const TIMER_STARTS = {
  zone: () => ({ kind: "zone", zone: "Europe/London" }),
  countdown: () => {
    const d = new Date(Date.now() + 7 * 86400000);
    const pad = (n) => String(n).padStart(2, "0");
    return { kind: "countdown",
             until: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T09:00` };
  },
  cycle: () => ({ kind: "cycle", work: 25, rest: 5, start: "09:00" }),
};
const TIMER_NAMES = { zone: "clock", countdown: "countdown", cycle: "focus" };

function timersForm(P, out) {
  out.push(groupTitle("timers"));
  out.push(hint("Readings this panel makes from the clock: the time somewhere else, a "
    + "countdown, or focus and break turns. Bind a layer to timer.<id>.<reading>."));
  const list = P.timers || [];
  list.forEach((t, i) => {
    const box = document.createElement("div");
    box.className = "rule-box";
    const head = document.createElement("strong");
    head.textContent = `timer.${t.id}`;
    box.appendChild(head);
    box.appendChild(field("name", text(P, `timers.${i}.id`, "london", { commit: commitPanel })));
    if (t.kind === "zone") {
      box.appendChild(field("time zone",
        text(P, `timers.${i}.zone`, "Europe/London", { commit: commitPanel })));
      box.appendChild(hint("Continent/City, as in America/New_York or Asia/Manila."));
    } else if (t.kind === "countdown") {
      const i2 = document.createElement("input");
      i2.type = "datetime-local";
      i2.value = (t.until || "").replace(" ", "T").slice(0, 16);
      i2.addEventListener("change", () => commitPanel(`timers.${i}.until`, i2.value));
      box.appendChild(field("until", i2));
    } else {
      box.appendChild(field("focus / break",
        num(P, `timers.${i}.work`, { min: 1, commit: commitPanel }),
        num(P, `timers.${i}.rest`, { min: 0, commit: commitPanel })));
      box.appendChild(field("first focus at", timeBox(P, `timers.${i}.start`, commitPanel)));
    }
    const rm = document.createElement("button");
    rm.className = "danger"; rm.textContent = "remove timer";
    rm.addEventListener("click", () => {
      const next = list.filter((_, j) => j !== i);
      commitPanel("timers", next.length ? next : undefined);
    });
    box.appendChild(rm);
    out.push(box);
  });
  const row = document.createElement("div");
  row.className = "look-row";
  for (const [kind, label] of Object.entries(TIMER_NAMES)) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "look-chip";
    b.textContent = `+ ${label}`;
    b.addEventListener("click", () => {
      const taken = new Set(list.map((t) => t.id));
      let n = 1;
      while (taken.has(`${label}${n}`)) n++;
      commitPanel("timers", [...list, { id: `${label}${n}`, ...TIMER_STARTS[kind]() }]);
    });
    row.appendChild(b);
  }
  out.push(row);
}

/** Turn the flat list a form produces into collapsible sections.
 *
 *  The forms already mark their groups, so splitting on those markers keeps one
 *  description of each layer type rather than making twenty call sites each
 *  build a section of their own. Anything before the first marker goes into a
 *  section of its own so it cannot be lost.
 */
function sectionise(out) {
  const groups = [];
  let current = null;
  for (const el of out) {
    if (el.classList?.contains("group-title")) {
      current = { name: el.textContent, items: [] };
      groups.push(current);
      continue;
    }
    if (!current) { current = { name: "layer", items: [] }; groups.push(current); }
    current.items.push(el);
  }
  return groups.filter((g) => g.items.length);
}

function paint(groups) {
  const built = groups.map((g) => buildSection(g.name, (body) => {
    g.items.forEach((el) => body.appendChild(el));
  }, { onReorder: () => {} }));
  applyOrder(built).forEach((el) => host.appendChild(el));
}

export function render() {
  const L = selectedLayer();
  host.innerHTML = "";

  // More than one layer selected: the per-layer form would claim to describe
  // all of them while editing only one, so say what is selected instead and
  // leave the work to the right-click menu, which does act on all of them.
  if (state.selection.length > 1) {
    title.textContent = `${state.selection.length} layers`;
    const d = document.createElement("div");
    d.className = "empty";
    d.innerHTML = `<p>${state.selection.length} layers selected.</p>`
      + "<p>Drag to move them together, or right-click the stage to line them "
      + "up and space them out.</p>"
      + "<p>Click one on its own to edit its properties.</p>";
    host.appendChild(d);
    return;
  }

  if (!L) {
    title.textContent = "Panel";
    if (!state.panel) {
      host.innerHTML = '<div class="empty">Open or create a panel.</div>';
      return;
    }
    const out = [];
    panelForm(state.panel, out);
    paint(sectionise(out));
    return;
  }
  title.textContent = `${L.id} \u00b7 ${L.type}`;
  const out = [];
  common(L, out);
  FORMS[L.type]?.(L, out);
  whenFields(L, out);
  paint(sectionise(out));
}

/** Where a layer's reading is edited, by layer type. */
const BINDING_SECTION = {
  text: "content", qr: "content", image: "picture",
  bar: "data", radial: "data", linegraph: "data",
};

/** Open the section holding the selected layer's reading and bring it into view.
 *
 *  Asked for when a red layer is clicked on the canvas: the red says the
 *  reading will be 0 on the glass, and hunting down a section that may be
 *  closed, below the fold, is the slow part of fixing it. A closed section is
 *  opened the way a click would, so it is remembered as open.
 */
export function revealBinding() {
  const L = selectedLayer();
  const name = L && BINDING_SECTION[L.type];
  if (!name) return;
  const sect = [...host.querySelectorAll(".sect")].find((s) => s.dataset.name === name);
  if (!sect) return;
  if (sect.classList.contains("shut")) sect.querySelector(".sect-head").click();
  sect.scrollIntoView({ block: "start", behavior: "smooth" });
  const button = sect.querySelector(".picker-button");
  if (button) {
    button.classList.remove("flash");
    void button.offsetWidth;          // restart the animation on a second click
    button.classList.add("flash");
    button.focus({ preventScroll: true });
  }
}

document.addEventListener("turingsmart:reveal-binding", () => {
  // After the selection has redrawn this panel for the layer just clicked.
  requestAnimationFrame(revealBinding);
});

makeReorderable(host);
