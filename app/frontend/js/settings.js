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

const $ = (id) => document.getElementById(id);

let KINDS = {};
let probed = null;        // the last successful test
let chosen = {};          // path -> sensor_id, as confirmed on this page
let dirty = false;

function setDirty(on) {
  dirty = on;
  $("settings-save").disabled = !on;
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

function renderMapping(suggested) {
  const box = $("conn-mapping");
  box.innerHTML = "";
  if (!suggested || !Object.keys(suggested).length) {
    box.innerHTML = `<p class="hint">No readings this project uses were recognised ` +
      `among those sensors. You can still save the connector, but nothing will ` +
      `be filled from it.</p>`;
    return;
  }

  const h = document.createElement("h3");
  h.textContent = "What to take from it";
  box.appendChild(h);

  const note = document.createElement("p");
  note.className = "hint";
  note.textContent =
    "These are guesses. Check each one: a machine usually reports several " +
    "temperatures, and the wrong one looks perfectly believable on a panel.";
  box.appendChild(note);

  for (const [path, pick] of Object.entries(suggested)) {
    const row = document.createElement("div");
    row.className = "field";

    const label = document.createElement("label");
    label.textContent = path;
    row.appendChild(label);

    const sel = document.createElement("select");
    const options = [
      { sensor_id: pick.sensor_id, name: pick.name, where: pick.where,
        value: pick.value, unit: pick.unit },
      ...pick.alternatives,
    ];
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

    sel.value = pick.sensor_id;
    chosen[path] = { sensor_id: pick.sensor_id, unit: pick.unit };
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

async function test() {
  const result = $("conn-result");
  result.className = "hint";
  result.textContent = "Testing...";
  try {
    const r = await api.testConnector($("conn-kind").value, $("conn-url").value.trim());
    probed = r.ok ? r : null;
    result.className = r.ok ? "hint ok" : "hint warn";
    result.textContent = r.detail;
    chosen = {};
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

async function save(toast) {
  const body = {
    monitor_path: "",
    connectors: Object.keys(chosen).length || probed
      ? [{ kind: $("conn-kind").value, url: $("conn-url").value.trim(),
           enabled: true, mapping: chosen }]
      : [],
  };
  try {
    await api.putSettings(body);
    setDirty(false);
    toast("settings saved", "ok");
    await showMissing();
  } catch (e) {
    toast(e.message, "err");
  }
}

export function initSettings(toast) {
  const dialog = $("settings-dialog");

  $("settings").addEventListener("click", async () => {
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

    const existing = (s.connectors || [])[0];
    kindSel.value = existing?.kind || "lhm-web";
    $("conn-url").value = existing?.url || KINDS[kindSel.value]?.default_url || "";
    $("conn-hint").textContent = KINDS[kindSel.value]?.hint || "";
    $("conn-result").textContent = existing
      ? "Saved. Press Test to check it is still reachable."
      : "";
    chosen = existing?.mapping || {};
    $("conn-mapping").innerHTML = "";
    setDirty(false);

    showMissing();

    // Say where a monitor already is, if one is installed. Nothing is launched.
    api.findMonitor().then((m) => {
      $("settings-found").textContent = m.found.length
        ? `Found installed: ${m.found.join(", ")}`
        : "";
    }).catch(() => {});

    dialog.showModal();
  });

  $("conn-kind").addEventListener("change", () => {
    const info = KINDS[$("conn-kind").value] || {};
    $("conn-hint").textContent = info.hint || "";
    if (info.default_url) $("conn-url").value = info.default_url;
    $("conn-result").textContent = "";
    $("conn-mapping").innerHTML = "";
    setDirty(false);
  });

  $("conn-test").addEventListener("click", test);
  $("conn-url").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); test(); }
  });
  $("settings-save").addEventListener("click", () => save(toast));
  $("settings-clear").addEventListener("click", async () => {
    chosen = {}; probed = null;
    await api.putSettings({ connectors: [], monitor_path: "" });
    $("conn-mapping").innerHTML = "";
    $("conn-result").textContent = "";
    setDirty(false);
    toast("connector removed", "ok");
    showMissing();
  });
  $("settings-close").addEventListener("click", () => {
    if (dirty && !confirm("Close without saving the connector?")) return;
    dialog.close();
  });
}
