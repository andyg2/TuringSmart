/** What the panel costs to keep on the screen.
 *
 *  The display is only updated where the picture changed, so a panel's running
 *  cost is set by how much of it moves, not by how complicated it looks. That
 *  is deeply unobvious while designing: a blurred glow behind one number is
 *  dearer than a whole second screenful of static text, because every pixel the
 *  blur touches has to be sent again each time the number changes.
 *
 *  Measured on the panel, three of the bundled designs run 10 KB, 21 KB and
 *  76 KB per tick. Nothing in the editor showed that until this did. */
import { api } from "./api.js";
import { state } from "./store.js";

const el = document.getElementById("cost");

let timer = null;
let inFlight = false;

function describe(c) {
  const kb = c.tick.bytes / 1024;
  const ms = c.tick.ms;
  const p = c.periodic;

  // A slideshow is nearly free between pictures and a whole frame when one
  // changes. Reporting only the quiet part would call it cheap when it is not.
  if (p && p.bytes > c.tick.bytes * 4) {
    const every = p.seconds;
    el.className = "cost ok";
    el.textContent = kb < 0.5
      ? `idle · ${(p.bytes / 1024).toFixed(0)} KB every ${every}s`
      : `${kb.toFixed(1)} KB/tick · ${(p.bytes / 1024).toFixed(0)} KB every ${every}s`;
    el.title =
      `Between pictures this sends ${kb.toFixed(1)} KB a tick, about ${Math.round(ms)} ms.\n` +
      `Changing picture sends ${(p.bytes / 1024).toFixed(0)} KB, about ` +
      `${(p.ms / 1000).toFixed(1)} s, every ${every} seconds.\n\n` +
      `The whole image changes, so there is nothing to send less of. Keep the ` +
      `interval generous: at ${every}s this is ${Math.round(p.ms / (every * 10))}% of the time.`;
    return;
  }
  // Thresholds from the measured designs: Minimal sits near 10 KB and feels
  // instant; Neon at 76 KB takes a third of a second per update.
  const band = ms < 120 ? "ok" : ms < 300 ? "warm" : "hot";
  const verdict = band === "ok" ? "cheap to update"
    : band === "warm" ? "noticeable to update"
    : "slow to update";
  el.className = `cost ${band}`;
  el.textContent = `${kb.toFixed(1)} KB/tick \u00b7 ${Math.round(ms)} ms \u00b7 ${verdict}`;
  el.title =
    `Each update sends ${c.tick.rects} rectangles, ${kb.toFixed(1)} KB, about ${Math.round(ms)} ms.\n` +
    `That is ${Math.round(c.share_of_full * 100)}% of a full redraw ` +
    `(${Math.round(c.full.ms)} ms).\n` +
    `Worst tick seen: ${(c.worst.bytes / 1024).toFixed(1)} KB, ${Math.round(c.worst.ms)} ms.\n\n` +
    `Only the parts that change are sent. Blur and glow are the expensive case: ` +
    `they spread one changing value over a wide area.`;
}

/** Recompute, well after the edit that prompted it. This is advisory, so it
 *  must never compete with the preview render for the backend's attention. */
export function refreshCost(delay = 900) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (!state.panel || inFlight) return;
    inFlight = true;
    try {
      describe(await api.cost(state.panel, state.phase));
    } catch {
      el.textContent = "";          // never let an advisory number raise a fuss
      el.className = "cost";
    } finally {
      inFlight = false;
    }
  }, delay);
}
