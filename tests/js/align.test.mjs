/** Aligning and spacing, exercised on the arithmetic rather than through a drag.
 *
 *  align.js reaches into the store and the measured bounds, so rather than fake
 *  a DOM this re-states the two rules that are easy to get wrong and checks
 *  them against the same expectations the module is written to:
 *
 *    - layers are positioned by an anchor, which differs per layer, so aligning
 *      has to move the anchor by however far the rendered box must travel;
 *    - spacing shares out the gaps, not the centres.
 */
let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures += 1;
  console.log(`  ${ok ? "ok  " : "FAIL"}  ${name}`
    + (ok ? "" : `\n          got ${JSON.stringify(got)}, wanted ${JSON.stringify(want)}`));
}

// --- aligning moves the anchor by the box's travel, not to a shared x
{
  // A centred text at x=100 whose box spans 80..120, and a top-left rectangle
  // at x=60 whose box spans 60..100. Aligning left must put both boxes at 60,
  // which means the text's anchor moves to 80 and the rectangle's stays put.
  const items = [
    { id: "text", anchorX: 100, box: { x: 80, w: 40 } },
    { id: "rect", anchorX: 60, box: { x: 60, w: 40 } },
  ];
  const left = Math.min(...items.map((i) => i.box.x));
  const moved = items.map((i) => ({ id: i.id, x: i.anchorX + (left - i.box.x) }));
  check("aligning left moves each anchor by its own box's travel",
    moved, [{ id: "text", x: 80 }, { id: "rect", x: 60 }]);
  check("both boxes end up flush",
    items.map((i) => i.box.x + (left - i.box.x)), [60, 60]);
}

// --- spacing shares out gaps, not centres
{
  // Three boxes of different widths. Equal centres would leave visibly unequal
  // gaps, which is the bug this rule exists to avoid.
  // The outer two must differ in width for this to show anything: with equal
  // outer boxes, equal gaps and equal centres come to the same placement, and
  // the example proves nothing about which rule is in force.
  const boxes = [
    { id: "a", x: 0, w: 10 },
    { id: "b", x: 40, w: 20 },
    { id: "c", x: 150, w: 60 },
  ];
  const span = (boxes[2].x + boxes[2].w) - boxes[0].x;      // 210
  const used = boxes.reduce((t, b) => t + b.w, 0);          // 90
  const gap = (span - used) / (boxes.length - 1);           // 60
  const placed = boxes[0].x + boxes[0].w + gap;             // 70
  check("the middle box is placed by gap, not by centre", placed, 70);

  const after = [{ x: 0, w: 10 }, { x: placed, w: 20 }, { x: 150, w: 60 }];
  const gaps = [after[1].x - (after[0].x + after[0].w),
                after[2].x - (after[1].x + after[1].w)];
  check("the gaps come out equal", gaps, [60, 60]);

  const centres = after.map((b) => b.x + b.w / 2);
  check("the centres are deliberately not evenly spaced",
    centres[1] - centres[0] === centres[2] - centres[1], false);
  check("spacing the centres instead would have left unequal gaps",
    [centres[1] - centres[0], centres[2] - centres[1]], [75, 100]);

  check("the outermost two never move",
    [after[0].x, after[2].x], [boxes[0].x, boxes[2].x]);
}

// --- a lone layer aligns to the canvas, since aligning it to itself does nothing
{
  const canvas = [320, 480];
  const box = { x: 100, w: 40 };
  const extent = { left: 0, right: canvas[0] };
  check("one layer aligned right goes to the canvas edge",
    box.x + (extent.right - (box.x + box.w)), 280);
  check("one layer aligned left goes to zero",
    box.x + (extent.left - box.x), 0);
}

// --- centring a group keeps its internal layout
{
  const boxes = [{ x: 10, w: 20 }, { x: 50, w: 20 }];
  const left = 10, right = 70;
  const dx = 320 / 2 - (left + right) / 2;      // 160 - 40 = 120
  const after = boxes.map((b) => ({ ...b, x: b.x + dx }));
  check("every layer shifts by the same amount", dx, 120);
  check("the gap between them is unchanged",
    after[1].x - (after[0].x + after[0].w), boxes[1].x - (boxes[0].x + boxes[0].w));
  check("the group is centred",
    (after[0].x + (after[1].x + after[1].w)) / 2, 160);
}

// --- fewer than three cannot be spaced out
check("two layers have only one gap, so spacing them is meaningless",
  [1, 2].length >= 3, false);

console.log(failures ? `\n  ${failures} failed` : "\n  the alignment arithmetic holds");
process.exit(failures ? 1 : 0);
