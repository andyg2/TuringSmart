// Deciding whether removing a source is worth asking about.
import assert from 'node:assert/strict';

// Mirrors bindingsAtRisk in js/settings.js.
function bindingsAtRisk(entry, panel) {
  const supplied = new Set(Object.keys(entry.mapping || {}));
  if (!supplied.size || !panel) return [];
  const used = new Set();
  for (const layer of panel.layers || []) {
    if (layer.bind && supplied.has(layer.bind)) used.add(layer.bind);
  }
  return [...used].sort();
}

let checks = 0;
const check = (name, fn) => { fn(); checks++; };

const source = { mapping: { 'custom.tank': 'tank.level', 'fx.usd': '/fx/USD' } };

check('a source nothing is bound to goes without a word', () => {
  const panel = { layers: [{ bind: 'cpu.percent' }, { bind: 'date.hour' }] };
  assert.deepEqual(bindingsAtRisk(source, panel), []);
});

check('a source the panel reads from names what would break', () => {
  const panel = { layers: [{ bind: 'custom.tank' }, { bind: 'cpu.percent' }] };
  assert.deepEqual(bindingsAtRisk(source, panel), ['custom.tank']);
});

check('every affected binding is named, not just the first', () => {
  const panel = { layers: [{ bind: 'fx.usd' }, { bind: 'custom.tank' }] };
  assert.deepEqual(bindingsAtRisk(source, panel), ['custom.tank', 'fx.usd']);
});

check('a reading used by several layers is named once', () => {
  const panel = { layers: [{ bind: 'fx.usd' }, { bind: 'fx.usd' },
                           { bind: 'fx.usd' }] };
  assert.deepEqual(bindingsAtRisk(source, panel), ['fx.usd']);
});

check('layers bound to nothing are not counted', () => {
  // A rect or a fixed label has no binding, and `undefined` must not be
  // treated as a reading this source happens to supply.
  const panel = { layers: [{}, { bind: undefined }, { bind: '' }] };
  assert.deepEqual(bindingsAtRisk(source, panel), []);
});

check('a source that supplies nothing cannot put anything at risk', () => {
  const panel = { layers: [{ bind: 'custom.tank' }] };
  assert.deepEqual(bindingsAtRisk({ mapping: {} }, panel), []);
  assert.deepEqual(bindingsAtRisk({}, panel), []);
});

check('no panel open is not an error', () => {
  assert.deepEqual(bindingsAtRisk(source, null), []);
  assert.deepEqual(bindingsAtRisk(source, undefined), []);
});

check('a panel with no layers yet is not an error', () => {
  assert.deepEqual(bindingsAtRisk(source, {}), []);
  assert.deepEqual(bindingsAtRisk(source, { layers: [] }), []);
});

console.log(`removal: ${checks} checks passed`);
