/** Starting points, shown as panels rather than as filenames.
 *
 *  A list of yaml names tells you nothing about what a panel looks like, and
 *  the fastest way to learn what this editor can do is to open something that
 *  already works and take it apart. */
import { api } from "./api.js";
import { categories, matches } from "./galleryfilter.js";

const dialog = document.getElementById("gallery-dialog");
const grid = document.getElementById("gallery-grid");
const search = document.getElementById("gallery-search");
const category = document.getElementById("gallery-category");
const count = document.getElementById("gallery-count");

// Each card with the panel it shows, so filtering hides cards rather than
// rebuilding them: a rebuilt card would fetch its preview again.
let cards = [];

function applyFilter() {
  let shown = 0;
  for (const { el, ex } of cards) {
    const keep = matches(ex, search.value, category.value);
    el.classList.toggle("hidden", !keep);
    if (keep) shown += 1;
  }
  count.textContent = shown === cards.length
    ? `${cards.length} panels` : `${shown} of ${cards.length} panels`;
}

function fillCategories(examples) {
  category.textContent = "";
  const all = document.createElement("option");
  all.value = "";
  all.textContent = "All categories";
  category.appendChild(all);
  for (const c of categories(examples)) {
    const opt = document.createElement("option");
    opt.value = c.name;
    opt.textContent = `${c.name} (${c.count})`;
    category.appendChild(opt);
  }
}

let resolveChoice = null;

function card(ex) {
  const el = document.createElement("button");
  el.className = "gal-card";
  el.type = "button";

  const pic = document.createElement("img");
  pic.src = `/api/examples/${encodeURIComponent(ex.file)}/thumb`;
  pic.alt = "";
  pic.loading = "lazy";

  const body = document.createElement("div");
  body.className = "gal-body";

  const h = document.createElement("strong");
  h.textContent = ex.name;

  const d = document.createElement("span");
  d.className = "gal-desc";
  // Descriptions are folded YAML, so they arrive with newlines in them.
  d.textContent = (ex.description || "").replace(/\s+/g, " ").trim();

  const meta = document.createElement("span");
  meta.className = "gal-meta";
  meta.textContent = [ex.category, ex.size, `${ex.layers} layers`]
    .filter(Boolean).join(" \u00b7 ");

  body.append(h, d, meta);

  if (ex.error) {
    el.classList.add("broken");
    d.textContent = ex.error;
  }

  el.append(pic, body);
  el.addEventListener("click", async () => {
    const done = resolveChoice;
    resolveChoice = null;
    dialog.close();
    if (!done) return;
    try {
      const got = await api.example(ex.file);
      done({ panel: got.panel, name: ex.name });
    } catch (err) {
      done(null);
      alert(`Could not open ${ex.name}: ${err.message}`);
    }
  });
  return el;
}

/** Resolves with { panel, name }, or null if dismissed. */
export function pickExample() {
  return new Promise((resolve) => {
    resolveChoice = resolve;
    grid.textContent = "";
    cards = [];
    search.value = "";
    count.textContent = "";
    const loading = document.createElement("p");
    loading.className = "lib-empty";
    loading.textContent = "rendering previews...";
    grid.appendChild(loading);
    dialog.showModal();

    api.examples()
      .then((d) => {
        grid.textContent = "";
        const examples = d.examples || [];
        fillCategories(examples);
        cards = examples.map((ex) => ({ el: card(ex), ex }));
        cards.forEach((c) => grid.appendChild(c.el));
        applyFilter();
        search.focus();
      })
      .catch((err) => { loading.textContent = err.message; });
  });
}

export function initGallery() {
  document.getElementById("gallery-close")
    .addEventListener("click", () => dialog.close());
  search.addEventListener("input", applyFilter);
  category.addEventListener("change", applyFilter);
  dialog.addEventListener("close", () => {
    const done = resolveChoice;
    resolveChoice = null;
    if (done) done(null);
  });
}
