/** Colour picking, with alpha.
 *
 *  A native <input type=color> cannot do alpha, and the panel format is built
 *  on #rrggbbaa: translucent fills and shadows are most of what a panel is made
 *  of. So this is a hand-built picker. It stays a popover rather than a dialog
 *  because you need to watch the panel change while you drag. */

const PALETTE = [
  // A readable set for dark panels: accents, then neutrals, then states.
  "#ff8c00", "#ffb340", "#ffd166", "#50c8ff", "#2bd6a4", "#a78bfa",
  "#ff5a6a", "#ff8fa3", "#7dd3fc", "#86efac", "#fde68a", "#f0abfc",
  "#ffffff", "#dfe5f2", "#8290ab", "#3b465e", "#19203a", "#0b0e16",
];
const ALPHAS = [
  { label: "solid", a: "ff" }, { label: "75%", a: "bf" },
  { label: "50%", a: "80" }, { label: "25%", a: "40" },
  { label: "10%", a: "1a" }, { label: "clear", a: "00" },
];
const RECENT_KEY = "ts.recentColours";
const RECENT_MAX = 12;

function recents() {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY)) || []; }
  catch { return []; }
}
function remember(hex) {
  if (!hex) return;
  const list = [hex, ...recents().filter((c) => c !== hex)].slice(0, RECENT_MAX);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch { /* private mode */ }
}

// ------------------------------------------------------------- conversions
export function parseHex(str) {
  const s = String(str || "").trim().replace(/^#/, "");
  const grow = (t) => t.split("").map((c) => c + c).join("");
  let body = s;
  if (s.length === 3 || s.length === 4) body = grow(s);
  if (body.length === 6) body += "ff";
  if (!/^[0-9a-f]{8}$/i.test(body)) return null;
  return [0, 2, 4, 6].map((i) => parseInt(body.slice(i, i + 2), 16));
}

const hex2 = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");

export function toHex([r, g, b, a]) {
  return `#${hex2(r)}${hex2(g)}${hex2(b)}${a >= 255 ? "" : hex2(a)}`;
}

export function rgbToHsv(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), d = max - min;
  let h = 0;
  if (d) {
    if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6;
    else if (max === g) h = ((b - r) / d + 2) / 6;
    else h = ((r - g) / d + 4) / 6;
  }
  return [h, max ? d / max : 0, max];
}

export function hsvToRgb(h, s, v) {
  const i = Math.floor(h * 6), f = h * 6 - i;
  const p = v * (1 - s), q = v * (1 - f * s), t = v * (1 - (1 - f) * s);
  const [r, g, b] = [[v, t, p], [q, v, p], [p, v, t],
                     [p, q, v], [t, p, v], [v, p, q]][i % 6];
  return [r * 255, g * 255, b * 255];
}

/** Perceived lightness, for choosing a readable caption over a swatch. */
export function isLight([r, g, b]) {
  return (0.299 * r + 0.587 * g + 0.114 * b) > 150;
}

// ------------------------------------------------------------------ the pop
let open = null;

function closePop() {
  if (!open) return;
  open.el.remove();
  document.removeEventListener("pointerdown", open.away, true);
  document.removeEventListener("keydown", open.key, true);
  open = null;
}

function swatchGrid(colours, alpha, pick) {
  const g = document.createElement("div");
  g.className = "cp-grid";
  for (const c of colours) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cp-chip";
    b.style.setProperty("--c", c);
    b.title = c;
    b.addEventListener("click", () => {
      const rgba = parseHex(c);
      pick([rgba[0], rgba[1], rgba[2], alpha()]);
    });
    g.appendChild(b);
  }
  return g;
}

/** Open the picker under `anchor`. `onChange` fires live while dragging;
 *  `onCommit` once, when the interaction ends. */
export function openPicker(anchor, value, { onChange, onCommit, optional }) {
  closePop();
  let rgba = parseHex(value) || [255, 140, 0, 255];
  let [h, s, v] = rgbToHsv(rgba[0], rgba[1], rgba[2]);

  const el = document.createElement("div");
  el.className = "cp-pop";

  const sv = document.createElement("div");
  sv.className = "cp-sv";
  const svDot = document.createElement("i");
  sv.appendChild(svDot);

  const hue = document.createElement("div");
  hue.className = "cp-hue";
  const hueDot = document.createElement("i");
  hue.appendChild(hueDot);

  const alpha = document.createElement("div");
  alpha.className = "cp-alpha";
  const alphaDot = document.createElement("i");
  alpha.appendChild(alphaDot);

  const hexBox = document.createElement("input");
  hexBox.className = "cp-hex";
  hexBox.spellcheck = false;

  const preview = document.createElement("div");
  preview.className = "cp-preview";

  const paint = () => {
    const hx = toHex(rgba);
    sv.style.setProperty("--hue", `hsl(${h * 360} 100% 50%)`);
    svDot.style.left = `${s * 100}%`;
    svDot.style.top = `${(1 - v) * 100}%`;
    hueDot.style.left = `${h * 100}%`;
    alpha.style.setProperty("--solid", `rgb(${rgba[0]} ${rgba[1]} ${rgba[2]})`);
    alphaDot.style.left = `${(rgba[3] / 255) * 100}%`;
    preview.style.setProperty("--c", hx);
    if (document.activeElement !== hexBox) hexBox.value = hx;
  };

  const push = (commit) => {
    paint();
    const hx = toHex(rgba);
    onChange?.(hx);
    if (commit) { remember(hx); onCommit?.(hx); }
  };

  // One drag handler for all three strips: press, move, release.
  const dragger = (node, fn) => {
    let down = false;
    const at = (ev) => {
      const r = node.getBoundingClientRect();
      fn(Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)),
         Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height)));
    };
    node.addEventListener("pointerdown", (ev) => {
      down = true; node.setPointerCapture(ev.pointerId); at(ev); push(false);
      ev.preventDefault();
    });
    node.addEventListener("pointermove", (ev) => { if (down) { at(ev); push(false); } });
    node.addEventListener("pointerup", () => { if (down) { down = false; push(true); } });
  };

  dragger(sv, (x, y) => {
    s = x; v = 1 - y;
    const [r, g, b] = hsvToRgb(h, s, v);
    rgba = [r, g, b, rgba[3]];
  });
  dragger(hue, (x) => {
    h = x;
    const [r, g, b] = hsvToRgb(h, s, v);
    rgba = [r, g, b, rgba[3]];
  });
  dragger(alpha, (x) => { rgba = [rgba[0], rgba[1], rgba[2], x * 255]; });

  hexBox.addEventListener("input", () => {
    const got = parseHex(hexBox.value);
    if (!got) return;
    rgba = got;
    [h, s, v] = rgbToHsv(rgba[0], rgba[1], rgba[2]);
    push(false);
  });
  hexBox.addEventListener("change", () => push(true));

  const pick = (next) => {
    rgba = next;
    [h, s, v] = rgbToHsv(rgba[0], rgba[1], rgba[2]);
    push(true);
  };

  const alphaRow = document.createElement("div");
  alphaRow.className = "cp-alphas";
  for (const { label, a } of ALPHAS) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "mini"; b.textContent = label;
    b.title = `Set opacity to ${label}`;
    b.addEventListener("click", () => pick([rgba[0], rgba[1], rgba[2], parseInt(a, 16)]));
    alphaRow.appendChild(b);
  }

  const label = (t) => {
    const d = document.createElement("div");
    d.className = "cp-label";
    d.textContent = t;
    return d;
  };

  el.append(sv, hue, alpha, preview, hexBox, label("opacity"), alphaRow,
            label("palette"), swatchGrid(PALETTE, () => rgba[3], pick));

  const recent = recents();
  if (recent.length) {
    el.append(label("recent"), swatchGrid(recent, () => rgba[3], pick));
  }

  if (optional) {
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "mini cp-clear";
    clear.textContent = "no colour";
    clear.addEventListener("click", () => { closePop(); onCommit?.(undefined); });
    el.appendChild(clear);
  }

  document.body.appendChild(el);
  const r = anchor.getBoundingClientRect();
  const w = el.offsetWidth, hgt = el.offsetHeight;
  // Keep it on screen: flip above or shift left rather than running off.
  el.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.left))}px`;
  el.style.top = r.bottom + hgt + 8 > window.innerHeight && r.top - hgt - 6 > 0
    ? `${r.top - hgt - 6}px`
    : `${r.bottom + 6}px`;

  paint();

  const away = (ev) => { if (!el.contains(ev.target) && !anchor.contains(ev.target)) closePop(); };
  const key = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); closePop(); } };
  document.addEventListener("pointerdown", away, true);
  document.addEventListener("keydown", key, true);
  open = { el, away, key };
}

export { closePop as closeColourPicker };
