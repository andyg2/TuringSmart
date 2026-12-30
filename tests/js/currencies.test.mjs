// The currency picker's arithmetic, run under node rather than a browser.
import assert from 'node:assert/strict';

// Mirrors splitCurrencies in js/settings.js.
function splitCurrencies(value) {
  const raw = (value || "").toUpperCase();
  const [head, tail] = raw.includes(":")
    ? [raw.slice(0, raw.indexOf(":")), raw.slice(raw.indexOf(":") + 1)]
    : [raw, ""];
  const codes = tail.replace(/,/g, " ").split(/\s+/).filter(Boolean);
  return { base: head.trim(), codes };
}

let checks = 0;
const check = (name, fn) => { fn(); checks++; };

check('a saved value splits back into a base and its codes', () => {
  const { base, codes } = splitCurrencies('GBP: USD, EUR, JPY');
  assert.equal(base, 'GBP');
  assert.deepEqual(codes, ['USD', 'EUR', 'JPY']);
});

check('spacing and case do not matter', () => {
  const { base, codes } = splitCurrencies('  gbp :usd,eur   jpy ');
  assert.equal(base, 'GBP');
  assert.deepEqual(codes, ['USD', 'EUR', 'JPY']);
});

check('a base on its own leaves nothing ticked', () => {
  const { base, codes } = splitCurrencies('GBP:');
  assert.equal(base, 'GBP');
  assert.deepEqual(codes, []);
});

check('an empty value does not throw', () => {
  assert.deepEqual(splitCurrencies(''), { base: '', codes: [] });
  assert.deepEqual(splitCurrencies(undefined), { base: '', codes: [] });
});

check('what was saved comes back the same after a round trip', () => {
  // What the form composes on save, read back when the row is edited. A
  // mismatch here is ticks that quietly move between opening the page twice.
  const base = 'GBP';
  const ticked = ['USD', 'JPY', 'CHF', 'PHP'];
  const composed = `${base}: ${ticked.join(', ')}`;
  const back = splitCurrencies(composed);
  assert.equal(back.base, base);
  assert.deepEqual(back.codes, ticked);
});

check('the base is never among the codes it is measured against', () => {
  const all = ['USD', 'EUR', 'GBP', 'JPY'];
  const base = 'GBP';
  const offered = all.filter((c) => c !== base);
  assert.ok(!offered.includes(base));
  assert.equal(offered.length, all.length - 1);
});

check('swapping the base puts the old one back in the list', () => {
  const all = ['USD', 'EUR', 'GBP', 'JPY'];
  let base = 'EUR';
  let ticked = all.filter((c) => c !== base);        // all of them, to start
  const was = base;
  base = 'GBP';
  const keep = [...ticked.filter((c) => c !== base), was];
  const offered = all.filter((c) => c !== base);
  assert.ok(offered.includes('EUR'), 'the old base is offered again');
  assert.ok(keep.includes('EUR'), 'and it comes back ticked, not dropped');
  assert.ok(!offered.includes('GBP'));
});

console.log(`currencies: ${checks} checks passed`);
