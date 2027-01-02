/** Which gallery panels a filter shows. No page in here, so it runs under node. */

/** Everything about a panel that typed text is matched against, lower case. */
export function wordsOf(ex) {
  return [ex.name, ex.category, ex.description, ex.file]
    .filter(Boolean).join(" ").toLowerCase().replace(/\s+/g, " ");
}

/** Every word typed must appear somewhere, in any order, so "solar today"
 *  finds a panel that says "today's solar energy". Blank text matches all. */
export function matches(ex, text, category) {
  if (category && (ex.category || "") !== category) return false;
  const hay = wordsOf(ex);
  return String(text || "").toLowerCase().split(/\s+/).filter(Boolean)
    .every((word) => hay.includes(word));
}

/** The categories in use, in alphabetical order, each with how many it holds. */
export function categories(examples) {
  const count = new Map();
  for (const ex of examples) {
    if (ex.category) count.set(ex.category, (count.get(ex.category) || 0) + 1);
  }
  return [...count.entries()].sort((a, b) => a[0].localeCompare(b[0]))
    .map(([name, n]) => ({ name, count: n }));
}
