/** What the editor remembers between visits.
 *
 *  Only how the editor was left, never panel content: the panel lives in a file
 *  on the server and localStorage must not become a second, staler copy of it.
 *  So: which panel was open by name, the zoom, and the shape of the property
 *  panel. Reopening restores the view, and the panel itself is loaded fresh.
 *
 *  Every read is defensive. localStorage throws in private windows and when the
 *  quota is full, and stored JSON can be from an older build with a different
 *  shape, so a bad value must leave the editor working rather than refusing to
 *  start. A remembered preference is a convenience; it is never load-bearing.
 */
const NS = "turingsmart.";

export function remember(key, value) {
  try {
    localStorage.setItem(NS + key, JSON.stringify(value));
  } catch {
    /* private window, or the quota is full: carry on without remembering */
  }
}

export function recall(key, fallback = null) {
  try {
    const raw = localStorage.getItem(NS + key);
    if (raw === null) return fallback;
    const parsed = JSON.parse(raw);
    return parsed === null || parsed === undefined ? fallback : parsed;
  } catch {
    return fallback;
  }
}

export function forget(key) {
  try { localStorage.removeItem(NS + key); } catch { /* nothing to do */ }
}

/** Recall something that must be one of a known set.
 *
 *  A remembered layer type or section name can refer to something a later build
 *  renamed or removed. Checking on the way out keeps that from reaching the
 *  rest of the editor as a mystery value.
 */
export function recallFrom(key, allowed, fallback) {
  const v = recall(key, fallback);
  return allowed.includes(v) ? v : fallback;
}

/** Recall a number, clamped to a range it is allowed to be in. */
export function recallNumber(key, fallback, min, max) {
  const v = Number(recall(key, fallback));
  if (!Number.isFinite(v)) return fallback;
  return Math.min(max, Math.max(min, v));
}
