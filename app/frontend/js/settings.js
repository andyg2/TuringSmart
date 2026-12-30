/**
 * The settings page: connecting a hardware monitor.
 *
 * The flow is test-then-save on purpose. A connector that cannot be reached is
 * the normal state while you are setting one up, so the page has to be able to
 * say what is wrong without first saving something broken. And the mapping is
 * always shown for confirmation rather than applied silently: a machine reports
 * several temperatures, and the wrong one reads like a plausible CPU figure
 * that nobody notices is wrong.
 */
import { api } from "./api.js";
import { state } from "./store.js";
import { updateSensors } from "./controls.js";

const $ = (id) => document.getElementById(id);

let KINDS = {};
let probed = null;        // the last successful test
let chosen = {};          // path -> sensor_id, as confirmed on this page
let dirty = false;

function setDirty(on) {
  dirty = on;
  $("conn-save").disabled = !on;
}

/** Readings this machine cannot supply, so the page opens on the real problem. */
async function showMissing() {
  const box = $("settings-missing");
  try {
    const s = await api.sensors();
    const missing = s.unavailable || [];
    if (!missing.length) {
      box.className = "note ok";
      box.textContent = "Every reading this project knows about is available on this machine.";
      return;
    }
    box.className = "note";
    box.innerHTML =
      `<strong>${missing.length} readings are not available on this machine</strong>` +
      `<br>${missing.join(", ")}` +
      `<br><span class="dim">A panel bound to one of these shows 0 on the screen, ` +
      `however good it looks in the editor.</span>`;
  } catch {
    box.textContent = "";
  }
}

/** What actually works here, probed rather than guessed.
 *
 * Probing is the only honest test: a program being installed says nothing about
 * whether it is running or whether its shared memory is switched on, and a
 * recommendation made from the installed list would suggest things that then
 * fail, which is worse than suggesting nothing.
 */
async function renderRecommendations(onUse) {
  const box = $("settings-recommend");
  box.textContent = "Checking what this machine can read...";
  let r;
  try {
    r = await api.recommend();
  } catch {
    box.textContent = "";
    return;
  }
  box.innerHTML = "";

  for (const o of r.options) {
    const row = document.createElement("div");
    row.className = o.ok ? "rec ok" : "rec";

    const head = document.createElement("div");
    head.className = "rec-head";
    head.innerHTML = `<strong>${o.label}</strong>` +
      (o.ok ? ` <span class="tag">works now</span>` : ` <span class="dim">not available</span>`);
    row.appendChild(head);

    const detail = document.createElement("p");
    detail.className = "hint";
    detail.textContent = o.detail;
    row.appendChild(detail);

    if (o.ok) {
      const fills = document.createElement("p");
      fills.className = "hint ok";
      fills.textContent = o.fills.length
        ? `Would fill: ${o.fills.join(", ")}`
        : "Reachable, but nothing it reports matches a reading this project uses.";
      row.appendChild(fills);

      if (o.fills.length) {
        const use = document.createElement("button");
        use.textContent = `Use ${o.label}`;
        use.addEventListener("click", () => onUse(o.kind));
        row.appendChild(use);
      }
    }
    box.appendChild(row);
  }

  if (r.installed.length) {
    const inst = document.createElement("p");
    inst.className = "hint";
    inst.innerHTML = "<strong>Already installed here:</strong> " + r.installed
      .map((i) => `${i.label} - ${i.note}`).join("<br>");
    box.appendChild(inst);
  }
}


// The last probe's guesses, kept so the list can be narrowed as ticks change.
let suggestions = null;

/** Which of the ticked readings fill a standard slot.
 *
 *  This is not the same question as which readings to collect, and that is why
 *  it survives alongside the tick list. Ticking gives a reading a name of its
 *  own, custom.weather_temperature_2m. A panel does not bind to that: every
 *  example here binds weather.temperature, and a panel built against Core Temp
 *  binds cpu.temperature and then works on a machine running HWiNFO instead.
 *  Standard names are what makes a panel portable, and what makes the question
 *  "which of these four temperatures is the processor" worth asking at all.
 *
 *  Only ticked readings are offered. Untick the temperature and keep only the
 *  wind, and a guess at weather.temperature is a guess at a reading that is no
 *  longer being collected.
 */
function renderMapping(suggested) {
  if (suggested !== undefined) suggestions = suggested;
  const box = $("conn-mapping");
  box.innerHTML = "";
  if (!suggestions) return;

  const live = {};
  for (const [path, pick] of Object.entries(suggestions)) {
    const options = [pick, ...(pick.alternatives || [])]
      .filter((o) => !found.length || picked.has(o.sensor_id));
    if (options.length) live[path] = { ...pick, options };
    else delete chosen[path];
  }

  if (!Object.keys(live).length) {
    box.innerHTML = `<p class="hint">None of the readings you are collecting ` +
      `fill a reading this project already knows by name, so they will be ` +
      `bound by their own names.</p>`;
    return;
  }

  const h = document.createElement("h3");
  h.textContent = "Also fill these standard readings";
  box.appendChild(h);

  const note = document.createElement("p");
  note.className = "hint";
  note.textContent =
    "Panels bind to these names, so a panel using one works on any machine "
    + "with a source that fills it. The choices are guesses: check each, "
    + "because a machine usually reports several temperatures and the wrong "
    + "one looks perfectly believable on a panel.";
  box.appendChild(note);

  for (const [path, pick] of Object.entries(live)) {
    const row = document.createElement("div");
    row.className = "field";

    const label = document.createElement("label");
    label.textContent = path;
    row.appendChild(label);

    const sel = document.createElement("select");
    const options = pick.options;
    for (const o of options) {
      const opt = document.createElement("option");
      opt.value = o.sensor_id;
      const reading = `${Math.round(o.value * 10) / 10}${o.unit || ""}`;
      opt.textContent = `${o.name}  -  ${o.where}  -  reads ${reading}`;
      sel.appendChild(opt);
    }
    const none = document.createElement("option");
    none.value = "";
    none.textContent = "(do not take this reading from the monitor)";
    sel.appendChild(none);

    // Keep an earlier choice where it is still on offer, so narrowing the
    // ticks does not silently undo a correction already made here.
    const kept = chosen[path] && options.some(
      (o) => o.sensor_id === chosen[path].sensor_id);
    sel.value = kept ? chosen[path].sensor_id : options[0].sensor_id;
    chosen[path] = { sensor_id: sel.value, unit: pick.unit };
    sel.addEventListener("change", () => {
      if (!sel.value) delete chosen[path];
      else {
        const hit = options.find((o) => o.sensor_id === sel.value);
        chosen[path] = { sensor_id: sel.value, unit: pick.unit || hit?.unit || "" };
      }
      setDirty(true);
    });
    row.appendChild(sel);

    if (!pick.confident) {
      const warn = document.createElement("p");
      warn.className = "hint warn";
      warn.textContent = "More than one sensor fits this equally well, so this " +
        "guess is weak. Worth checking against the monitor itself.";
      row.appendChild(warn);
    }
    box.appendChild(row);
  }
}

/** Switch to a recommended connector and test it straight away.
 *
 * One press rather than three: pick the kind, fill the address, test. The
 * mapping still has to be confirmed, because that is the step where a wrong
 * guess becomes a believable wrong number.
 */
async function useKind(kind) {
  $("conn-kind").value = kind;
  const info = KINDS[kind] || {};
  $("conn-hint").textContent = info.hint || "";
  $("conn-url").value = info.default_url || "";
  showUrlField();
  await test();
}


/** Show only the boxes this connector has any use for.
 *
 *  A connector that reads shared memory has nothing to address; one that reads
 *  the weather wants coordinates rather than a URL; Home Assistant wants a
 *  token and Prometheus a query. Showing all of them at once would make every
 *  connector look harder to set up than it is.
 */
/** Split "GBP: USD, EUR" into a base and the codes ticked against it. */
function splitCurrencies(value) {
  const raw = (value || "").toUpperCase();
  const [head, tail] = raw.includes(":")
    ? [raw.slice(0, raw.indexOf(":")), raw.slice(raw.indexOf(":") + 1)]
    : [raw, ""];
  const codes = tail.replace(/,/g, " ").split(/\s+/).filter(Boolean);
  return { base: head.trim(), codes };
}

/** The base currency to pick, and the rates to tick against it.
 *
 *  The base is left out of the list: a currency is worth exactly one of
 *  itself, so a row for it would read 1 and tell nobody anything.
 */
function paintChoices(info, chosenCodes, base) {
  const baseSel = $("conn-base");
  const all = info.choices || [];
  if (baseSel.options.length !== all.length) {
    baseSel.textContent = "";
    for (const c of all) {
      const o = document.createElement("option");
      o.value = c.code;
      o.textContent = `${c.code} - ${c.name}`;
      baseSel.appendChild(o);
    }
  }
  if (base) baseSel.value = base;

  baseSel.dataset.was = baseSel.value;
  const picked = new Set(chosenCodes);
  const host = $("conn-choices");
  host.textContent = "";
  for (const c of all) {
    if (c.code === baseSel.value) continue;      // never against itself
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = c.code;
    box.checked = picked.has(c.code);
    box.addEventListener("change", () => setDirty(true));
    const code = document.createElement("code");
    code.textContent = c.code;
    const name = document.createElement("span");
    name.textContent = c.name;
    label.appendChild(box);
    label.appendChild(code);
    label.appendChild(name);
    host.appendChild(label);
  }
}

function tickedCurrencies() {
  return [...$("conn-choices").querySelectorAll("input:checked")]
    .map((b) => b.value);
}

function showUrlField() {
  const kind = $("conn-kind").value;
  const info = KINDS[kind] || {};
  const picks = Boolean(info.choices);
  // The typed address and the picker are two ways to say the same thing, so
  // only one of them is ever on screen.
  $("conn-url-field").style.display = info.needs && !picks ? "" : "none";
  $("conn-base-field").className = `field${picks ? "" : " hidden"}`;
  $("conn-choices-field").className = `field${picks ? "" : " hidden"}`;
  if (picks && !$("conn-choices").children.length) {
    const { base, codes } = splitCurrencies(
      $("conn-url").value || info.default_url);
    paintChoices(info, codes, base);
  }
  $("conn-url-label").textContent =
    info.needs === "coords" ? "Latitude, longitude"
    : info.needs === "currencies" ? "Currencies"
    : info.needs === "namespace" ? "Namespace"
    : "Address";
  $("conn-url").placeholder =
    info.needs === "coords" ? "51.5, -0.13"
    : info.needs === "currencies" ? "GBP: USD, EUR, JPY"
    : (info.default_url || "");
  $("conn-token-field").className = `field${info.token ? "" : " hidden"}`;
  $("conn-query-field").className = `field${info.query ? "" : " hidden"}`;
  $("conn-topic-field").className = `field${info.topic ? "" : " hidden"}`;
}

/** Everything the current connector needs, as the API wants it. */
function connectorEntry() {
  const kind = $("conn-kind").value;
  const info = KINDS[kind] || {};
  // A connector with nothing to address does not get an address. Keeping one
  // meant a Core Temp saved after a weather source carried the coordinates
  // left in the box, which made it look like a different source from the Core
  // Temp already in the list, so both were saved and both were read.
  const entry = { kind, url: info.needs ? $("conn-url").value.trim() : "" };
  if (info.choices) {
    entry.url = `${$("conn-base").value}: ${tickedCurrencies().join(", ")}`;
  }
  if (info.token) entry.token = $("conn-token").value;
  if (info.query) entry.query = $("conn-query").value.trim();
  if (info.topic) entry.topic = $("conn-topic").value.trim() || "#";
  return entry;
}


async function test() {
  const result = $("conn-result");
  result.className = "hint";
  result.textContent = "Testing...";
  try {
    const r = await api.testConnector(connectorEntry());
    probed = r.ok ? r : null;
    result.className = r.ok ? "hint ok" : "hint warn";
    result.textContent = r.detail;
    chosen = {};
    found = r.ok ? (r.found || []) : [];
    // Everything ticked on a first look: a source was connected in order to
    // read it, so collecting all of it is the better guess, and cutting a list
    // down is quicker than building one up.
    const already = editing >= 0 ? Object.values(saved[editing].mapping || {}) : [];
    picked = already.length
      ? new Set(found.filter((f) => already.includes(f.source)).map((f) => f.source))
      : new Set(found.map((f) => f.source));
    $("conn-found-filter").value = "";
    renderFound();
    renderMapping(r.ok ? r.suggested : null);
    setDirty(Boolean(r.ok));
  } catch (e) {
    probed = null;
    result.className = "hint warn";
    result.textContent = e.message;
    renderMapping(null);
    setDirty(false);
  }
}

/** Connectors already saved, which the form edits one of at a time.
 *
 *  Several at once is the normal case rather than an advanced one: a hardware
 *  monitor reads the processor, a weather service reads outside, and a Home
 *  Assistant reads the tank in the garden. No one source has all three, so a
 *  page that kept only the last one saved would make most of these useless.
 */
let saved = [];
let editing = -1;          // index into `saved`, or -1 for a new one

function describe(entry) {
  const info = KINDS[entry.kind] || {};
  const fills = Object.keys(entry.mapping || {});
  const where = entry.url ? ` - ${entry.url}` : "";
  return { label: (info.label || entry.kind) + where, fills };
}

/** The list of saved connectors, above the form that edits one. */
function renderSaved(toast) {
  const host = $("conn-list");
  host.textContent = "";
  if (!saved.length) {
    host.className = "conn-list empty-list";
    host.textContent = "No sources connected yet.";
    return;
  }
  host.className = "conn-list";
  saved.forEach((entry, i) => {
    const { label, fills } = describe(entry);
    const row = document.createElement("div");
    row.className = "conn-row" + (i === editing ? " editing" : "")
                  + (entry.enabled === false ? " off" : "");

    const on = document.createElement("input");
    on.type = "checkbox";
    on.checked = entry.enabled !== false;
    on.title = "Use this source";
    on.addEventListener("change", async () => {
      saved[i].enabled = on.checked;
      await persist(toast);
    });

    const text = document.createElement("div");
    text.className = "conn-row-text";
    const strong = document.createElement("strong");
    strong.textContent = label;
    const small = document.createElement("span");
    small.textContent = fills.length
      ? `supplies ${fills.join(", ")}`
      : "supplies nothing yet";
    text.appendChild(strong);
    text.appendChild(small);

    const edit = document.createElement("button");
    edit.textContent = "Edit";
    edit.addEventListener("click", () => loadIntoForm(i));

    const remove = document.createElement("button");
    remove.className = "danger";
    remove.textContent = "Remove";
    remove.addEventListener("click", async () => {
      if (!confirmRemoval(entry)) return;
      saved.splice(i, 1);
      if (editing === i) { editing = -1; clearForm(); }
      else if (editing > i) editing -= 1;
      await persist(toast);
    });

    row.appendChild(on);
    row.appendChild(text);
    row.appendChild(edit);
    row.appendChild(remove);
    host.appendChild(row);
  });
}

// Everything the last test found, and which of them to collect.
let found = [];
let picked = new Set();

/** Show what the source returned, as a list to tick.
 *
 *  A response can carry hundreds of values - a Home Assistant with every light
 *  in the house, a Prometheus with a series per disk - and only the person
 *  looking at it knows which three belong on a panel. So nothing is assumed:
 *  everything found is listed, with the value it has right now, because a name
 *  alone is often not enough to tell which of four similar readings is wanted.
 */
function renderFound(filter = "") {
  const host = $("conn-found");
  const note = $("conn-found-note");
  $("conn-found-field").className = `field${found.length ? "" : " hidden"}`;
  host.textContent = "";
  if (!found.length) { note.textContent = ""; return; }

  const needle = filter.trim().toLowerCase();
  const shown = needle
    ? found.filter((f) => `${f.source} ${f.path} ${f.name}`.toLowerCase()
                            .includes(needle))
    : found;

  if (!shown.length) {
    const p = document.createElement("div");
    p.className = "nothing";
    p.textContent = `Nothing matches "${filter.trim()}".`;
    host.appendChild(p);
  }

  for (const f of shown) {
    const row = document.createElement("label");
    row.className = "found-row";

    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = picked.has(f.source);
    box.addEventListener("change", () => {
      if (box.checked) picked.add(f.source); else picked.delete(f.source);
      note.textContent = summary();
      // A reading that is no longer collected cannot fill a standard slot.
      renderMapping();
      setDirty(true);
    });

    const where = document.createElement("div");
    where.className = "found-where";
    where.textContent = f.source;
    const as = document.createElement("em");
    as.className = "found-as";
    as.textContent = `binds as ${f.path}`;
    where.appendChild(as);

    const value = document.createElement("div");
    value.className = "found-value";
    value.textContent = f.text
      ? f.text
      : `${Math.round(f.value * 1000) / 1000}${f.unit || ""}`;

    row.appendChild(box);
    row.appendChild(where);
    row.appendChild(value);
    host.appendChild(row);
  }
  note.textContent = summary(needle ? shown.length : 0);
}

function summary(filtered = 0) {
  const n = picked.size;
  const of = `${n} of ${found.length} collected`;
  return filtered ? `${of}  -  showing ${filtered}` : of;
}

/** Readings this source supplies that the open panel is actually using. */
function bindingsAtRisk(entry) {
  const supplied = new Set(Object.keys(entry.mapping || {}));
  if (!supplied.size || !state.panel) return [];
  const used = new Set();
  for (const layer of state.panel.layers || []) {
    if (layer.bind && supplied.has(layer.bind)) used.add(layer.bind);
  }
  return [...used].sort();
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
  const { label } = describe(entry);
  const name = label.split(" - ")[0];
  return confirm(
    `Removing ${name} will remove the data bindings for `
    + `${at_risk.join(", ")}.\n\n`
    + `${at_risk.length === 1 ? "That layer reads" : "Those layers read"} 0 `
    + `until something else supplies ${at_risk.length === 1 ? "it" : "them"}.`);
}

function loadIntoForm(i) {
  const entry = saved[i];
  editing = i;
  $("conn-kind").value = entry.kind;
  $("conn-url").value = entry.url || "";
  if (KINDS[entry.kind]?.choices) {
    const { base, codes } = splitCurrencies(entry.url);
    paintChoices(KINDS[entry.kind], codes, base);
  }
  $("conn-token").value = entry.token || "";
  $("conn-query").value = entry.query || "";
  $("conn-topic").value = entry.topic || "";
  $("conn-hint").textContent = KINDS[entry.kind]?.hint || "";
  chosen = { ...(entry.mapping || {}) };
  showUrlField();
  renderMapping(null);
  $("conn-save").textContent = "Save changes";
}

function clearForm() {
  editing = -1;
  chosen = {};
  probed = null;
  found = [];
  picked = new Set();
  renderFound();
  $("conn-result").textContent = "";
  renderMapping(null);
  $("conn-save").textContent = "Add this source";
}

async function persist(toast) {
  try {
    await api.putSettings({ monitor_path: "", connectors: saved });
    setDirty(false);
    await showMissing();
    // Take the readings again: what a source supplies only becomes bindable
    // once it is actually working, so the picker has to be told.
    try {
      const fresh = await api.sensors();
      updateSensors(fresh.paths, fresh.offers || []);
    } catch { /* the picker keeps the list it had */ }
    renderSaved(toast);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function save(toast) {
  if (!Object.keys(chosen).length && !probed) {
    toast("test the source first, then pick what it supplies", "err");
    return;
  }
  // The readings ticked in the list join the ones matched to known paths. A
  // known path wins where both name the same reading: cpu.temperature is what
  // a panel binds to, and a second name for the same number would be a second
  // way to say the same thing.
  // A reading filling a standard slot is saved under that name only. Saving
  // it under both would read the same number twice, offer two bindings that
  // can never disagree, and make the panel's choice of name arbitrary.
  const standard = new Set(
    Object.values(chosen).map((c) => (c && c.sensor_id) || c));
  const fromList = {};
  for (const f of found) {
    if (picked.has(f.source) && !standard.has(f.source)) {
      fromList[f.path] = f.source;
    }
  }
  const mapping = { ...fromList, ...chosen };
  const entry = { ...connectorEntry(), enabled: true, mapping };
  // Replacing rather than appending when editing, or pressing Save twice
  // would quietly leave two copies of the same source both being read.
  //
  // The same check catches adding a source that is already in the list: two
  // Core Temps read the same shared memory and fill the same paths, so the
  // second silently decides what the panel shows and the list stops being a
  // description of where the readings come from.
  const same = saved.findIndex((c, i) => i !== editing
    && c.kind === entry.kind && (c.url || "") === (entry.url || ""));
  if (editing >= 0) {
    saved[editing] = { ...saved[editing], ...entry };
    if (same >= 0) saved.splice(same, 1);
  } else if (same >= 0) {
    saved[same] = { ...saved[same], ...entry };
    toast("that source was already connected, so it was updated", "ok");
  } else {
    saved.push(entry);
  }
  editing = -1;
  await persist(toast);
  clearForm();
  toast("settings saved", "ok");
}

export function initSettings(toast) {
  const dialog = $("settings-dialog");

  const open = async (wanted) => {
    const s = await api.settings();
    KINDS = s.kinds || {};

    const kindSel = $("conn-kind");
    kindSel.innerHTML = "";
    for (const [kind, info] of Object.entries(KINDS)) {
      const o = document.createElement("option");
      o.value = kind;
      o.textContent = info.label;
      kindSel.appendChild(o);
    }

    saved = (s.connectors || []).map((c) => ({ ...c }));
    editing = -1;
    kindSel.value = KINDS.coretemp ? "coretemp" : Object.keys(KINDS)[0];
    $("conn-url").value = KINDS[kindSel.value]?.default_url || "";
    $("conn-token").value = "";
    $("conn-query").value = "";
    $("conn-topic").value = "";
    $("conn-hint").textContent = KINDS[kindSel.value]?.hint || "";
    showUrlField();
    $("conn-result").textContent = "";
    chosen = {};
    probed = null;
    $("conn-mapping").innerHTML = "";
    $("conn-save").textContent = "Add this source";
    renderSaved(toast);
    setDirty(false);

    showMissing();
    renderRecommendations(useKind);

    // Say where a monitor already is, if one is installed. Nothing is launched.
    api.findMonitor().then((m) => {
      $("settings-found").textContent = m.found.length
        ? `Found installed: ${m.found.join(", ")}`
        : "";
    }).catch(() => {});

    // Opened from the picker rather than the toolbar: start on the connector
    // whose readings were being looked for, so the answer to "where did the
    // exchange rates go" is one click rather than a hunt through a list.
    if (wanted && KINDS[wanted]) {
      kindSel.value = wanted;
      kindSel.dispatchEvent(new Event("change"));
    }
    dialog.showModal();
  };

  $("settings").addEventListener("click", () => open(null));
  document.addEventListener("turingsmart:connect", (ev) => {
    open(ev.detail && ev.detail.kind ? ev.detail.kind : null);
  });

  $("conn-kind").addEventListener("change", () => {
    const info = KINDS[$("conn-kind").value] || {};
    $("conn-hint").textContent = info.hint || "";
    // Always, not just when there is a default: a leftover address from the
    // previous kind is never right for this one.
    $("conn-url").value = info.default_url || "";
    if (info.choices) {
      // Everything ticked to start with, which is what someone adding a rates
      // source almost always wants and is quicker to cut down than build up.
      const { base, codes } = splitCurrencies(info.default_url);
      paintChoices(info, codes, base);
    } else {
      $("conn-choices").textContent = "";
    }
    showUrlField();
    $("conn-result").textContent = "";
    $("conn-mapping").innerHTML = "";
    setDirty(false);
  });

  // Changing the base repaints the list, because the new base has to come out
  // of it and the old one has to go back in. What was ticked is kept.
  $("conn-base").addEventListener("change", () => {
    const info = KINDS[$("conn-kind").value] || {};
    // The currency that was the base rejoins the list ticked. It was not
    // unticked by anyone - it was simply not offered - so coming back off
    // would quietly drop a rate the panel had been showing.
    //
    // Read from the element rather than a variable captured at startup: the
    // dropdown is empty until a rates connector is chosen, so anything
    // remembered before that is the empty string.
    const was = $("conn-base").dataset.was || "";
    const keep = tickedCurrencies();
    if (was && was !== $("conn-base").value) keep.push(was);
    paintChoices(info, keep, $("conn-base").value);
    setDirty(true);
  });

  const tickAll = (on) => () => {
    for (const box of $("conn-choices").querySelectorAll("input"))
      box.checked = on;
    setDirty(true);
  };
  $("conn-choices-all").addEventListener("click", tickAll(true));
  $("conn-choices-none").addEventListener("click", tickAll(false));

  // Select all and deselect all act on what the filter is showing, not on
  // everything found: filtering to "temp" and pressing select all plainly
  // means those, and having it tick four hundred other readings as well would
  // be the opposite of what was asked.
  const tickFound = (on) => () => {
    const needle = $("conn-found-filter").value.trim().toLowerCase();
    for (const f of found) {
      const hit = !needle
        || `${f.source} ${f.path} ${f.name}`.toLowerCase().includes(needle);
      if (!hit) continue;
      if (on) picked.add(f.source); else picked.delete(f.source);
    }
    renderFound($("conn-found-filter").value);
    renderMapping();
    setDirty(true);
  };
  $("conn-found-all").addEventListener("click", tickFound(true));
  $("conn-found-none").addEventListener("click", tickFound(false));
  $("conn-found-filter").addEventListener("input", (ev) => {
    renderFound(ev.target.value);
  });

  $("conn-test").addEventListener("click", test);
  $("conn-url").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); test(); }
  });
  $("conn-save").addEventListener("click", () => save(toast));
  $("settings-clear").addEventListener("click", async () => {
    // This empties the whole list, not the one in the form. It used to say
    // "Remove connector" and take every source without asking, which was
    // survivable when there could only be one and is not now.
    if (!saved.length) {
      toast("there are no sources to remove", "err");
      return;
    }
    const what = saved.length === 1 ? "the one source"
                                    : `all ${saved.length} sources`;
    if (!confirm(`Remove ${what}? Readings they supply go back to showing 0.`))
      return;
    saved = [];
    clearForm();
    $("conn-mapping").innerHTML = "";
    await persist(toast);
    toast("all sources removed", "ok");
  });
  $("settings-close").addEventListener("click", () => {
    if (dirty && !confirm("Close without saving the connector?")) return;
    dialog.close();
  });
}
