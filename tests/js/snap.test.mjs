/** The snapping rule, exercised directly.
 *
 *  Imported from the module the editor uses, not copied: a copy drifts, and a
 *  test that passes against a stale copy of the rule is worse than no test.
 */
import { bestSnap, collectTargets, WEIGHT } from "../../app/frontend/js/snap.js";

let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures += 1;
  console.log(`  ${ok ? "ok  " : "FAIL"}  ${name}`
    + (ok ? "" : `\n          got ${JSON.stringify(got)}, wanted ${JSON.stringify(want)}`));
}

const CENTRE = { at: 160, weight: WEIGHT.canvasCentre, kind: "canvas" };
const edge = (at) => ({ at, weight: WEIGHT.layerEdge, kind: "layer" });
const at = (r) => (r ? r.at : null);

// --- close comes first
check("a clearly nearer layer edge beats the canvas centre",
  at(bestSnap([158], [CENTRE, edge(158.2)])), 158.2);

check("nothing within four pixels does not snap",
  bestSnap([100], [CENTRE, edge(120)]), null);

check("exactly on a guide still reports it",
  at(bestSnap([160], [CENTRE])), 160);

check("any of the dragged edges may be the one that lands",
  at(bestSnap([10, 90, 158.5], [CENTRE])), 160);

// --- then large
// The case the weighting exists for: a stray edge a fraction nearer used to
// steal the centre of the screen.
check("a near-tie goes to the canvas centre, not a stray edge",
  at(bestSnap([159.4], [CENTRE, edge(159)])), 160);

check("and from the other side",
  at(bestSnap([160.6], [CENTRE, edge(161)])), 160);

// Exactly TIE_PX apart. This failed before the comparison carried any slack:
// 1.5 - 1.2 is 0.30000000000000004, so the tie-break never ran.
check("a tie at exactly the tolerance still goes to the heavier line",
  at(bestSnap([100.5], [{ at: 102, weight: 3, kind: "layer" }, edge(100.2)])), 102);

check("order of the targets does not change the answer",
  at(bestSnap([100.5], [edge(100.2), { at: 102, weight: 3, kind: "layer" }])), 102);

// --- weights accumulate, so a shared line pulls harder
{
  const boxes = [
    { id: "a", visible: true, x: 40, y: 10, w: 20, h: 10 },
    { id: "b", visible: true, x: 40, y: 30, w: 20, h: 10 },
    { id: "c", visible: true, x: 40, y: 50, w: 20, h: 10 },
    { id: "stray", visible: true, x: 41, y: 90, w: 8, h: 8 },
  ];
  const { xs } = collectTargets([320, 480], boxes, []);
  const shared = xs.find((t) => t.at === 40);
  const stray = xs.find((t) => t.at === 41);
  check("three layers on one line weigh more than one layer beside it",
    shared.weight > stray.weight, true);
  check("a dragged layer joins the row of three, not the stray",
    at(bestSnap([40.6], xs.filter((t) => t.at === 40 || t.at === 41))), 40);
}

check("a layer being dragged is not a guide for itself",
  collectTargets([320, 480], [{ id: "me", visible: true, x: 7, y: 7, w: 5, h: 5 }], ["me"])
    .xs.some((t) => t.at === 7), false);

check("a hidden layer is not a guide",
  collectTargets([320, 480], [{ id: "h", visible: false, x: 7, y: 7, w: 5, h: 5 }], [])
    .xs.some((t) => t.at === 7), false);

console.log(failures ? `\n  ${failures} failed` : "\n  every snapping rule holds");
process.exit(failures ? 1 : 0);
