/**
 * The settings page: the sources a panel reads from.
 *
 * Each source gets its own section holding everything it needs - its own
 * settings and its own list of readings. Nothing is shared between them.
 *
 * It used to be one form that every source took turns using, and that form
 * was the cause of a run of bugs rather than a victim of them: an address left
 * over from the previous kind, a readings list belonging to whichever source
 * was tested last, and a number for a new source that was really the number of
 * the one before it. A section per source cannot have any of those, because
 * there is nothing for a source to leave behind.
 *
 * A source in the list is one that answered. Adding probes first and refuses
 * to add anything that returned no data; changing a source's settings probes
 * again and refuses to apply a change that stops it working. Ticks are not
 * settings and apply straight away, so a source that has since gone offline
 * can still be switched off by unticking it.
 */
import { api } from "./api.js";
import { state } from "./store.js";
import { updateSensors } from "./controls.js";

const $ = (id) => document.getElementById(id);

let KINDS = {};
let saved = [];           // the connectors as the server has them
let notify = () => {};    // the toast function, set by initSettings

/** Every reading the open panel is bound to, at any depth. */
function boundByPanel() {
  const out = new Set();
  const walk = (o) => {
    if (Array.isArray(o)) { o.forEach(walk); return; }
    if (!o || typeof o !== "object") return;
    for (const [k, v] of Object.entries(o)) {
      if (k.startsWith("bind") && typeof v === "string" && v) out.add(v);
      else walk(v);
    }
  };
  walk(state.panel?.layers);
  return out;
}

/** Readings the open panel uses that this machine cannot supply.
 *
 *  Only the panel's own: it listed every reading the machine lacks, so a
 *  rates panel was warned about a GPU frame rate it never shows.
 */
async function showMissing() {
  const box = $("settings-missing");
  try {
    const s = await api.sensors();
    const used = boundByPanel();
    const missing = (s.unavailable || []).filter((p) => used.has(p));
    if (!missing.length) {
      box.className = "note ok";
      box.textContent = "Every reading this panel takes from this machine is available.";
      return;
    }
    box.className = "note";
    box.innerHTML =
      `<strong>${missing.length} reading${missing.length === 1 ? " is" : "s are"} `
      + `not available on this machine</strong>`
      + `<br>${missing.join(", ")}`
      + `<br><span class="dim">This panel uses ${missing.length === 1 ? "it" : "them"}, `
      + `and shows 0 for ${missing.length === 1 ? "it" : "them"} on the screen, `
      + `however good it looks in the editor.</span>`;
  } catch {
    box.textContent = "";
  }
}

// ------------------------------------------------------- naming a source

/** What a panel calls this source: the prefix its readings carry.
 *
 *  "Weather2", because that is the first thing in every path it supplies.
 *  The kind's own label, "Weather (Open-Meteo)", names the software rather
 *  than this particular source, and says nothing when there are three.
 */
function sourceName(entry) {
  const info = KINDS[entry.kind] || {};
  const base = info.source || entry.kind;
  return base.charAt(0).toUpperCase() + base.slice(1) + (entry.instance || 1);
}

function sourceTitle(entry) {
  // A rates source keeps its ticked currencies in its address as well, which
  // made the title a list of thirty codes. The base is what tells two apart.
  const info = KINDS[entry.kind] || {};
  // A spec source is told apart by its first plain setting: usually the
  // address of the device.
  const where = info.choices ? baseOf(entry)
    : info.fields ? firstValue(info, entry) : entry.url;
  return where ? `${sourceName(entry)} (${where})` : sourceName(entry);
}

/** The path a reading of this source's is bound by. */
function bindingPath(entry, sensorId) {
  const info = KINDS[entry.kind] || {};
  const name = info.source || entry.kind;
  let tail = String(sensorId).replace(/^\/+/, "");
  if (tail.startsWith(`${name}/`)) tail = tail.slice(name.length + 1);
  return `/${name}${entry.instance || 1}/${tail}`;
}

/** The first non-secret setting a spec source has, for its title. */
function firstValue(info, entry) {
  for (const f of info.fields || []) {
    const v = (entry.values || {})[f.key];
    if (!f.secret && v) return v;
  }
  return "";
}

// ------------------------------------------------- the fields a kind needs

/** The boxes a source described by a spec asks for, as its spec lists them.
 *
 *  Where it can be signed in to in more than one way, the way comes first,
 *  and each box says which ways use it, so nobody is asked for a password a
 *  method never sends.
 */
function specFields(info) {
  const out = [];
  if ((info.methods || []).length) {
    const options = info.methods.map((m) => ({ value: m.id, text: m.label }));
    if (info.choose === "try") {
      options.unshift({ value: "", text: "Find out when it is checked" });
    }
    out.push({ key: "__method", label: "How do you sign in?", type: "select", options,
               hint: info.choose === "try"
                 ? "Each way is tried in turn and the first that answers is kept."
                 : "" });
  }
  for (const f of info.fields || []) {
    out.push({
      key: f.key, label: f.label + (f.required ? "" : " (optional)"),
      type: f.type === "select" ? "select" : f.secret ? "password" : f.type,
      options: (f.options || []).map((o) => ({ value: o, text: o })),
      placeholder: f.placeholder || f.default || "",
      hint: (f.hint || "") + (f.secret
        ? `${f.hint ? " " : ""}Locked to your Windows account when saved, and only `
          + "sent where this source's requests go."
        : ""),
      methods: f.methods, secret: f.secret,
    });
  }
  return out;
}

/** Which boxes this kind of source has any use for.
 *
 *  A source that reads shared memory has nothing to address; one that reads
 *  the weather wants coordinates; Home Assistant wants a token and Prometheus
 *  a query. Showing every box for every kind would make each one look harder
 *  to set up than it is.
 */
function fieldsFor(kind) {
  const info = KINDS[kind] || {};
  const out = info.fields ? specFields(info) : [];
  if (info.fields) {
    // nothing more: a spec lists every box it needs
  } else if (info.choices) {
    out.push({ key: "base", label: "Base currency", type: "select",
               options: info.choices.map((c) => ({ value: c.code,
                                                   text: `${c.code} - ${c.name}` })),
               hint: "Every rate is shown as what one of this buys. It is "
                   + "never listed against itself." });
  } else if (info.needs) {
    out.push({
      key: "url",
      // A kind can name its own box: "Feed address" or "Allowed chat ids"
      // says what to type where a bare "Address" would leave it a guess.
      label: info.url_label
           || (info.needs === "coords" ? "Latitude, longitude"
             : info.needs === "namespace" ? "Namespace"
             : "Address"),
      type: "text",
      placeholder: info.needs === "coords" ? "51.5, -0.13" : (info.default_url || ""),
      hint: info.url_hint || "",
    });
  }
  if (info.token && !info.fields) {
    out.push({ key: "token", label: "Access token", type: "password",
               hint: (info.token_hint
                      || "Home Assistant: your profile, Security, Create token.")
                   + " Kept on this machine and sent to that address only." });
  }
  if (info.query) {
    out.push({ key: "query", label: "Query", type: "text",
               hint: "A PromQL query returning one value per series. Blank "
                   + "gives the node_exporter readings a panel usually wants." });
  }
  if (info.topic) {
    out.push({ key: "topic", label: "Topic", type: "text", placeholder: "#",
               hint: "Which topics to subscribe to. # is everything. Only "
                   + "topics something has published to since connecting "
                   + "can be seen." });
  }
  if (info.cache !== undefined) {
    out.push({ key: "cache", label: "Cache seconds", type: "number", min: 0,
               placeholder: String(info.cache),
               hint: `How long a reading is kept before this source is asked `
                   + `again. Blank uses ${info.cache}`
                   + (info.cache ? "" : ", which asks every few seconds")
                   + `. A public service limits how often it may be asked.` });
  }
  return out;
}

/** The field boxes for one source, as DOM, with their current values. */
function buildFields(root, kind, values) {
  root.textContent = "";
  for (const f of fieldsFor(kind)) {
    const wrap = document.createElement("div");
    wrap.className = "field";
    const id = `f-${Math.random().toString(36).slice(2, 9)}`;
    const label = document.createElement("label");
    label.setAttribute("for", id);
    label.textContent = f.label;
    wrap.appendChild(label);

    let input;
    if (f.type === "select") {
      input = document.createElement("select");
      for (const o of f.options) {
        const opt = document.createElement("option");
        opt.value = o.value;
        opt.textContent = o.text;
        input.appendChild(opt);
      }
    } else {
      input = document.createElement("input");
      input.type = f.type;
      input.spellcheck = false;
      input.autocomplete = "off";
      if (f.placeholder) input.placeholder = f.placeholder;
      if (f.min !== undefined) input.min = String(f.min);
    }
    input.id = id;
    input.dataset.key = f.key;
    input.value = values[f.key] ?? "";
    wrap.appendChild(input);

    if (f.hint) {
      const hint = document.createElement("p");
      hint.className = "hint";
      hint.textContent = f.hint;
      wrap.appendChild(hint);
    }
    if (f.methods) wrap.dataset.methods = f.methods.join(" ");
    root.appendChild(wrap);
  }
  // Only the boxes the chosen way of signing in uses are shown.
  const method = root.querySelector('[data-key="__method"]');
  if (method) {
    const show = () => {
      for (const w of root.querySelectorAll("[data-methods]")) {
        const uses = w.dataset.methods.split(" ");
        w.classList.toggle("hidden", !!method.value && !uses.includes(method.value));
      }
    };
    method.addEventListener("change", show);
    show();
  }
}

function readFields(root) {
  const out = {};
  for (const el of root.querySelectorAll("[data-key]")) {
    out[el.dataset.key] = el.value.trim();
  }
  return out;
}

/** The settings as the API wants them, from one section's boxes.
 *
 *  A source with nothing to address does not get an address. Carrying one
 *  meant a Core Temp saved after a weather source kept the coordinates, which
 *  made it look like a different source from the Core Temp already connected,
 *  so both were saved and both were read.
 */
function entryFrom(kind, fields, instance) {
  const info = KINDS[kind] || {};
  const entry = { kind, instance: instance || 0, url: "" };
  if (info.fields) {
    // Secrets are kept apart from the rest so they are locked like a token.
    entry.values = {};
    entry.secrets = {};
    entry.method = fields.__method || "";
    for (const f of info.fields) {
      const v = fields[f.key] ?? "";
      if (f.secret) entry.secrets[f.key] = v;
      else if (v !== "") entry.values[f.key] = v;
    }
  } else if (info.choices) {
    // The base and nothing else. A base on its own asks the service for every
    // rate it publishes, and the ticks decide which of those a panel can
    // bind. Putting the ticked codes in the address as well meant the next
    // look at the source only asked for those, so a currency once unticked
    // dropped out of the list and could never be ticked again.
    entry.url = fields.base || "";
  } else if (info.needs) {
    entry.url = fields.url || "";
  }
  if (info.token) entry.token = fields.token || "";
  if (info.query) entry.query = fields.query || "";
  if (info.topic) entry.topic = fields.topic || "#";
  if (info.cache !== undefined) {
    // Blank is the kind's default, sent as null so a cleared box clears it.
    const n = Math.round(Number(fields.cache));
    entry.cache = fields.cache === "" || !Number.isFinite(n) ? null : Math.max(0, n);
  }
  return entry;
}

/** The base currency a rates source is set to. */
function baseOf(entry) {
  const head = String(entry.url || "").split(":")[0].trim().toUpperCase();
  return /^[A-Z]{3}$/.test(head) ? head : "";
}

// ------------------------------------------------------ the readings list

/** Which of this source's readings the open panel is using. */
function usedPaths() {
  const out = new Set();
  // A condition or a rule reads a reading as much as a binding does.
  const from = (test) => {
    if (!test) return;
    if (test.bind) out.add(test.bind);
    if (test.compare && test.than) out.add(test.than);
    (test.also || []).forEach(from);
  };
  for (const layer of (state.panel && state.panel.layers) || []) {
    if (layer.bind) out.add(layer.bind);
    from(layer.show_when);
    (layer.rules || []).forEach(from);
  }
  return out;
}

/** The list of readings inside one source's section.
 *
 *  The dot says whether the open panel is using that reading, which is the
 *  thing worth knowing before unticking one.
 */
function renderReadings(section, found, picked, filter) {
  const host = section.querySelector(".found-grid");
  const note = section.querySelector(".found-note");
  const used = usedPaths();
  host.textContent = "";

  const needle = (filter || "").trim().toLowerCase();
  const shown = needle
    ? found.filter((f) => `${f.path} ${f.name} ${f.source}`.toLowerCase()
                            .includes(needle))
    : found;

  if (!shown.length) {
    const p = document.createElement("div");
    p.className = "nothing";
    p.textContent = needle ? `Nothing matches "${filter.trim()}".`
                           : "This source returned no readings.";
    host.appendChild(p);
  }

  for (const f of shown) {
    const row = document.createElement("label");
    row.className = "found-row";

    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = picked.has(f.source);
    box.dataset.source = f.source;

    const dot = document.createElement("span");
    dot.className = "found-dot" + (used.has(f.path) ? " used" : "");
    dot.title = used.has(f.path) ? "the open panel reads this" : "";

    const where = document.createElement("code");
    where.className = "found-where";
    where.textContent = f.path;

    const value = document.createElement("span");
    value.className = "found-value";
    value.textContent = f.text
      ? f.text
      : `${Math.round(f.value * 1000) / 1000}${f.unit || ""}`;

    row.appendChild(box);
    row.appendChild(dot);
    row.appendChild(where);
    row.appendChild(value);
    host.appendChild(row);
  }

  const n = picked.size;
  note.textContent = needle
    ? `${n} of ${found.length} collected  -  showing ${shown.length}`
    : `${n} of ${found.length} collected`;
}

// ---------------------------------------------------- one source's section

/** Everything one connected source needs, in its own collapsible section.
 *
 *  The header alone is enough to see what is connected; the body is built and
 *  probed only when it is opened, so a page with six sources does not make six
 *  network calls to show a list.
 */
function buildSection(entry, i) {
  const section = document.createElement("section");
  section.className = "conn-src";
  // Which source this is, by kind and number. Not by title: the title
  // includes the address, so changing a source's settings changed its title
  // and it was no longer recognised as the section that had been open.
  section.dataset.key = `${entry.kind}:${entry.instance}`;

  const header = document.createElement("div");
  header.className = "conn-head";

  const twisty = document.createElement("button");
  twisty.type = "button";
  twisty.className = "twisty";
  twisty.setAttribute("aria-expanded", "false");
  twisty.textContent = "\u25b8";

  const title = document.createElement("strong");
  title.textContent = sourceTitle(entry);

  const count = document.createElement("span");
  count.className = "conn-count";
  const n = Object.keys(entry.mapping || {}).length;
  count.textContent = n ? `${n} reading${n === 1 ? "" : "s"}`
                        : "nothing collected";

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "danger conn-x";
  remove.title = `Remove ${sourceName(entry)}`;
  remove.textContent = "\u00d7";
  remove.addEventListener("click", async (ev) => {
    ev.stopPropagation();
    // As it is now, not as it was drawn: ticks and settings change it in
    // place, and the warning has to name the readings it supplies today.
    const now = saved[i];
    if (!confirmRemoval(now)) return;
    saved.splice(i, 1);
    await persist();
    notify(`${sourceName(now)} removed`, "ok");
  });

  header.appendChild(twisty);
  header.appendChild(title);
  header.appendChild(count);
  header.appendChild(remove);

  const body = document.createElement("div");
  body.className = "conn-body hidden";

  let opened = false;
  const toggle = async () => {
    const open = body.classList.contains("hidden");
    body.classList.toggle("hidden", !open);
    twisty.textContent = open ? "\u25be" : "\u25b8";
    twisty.setAttribute("aria-expanded", String(open));
    section.classList.toggle("open", open);
    if (open && !opened) {
      opened = true;
      await fillBody(section, body, entry, i);
    }
  };
  twisty.addEventListener("click", toggle);
  title.addEventListener("click", toggle);

  section.appendChild(header);
  section.appendChild(body);
  return section;
}

/** The inside of a section: this source's own settings and its readings.
 *
 *  Probed on opening rather than remembered, because a saved list of readings
 *  is a list of what the source had last time. A reading that has since gone
 *  would otherwise sit there with a stale value and a tick beside it.
 */
async function fillBody(section, body, entry, i) {
  body.textContent = "";
  const info = KINDS[entry.kind] || {};

  const fields = document.createElement("div");
  fields.className = "conn-fields";
  buildFields(fields, entry.kind, info.choices
    ? { base: baseOf(entry) }
    : info.fields
      ? { ...(entry.values || {}), ...(entry.secrets || {}), __method: entry.method || "" }
      : { url: entry.url, token: entry.token, query: entry.query, topic: entry.topic });
  if (info.cache !== undefined && entry.cache != null) {
    fields.querySelector('[data-key="cache"]').value = String(entry.cache);
  }
  body.appendChild(fields);

  if (info.hint) {
    const hint = document.createElement("p");
    hint.className = "hint";
    hint.textContent = info.hint;
    body.appendChild(hint);
  }

  const apply = document.createElement("button");
  apply.type = "button";
  apply.className = "primary";
  apply.textContent = "Save changes";
  apply.disabled = true;
  const said = document.createElement("p");
  said.className = "hint";
  if (fieldsFor(entry.kind).length) {
    const applyRow = document.createElement("div");
    applyRow.className = "field conn-apply";
    applyRow.appendChild(apply);
    applyRow.appendChild(said);
    body.appendChild(applyRow);
  }

  // The readings, in a box of their own so they can be put away while the
  // settings above them are being changed. Shown then, they would be the
  // readings of the settings being replaced: change the base from GBP to PHP
  // and the list would go on offering rates against the pound.
  const readings = document.createElement("div");
  readings.className = "conn-readings";
  const pending = document.createElement("p");
  pending.className = "hint conn-pending hidden";
  pending.textContent = "Save the changes above to see what this source "
                      + "returns with them.";
  body.appendChild(pending);
  body.appendChild(readings);

  const tools = document.createElement("div");
  tools.className = "row choice-actions";
  const allWrap = document.createElement("label");
  allWrap.className = "all-box";
  const all = document.createElement("input");
  all.type = "checkbox";
  const allText = document.createElement("span");
  allText.textContent = "Select all";
  allWrap.appendChild(all);
  allWrap.appendChild(allText);
  const filter = document.createElement("input");
  filter.type = "search";
  filter.spellcheck = false;
  filter.placeholder = "filter, e.g. temp";
  tools.appendChild(allWrap);
  tools.appendChild(filter);
  readings.appendChild(tools);

  const grid = document.createElement("div");
  grid.className = "found-grid";
  grid.textContent = "Reading this source...";
  readings.appendChild(grid);
  const note = document.createElement("p");
  note.className = "hint found-note";
  readings.appendChild(note);

  let found = [];
  let picked = new Set();

  const paint = () => {
    renderReadings(section, found, picked, filter.value);
    all.checked = found.length > 0 && found.every((f) => picked.has(f.source));
  };

  const fieldsChanged = () => {
    apply.disabled = false;
    said.textContent = "";
    readings.classList.add("hidden");
    pending.classList.remove("hidden");
  };
  for (const el of fields.querySelectorAll("[data-key]")) {
    el.addEventListener("input", fieldsChanged);
    el.addEventListener("change", fieldsChanged);
  }

  /** Save the ticks, without redrawing the list.
   *
   *  A redraw rebuilt every section and opened this one again, which asked the
   *  source for its readings again on every tick and emptied the filter box
   *  in the middle of using it.
   */
  const sync = async () => {
    const mapping = {};
    for (const f of found) if (picked.has(f.source)) mapping[f.path] = f.source;
    saved[i] = { ...saved[i], mapping };
    setHeader(section, saved[i]);
    await persist({ redraw: false });
  };

  apply.addEventListener("click", async () => {
    said.className = "hint";
    said.textContent = "Checking...";
    apply.disabled = true;
    const next = entryFrom(entry.kind, readFields(fields), entry.instance);
    let r;
    try {
      r = await api.testConnector({ ...next, instance: entry.instance });
    } catch (e) {
      r = { ok: false, detail: e.message };
    }
    if (!r.ok) {
      // The change is not applied. A source in this list is one that
      // answered, and a setting that stops it answering would leave a
      // section that looks connected and supplies nothing.
      said.className = "hint warn";
      said.textContent = `${r.detail}  -  the change was not saved.`;
      apply.disabled = false;
      return;
    }
    // What to collect from the new data. A reading ticked before and still
    // there stays ticked, one unticked before stays unticked, and one that
    // is new in this data is ticked, as everything is when a source is first
    // added. Change the base from GBP to PHP and the pound is new: a panel
    // showing /fx1/GBP starts working without a trip through the list.
    const before = new Set(found.map((f) => f.source));
    const fresh = r.found || [];
    picked = new Set(fresh.filter((f) => picked.has(f.source) || !before.has(f.source))
                          .map((f) => f.source));
    found = fresh;
    const mapping = {};
    for (const f of found) if (picked.has(f.source)) mapping[f.path] = f.source;
    saved[i] = { ...saved[i], ...next, instance: entry.instance, mapping };
    if (r.method !== undefined && info.fields) saved[i].method = r.method;
    entry = saved[i];
    said.className = "hint ok";
    said.textContent = r.detail;
    pending.classList.add("hidden");
    readings.classList.remove("hidden");
    filter.value = "";
    paint();
    setHeader(section, saved[i]);
    await persist({ redraw: false });
    notify(`${sourceName(saved[i])} updated`, "ok");
  });

  grid.addEventListener("change", async (ev) => {
    const box = ev.target;
    if (!box.dataset || !box.dataset.source) return;
    const f = found.find((x) => x.source === box.dataset.source);
    if (!box.checked && f && usedPaths().has(f.path)) {
      // Unticking a reading a layer is bound to drops that layer to 0 on the
      // glass while it goes on looking right in the editor, which is the one
      // failure nothing else here warns about.
      const ok = confirm(
        `${f.path} is being read by the open panel.\n\n`
        + `Stop collecting it and that layer reads 0 until something else `
        + `supplies it.`);
      if (!ok) { box.checked = true; return; }
    }
    if (box.checked) picked.add(box.dataset.source);
    else picked.delete(box.dataset.source);
    paint();
    await sync();
  });

  // Select all acts on what the filter is showing. Filtering to "temp" and
  // pressing it plainly means those, and having it tick four hundred other
  // readings as well would be the opposite of what was asked.
  all.addEventListener("change", async () => {
    const needle = filter.value.trim().toLowerCase();
    for (const f of found) {
      const hit = !needle
        || `${f.path} ${f.name} ${f.source}`.toLowerCase().includes(needle);
      if (!hit) continue;
      if (all.checked) picked.add(f.source); else picked.delete(f.source);
    }
    paint();
    await sync();
  });
  filter.addEventListener("input", paint);

  let r;
  try {
    r = await api.testConnector({ ...entry, instance: entry.instance });
  } catch (e) {
    r = { ok: false, detail: e.message };
  }
  if (!r.ok) {
    grid.textContent = "";
    note.className = "hint warn found-note";
    note.textContent = `${r.detail}  -  its readings cannot be listed until it `
                     + `answers again.`;
    return;
  }
  found = r.found || [];
  picked = new Set(Object.values(entry.mapping || {})
    .filter((src) => found.some((f) => f.source === src)));
  paint();
}

/** The header line of a section, from the entry as it now stands. */
function setHeader(section, entry) {
  section.querySelector(".conn-head strong").textContent = sourceTitle(entry);
  const n = Object.keys(entry.mapping || {}).length;
  section.querySelector(".conn-count").textContent =
    n ? `${n} reading${n === 1 ? "" : "s"}` : "nothing collected";
  section.dataset.key = `${entry.kind}:${entry.instance}`;
}

// ------------------------------------------------------------- the list

function renderSaved() {
  const host = $("conn-list");
  const wasOpen = [...host.querySelectorAll(".conn-src.open")]
    .map((el) => el.dataset.key);
  host.textContent = "";
  if (!saved.length) {
    host.className = "conn-list empty-list";
    host.textContent = "No sources connected yet.";
    return;
  }
  host.className = "conn-list";
  saved.forEach((entry, i) => {
    const section = buildSection(entry, i);
    host.appendChild(section);
    // Re-opened after a redraw, so adding or removing one source does not
    // fold another that was being looked at.
    if (wasOpen.includes(section.dataset.key)) {
      section.querySelector(".twisty").click();
    }
  });
}

/** Readings this source supplies that the open panel is actually using. */
function bindingsAtRisk(entry) {
  const supplied = new Set(Object.keys(entry.mapping || {}));
  if (!supplied.size) return [];
  return [...usedPaths()].filter((p) => supplied.has(p)).sort();
}

/** Ask before removing a source the panel is reading from, and only then.
 *
 *  A source nothing is bound to can go without a word. One the panel is using
 *  takes its readings with it, and those layers drop to 0 on the glass while
 *  still looking right in the editor, so that is worth a sentence.
 */
function confirmRemoval(entry) {
  const at_risk = bindingsAtRisk(entry);
  if (!at_risk.length) return true;
  return confirm(
    `Removing ${sourceName(entry)} will remove the data bindings for `
    + `${at_risk.join(", ")}.\n\n`
    + `${at_risk.length === 1 ? "That layer reads" : "Those layers read"} 0 `
    + `until something else supplies ${at_risk.length === 1 ? "it" : "them"}.`);
}

/** Keep the "2 connected" counts true without rebuilding the list.
 *
 *  Rebuilding would empty a half-filled add form, and saving a change in one
 *  source's section saves the whole list, so that happens often.
 */
function refreshCounts() {
  for (const row of $("conn-add").querySelectorAll(".kind-row")) {
    const have = saved.filter((c) => c.kind === row.dataset.kind).length;
    const count = row.querySelector(".kind-count");
    if (count) count.textContent = have ? `${have} connected` : "";
  }
}

async function persist(opts = {}) {
  try {
    await api.putSettings({ monitor_path: "", connectors: saved });
    await showMissing();
    // Take the readings again: what a source supplies only becomes bindable
    // once it is actually working, so the picker has to be told.
    try {
      const fresh = await api.sensors();
      updateSensors(fresh.paths, fresh.offers || []);
    } catch { /* the picker keeps the list it had */ }
    // Only when the list itself changed. A tick or a settings change in one
    // section updates that section where it stands.
    if (opts.redraw !== false) renderSaved();
    refreshCounts();
  } catch (e) {
    notify(e.message, "err");
  }
}

// --------------------------------------------------------- adding a source

/** One short line about a kind, for the list of what can be added.
 *
 *  The first sentence of its hint. The rest explains how to set it up, which
 *  is worth reading once you have chosen and is noise while you are choosing.
 */
function shortly(info) {
  const text = (info.hint || "").trim();
  const stop = text.indexOf(". ");
  return stop > 0 ? text.slice(0, stop + 1) : text;
}

/** The rest of a kind's hint, for under its row once it is opened. The first
 *  sentence is already on the row itself. */
function restOf(info) {
  const text = (info.hint || "").trim();
  const stop = text.indexOf(". ");
  return stop > 0 ? text.slice(stop + 2) : "";
}

/** Everything that can be added, one row each, with its own Add button.
 *
 *  A list rather than a dropdown, because a dropdown hides eleven of the
 *  twelve choices behind the one that happens to be selected, and reads as
 *  though a source is a setting with one value. Adding a second of the same
 *  kind is the normal case here - three towns, two machines - so each row
 *  stays available after it has been used.
 */
function renderAddForm(wanted) {
  const host = $("conn-add");
  host.textContent = "";

  // With sources from spec files the list runs to dozens, so it can be
  // searched by name, category, brand and the other names a source goes by.
  const search = document.createElement("input");
  search.type = "search";
  search.className = "kind-search";
  search.spellcheck = false;
  search.placeholder = "Search sources, e.g. solar, printer, weather";
  host.appendChild(search);
  search.addEventListener("input", () => {
    const needle = search.value.trim().toLowerCase();
    for (const row of host.querySelectorAll(".kind-row")) {
      row.classList.toggle("hidden", !!needle && !row.dataset.words.includes(needle));
    }
  });

  for (const [kind, info] of Object.entries(KINDS)) {
    const row = document.createElement("div");
    row.className = "kind-row";
    row.dataset.kind = kind;
    row.dataset.words = [info.label, info.category, info.brand, ...(info.aliases || []),
                         info.hint].join(" ").toLowerCase();

    const head = document.createElement("div");
    head.className = "kind-head";

    const text = document.createElement("div");
    text.className = "kind-text";
    const name = document.createElement("strong");
    name.textContent = info.label;
    const about = document.createElement("span");
    about.textContent = (info.spec && info.category ? `${info.category}. ` : "")
                      + shortly(info);
    text.appendChild(name);
    text.appendChild(about);

    const have = saved.filter((c) => c.kind === kind).length;
    const count = document.createElement("span");
    count.className = "kind-count";
    count.textContent = have ? `${have} connected` : "";

    const add = document.createElement("button");
    add.type = "button";
    add.className = "primary kind-add";
    add.textContent = "Add";

    head.appendChild(text);
    head.appendChild(count);
    head.appendChild(add);
    row.appendChild(head);

    const body = document.createElement("div");
    body.className = "kind-body hidden";
    row.appendChild(body);

    if (!info.here) {
      // Offering it anyway would be offering something certain to fail: the
      // test endpoint refuses a kind that cannot run on this machine.
      add.disabled = true;
      add.textContent = "Not here";
      add.title = "This source cannot run on this machine";
      row.classList.add("off");
    } else {
      add.addEventListener("click", () => {
        if (!fieldsFor(kind).length) {
          // Nothing to fill in, so pressing Add means add it.
          attemptAdd(kind, {}, add, ensureSaid(body));
          return;
        }
        const open = body.classList.contains("hidden");
        body.classList.toggle("hidden", !open);
        add.textContent = open ? "Cancel" : "Add";
        if (open && !body.children.length) buildAddBody(body, kind, add);
      });
    }
    host.appendChild(row);
  }

  // Opened from a layer bound to a reading nothing supplies: the row for the
  // kind that would supply it is open and ready, rather than somewhere in a
  // list of twelve.
  if (wanted && KINDS[wanted]) {
    const row = host.querySelector(`.kind-row[data-kind="${wanted}"]`);
    if (row && KINDS[wanted].here && fieldsFor(wanted).length) {
      row.querySelector(".kind-add").click();
    }
  }
}

function ensureSaid(body) {
  let said = body.querySelector(".kind-said");
  if (!said) {
    said = document.createElement("p");
    said.className = "hint kind-said";
    body.classList.remove("hidden");
    body.appendChild(said);
  }
  return said;
}

/** The boxes one kind needs, below its row, with its own confirm button. */
function buildAddBody(body, kind, addButton) {
  const fields = document.createElement("div");
  fields.className = "conn-fields";
  const info = KINDS[kind] || {};
  const start = {};
  for (const f of info.fields || []) if (f.default) start[f.key] = f.default;
  if (info.choices) start.base = "EUR";
  else if (info.needs) start.url = info.default_url || "";
  if (info.topic) start.topic = "#";
  buildFields(fields, kind, start);
  body.appendChild(fields);

  if (restOf(info)) {
    const hint = document.createElement("p");
    hint.className = "hint";
    hint.textContent = restOf(info);
    body.appendChild(hint);
  }

  const row = document.createElement("div");
  row.className = "field conn-apply";
  const go = document.createElement("button");
  go.type = "button";
  go.className = "primary";
  go.textContent = "Add this source";
  row.appendChild(go);
  body.appendChild(row);
  const said = document.createElement("p");
  said.className = "hint kind-said";
  body.appendChild(said);

  go.addEventListener("click", () => {
    attemptAdd(kind, readFields(fields), go, said, body, addButton);
  });
  for (const el of fields.querySelectorAll("[data-key]")) {
    el.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); go.click(); }
    });
  }
}

/** Probe, and add only if something came back.
 *
 *  A source that returns no data is not added at all. The list is meant to say
 *  where readings actually come from, and an entry that never worked would
 *  make it a list of intentions instead.
 */
async function attemptAdd(kind, fields, button, said, body, addButton) {
  said.className = "hint kind-said";
  said.textContent = "Checking...";
  button.disabled = true;
  // No number is sent. The number a new source gets is the server's to work
  // out: sending the one the page last saw is how a second weather source
  // came back numbered 1 and claimed every path the first already owned.
  const draft = entryFrom(kind, fields, 0);
  let r;
  try {
    r = await api.testConnector({ ...draft, instance: 0 });
  } catch (e) {
    r = { ok: false, detail: e.message };
  }
  button.disabled = false;
  if (!r.ok) {
    said.className = "hint warn kind-said";
    said.textContent = `${r.detail}  -  nothing was added.`;
    return;
  }
  const found = r.found || [];
  if (!found.length) {
    said.className = "hint warn kind-said";
    said.textContent = "That answered, but returned no readings, so there "
                     + "would be nothing to bind. Nothing was added.";
    return;
  }
  // Everything ticked to start with: a source is connected in order to read
  // it, and cutting a list down is quicker than building one up.
  const entry = { ...draft, instance: r.instance || 1, enabled: true,
                  mapping: {} };
  if (r.method && (KINDS[kind] || {}).fields) entry.method = r.method;
  for (const f of found) entry.mapping[f.path] = f.source;
  saved.push(entry);
  said.className = "hint ok kind-said";
  said.textContent = r.detail;
  await persist();
  notify(`${sourceName(entry)} added with ${found.length} readings`, "ok");
  if (body) {
    body.classList.add("hidden");
    body.textContent = "";
  }
  if (addButton) addButton.textContent = "Add";
  // Open the new one, so the readings to untick are on screen rather than
  // behind a twisty nobody knows to press.
  const sections = $("conn-list").querySelectorAll(".conn-src");
  const last = sections[sections.length - 1];
  if (last) last.querySelector(".twisty").click();
}

// ---------------------------------------------------------------- startup

export function initSettings(toast) {
  notify = toast;
  const dialog = $("settings-dialog");

  const open = async (wanted, prefix) => {
    const s = await api.settings();
    KINDS = s.kinds || {};
    saved = (s.connectors || []).map((c) => ({ ...c }));
    renderSaved();
    renderAddForm(wanted);
    showMissing();
    // Spec files that could not be used say why, rather than vanishing.
    api.specs().then((r) => {
      $("spec-problems").textContent = (r.problems || []).map(
        (p) => `${p.file} was not loaded: ${p.error}`).join("\n");
    }).catch(() => {});

    // Say where a monitor already is, if one is installed. Nothing is launched.
    api.findMonitor().then((m) => {
      $("settings-found").textContent = m.found.length
        ? `Found installed: ${m.found.join(", ")}`
        : "";
    }).catch(() => {});

    dialog.showModal();
    // Opened from a layer bound to a reading nothing supplies. If the source
    // it named is connected, open that one - /weather2/... means the second
    // weather source, not whichever comes first. If not, the add row for its
    // kind, which renderAddForm has already opened.
    //
    // Scrolled to here, after showModal, and not when the row is built: a
    // dialog that is not on screen yet has nothing to scroll, so the call
    // did nothing and the row was left somewhere below the fold.
    let target = null;
    if (prefix) {
      const want = prefix.toLowerCase();
      for (const section of $("conn-list").querySelectorAll(".conn-src")) {
        const title = section.querySelector("strong").textContent.toLowerCase();
        if (title.startsWith(want)) {
          section.querySelector(".twisty").click();
          target = section;
          break;
        }
      }
    }
    if (!target && wanted) {
      target = $("conn-add").querySelector(`.kind-row[data-kind="${wanted}"]`);
    }
    if (target) {
      target.scrollIntoView({ block: "center", behavior: "smooth" });
      // A moment of colour, so the eye lands on the right row of twelve.
      target.classList.add("flash");
      setTimeout(() => target.classList.remove("flash"), 1600);
    }
  };

  $("settings").addEventListener("click", () => open(null));

  // Installing a spec: checked first, then the addresses it contacts are
  // shown and the person confirms before anything is written.
  $("spec-file").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    const said = $("spec-said");
    said.className = "hint";
    let text;
    try {
      text = await file.text();
      const r = await api.installSpec(text, false);
      const where = r.hosts.length
        ? `It contacts ${r.hosts.join(", ")} on its own, and the address you give it.`
        : "It contacts only the address you give it.";
      const again = r.replaces ? ` This replaces the ${r.name} already installed.` : "";
      if (!confirm(`Install ${r.name}?\n\n${where}${again}`)) {
        said.textContent = "Nothing was installed.";
        return;
      }
      await api.installSpec(text, true);
      const s = await api.settings();
      KINDS = s.kinds || {};
      renderAddForm(r.id);
      said.className = "hint ok";
      said.textContent = `${r.name} installed. Its row is open below the search box.`;
    } catch (e) {
      said.className = "hint warn";
      said.textContent = `Not installed: ${e.message}`;
    }
  });
  document.addEventListener("turingsmart:connect", (ev) => {
    const d = ev.detail || {};
    open(d.kind || null, d.prefix || null);
  });

  $("settings-clear").addEventListener("click", async () => {
    if (!saved.length) {
      toast("there are no sources to remove", "err");
      return;
    }
    const what = saved.length === 1 ? "the one source"
                                    : `all ${saved.length} sources`;
    if (!confirm(`Remove ${what}? Readings they supply go back to showing 0.`))
      return;
    saved = [];
    await persist();
    toast("all sources removed", "ok");
  });
  $("settings-close").addEventListener("click", () => dialog.close());
}
