/** Wiring: load reference data, bind the toolbar, keep the three panes in step. */
import { api } from "./api.js";
import { state, subscribe, setPanel, mutate, undo, redo, select,
         selectMany } from "./store.js";
import * as canvas from "./canvas.js";
import * as layers from "./layers.js";
import * as props from "./props.js";
import { initLibrary } from "./library.js";
import { initGallery, pickExample } from "./gallery.js";
import { refreshCost } from "./cost.js";
import { unavailableBindings } from "./controls.js";
import { initSettings } from "./settings.js";
import { initContextMenu } from "./contextmenu.js";
import { remember, recall } from "./prefs.js";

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
    offers: sensors.offers || [],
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
    remember("panel", { name: chosen.name, kind: "example" });
    setPanel(chosen.panel, chosen.name);
    // The name box is written imperatively, not driven by state, so it has to
    // be set here too or the next Save would overwrite whatever was open.
    $("panel-name").value = chosen.name;
    toast(`started from ${chosen.name}`, "ok");
  });

  buildAddMenu();
  initContextMenu(toast);
  // The zoom is restored inside the canvas module at load, but nothing has
  // told the header yet: without this the readout claims 100% over a stage
  // that is plainly not at 100%.
  $("zoom-read").textContent = `${Math.round(canvas.getZoom() * 100)}%`;
  await refreshPanelList();

  await reopenLast();

  checkDevice();
  setInterval(checkDevice, 4000);
}

/** Reopen whatever was open last time, falling back to the demo.
 *
 *  Only the name is remembered, never the panel itself: the file on the server
 *  is the panel, and keeping a copy in the browser would mean deciding which
 *  of the two is right every time someone edits one elsewhere. So this reloads
 *  by name and quietly falls back when that name has since been renamed or
 *  deleted, which must not be an error on startup.
 */
async function reopenLast() {
  const last = recall("panel");
  if (last?.name && last?.kind) {
    try {
      const r = last.kind === "panel"
        ? await api.loadPanel(last.name)
        : await api.example(`${last.name}.panel.yaml`);
      setPanel(r.panel, last.name);
      $("panel-name").value = last.name;
      return;
    } catch {
      // Renamed, deleted, or saved by a build that spelled it differently.
      // Starting on the demo is a better greeting than an error.
    }
  }
  const ex = await api.example("demo.panel.yaml");
  setPanel(ex.panel, "demo");
  $("panel-name").value = "demo";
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


async function openPanel(kind, name) {
  try {
    const r = kind === "panel" ? await api.loadPanel(name) : await api.example(name);
    const clean = kind === "panel" ? name : name.replace(".panel.yaml", "");
    // "opened" first, because setPanel notifies synchronously and the warning
    // about readings this machine cannot supply is raised from there. It is
    // the more important of the two, so it must be the one left on screen.
    toast(`opened ${clean}`, "ok");
    $("panel-name").value = clean;
    remember("panel", { name: clean, kind });
    setPanel(r.panel, clean);
  } catch (e) { toast(e.message, "err"); }
}

/** The panels list: [x] name [Load] per saved panel, name [Load] per example.
 *
 *  Load needs no confirmation and leaves the list open, so panels can be
 *  flicked through. Delete asks first. Examples ship with the program, so
 *  they have no delete.
 */
async function refreshPanelList() {
  const [saved, examples] = await Promise.all([api.panels(), api.examples()]);
  const menu = $("panel-menu");
  menu.innerHTML = "";
  const heading = (text) => {
    const h = document.createElement("div");
    h.className = "panel-menu-head";
    h.textContent = text;
    menu.appendChild(h);
  };
  const row = (label, kind, value, title) => {
    const r = document.createElement("div");
    r.className = "panel-row";
    if (title) r.title = title;
    const x = document.createElement("button");
    x.type = "button";
    x.className = "panel-del";
    if (kind === "panel") {
      x.textContent = "\u00d7";
      x.title = `Delete ${label}`;
      x.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm(`Delete the panel "${label}"? This cannot be undone.`)) return;
        try {
          await api.deletePanel(value);
          toast(`deleted ${label}`, "ok");
          if (state.name === label) state.dirty = true;   // still open, now unsaved
          await refreshPanelList();
        } catch (err) { toast(err.message, "err"); }
      });
    } else {
      x.disabled = true;
      x.classList.add("blank");
    }
    const name = document.createElement("span");
    name.className = "panel-row-name";
    name.textContent = label;
    const load = document.createElement("button");
    load.type = "button";
    load.className = "panel-load";
    load.textContent = "Load";
    load.addEventListener("click", (e) => { e.stopPropagation(); openPanel(kind, value); });
    r.append(x, name, load);
    menu.appendChild(r);
  };
  heading("My panels");
  if (!saved.panels.length) {
    const d = document.createElement("div");
    d.className = "panel-menu-empty";
    d.textContent = "None saved yet.";
    menu.appendChild(d);
  }
  saved.panels.forEach((n) => row(n, "panel", n));
  heading("Examples");
  examples.examples.forEach((ex) => row(
    ex.name || ex.file.replace(".panel.yaml", ""), "example", ex.file,
    (ex.description || "").replace(/\s+/g, " ").trim()));
}

$("panels-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  $("panel-menu").classList.toggle("hidden");
});
// Closed on pointerdown, in the capture phase, because the canvas stops its
// clicks from bubbling and a click on the panel left the list open.
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest("#panel-menu, #panels-btn")) $("panel-menu").classList.add("hidden");
}, true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("panel-menu").classList.add("hidden");
});

// What each layer type is for, in the words someone would use before they
// know our names for things. "linegraph" tells you nothing on its own.
const LAYER_KINDS = [
  ["text", "Text", "A reading, a label or the clock"],
  ["rect", "Panel", "A box or a hairline, to group things"],
  ["bar", "Bar", "A reading as a filling bar"],
  ["radial", "Dial", "A reading as an arc, with a number in the middle"],
  ["linegraph", "Graph", "A reading over time"],
  ["image", "Picture", "A photo, or a folder of them"],
  ["qr", "QR code", "A link or the Wi-Fi details, for a phone to scan"],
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
$("save").addEventListener("click", async () => {
  const name = $("panel-name").value.trim();
  if (!name) return toast("give the panel a name first", "err");
  try {
    const r = await api.savePanel(name, state.panel);
    state.name = name;
    state.dirty = false;
    remember("panel", { name, kind: "panel" });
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

// The zoom slider is gone: the wheel over the stage does it, which is what
// everyone reached for anyway. This is a readout, and a way back to 100%.
$("zoom-read").addEventListener("click", () => canvas.setZoom(1));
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

/** Status text for the build. Always as text: an error can quote a panel's
 *  own font or picture names, and a panel can come from someone else. The
 *  path of a finished exe is the one thing set apart, as code. */
function showExportStatus(text, kind = "", code = "") {
  const box = $("export-status");
  box.className = `export-status ${kind}`;
  box.textContent = "";
  const parts = text.split("{code}");
  box.append(parts[0]);
  if (parts.length > 1) {
    const c = document.createElement("code");
    c.textContent = code;
    box.append(c, parts.slice(1).join(""));
  }
}

$("export").addEventListener("click", () => {
  $("export-name").value = state.name || "Panel";
  $("export-status").className = "export-status hidden";
  $("export-go").disabled = false;
  dlg.showModal();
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
                          $("export-readable").checked);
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
      const creds = {
        locked: " Passwords and tokens are locked to your Windows account: on another "
              + "PC or account the app asks for them once.",
        readable: " Passwords and tokens are included readable: anyone with a copy can see them.",
      }[job.credentials] || "";
      showExportStatus(
        `Built in ${job.seconds}s.\n\n{code}\n\n` +
        `${mb} MB, with the panel and ${embedded} embedded. ` +
        `Copy it anywhere and run it.${creds}`, "ok", job.exe);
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
  if ((e.key === "Delete" || e.key === "Backspace") && state.selection.length) {
    e.preventDefault();
    const n = layers.deleteSelected();
    if (n > 1) toast(`deleted ${n} layers`, "ok");
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && state.panel) {
    e.preventDefault();
    selectMany(state.panel.layers.map((l) => l.id));
    return;
  }
  if (e.key === "Escape") { select(null); return; }
  const nudge = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (nudge && state.selection.length) {
    e.preventDefault();
    const step = e.shiftKey ? 10 : 1;
    const ids = [...state.selection];
    mutate((p) => {
      for (const id of ids) {
        const L = p.layers.find((x) => x.id === id);
        if (!L?.at) continue;
        L.at.x = Math.round((L.at.x + nudge[0] * step) * 10) / 10;
        L.at.y = Math.round((L.at.y + nudge[1] * step) * 10) / 10;
      }
    });
    canvas.requestRender(40);
  }
});

window.addEventListener("beforeunload", (e) => {
  if (state.dirty) { e.preventDefault(); e.returnValue = ""; }
});

// ------------------------------------------------------------- reactivity
subscribe((what) => {
  if (what === "zoom") {
    $("zoom-read").textContent = `${Math.round(canvas.getZoom() * 100)}%`;
    return;                       // nothing else depends on the zoom
  }
  layers.render();
  props.render();
  if (what === "selection") canvas.refreshOverlay();
  // A source was connected, changed or removed. The preview draws its
  // readings, and the red marks say which layers have none, so both are
  // stale until redrawn.
  if (what === "sensors") {
    canvas.refreshOverlay();
    canvas.requestRender();
  }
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
