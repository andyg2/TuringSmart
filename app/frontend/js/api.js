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
  frame: (panel, phase, liveClock = true, page = 0) =>
    post("/api/frame", { panel, phase, live_clock: liveClock, page }),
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
  settings: () => req("/api/settings"),
  // req passes options straight to fetch, so the body must be encoded here.
  putSettings: (body) =>
    req("/api/settings", { method: "PUT", headers: JSON_HEADERS,
                           body: JSON.stringify(body) }),
  testConnector: (entry) =>
    post("/api/settings/test", { ...entry, suggest: true }),
  findMonitor: () => req("/api/settings/monitor"),
  specs: () => req("/api/settings/specs"),
  installSpec: (text, confirm = false) => post("/api/settings/specs", { text, confirm }),
  recommend: () => req("/api/settings/recommend"),
  push: (panel, phase, brightness = 50, forceFull = false) =>
    post("/api/device/push", { panel, phase, brightness, force_full: forceFull }),
  startExport: (panel, name, consoleWindow, readableCredentials = false) =>
    post("/api/export", { panel, name, console: consoleWindow,
                          readable_credentials: readableCredentials }),
  exportStatus: () => req("/api/export"),
  releaseDevice: () => post("/api/device/release", {}),

  // --------------------------------------------------------------- library
  library: () => req("/api/library"),
  uploadImage: (file) => {
    const body = new FormData();
    body.append("file", file, file.name);
    // No Content-Type header: the browser must set the multipart boundary.
    return req("/api/library", { method: "POST", body });
  },
  deleteImage: (name) =>
    req(`/api/library/${encodeURIComponent(name)}`, { method: "DELETE" }),
  formatPreview: (spec, path, phase = 0) => {
    const q = new URLSearchParams({ spec, phase: String(phase) });
    if (path) q.set("path", path);
    return req(`/api/format?${q}`);
  },
  cost: (panel, phase = 0) => post("/api/cost", { panel, phase, ticks: 6 }),
  thumbUrl: (name) => `/api/library/${encodeURIComponent(name)}/thumb`,
  imageUrl: (name) => `/api/library/${encodeURIComponent(name)}/full`,
};
