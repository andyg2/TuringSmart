/** Wiring: load reference data, bind the toolbar, keep the three panes in step. */
import { api } from "./api.js";
import { state, subscribe, setPanel, mutate, undo, redo, selectedLayer, select } from "./store.js";
import * as canvas from "./canvas.js";
import * as layers from "./layers.js";
import * as props from "./props.js";
import { initLibrary } from "./library.js";
import { initGallery, pickExample } from "./gallery.js";
import { refreshCost } from "./cost.js";
import { unavailableBindings } from "./controls.js";
import { initSettings } from "./settings.js";

const $ = (id) => document.getElementById(id);

function toast(msg, kind = "", ms = 2600) {
  const t = $("toast");
  t.textContent = msg;
  t.className = `toast ${kind}`;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}

// ----------------------------------------------------------------- startup
async function boot() {
  const [sizes, sensors, fonts] = await Promise.all([
    api.sizes(), api.sensors(), api.fonts(),
  ]);

  const sizeSel = $("canvas-size");
  for (const s of sizes.sizes) {
    const o = document.createElement("option");
    o.value = s.size; o.textContent = `${s.size}  ${s.portrait[0]}x${s.portrait[1]}`;
    sizeSel.appendChild(o);
  }

  props.init({
    sensors: sensors.paths,
    fonts: fonts.families,
    change: () => { canvas.requestRender(); refreshCost(); },
  });

  initSettings(toast);
  initLibrary();
  initGallery();
  const keys = $("keys-dialog");
  $("keys").addEventListener("click", () => keys.showModal());
  $("keys-close").addEventListener("click", () => keys.close());
  $("gallery").addEventListener("click", async () => {
    const chosen = await pickExample();
    if (!chosen) return;
    setPanel(chosen.panel, chosen.name);
    // The name box is written imperatively, not driven by state, so it has to
    // be set here too or the next Save would overwrite whatever was open.
    $("panel-name").value = chosen.name;
    toast(`started from ${chosen.name}`, "ok");
  });

  buildAddMenu();
  await refreshPanelList();

  // Start from the demo so the editor is never a blank stare.
  const ex = await api.example("demo.panel.yaml");
  setPanel(ex.panel, "demo");
  $("panel-name").value = "demo";

  checkDevice();
  setInterval(checkDevice, 4000);
}

let deviceWas = null;
let fedWas = null;

async function checkDevice() {
  let d;
  try {
    d = await api.device();
  } catch {
    return;  // backend down; the stage is already showing an error
  }
  const dot = $("device-dot");
  dot.classList.toggle("on", !!d.connected);
  dot.classList.toggle("fed", !!d.fed_by);
  // An exported app sending its frames through here is worth showing: the
  // panel is live and someone else is driving it, so a push of your own is
  // about to be overwritten a second later. Without this the panel appears to
  // ignore you.
  dot.title = d.fed_by
    ? `${d.fed_by.name} is driving the panel through this editor `
      + `(${d.fed_by.frames} frames). Pushing will be overwritten by its next frame.`
    : d.connected ? `Display connected on ${d.port}`
                  : (d.detail || "No display found");
  $("push").disabled = !d.connected;
  $("export").disabled = false;  // exporting never needs the panel attached

  // Say something when it changes, so unplugging mid-design is not silent.
  if (deviceWas !== null && deviceWas !== d.connected) {
    toast(d.connected ? `Display reconnected on ${d.port}` : "Display disconnected",
          d.connected ? "ok" : "err");
  }
  deviceWas = d.connected;

  const fed = d.fed_by ? d.fed_by.name : null;
  if (fedWas !== fed) {
    if (fed) toast(`${fed} is driving the panel through this editor`, "ok");
    else if (fedWas) toast(`${fedWas} stopped driving the panel`);
    fedWas = fed;
  }
}

/** Say on load if the panel reads sensors this machine cannot supply.
 *
 * The preview invents a value for every reading, which is right for designing
 * against and wrong as the only thing you ever see: such a panel looks
 * finished in the editor and shows 0 on the glass. Clicking every layer to
 * find out is not a reasonable thing to ask.
 */
let warnedAbout = "";

function warnAboutMissingReadings(panel) {
  const hits = unavailableBindings(panel);
  const names = [...new Set(hits.map((h) => h.path))].sort();
  // Keyed by panel as well as by bindings: opening a different panel with the
  // same fault must say so again, while editing within one panel must not
  // repeat itself on every keystroke. Without the name, loading a panel after
  // one with the same missing reading said nothing at all.
  const key = `${state.name}|${names.join(",")}`;
  if (key === warnedAbout) return;
  warnedAbout = key;
  if (!hits.length) return;
  toast(
    `${names.join(", ")} cannot be read on this machine, so ` +
    `${hits.length === 1 ? "1 layer" : hits.length + " layers"} will show 0 on the panel`,
    "warn", 9000);
}


async function refreshPanelList() {
  const [saved, examples] = await Promise.all([api.panels(), api.examples()]);
  const sel = $("panel-list");
  sel.innerHTML = "";
  const add = (label, value, group) => {
    const o = document.createElement("option");
    o.value = value; o.textContent = label; o.dataset.group = group;
    sel.appendChild(o);
  };
  if (saved.panels.length) {
    const g = document.createElement("optgroup"); g.label = "My panels"; sel.appendChild(g);
    saved.panels.forEach((n) => { const o = document.createElement("option");
      o.value = `panel:${n}`; o.textContent = n; g.appendChild(o); });
  }
  const g2 = document.createElement("optgroup"); g2.label = "Examples"; sel.appendChild(g2);
  // The examples endpoint describes each panel now, rather than naming a file.
  examples.examples.forEach((ex) => {
    const o = document.createElement("option");
    o.value = `example:${ex.file}`;
    o.textContent = ex.name || ex.file.replace(".panel.yaml", "");
    o.title = (ex.description || "").replace(/\s+/g, " ").trim();
    g2.appendChild(o);
  });
}

// What each layer type is for, in the words someone would use before they
// know our names for things. "linegraph" tells you nothing on its own.
const LAYER_KINDS = [
  ["text", "Text", "A reading, a label or the clock"],
  ["rect", "Panel", "A box or a hairline, to group things"],
  ["bar", "Bar", "A reading as a filling bar"],
  ["radial", "Dial", "A reading as an arc, with a number in the middle"],
  ["linegraph", "Graph", "A reading over time"],
  ["image", "Picture", "A photo, or a folder of them"],
];

function buildAddMenu() {
  const menu = $("add-menu");
  for (const [kind, label, blurb] of LAYER_KINDS) {
    const b = document.createElement("button");
    b.className = "add-item";
    const t = document.createElement("strong");
    t.textContent = label;
    const d = document.createElement("span");
    d.textContent = blurb;
    b.append(t, d);
    b.title = `${label} (${kind})`;
    b.addEventListener("click", () => { layers.addLayer(kind); menu.classList.add("hidden"); });
    menu.appendChild(b);
  }
  $("add-layer").addEventListener("click", (e) => {
    e.stopPropagation();
    menu.classList.toggle("hidden");
  });
  document.addEventListener("click", () => menu.classList.add("hidden"));
}

// ----------------------------------------------------------------- toolbar
$("open").addEventListener("click", async () => {
  const v = $("panel-list").value;
  if (!v) return;
  const [kind, name] = [v.slice(0, v.indexOf(":")), v.slice(v.indexOf(":") + 1)];
  try {
    const r = kind === "panel" ? await api.loadPanel(name) : await api.example(name);
    const clean = kind === "panel" ? name : name.replace(".panel.yaml", "");
    // "opened" first, because setPanel notifies synchronously and the warning
    // about readings this machine cannot supply is raised from there. It is
    // the more important of the two, so it must be the one left on screen.
    toast(`opened ${clean}`, "ok");
    $("panel-name").value = clean;
    setPanel(r.panel, clean);
  } catch (e) { toast(e.message, "err"); }
});

$("save").addEventListener("click", async () => {
  const name = $("panel-name").value.trim();
  if (!name) return toast("give the panel a name first", "err");
  try {
    const r = await api.savePanel(name, state.panel);
    state.name = name;
    state.dirty = false;
    await refreshPanelList();
    toast(`saved ${name} (${r.bytes} bytes)`, "ok");
  } catch (e) { toast(e.message, "err"); }
});

$("canvas-size").addEventListener("change", (e) => {
  mutate((p) => { p.canvas.size = e.target.value; delete p.canvas.width; delete p.canvas.height; });
  canvas.requestRender(0);
});
$("canvas-orientation").addEventListener("change", (e) => {
  mutate((p) => { p.canvas.orientation = e.target.value; });
  canvas.requestRender(0);
});

$("zoom").addEventListener("input", (e) => canvas.setZoom(Number(e.target.value) / 100));
$("phase").addEventListener("input", (e) => {
  state.phase = Number(e.target.value);
  canvas.requestRender(30);
});

let playing = null;
$("animate").addEventListener("click", () => {
  if (playing) {
    clearInterval(playing); playing = null;
    $("animate").textContent = "Play";
    return;
  }
  $("animate").textContent = "Stop";
  playing = setInterval(() => {
    state.phase = (state.phase + 0.5) % 60;
    $("phase").value = state.phase;
    canvas.requestRender(0);
  }, 400);
});

$("push").addEventListener("click", async () => {
  const btn = $("push");
  btn.disabled = true; btn.textContent = "Pushing...";
  try {
    const r = await api.push(state.panel, state.phase, 60);
    toast(r.full
      ? `Full frame sent in ${(r.ms / 1000).toFixed(1)}s. Pushes from here only send what changes.`
      : `Updated ${r.rects} areas, ${(r.bytes / 1024).toFixed(1)} KB in ${Math.round(r.ms)} ms`,
      "ok");
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "Push to screen"; }
});

// ------------------------------------------------------------------ export
const dlg = $("export-dialog");
let pollTimer = null;

function showExportStatus(text, kind = "") {
  const box = $("export-status");
  box.className = `export-status ${kind}`;
  box.innerHTML = text;
}

/** Say whether an elevated build is needed, rather than explaining elevation.
 *
 * The connector has just been probed from this unelevated process, so the
 * answer is known: it either read fine, was refused, or is not there, and only
 * the middle case can be fixed by elevating. Asking the reader to work that out
 * from a paragraph about integrity levels was work the program can do.
 */
async function showElevationVerdict() {
  const note = $("export-admin-note");
  const box = $("export-admin");
  note.className = "hint";
  note.textContent = "Checking whether this is needed...";
  try {
    const v = await api.elevation();
    note.className = v.verdict === "maybe" ? "hint warn" : "hint";
    note.textContent = `${v.headline} ${v.detail}`;
    // Not disabled: it stays available for a case neither of us predicted.
    // Unticked and plainly labelled is enough.
    box.title = v.headline;
  } catch {
    note.className = "hint";
    note.textContent = "Adds a prompt on every launch. Only needed when a monitor "
      + "publishes readings an ordinary program may not read.";
  }
}


$("export").addEventListener("click", () => {
  $("export-name").value = state.name || "Panel";
  $("export-status").className = "export-status hidden";
  $("export-go").disabled = false;
  $("export-admin").checked = false;
  dlg.showModal();
  showElevationVerdict();
});

$("export-cancel").addEventListener("click", () => {
  clearInterval(pollTimer);
  dlg.close();
});

$("export-go").addEventListener("click", async () => {
  const name = $("export-name").value.trim() || "Panel";
  $("export-go").disabled = true;
  showExportStatus("Building. This takes about half a minute...");
  try {
    await api.startExport(state.panel, name, $("export-console").checked,
                          $("export-admin").checked);
  } catch (e) {
    $("export-go").disabled = false;
    return showExportStatus(e.message, "err");
  }
  clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    let job;
    try { job = await api.exportStatus(); } catch { return; }
    if (job.state === "running") {
      showExportStatus(`Building. This takes about half a minute...\n${job.elapsed}s elapsed`);
      return;
    }
    clearInterval(pollTimer);
    $("export-go").disabled = false;
    if (job.state === "done") {
      const mb = (job.size / 1e6).toFixed(1);
      const embedded = [
        `${job.fonts.length} font${job.fonts.length === 1 ? "" : "s"}`,
        job.images.length ? `${job.images.length} image${job.images.length === 1 ? "" : "s"}` : null,
      ].filter(Boolean).join(" and ");
      showExportStatus(
        `Built in ${job.seconds}s.\n\n<code>${job.exe}</code>\n\n` +
        `${mb} MB, with the panel and ${embedded} embedded. ` +
        `Copy it anywhere and run it.`, "ok");
      toast("export finished", "ok");
    } else {
      showExportStatus(job.error || "the build failed", "err");
    }
  }, 1200);
});

$("redraw").addEventListener("click", async () => {
  const btn = $("redraw");
  btn.disabled = true; btn.textContent = "Redrawing...";
  try {
    const r = await api.push(state.panel, state.phase, 60, true);
    toast(`Full redraw: every pixel repainted in ${(r.ms / 1000).toFixed(1)}s`, "ok");
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "Full redraw"; }
});

$("layer-up").addEventListener("click", () => layers.moveLayer(1));
$("layer-down").addEventListener("click", () => layers.moveLayer(-1));
$("layer-dup").addEventListener("click", () => layers.duplicateLayer());
$("layer-del").addEventListener("click", () => layers.deleteLayer());

// ---------------------------------------------------------------- keyboard
document.addEventListener("keydown", (e) => {
  const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
    e.preventDefault();
    (e.shiftKey ? redo() : undo()) && canvas.requestRender(0);
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault(); $("save").click(); return;
  }
  if (typing) return;
  if (e.key === "?" || (e.key === "/" && e.shiftKey)) {
    e.preventDefault();
    const d = $("keys-dialog");
    if (d.open) d.close(); else d.showModal();
    return;
  }
  if ((e.key === "Delete" || e.key === "Backspace") && state.selected) {
    e.preventDefault(); layers.deleteLayer(); return;
  }
  if (e.key === "Escape") { select(null); return; }
  const nudge = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (nudge && selectedLayer()) {
    e.preventDefault();
    const step = e.shiftKey ? 10 : 1;
    const id = state.selected;
    mutate((p) => {
      const L = p.layers.find((x) => x.id === id);
      L.at.x = Math.round((L.at.x + nudge[0] * step) * 10) / 10;
      L.at.y = Math.round((L.at.y + nudge[1] * step) * 10) / 10;
    });
    canvas.requestRender(40);
  }
});

window.addEventListener("beforeunload", (e) => {
  if (state.dirty) { e.preventDefault(); e.returnValue = ""; }
});

// ------------------------------------------------------------- reactivity
subscribe((what) => {
  layers.render();
  props.render();
  if (what === "selection") canvas.refreshOverlay();
  if (what === "panel" || what === "all") {
    if (state.panel) {
      $("canvas-size").value = state.panel.canvas.size ?? "";
      $("canvas-orientation").value = state.panel.canvas.orientation ?? "portrait";
      warnAboutMissingReadings(state.panel);
    }
    canvas.requestRender();
    refreshCost();
  }
});

boot().catch((e) => toast(`startup failed: ${e.message}`, "err"));
