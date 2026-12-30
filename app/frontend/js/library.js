/** The image library: a picker, an uploader, and a drop target.
 *
 *  Pictures live in the repo's library/ folder and panels reference them as
 *  library/<name>. Uploading here rather than typing a path means a panel can
 *  be moved to another machine with the folder beside it and still work. */
import { api } from "./api.js";

const dialog = document.getElementById("library-dialog");
const grid = document.getElementById("library-grid");
const empty = document.getElementById("library-empty");
const fileInput = document.getElementById("library-file");
const status = document.getElementById("library-status");

let resolveChoice = null;
let images = [];

function say(message, kind = "") {
  status.textContent = message;
  status.className = `library-status ${kind}`;
}

function kb(bytes) {
  return bytes > 1024 * 1024
    ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
    : `${Math.round(bytes / 1024)} KB`;
}

function tile(img) {
  const el = document.createElement("button");
  el.className = "lib-tile";
  el.type = "button";
  el.title = `${img.name}\n${img.width}x${img.height}, ${kb(img.bytes)}`;

  const pic = document.createElement("img");
  // Cache-bust on size so a replaced picture does not show a stale thumbnail.
  pic.src = `${api.thumbUrl(img.name)}?v=${img.bytes}`;
  pic.alt = img.name;
  pic.loading = "lazy";

  const cap = document.createElement("span");
  cap.className = "lib-name";
  cap.textContent = img.name;

  const dims = document.createElement("span");
  dims.className = "lib-dims";
  dims.textContent = img.width ? `${img.width}x${img.height}` : "unreadable";

  const bin = document.createElement("span");
  bin.className = "lib-remove";
  bin.textContent = "x";
  bin.title = `Remove ${img.name} from the library`;
  bin.addEventListener("click", async (e) => {
    e.stopPropagation();
    if (!confirm(`Remove ${img.name} from the library?\n\nPanels using it will stop rendering.`)) return;
    try {
      await api.deleteImage(img.name);
      say(`removed ${img.name}`);
      await refresh();
    } catch (err) {
      say(err.message, "bad");
    }
  });

  el.append(pic, cap, dims, bin);
  el.addEventListener("click", () => choose(img));
  return el;
}

function choose(img) {
  const done = resolveChoice;
  resolveChoice = null;
  dialog.close();
  if (done) done(img);
}

async function refresh() {
  try {
    const data = await api.library();
    images = data.images || [];
  } catch (err) {
    say(err.message, "bad");
    return;
  }
  grid.textContent = "";
  images.forEach((img) => grid.appendChild(tile(img)));
  empty.hidden = images.length > 0;
}

async function upload(files) {
  const list = [...files].filter((f) => f.size > 0);
  if (!list.length) return;
  say(`uploading ${list.length} picture${list.length > 1 ? "s" : ""}...`);
  const failed = [];
  for (const f of list) {
    try {
      await api.uploadImage(f);
    } catch (err) {
      failed.push(`${f.name}: ${err.message}`);
    }
  }
  await refresh();
  if (failed.length) say(failed.join("; "), "bad");
  else say(`added ${list.length} picture${list.length > 1 ? "s" : ""}`, "good");
}

/** Open the picker. Resolves with the chosen image, or null if dismissed. */
export function pickImage() {
  return new Promise((resolve) => {
    resolveChoice = resolve;
    say("");
    refresh();
    dialog.showModal();
  });
}

export function initLibrary() {
  fileInput.addEventListener("change", async () => {
    await upload(fileInput.files);
    fileInput.value = "";
  });

  document.getElementById("library-close").addEventListener("click", () => {
    dialog.close();
  });

  // Dismissing by any route (Escape, backdrop) must still settle the promise,
  // or the caller waits for a click that can never come.
  dialog.addEventListener("close", () => {
    const done = resolveChoice;
    resolveChoice = null;
    if (done) done(null);
  });

  const zone = document.getElementById("library-drop");
  ["dragenter", "dragover"].forEach((e) =>
    zone.addEventListener(e, (ev) => {
      ev.preventDefault();
      zone.classList.add("over");
    }));
  ["dragleave", "drop"].forEach((e) =>
    zone.addEventListener(e, (ev) => {
      ev.preventDefault();
      zone.classList.remove("over");
    }));
  zone.addEventListener("drop", (ev) => upload(ev.dataTransfer.files));
}
