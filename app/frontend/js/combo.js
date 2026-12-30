/** A searchable, grouped dropdown.
 *
 *  The two lists it replaces had outgrown a plain <select>: around sixty sensor
 *  paths, and fonts whose names say nothing about how they look. Both are far
 *  easier to choose from when you can type a few letters and see what you are
 *  picking, which a native select cannot do. */

let open = null;

export function closeCombo() {
  if (!open) return;
  open.el.remove();
  document.removeEventListener("pointerdown", open.away, true);
  document.removeEventListener("keydown", open.key, true);
  open = null;
}

/**
 * items: [{ value, label, group, hint, warn?, render? }]
 *   render(node) decorates the row, e.g. to set a preview typeface.
 */
export function openCombo(anchor, items, current, onPick, { placeholder = "type to filter" } = {}) {
  closeCombo();

  const el = document.createElement("div");
  el.className = "combo-pop";

  const search = document.createElement("input");
  search.className = "combo-search";
  search.placeholder = placeholder;
  search.spellcheck = false;

  const list = document.createElement("div");
  list.className = "combo-list";
  el.append(search, list);

  let rows = [];
  let active = -1;

  const choose = (i) => {
    const row = rows[i];
    if (!row) return;
    closeCombo();
    onPick(row.item.value);
  };

  const highlight = (i) => {
    rows.forEach((r, n) => r.node.classList.toggle("on", n === i));
    active = i;
    rows[i]?.node.scrollIntoView({ block: "nearest" });
  };

  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const terms = q.split(/\s+/).filter(Boolean);
    const hits = items.filter((it) => {
      if (!terms.length) return true;
      const hay = `${it.group || ""} ${it.label} ${it.value} ${it.hint || ""} ${it.alias || ""}`
        .toLowerCase();
      return terms.every((t) => hay.includes(t));
    });

    list.textContent = "";
    rows = [];
    if (!hits.length) {
      const none = document.createElement("div");
      none.className = "combo-none";
      none.textContent = "nothing matches";
      list.appendChild(none);
      return;
    }

    let group = null;
    for (const item of hits) {
      if (item.group && item.group !== group) {
        group = item.group;
        const g = document.createElement("div");
        g.className = "combo-group";
        g.textContent = group;
        list.appendChild(g);
      }
      const node = document.createElement("button");
      node.type = "button";
      node.className = "combo-row";
      if (item.value === current) node.classList.add("current");

      const main = document.createElement("span");
      main.className = "combo-label";
      main.textContent = item.label;
      node.appendChild(main);

      if (item.hint) {
        const hint = document.createElement("span");
        // warn marks a choice that is valid but will not work here, such as a
        // reading this machine cannot supply. It must look different from a
        // normal hint or it reads as just another value.
        hint.className = item.warn ? "combo-hint warn" : "combo-hint";
        hint.textContent = item.hint;
        node.appendChild(hint);
      }
      item.render?.(main, node);

      const index = rows.length;
      node.addEventListener("click", () => choose(index));
      node.addEventListener("pointerenter", () => highlight(index));
      list.appendChild(node);
      rows.push({ node, item });
    }
    highlight(Math.max(0, rows.findIndex((r) => r.item.value === current)));
  };

  search.addEventListener("input", draw);
  search.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown") { ev.preventDefault(); highlight(Math.min(active + 1, rows.length - 1)); }
    else if (ev.key === "ArrowUp") { ev.preventDefault(); highlight(Math.max(active - 1, 0)); }
    else if (ev.key === "Enter") { ev.preventDefault(); choose(active); }
    else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); closeCombo(); }
  });

  document.body.appendChild(el);
  draw();

  const r = anchor.getBoundingClientRect();
  el.style.width = `${Math.max(248, r.width)}px`;
  const h = el.offsetHeight;
  el.style.left = `${Math.max(8, Math.min(window.innerWidth - el.offsetWidth - 8, r.left))}px`;
  el.style.top = r.bottom + h + 8 > window.innerHeight && r.top - h - 6 > 0
    ? `${r.top - h - 6}px`
    : `${r.bottom + 6}px`;
  search.focus();

  const away = (ev) => { if (!el.contains(ev.target) && !anchor.contains(ev.target)) closeCombo(); };
  const key = (ev) => {
    if (ev.key !== "Escape") return;
    // Swallow it: Escape is also the app's "deselect layer", and closing a
    // dropdown must not throw away what you were editing.
    ev.stopPropagation();
    closeCombo();
  };
  document.addEventListener("pointerdown", away, true);
  document.addEventListener("keydown", key, true);
  open = { el, away, key };
}
