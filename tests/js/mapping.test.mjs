// What gets saved when the ticks are confirmed. One question now, not two:
// which readings to collect. Each keeps the name its own source gave it.
import assert from 'node:assert/strict';

// Mirrors the mapping composition in save(), js/settings.js.
function compose(found, picked) {
  const mapping = {};
  for (const f of found) {
    if (picked.has(f.source)) mapping[f.path] = f.source;
  }
  return mapping;
}

// Mirrors groupLabel/sensorGroup in js/controls.js.
function sensorGroup(path) {
  if (!path.startsWith('/')) return path.split('.')[0];
  return path.slice(1).split('/')[0];
}
function groupLabel(head, names = {}) {
  const m = /^([a-z-]+?)([0-9]+)$/.exec(head);
  if (!m) return { label: names[head] || head, key: head };
  return { label: `${names[m[1]] || m[1]} ${m[2]}`, key: m[1] };
}

const found = [
  { source: '/weather/temperature_2m', path: '/weather2/temperature_2m' },
  { source: '/weather/relative_humidity_2m', path: '/weather2/relative_humidity_2m' },
  { source: '/weather/wind_speed_10m', path: '/weather2/wind_speed_10m' },
];

// 1. Only ticked readings are collected.
{
  const m = compose(found, new Set(['/weather/wind_speed_10m']));
  assert.deepEqual(Object.keys(m), ['/weather2/wind_speed_10m'],
    'an unticked reading was collected anyway');
}

// 2. A reading is saved under exactly one name: the path of its own source.
{
  const m = compose(found, new Set(found.map((f) => f.source)));
  assert.equal(Object.keys(m).length, 3);
  assert.equal(new Set(Object.values(m)).size, 3,
    'a reading was saved twice under different names');
  for (const k of Object.keys(m)) {
    assert.ok(k.startsWith('/weather2/'), `${k} is not under this source`);
  }
}

// 3. Ticking nothing collects nothing, rather than guessing.
assert.deepEqual(compose(found, new Set()), {});

// 4. Two sources of a kind never produce the same path. This is the whole
//    reason a path carries a number: three towns on one panel.
{
  const one = compose(found.map((f) => ({ ...f, path: f.path.replace('2', '1') })),
                      new Set(found.map((f) => f.source)));
  const two = compose(found, new Set(found.map((f) => f.source)));
  const shared = Object.keys(one).filter((k) => k in two);
  assert.deepEqual(shared, [], 'two sources claimed the same binding path');
}

// 5. A reading groups under its source, not under its whole path. Taking the
//    whole path gave sixteen readings sixteen headings of their own.
{
  assert.equal(sensorGroup('/weather2/temperature_2m'), 'weather2');
  assert.equal(sensorGroup('cpu.percent'), 'cpu');
  assert.equal(sensorGroup('/json1/data.result.house[0].temp'), 'json1');
}

// 6. The heading reads as a name, and still answers to the words someone
//    types when they do not remember the path.
{
  const names = { weather: 'Weather', cpu: 'Processor' };
  assert.deepEqual(groupLabel('weather2', names), { label: 'Weather 2', key: 'weather' });
  assert.deepEqual(groupLabel('cpu', names), { label: 'Processor', key: 'cpu' });
  assert.deepEqual(groupLabel('coretemp1', {}), { label: 'coretemp 1', key: 'coretemp' });
}

console.log('mapping: 6 checks passed');
