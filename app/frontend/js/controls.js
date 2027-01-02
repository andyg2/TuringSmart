/** Higher-level property controls, built on the colour picker and the combo.
 *
 *  These exist because the first editor used the plainest possible control for
 *  every field, and plain controls turned out to be the slow part of designing
 *  a panel: a text box for a colour you cannot see, a list of sixty sensor
 *  paths, fonts named rather than shown, an angle typed in degrees. Each
 *  control here replaces typing with looking. */
import { api } from "./api.js";
import { openPicker, parseHex, toHex, isLight } from "./colour.js";
import { openCombo } from "./combo.js";
import { emit, state } from "./store.js";

let SENSORS = [];
let OFFERS = [];
let FONTS = [];
let COMMIT = () => {};
let PREVIEW = () => {};

/** Take the readings again after a source is connected or removed.
 *
 *  Without this the picker keeps the list it was built with at startup, so
 *  connecting a source appears to do nothing until the page is reloaded, and
 *  removing one leaves its readings on offer after they have stopped working.
 */
export function updateSensors(sensors, offers) {
  SENSORS = sensors || [];
  OFFERS = offers || [];
  // Redraw what was drawn from the old list. A binding field paints itself
  // once, so removing the source behind it left it showing a working reading
  // with no Connect button until some unrelated change redrew the panel.
  emit("sensors");
}

export function initControls({ sensors, offers, fonts, commit, preview }) {
  SENSORS = sensors || [];
  OFFERS = offers || [];
  FONTS = fonts || [];
  COMMIT = commit;
  PREVIEW = preview || (() => {});
  injectFontFaces();
}

// -------------------------------------------------------------- font faces
// Previews must be drawn in the real typeface, so the browser needs the same
// files the renderer uses. One stylesheet, built once, reused by every picker.
let fontsInjected = false;
export function fontFaceName(path) {
  return `tsf-${path.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}`;
}

function injectFontFaces() {
  if (fontsInjected || !FONTS.length) return;
  fontsInjected = true;
  const css = [];
  for (const fam of FONTS) {
    for (const p of fam.paths) {
      const [family, face] = p.split("/");
      css.push(`@font-face{font-family:"${fontFaceName(p)}";` +
               `src:url("/api/fonts/file/${encodeURIComponent(family)}/${encodeURIComponent(face)}");` +
               `font-display:swap;}`);
    }
  }
  const style = document.createElement("style");
  style.id = "ts-font-faces";
  style.textContent = css.join("\n");
  document.head.appendChild(style);
}

// ------------------------------------------------------------- help bubbles
/** Plain-language notes. Keyed by the field label, so a field gets help by
 *  being named, and an unexplained field simply has no icon. */
export const HELP = {
  id: "A name for this layer. It only identifies the layer in this editor; it is never drawn.",
  opacity: "How solid the whole layer is, 0 to 1. Separate from any colour's own alpha, and applied to the finished layer.",
  anchor: "Which part of the layer sits at the x,y point. Centre is usually what you want for text and gauges.",
  binding: "The reading this layer follows. Values shown are from the simulator, so you can design without the real machine being busy.",
  format: "How the number is written. {value:.1f} is one decimal place, {unit} adds the unit, {text} is the preformatted reading.",
  "min / max": "The range the reading is mapped across. Leave empty to use the sensor's own range.",
  fit: "cover fills the box and crops the overflow. contain fits the whole picture and leaves gaps. stretch distorts it. none draws it at its own size.",
  "keep this part": "When cropping, the part of the picture to keep. Drag the dot onto the faces.",
  "seconds each": "How long each picture is shown when the source is a folder. 0 holds the first picture.",
  blur: "Softens the picture. Useful behind text: a blurred photo stays recognisable but stops competing with the numbers.",
  brightness: "Multiplies the whole picture's brightness. Below 1 darkens it.",
  contrast: "Pushes tones apart from the midpoint. Below 1 flattens the picture toward grey.",
  saturation: "How strong the colours are. 0 is black and white.",
  vignette: "Darkens the corners, pulling the eye to the middle.",
  tint: "A colour laid over the picture. Use a low opacity; it is what makes a photo sit behind text instead of fighting it.",
  "history points": "How many past readings the graph holds. More points means a longer, flatter history in the same width.",
  "start / sweep (deg)": "Where the arc begins and how far it travels. 0 is to the right, and it runs clockwise.",
  "segments / gap": "Breaks the arc into ticks. 0 segments draws one continuous arc.",
  track: "The unfilled part of the gauge, behind the value.",
  "fill under": "Shades the area beneath the line. A gradient fading to transparent reads well on a small screen.",
  baseline: "A line at the bottom of the plot area.",
  letterbox: "Fills the gaps left when a picture is fitted whole rather than cropped.",
  source: "A single picture, or a folder to cycle through. Pictures added here live in the project's library folder.",
  dither: "Smooths colour banding when the panel's 16-bit colour cannot hold a gradient. Helps gradients and glows; does nothing for photographs.",
};

export function helpIcon(text) {
  if (!text) return null;
  const b = document.createElement("button");
  b.type = "button";
  b.className = "help-dot";
  b.textContent = "?";
  b.setAttribute("aria-label", text);
  b.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const was = document.querySelector(".help-bubble");
    was?.remove();
    if (was && was.dataset.for === text) return;
    const bub = document.createElement("div");
    bub.className = "help-bubble";
    bub.dataset.for = text;
    bub.textContent = text;
    document.body.appendChild(bub);
    const r = b.getBoundingClientRect();
    bub.style.top = `${r.bottom + 6}px`;
    bub.style.left = `${Math.max(8, Math.min(window.innerWidth - bub.offsetWidth - 8, r.left - 180))}px`;
    const shut = () => {
      bub.remove();
      document.removeEventListener("pointerdown", away, true);
      document.removeEventListener("keydown", key, true);
    };
    const away = (e) => {
      if (bub.contains(e.target) || b.contains(e.target)) return;
      shut();
    };
    const key = (e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();      // not the app's "deselect layer"
      shut();
    };
    setTimeout(() => {
      document.addEventListener("pointerdown", away, true);
      document.addEventListener("keydown", key, true);
    }, 0);
  });
  return b;
}

// ---------------------------------------------------------------- colour
/** A swatch that opens the picker. The swatch shows the real colour over a
 *  chequerboard, so alpha is visible rather than implied. */
export function colourField(value, { optional = false, onCommit, onLive } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "colour-field";

  const sw = document.createElement("button");
  sw.type = "button";
  sw.className = "colour-swatch";
  const cap = document.createElement("span");
  sw.appendChild(cap);

  let shown = value;
  const paint = (v) => {
    shown = v;
    const rgba = parseHex(v);
    sw.style.setProperty("--c", v || "transparent");
    sw.classList.toggle("empty", !v);
    cap.textContent = v ? toHex(rgba) : "none";
    cap.className = rgba && isLight(rgba) && rgba[3] > 120 ? "on-light" : "";
  };
  paint(value);

  sw.addEventListener("click", () =>
    openPicker(sw, shown, {
      optional,
      onChange: (hx) => { paint(hx); onLive?.(hx); },
      onCommit: (hx) => { paint(hx); onCommit?.(hx); },
    }));

  wrap.appendChild(sw);
  return wrap;
}

/** Open the settings page at a particular connector.
 *
 *  Dispatched rather than called: the picker is built before the settings
 *  module exists, and a direct import between them is a cycle.
 */
/** Which kind of source would supply a path nothing supplies now.
 *
 *  /weather2/temperature_2m was waiting on a weather source, and saying so is
 *  the difference between a dead end and one press. A dotted name like
 *  cpu.temperature names no source, so there is nothing to guess and the
 *  button opens the page without choosing for anybody.
 */
function kindBehind(path) {
  if (!path || !path.startsWith("/")) return null;
  const prefix = path.slice(1).split("/")[0];
  const base = prefix.replace(/[0-9]+$/, "");
  const offer = OFFERS.find((o) => o.source === base);
  return offer ? { kind: offer.kind, prefix } : null;
}

function openConnectorSettings(kind, prefix) {
  // The prefix as well as the kind, so a dead /weather2/... binding opens the
  // second weather source rather than whichever weather source comes first.
  document.dispatchEvent(new CustomEvent("turingsmart:connect", {
    detail: { kind, prefix },
  }));
}

// ---------------------------------------------------------------- sensors
// Keyed on the real path roots the backend serves. Plain words, because the
// point of the group is to let you find a reading without knowing our names.
/** Which heading a reading belongs under.
 *
 * A reading from a source is named by that source and numbered, so
 * /weather2/temperature_2m groups under weather2, alongside the other seven
 * readings from the same town. Taking the whole path instead gave every
 * reading a heading of its own: sixteen readings, sixteen headings.
 */
function sensorGroup(path) {
  if (!path.startsWith("/")) return path.split(".")[0];
  return path.slice(1).split("/")[0];
}

/** The heading to print, and the word to search it by.
 *
 * weather2 shows as "Weather 2" and still answers to "forecast", which is
 * what someone types when they do not remember the path.
 */
function groupLabel(head) {
  const m = /^([a-z-]+?)([0-9]+)$/.exec(head);
  if (!m) return { label: SENSOR_GROUPS[head] || head, key: head };
  const base = m[1];
  return { label: `${SENSOR_GROUPS[base] || base} ${m[2]}`, key: base };
}

const SENSOR_GROUPS = {
  timer: "Timers",
  telegram: "Telegram", rss: "News feed", github: "GitHub", picture: "Picture",
  calendar: "Calendar", quakes: "Earthquakes", crypto: "Crypto",
  air: "Air quality", sea: "Sea", check: "Checks", ups: "UPS",
  media: "Now playing",
  cpu: "Processor", gpu: "Graphics", memory: "Memory", disk: "Storage",
  net: "Network", date: "Clock", weather: "Weather",
  // How each kind of source names its readings, from the registry.
  coretemp: "Core Temp", hwinfo: "HWiNFO", lhm: "Hardware monitor",
  hass: "Home Assistant", prom: "Prometheus", glances: "Glances",
  mqtt: "MQTT", json: "JSON source",
  uptime: "This machine", ping: "This machine", fx: "Exchange rates",
  // Readings picked out of a source's own data. Named for where they came
  // from rather than "Custom", which says nothing about what is in there.
  custom: "From your sources",
};
// Extra words that should find a reading even though they are not in its path.
const SENSOR_ALIASES = {
  timer: "clock zone countdown pomodoro focus",
  telegram: "message chat bot note",
  rss: "news headline feed ticker",
  github: "ci build stars issues pull",
  picture: "image webcam radar",
  calendar: "meeting event next agenda",
  quakes: "earthquake seismic",
  crypto: "bitcoin coin price",
  air: "pollution aqi uv pm",
  sea: "wave surf marine tide",
  check: "uptime status ping down",
  ups: "battery power mains",
  media: "music spotify song playing",
  cpu: "processor core load",
  gpu: "graphics card video",
  memory: "ram swap",
  disk: "drive storage space",
  net: "network wifi ethernet bandwidth up down",
  date: "clock time day",
  uptime: "how long running",
  ping: "latency lag network",
  weather: "outside temperature forecast",
  fx: "currency exchange rate money",
  coretemp: "cpu processor core temperature",
  hwinfo: "cpu processor fan voltage",
  lhm: "cpu gpu processor hardware monitor",
  hass: "home assistant entity sensor",
  prom: "prometheus metric query",
  glances: "glances remote computer",
  mqtt: "mqtt topic broker",
  json: "json http api",
  custom: "connector json mine own",
};

/** Bindings in this panel that this machine cannot supply.
 *
 * Worth saying on load rather than waiting for someone to click each layer:
 * the preview fabricates a value for every reading, so a panel bound to a
 * sensor this machine lacks looks finished and reads 0 on the glass.
 */
/** Readings the open panel makes for itself, from its timers.
 *
 *  They are not in the sensor list, which is built once from what the machine
 *  supplies: a timer is part of one panel, and appears the moment it is added.
 */
export function timerReadings(panel) {
  const names = {
    zone: ["time", "seconds", "time12", "day", "weekday", "hour", "offset", "zone"],
    countdown: ["remaining", "days", "hours", "minutes", "elapsed", "done"],
    cycle: ["phase", "remaining", "fraction", "round"],
  };
  const out = [];
  for (const t of panel?.timers || []) {
    for (const n of names[t.kind] || []) {
      out.push({ path: `timer.${t.id}.${n}`, value: null, unit: "",
                 text: "from this panel's clock", timer: true });
    }
  }
  return out;
}

function findReading(path) {
  return SENSORS.find((p) => p.path === path)
    || timerReadings(state.panel).find((p) => p.path === path);
}

export function unavailableBindings(panel) {
  const lacking = new Set(SENSORS.filter((p) => p.unavailable).map((p) => p.path));
  const hits = [];
  for (const layer of panel?.layers || []) {
    for (const key of ["bind", "bind_a", "bind_b"]) {
      if (layer[key] && lacking.has(layer[key])) {
        hits.push({ id: layer.id || layer.type, path: layer[key] });
      }
    }
  }
  return hits;
}


/** Layers whose reading this machine will not supply, by layer id.
 *
 *  Either nothing supplies the path at all - /fx1/GBP with no rates source
 *  connected - or it is a reading this machine cannot take. Both show 0 on
 *  the glass, and both preview with an invented value, so the canvas marks
 *  them rather than letting the invented value pass for a real one.
 */
export function invalidBindings(panel) {
  const known = new Map([...SENSORS, ...timerReadings(panel)].map((p) => [p.path, p]));
  const out = new Map();
  for (const layer of panel?.layers || []) {
    for (const key of ["bind", "bind_a", "bind_b"]) {
      const path = layer[key];
      if (!path) continue;
      const hit = known.get(path);
      if (!hit) { out.set(layer.id, `${path} - no such reading`); break; }
      if (hit.unavailable) { out.set(layer.id, `${path} - 0 on this machine`); break; }
    }
  }
  return out;
}

export function sensorField(current, onPick, { allowNone = true } = {}) {
  // A wrapper, because a binding with nothing behind it gets a second button
  // beside the first. Without it the only route to fixing one is to know that
  // the picker's own list ends with an offer to connect something.
  const wrap = document.createElement("div");
  wrap.className = "bind-field";
  const b = document.createElement("button");
  b.type = "button";
  b.className = "picker-button";

  const fix = document.createElement("button");
  fix.type = "button";
  fix.className = "bind-fix hidden";
  fix.textContent = "Connect";

  const paint = () => {
    const found = findReading(current);
    const unknown = Boolean(current) && !found;
    b.textContent = current || "(not bound)";
    b.classList.toggle("unset", !current);
    // A binding that does not exist reads as zero and says nothing, which is a
    // miserable thing to debug. Say so here, where it can be fixed.
    b.classList.toggle("bad", unknown);
    if (unknown) b.textContent = `${current}  - no such reading`;

    // The reading exists, but this machine cannot supply it. The preview
    // fabricates a plausible number, so without saying so here the panel looks
    // perfect in the editor and reads 0 on the glass. CPU temperature is the
    // usual one: it needs LibreHardwareMonitor and elevation on Windows.
    const missing = Boolean(found && found.unavailable);
    b.classList.toggle("warn", missing);
    if (missing) b.textContent = `${current}  - 0 on this machine`;

    // Nothing supplies this. Offer the page that could, and say which source
    // it is: /weather2/... was waiting on a weather source.
    const behind = unknown ? kindBehind(current) : null;
    fix.classList.toggle("hidden", !unknown);
    fix.textContent = behind ? "Connect" : "Settings";
    fix.title = behind
      ? `Set up the source that supplies ${current}`
      : `Open settings`;
    fix.onclick = (ev) => {
      ev.stopPropagation();
      openConnectorSettings(behind ? behind.kind : null,
                            behind ? behind.prefix : null);
    };

    b.title = unknown
      ? `No reading is called "${current}". It will show as zero.`
      : missing
        ? `This machine cannot read ${current}, so it will show as 0 on the `
          + `panel however good the preview looks.\n\nThe preview invents a `
          + `value (${found.text ?? found.value}${found.unit || ""}) so you can `
          + `design against it.`
        : found
          ? `${found.path}\nnow: ${found.text ?? found.value}${found.unit || ""}`
            + (found.live !== undefined ? `\non this machine: ${found.live}${found.unit || ""}` : "")
          : "Choose a reading for this layer to follow";
  };
  paint();

  b.addEventListener("click", () => {
    const items = [];
    if (allowNone) {
      items.push({ value: "", label: "(not bound)", group: "", hint: "a fixed value" });
    }
    // A reading waiting on a connector is not offered. Binding a layer to one
    // produces a panel that looks finished in the editor and reads 0 on the
    // glass, which is the worst way this project can fail: nothing warns, and
    // the number is plausible. The offer below replaces the whole set.
    for (const p of SENSORS.filter((x) => !x.needs)) {
      const { label: groupName, key: aliasKey } = groupLabel(sensorGroup(p.path));
      const reading = p.text ?? (p.value != null ? `${Math.round(p.value * 10) / 10}` : "");
      items.push({
        value: p.path,
        label: p.path,
        group: groupName,
        hint: p.unavailable
          ? `0 on this machine${p.has_history ? "  graphable" : ""}`
          : `${reading}${p.unit || ""}${p.has_history ? "  graphable" : ""}`,
        warn: Boolean(p.unavailable),
        // Searched but not shown, so "lag" finds ping and "ram" finds memory.
        alias: SENSOR_ALIASES[aliasKey] || "",
      });
    }
    for (const p of timerReadings(state.panel)) {
      items.push({ value: p.path, label: p.path, group: SENSOR_GROUPS.timer,
                   hint: "from this panel's clock", alias: SENSOR_ALIASES.timer });
    }
    // One line per thing that could be connected, in the group whose readings
    // it would bring back, so the gap is visible where the readings would be
    // rather than hidden in the settings dialog.
    for (const offer of OFFERS) {
      if (offer.listed === false) continue;
      items.push({
        value: `connect:${offer.kind}`,
        label: offer.action,
        group: SENSOR_GROUPS[offer.groups[0]] || offer.groups[0],
        // Not a count. What a source brings back is whatever it happens to
        // publish, which nothing here can know before it is set up, and
        // "0 readings once it works" read as a promise of nothing.
        hint: !offer.kind ? "every source, searchable"
          : offer.have
          ? `${offer.have} connected  -  set up another`
          : "set it up to see what it brings",
        alias: "connector add setup source",
        action: true,
      });
    }

    openCombo(b, items, current || "", (v) => {
      // Not a reading: an offer to connect something. The picker leaves the
      // binding alone and opens the settings page at that connector.
      if (typeof v === "string" && v.startsWith("connect:")) {
        openConnectorSettings(v.slice("connect:".length) || null);
        return;
      }
      current = v;
      paint();
      onPick(v === "" ? undefined : v);
    }, { placeholder: "search readings, e.g. cpu temp" });
  });
  wrap.appendChild(b);
  wrap.appendChild(fix);
  return wrap;
}

// ----------------------------------------------------------------- formats
/** Common shapes, with what each is for. `{value:.0f}{unit}` is not something
 *  anyone guesses, and a spec that does not apply is silently ignored rather
 *  than reported, so a mistake looks like a working panel showing the wrong
 *  thing. Hence the preview. */
const FORMATS = [
  ["{value:.0f}{unit}", "79%"],
  ["{value:.0f}", "79"],
  ["{value:.1f} {unit}", "79.0 %"],
  ["{value:.1f}", "79.0"],
  ["{value}", "as the sensor gives it"],
  ["{text}", "the sensor's own wording"],
];

export function formatField(current, binding, onCommit,
                            { phase = 0, onLive = null } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "format-field";

  const box = document.createElement("input");
  box.type = "text";
  box.value = current ?? "";
  box.placeholder = "{value:.0f}{unit}";
  box.spellcheck = false;

  const out = document.createElement("div");
  out.className = "format-out";

  let token = 0;
  const preview = async () => {
    const mine = ++token;
    try {
      const r = await api.formatPreview(box.value, binding || "", phase);
      if (mine !== token) return;             // a later keystroke overtook this
      out.textContent = r.text;
      out.title = r.note || "";
      out.classList.toggle("warn", Boolean(r.note));
    } catch (err) {
      // A failed request is unremarkable and should stay quiet, but a mistake
      // in this file must not look like one: an earlier version of this catch
      // swallowed a missing import and showed an empty box for it.
      if (err instanceof ReferenceError || err instanceof TypeError) throw err;
      if (mine === token) { out.textContent = ""; out.title = err.message; }
    }
  };
  preview();

  // Two jobs. Typing or pasting updates the panel at once, since a format's
  // effect cannot be guessed from its text. Finishing (Enter, or leaving the
  // box) records the edit, so all of the typing is one undo step. Leaving
  // also covers text typed and put back as it was, which fires no "change".
  let editing = false;
  const value = () => (box.value === "" ? undefined : box.value);
  box.addEventListener("input", () => {
    preview();
    if (onLive) { editing = true; onLive(value()); }
  });
  const finish = () => {
    if (!editing && onLive) return;     // nothing typed since the last finish
    editing = false;
    onCommit(value());
  };
  box.addEventListener("change", finish);
  box.addEventListener("blur", finish);

  const chips = document.createElement("div");
  chips.className = "look-row";
  for (const [spec, shows] of FORMATS) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "look-chip";
    b.textContent = shows;
    b.title = spec;
    b.addEventListener("click", () => {
      box.value = spec;
      preview();
      onCommit(spec);
    });
    chips.appendChild(b);
  }

  wrap.append(box, out, chips);
  return wrap;
}

// ------------------------------------------------------------------ fonts
export function fontField(current, onPick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "picker-button font-button";

  const paint = () => {
    b.textContent = current ? current.split("/")[1].replace(/\.(ttf|otf)$/i, "") : "(default)";
    b.style.fontFamily = current ? `"${fontFaceName(current)}"` : "";
    b.classList.toggle("unset", !current);
    b.title = current || "Choose a typeface";
  };
  paint();

  b.addEventListener("click", () => {
    const items = [];
    for (const fam of FONTS) {
      for (const p of fam.paths) {
        items.push({
          value: p,
          label: p.split("/")[1].replace(/\.(ttf|otf)$/i, ""),
          group: fam.family,
          hint: "AaBb 0123",
          // Draw each row in its own typeface: the only honest preview.
          render: (main, node) => {
            main.style.fontFamily = `"${fontFaceName(p)}"`;
            const hint = node.querySelector(".combo-hint");
            if (hint) hint.style.fontFamily = `"${fontFaceName(p)}"`;
          },
        });
      }
    }
    openCombo(b, items, current || "", (v) => { current = v; paint(); onPick(v); },
              { placeholder: "search fonts" });
  });
  return b;
}

// ----------------------------------------------------------------- anchors
const ANCHOR_GRID = [
  ["top-left", "top", "top-right"],
  ["left", "center", "right"],
  ["bottom-left", "bottom", "bottom-right"],
];

/** Nine buttons laid out the way the anchors actually sit. A dropdown of nine
 *  compass words makes you translate; this one you just point at. */
export function anchorGrid(current, onPick) {
  const g = document.createElement("div");
  g.className = "anchor-grid";
  for (const row of ANCHOR_GRID) {
    for (const name of row) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "anchor-cell";
      b.title = name;
      b.classList.toggle("on", (current || "top-left") === name);
      b.addEventListener("click", () => {
        g.querySelectorAll(".anchor-cell").forEach((c) => c.classList.remove("on"));
        b.classList.add("on");
        onPick(name);
      });
      g.appendChild(b);
    }
  }
  return g;
}

// ---------------------------------------------------------------- an angle
/** Drag the handle round the dial. Degrees are still shown and typeable,
 *  because "exactly 90" is a thing people want. */
export function angleDial(value, onLive, onCommit) {
  const wrap = document.createElement("div");
  wrap.className = "angle-row";
  const dial = document.createElement("div");
  dial.className = "angle-dial";
  const hand = document.createElement("i");
  dial.appendChild(hand);
  const box = document.createElement("input");
  box.type = "number"; box.step = 5; box.className = "angle-num";

  let deg = Number(value) || 0;
  const paint = () => {
    hand.style.transform = `rotate(${deg}deg)`;
    if (document.activeElement !== box) box.value = Math.round(deg);
  };
  paint();

  let down = false;
  const at = (ev) => {
    const r = dial.getBoundingClientRect();
    const a = Math.atan2(ev.clientY - (r.top + r.height / 2),
                         ev.clientX - (r.left + r.width / 2));
    deg = (Math.round((a * 180) / Math.PI) + 360) % 360;
    if (ev.shiftKey) deg = Math.round(deg / 15) * 15;   // shift snaps
    paint();
  };
  dial.addEventListener("pointerdown", (ev) => {
    down = true; dial.setPointerCapture(ev.pointerId); at(ev); onLive?.(deg);
  });
  dial.addEventListener("pointermove", (ev) => { if (down) { at(ev); onLive?.(deg); } });
  dial.addEventListener("pointerup", () => { if (down) { down = false; onCommit(deg); } });
  box.addEventListener("change", () => { deg = Number(box.value) || 0; paint(); onCommit(deg); });

  wrap.append(dial, box);
  return wrap;
}

// -------------------------------------------------------------- gradients
/** A gradient drawn as a gradient, with its stops sitting on it where they
 *  belong. Dragging a stop is the one action nobody needs explained. */
export function gradientBar(stops, { onCommit }) {
  const wrap = document.createElement("div");
  wrap.className = "grad-wrap";

  const bar = document.createElement("div");
  bar.className = "grad-bar";
  const paintBar = () => {
    const sorted = [...stops].sort((a, b) => a.at - b.at);
    bar.style.background =
      `linear-gradient(to right, ${sorted.map((s) => `${s.color} ${s.at * 100}%`).join(", ")})`;
  };

  const handles = document.createElement("div");
  handles.className = "grad-handles";

  const rebuild = () => {
    paintBar();
    handles.textContent = "";
    stops.forEach((st, i) => {
      const h = document.createElement("button");
      h.type = "button";
      h.className = "grad-stop";
      h.style.left = `${st.at * 100}%`;
      h.style.setProperty("--c", st.color);
      h.title = `${st.color} at ${Math.round(st.at * 100)}%\nDrag to move, click to recolour` +
                (stops.length > 2 ? ", right-click to remove" : "");

      let moved = false, down = false;
      h.addEventListener("pointerdown", (ev) => {
        down = true; moved = false; h.setPointerCapture(ev.pointerId); ev.preventDefault();
      });
      h.addEventListener("pointermove", (ev) => {
        if (!down) return;
        moved = true;
        const r = bar.getBoundingClientRect();
        st.at = Number(Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)).toFixed(3));
        h.style.left = `${st.at * 100}%`;
        paintBar();
      });
      h.addEventListener("pointerup", () => {
        if (!down) return;
        down = false;
        if (moved) onCommit([...stops]);
        else openPicker(h, st.color, {
          onChange: (hx) => { st.color = hx; h.style.setProperty("--c", hx); paintBar(); },
          onCommit: (hx) => { st.color = hx; onCommit([...stops]); },
        });
      });
      h.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        if (stops.length <= 2) return;
        onCommit(stops.filter((_, n) => n !== i));
      });
      handles.appendChild(h);
    });
  };
  rebuild();

  // Click the bar itself to drop a new stop, coloured as the gradient is there.
  bar.addEventListener("dblclick", (ev) => {
    const r = bar.getBoundingClientRect();
    const at = Number(((ev.clientX - r.left) / r.width).toFixed(3));
    const sorted = [...stops].sort((a, b) => a.at - b.at);
    const after = sorted.filter((s) => s.at <= at).pop() || sorted[0];
    onCommit([...stops, { at, color: after.color }]);
  });

  wrap.append(bar, handles);
  const note = document.createElement("p");
  note.className = "prop-hint";
  note.textContent = "Drag a stop to move it, click it to recolour, double-click the bar to add one.";
  wrap.appendChild(note);
  return wrap;
}

// ------------------------------------------------------------------ presets
/** One-click looks.
 *
 *  Every one of these is reachable by hand from the sliders and colour fields,
 *  so none of it is new capability. What it buys is a starting point: knowing
 *  that a photo behind text wants roughly "dim it, desaturate it, blur it a
 *  little, tint it toward the panel background" is the kind of thing you learn
 *  by fiddling for ten minutes, and there is no reason everyone should have to.
 */
export const IMAGE_LOOKS = {
  "as shot": { blur: 0, brightness: 1, contrast: 1, saturation: 1, vignette: 0, tint: null },
  "behind text": { blur: 3, brightness: 0.45, contrast: 0.9, saturation: 0.7,
                   vignette: 0.45, tint: "#0b0e1699" },
  cinematic: { blur: 0, brightness: 0.9, contrast: 1.25, saturation: 0.85,
               vignette: 0.6, tint: "#0b204033" },
  "black and white": { blur: 0, brightness: 1.05, contrast: 1.2, saturation: 0,
                       vignette: 0.3, tint: null },
  frosted: { blur: 18, brightness: 1.05, contrast: 0.85, saturation: 0.8,
             vignette: 0, tint: "#ffffff1f" },
  ember: { blur: 0, brightness: 0.95, contrast: 1.15, saturation: 1.15,
           vignette: 0.5, tint: "#ff6a0026" },
  night: { blur: 2, brightness: 0.5, contrast: 1.1, saturation: 0.5,
           vignette: 0.7, tint: "#0a1c3acc" },
  faded: { blur: 0, brightness: 1.1, contrast: 0.75, saturation: 0.6,
           vignette: 0, tint: "#f5e6d033" },
};

export const TEXT_EFFECTS = {
  none: { shadow: undefined },
  "soft shadow": { shadow: { blur: 6, dx: 0, dy: 2, color: "#000000a0" } },
  "hard shadow": { shadow: { blur: 0, dx: 2, dy: 2, color: "#000000cc" } },
  glow: { shadow: { blur: 14, dx: 0, dy: 0, color: "#ff8c00cc" } },
  "cool glow": { shadow: { blur: 14, dx: 0, dy: 0, color: "#50c8ffcc" } },
  "readable on photo": { shadow: { blur: 9, dx: 0, dy: 1, color: "#000000e6" } },
};

/** A row of named buttons that each apply a bundle of values. */
export function presetRow(presets, apply, { title: label } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "look-row";
  for (const [name, values] of Object.entries(presets)) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "look-chip";
    b.textContent = name;
    b.title = label ? `${label}: ${name}` : name;
    b.addEventListener("click", () => apply(values));
    wrap.appendChild(b);
  }
  return wrap;
}

/** Styles for the data layers. Same intent as the picture looks: a shape that
 *  already reads well at 320 pixels wide, to start from rather than discover. */
export const BAR_STYLES = {
  slim: { size: { w: 200, h: 4 }, radius: 2, track: "#ffffff1f", fill: "#ff8c00" },
  chunky: { size: { w: 200, h: 14 }, radius: 7, track: "#ffffff14",
            fill: { type: "linear", stops: [{ at: 0, color: "#ff5a00" },
                                            { at: 1, color: "#ffc828" }] } },
  "heat ramp": { size: { w: 200, h: 10 }, radius: 5, track: "#20283a",
                 fill: { type: "linear", stops: [{ at: 0, color: "#22c55e" },
                                                 { at: 0.6, color: "#fbbf24" },
                                                 { at: 1, color: "#ef4444" }] } },
  hairline: { size: { w: 200, h: 2 }, radius: 1, track: "#ffffff14", fill: "#50c8ff" },
};

export const DIAL_STYLES = {
  ring: { radius: 54, thickness: 6, start: 90, sweep: 360, segments: 0, cap: "round",
          track: "#20283a", fill: "#ff8c00" },
  segmented: { radius: 60, thickness: 14, start: 130, sweep: 280, segments: 26, gap: 3.5,
               cap: "butt", track: "#232b3d",
               fill: { type: "sweep", stops: [{ at: 0, color: "#ff5a00" },
                                              { at: 0.5, color: "#ffc828" },
                                              { at: 1, color: "#ff5a00" }] } },
  gauge: { radius: 58, thickness: 10, start: 150, sweep: 240, segments: 0, cap: "round",
           track: "#20283a",
           fill: { type: "sweep", stops: [{ at: 0, color: "#22c55e" },
                                          { at: 1, color: "#ef4444" }] } },
  "thin ring": { radius: 62, thickness: 3, start: 90, sweep: 360, segments: 0,
                 cap: "round", track: "#1b2234", fill: "#50c8ff" },
};

export const GRAPH_STYLES = {
  line: { stroke: { width: 2, fill: "#50c8ff", cap: "round", join: "round" },
          under: null, baseline: null },
  filled: { stroke: { width: 2, fill: "#50c8ff", cap: "round", join: "round" },
            under: { type: "linear", angle: 90,
                     stops: [{ at: 0, color: "#50c8ff66" }, { at: 1, color: "#50c8ff00" }] },
            baseline: null },
  sparkline: { stroke: { width: 1.2, fill: "#8290ab", cap: "round", join: "round" },
               under: null, baseline: "#232c42" },
  warm: { stroke: { width: 2, fill: "#ff8c00", cap: "round", join: "round" },
          under: { type: "linear", angle: 90,
                   stops: [{ at: 0, color: "#ff8c0059" }, { at: 1, color: "#ff8c0000" }] },
          baseline: "#2a2232" },
};
