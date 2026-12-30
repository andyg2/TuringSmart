const JSON_HEADERS = { "Content-Type": "application/json" };

async function req(url, opts = {}) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch { /* non-JSON error body */ }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

const post = (url, body) =>
  req(url, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });

export const api = {
  frame: (panel, phase, liveClock = true) =>
    post("/api/frame", { panel, phase, live_clock: liveClock }),
  sensors: () => req("/api/sensors"),
  fonts: () => req("/api/fonts"),
  sizes: () => req("/api/sizes"),
  examples: () => req("/api/examples"),
  example: (name) => req(`/api/examples/${encodeURIComponent(name)}`),
  panels: () => req("/api/panels"),
  loadPanel: (name) => req(`/api/panels/${encodeURIComponent(name)}`),
  savePanel: (name, panel) =>
    req(`/api/panels/${encodeURIComponent(name)}`, {
      method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ panel }),
    }),
  deletePanel: (name) =>
    req(`/api/panels/${encodeURIComponent(name)}`, { method: "DELETE" }),
  device: () => req("/api/device"),
  push: (panel, phase, brightness = 50, forceFull = false) =>
    post("/api/device/push", { panel, phase, brightness, force_full: forceFull }),
  startExport: (panel, name, consoleWindow) =>
    post("/api/export", { panel, name, console: consoleWindow }),
  exportStatus: () => req("/api/export"),
  releaseDevice: () => post("/api/device/release", {}),
};
