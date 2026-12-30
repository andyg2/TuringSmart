/** Property editor for the selected layer.
 *
 *  Fields are declared per layer type rather than generated from the schema:
 *  the panel format has enough special cases (fills that are either a colour or
 *  a gradient, bindings, anchors) that a generic form would be worse to use.
 *  The backend still validates everything, so a bad value surfaces as an error
 *  on the stage rather than silently corrupting a panel. */
import { state, mutate, selectedLayer } from "./store.js";

const host = document.getElementById("props");
const title = document.getElementById("props-title");

let SENSORS = [];
let FONTS = [];
let onChange = () => {};

export function init({ sensors, fonts, change }) {
  SENSORS = sensors; FONTS = fonts; onChange = change;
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
  mutate((p) => set(p.layers.find((l) => l.id === id), path, value));
  onChange();
}

// ------------------------------------------------------------ control atoms
function field(labelText, ...controls) {
  const d = document.createElement("div");
  d.className = "field";
  if (labelText) {
    const l = document.createElement("label");
    l.textContent = labelText;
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

function num(obj, path, { step = 1, min, max, placeholder } = {}) {
  const i = document.createElement("input");
  i.type = "number"; i.step = step;
  if (min !== undefined) i.min = min;
  if (max !== undefined) i.max = max;
  if (placeholder) i.placeholder = placeholder;
  const v = get(obj, path);
  i.value = v ?? "";
  i.addEventListener("change", () =>
    commit(path, i.value === "" ? undefined : Number(i.value)));
  return i;
}

function text(obj, path, placeholder = "") {
  const i = document.createElement("input");
  i.type = "text"; i.placeholder = placeholder;
  i.value = get(obj, path) ?? "";
  i.addEventListener("change", () => commit(path, i.value === "" ? undefined : i.value));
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

function bool(obj, path, labelText) {
  const w = document.createElement("label");
  w.className = "checkbox";
  const i = document.createElement("input");
  i.type = "checkbox";
  i.checked = get(obj, path) !== false;
  i.addEventListener("change", () => commit(path, i.checked));
  w.appendChild(i);
  w.appendChild(document.createTextNode(labelText));
  return w;
}

/** Hex colour with alpha. A plain text box plus a live swatch beats a native
 *  colour picker here, because the format supports #rrggbbaa and pickers do not. */
function colour(obj, path, { optional = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "swatch-row";
  const sw = document.createElement("div");
  sw.className = "swatch";
  const inner = document.createElement("i");
  sw.appendChild(inner);
  const i = document.createElement("input");
  i.type = "text"; i.placeholder = optional ? "(none)" : "#rrggbbaa";
  i.value = get(obj, path) ?? "";
  const paint = () => { inner.style.background = i.value || "transparent"; };
  paint();
  i.addEventListener("input", paint);
  i.addEventListener("change", () => commit(path, i.value === "" ? undefined : i.value));
  wrap.append(sw, i);
  return wrap;
}

/** A fill is either a colour string or a gradient object. */
function fillEditor(obj, path, { optional = false } = {}) {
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
    if (k === "none") commit(path, undefined);
    else if (k === "solid") commit(path, typeof cur === "string" ? cur : "#ff8c00");
    else {
      const stops = (cur && cur.stops) || [{ at: 0, color: "#ff5a00" }, { at: 1, color: "#ffc828" }];
      commit(path, { type: k, stops, ...(k === "linear" ? { angle: cur?.angle ?? 0 } : {}) });
    }
  });
  wrap.appendChild(kindSel);

  if (kind === "solid") {
    const c = colour(obj, path);
    c.style.marginTop = "6px";
    wrap.appendChild(c);
  } else if (kind !== "none") {
    const stops = cur.stops || [];
    const box = document.createElement("div");
    box.style.marginTop = "6px";
    stops.forEach((st, idx) => {
      const row = document.createElement("div");
      row.className = "stop";
      row.appendChild(num(obj, `${path}.stops.${idx}.at`, { step: 0.05, min: 0, max: 1 }));
      row.appendChild(colour(obj, `${path}.stops.${idx}.color`));
      if (stops.length > 2) {
        const del = document.createElement("button");
        del.textContent = "\u2715";
        del.title = "remove stop";
        del.addEventListener("click", () => {
          const next = stops.filter((_, k) => k !== idx);
          commit(`${path}.stops`, next);
        });
        row.appendChild(del);
      }
      box.appendChild(row);
    });
    const add = document.createElement("button");
    add.textContent = "+ stop";
    add.addEventListener("click", () =>
      commit(`${path}.stops`, [...stops, { at: 1, color: "#ffffff" }]));
    box.appendChild(add);
    if (kind === "linear") box.appendChild(field("angle", num(obj, `${path}.angle`, { step: 5 })));
    wrap.appendChild(box);
  }
  return wrap;
}

function bindPicker(obj, path) {
  const s = document.createElement("select");
  const blank = document.createElement("option");
  blank.value = ""; blank.textContent = "(static)";
  s.appendChild(blank);
  for (const p of SENSORS) {
    const o = document.createElement("option");
    o.value = p.path;
    o.textContent = p.has_history ? `${p.path}  ~` : p.path;
    s.appendChild(o);
  }
  s.value = get(obj, path) ?? "";
  s.addEventListener("change", () => commit(path, s.value === "" ? undefined : s.value));
  return s;
}

function fontPicker(obj, path) {
  const s = document.createElement("select");
  for (const fam of FONTS) {
    const g = document.createElement("optgroup");
    g.label = fam.family;
    for (const p of fam.paths) {
      const o = document.createElement("option");
      o.value = p;
      o.textContent = p.split("/")[1].replace(/\.(ttf|otf)$/i, "");
      g.appendChild(o);
    }
    s.appendChild(g);
  }
  s.value = get(obj, path) ?? "";
  s.addEventListener("change", () => commit(path, s.value));
  return s;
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
  out.push(field("opacity", num(L, "opacity", { step: 0.05, min: 0, max: 1 })));
  out.push(groupTitle("placement"));
  if (L.type === "radial") {
    out.push(field("centre x / y", num(L, "at.x"), num(L, "at.y")));
  } else {
    out.push(field("x / y", num(L, "at.x"), num(L, "at.y")));
    out.push(field("anchor", select(L, "at.anchor", ANCHORS)));
  }
  if (L.size && typeof L.size === "object") {
    out.push(field("width / height",
      num(L, "size.w", { min: 1 }), num(L, "size.h", { min: 1 })));
  }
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
    out.push(groupTitle("image"));
    out.push(field("source", text(L, "source", "file in examples/")));
    out.push(field("fit", select(L, "fit", ["cover", "contain", "stretch", "none"])));
    out.push(field("corner radius", num(L, "radius", { min: 0 })));
  },
  text(L, out) {
    out.push(groupTitle("content"));
    out.push(field("binding", bindPicker(L, "bind")));
    if (L.bind) out.push(field("format", text(L, "format", "{value:.0f}{unit}")));
    else out.push(field("text", text(L, "text")));
    out.push(groupTitle("style"));
    out.push(field("font", fontPicker(L, "font")));
    out.push(field("size", num(L, "size", { min: 1 })));
    out.push(field("fill", fillEditor(L, "fill")));
    out.push(field("shadow", shadowEditor(L, "shadow")));
  },
  bar(L, out) {
    boundFields(L, out);
    out.push(groupTitle("style"));
    out.push(field("direction", select(L, "direction", ["right", "left", "up", "down"])));
    out.push(field("corner radius", num(L, "radius", { min: 0, step: 0.5 })));
    out.push(field("track", fillEditor(L, "track", { optional: true })));
    out.push(field("fill", fillEditor(L, "fill")));
    out.push(field("shadow", shadowEditor(L, "shadow")));
  },
  radial(L, out) {
    boundFields(L, out);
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
      out.push(field("format", text(L, "text.format")));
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
  linegraph(L, out) {
    boundFields(L, out);
    out.push(groupTitle("plot"));
    out.push(field("history points", num(L, "history", { min: 2 })));
    out.push(field("", bool(L, "autoscale", "autoscale to data")));
    out.push(groupTitle("style"));
    out.push(field("line", strokeEditor(L, "stroke")));
    out.push(field("fill under", fillEditor(L, "under", { optional: true })));
    out.push(field("baseline", colour(L, "baseline", { optional: true })));
  },
};

export function render() {
  const L = selectedLayer();
  host.innerHTML = "";
  if (!L) {
    title.textContent = "Properties";
    host.innerHTML = '<div class="empty">Select a layer to edit it.</div>';
    return;
  }
  title.textContent = `${L.id} \u00b7 ${L.type}`;
  const out = [];
  common(L, out);
  FORMS[L.type]?.(L, out);
  out.forEach((el) => host.appendChild(el));
}
