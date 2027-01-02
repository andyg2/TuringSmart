/** The gallery's filters, exercised directly against the module the page uses. */
import { categories, matches } from "../../app/frontend/js/galleryfilter.js";

let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures += 1;
  console.log(`  ${ok ? "ok  " : "FAIL"}  ${name}`
    + (ok ? "" : `\n          got ${JSON.stringify(got)}, wanted ${JSON.stringify(want)}`));
}

const solar = { name: "Fronius solar inverter", category: "Energy", file: "source-fronius.panel.yaml",
                description: "Solar power now and\n  today's energy." };
const pihole = { name: "Pi-hole", category: "Network", file: "source-pihole.panel.yaml",
                 description: "Queries blocked today." };
const demo = { name: "Demo", file: "demo.panel.yaml", description: "Every layer type." };
const all = [solar, pihole, demo];
const names = (text, category) => all.filter((e) => matches(e, text, category)).map((e) => e.name);

check("no filter shows everything", names("", ""), ["Fronius solar inverter", "Pi-hole", "Demo"]);
check("text matches the name, whatever its case", names("PI-HOLE", ""), ["Pi-hole"]);
check("text matches the description", names("blocked", ""), ["Pi-hole"]);
check("text matches the category", names("energy", ""), ["Fronius solar inverter"]);
check("every word must appear, in any order", names("today solar", ""), ["Fronius solar inverter"]);
check("a word that appears nowhere hides the panel", names("solar printer", ""), []);
check("a description folded over two lines still matches across the fold",
  names("now and today", ""), ["Fronius solar inverter"]);
check("the category filter keeps only that category", names("", "Network"), ["Pi-hole"]);
check("a panel with no category is hidden by a category filter", names("", "Energy").includes("Demo"), false);
check("text and category apply together", names("solar", "Network"), []);
check("spaces around the text are ignored", names("  pi-hole  ", ""), ["Pi-hole"]);

check("categories are listed once each, in order, with counts",
  categories([...all, { name: "Shelly", category: "Energy" }]),
  [{ name: "Energy", count: 2 }, { name: "Network", count: 1 }]);
check("no categories from panels that have none", categories([demo]), []);

if (failures) {
  console.log(`\n${failures} failed`);
  process.exit(1);
}
console.log("\nall passed");
