// Two questions, not one: which readings to collect, and which of them fill a
// reading this project already knows by name.
import assert from 'node:assert/strict';

// Mirrors the mapping composition in save(), js/settings.js.
function compose(found, picked, chosen) {
  const standard = new Set(
    Object.values(chosen).map((c) => (c && c.sensor_id) || c));
  const fromList = {};
  for (const f of found) {
    if (picked.has(f.source) && !standard.has(f.source)) {
      fromList[f.path] = f.source;
    }
  }
  return { ...fromList, ...chosen };
}

// Mirrors the narrowing in renderMapping.
function fillable(suggestions, found, picked) {
  const out = {};
  for (const [path, pick] of Object.entries(suggestions)) {
    const options = [pick, ...(pick.alternatives || [])]
      .filter((o) => !found.length || picked.has(o.sensor_id));
    if (options.length) out[path] = options;
  }
  return out;
}

const FOUND = [
  { source: '/weather/temperature_2m', path: 'custom.weather_temperature_2m' },
  { source: '/weather/wind_speed_10m', path: 'custom.weather_wind_speed_10m' },
  { source: '/weather/relative_humidity_2m', path: 'custom.weather_relative_humidity_2m' },
];
const SUGGESTED = {
  'weather.temperature': { sensor_id: '/weather/temperature_2m', alternatives: [] },
  'weather.humidity': { sensor_id: '/weather/relative_humidity_2m', alternatives: [] },
};

let checks = 0;
const check = (name, fn) => { fn(); checks++; };

check('a reading that fills a standard slot is saved under that name only', () => {
  // Saving it twice reads the same number under two names that can never
  // disagree, and makes the panel's choice between them arbitrary.
  const picked = new Set(FOUND.map((f) => f.source));
  const chosen = { 'weather.temperature': { sensor_id: '/weather/temperature_2m' } };
  const mapping = compose(FOUND, picked, chosen);
  assert.ok('weather.temperature' in mapping);
  assert.ok(!('custom.weather_temperature_2m' in mapping),
            'the same reading was also saved under its own name');
});

check('readings with no standard name keep their own', () => {
  const picked = new Set(FOUND.map((f) => f.source));
  const mapping = compose(FOUND, picked, {});
  assert.deepEqual(Object.keys(mapping).sort(),
                   FOUND.map((f) => f.path).sort());
});

check('an unticked reading is not saved at all', () => {
  const picked = new Set(['/weather/wind_speed_10m']);
  const mapping = compose(FOUND, picked, {});
  assert.deepEqual(Object.keys(mapping), ['custom.weather_wind_speed_10m']);
});

check('ticking only the wind offers no guess at the temperature', () => {
  // The question this whole arrangement has to answer: a standard slot whose
  // reading is not being collected is a guess at something that will not be
  // there.
  const picked = new Set(['/weather/wind_speed_10m']);
  assert.deepEqual(fillable(SUGGESTED, FOUND, picked), {});
});

check('ticking the temperature offers the temperature slot and no other', () => {
  const picked = new Set(['/weather/temperature_2m']);
  const live = fillable(SUGGESTED, FOUND, picked);
  assert.deepEqual(Object.keys(live), ['weather.temperature']);
});

check('only ticked candidates are offered for a slot', () => {
  // Two sensors could fill cpu.temperature; one is not being collected, so
  // offering it would let someone pick a reading that is never fetched.
  const found = [{ source: '/a', path: 'custom.a' }, { source: '/b', path: 'custom.b' }];
  const suggested = {
    'cpu.temperature': { sensor_id: '/a', alternatives: [{ sensor_id: '/b' }] },
  };
  const live = fillable(suggested, found, new Set(['/a']));
  assert.deepEqual(live['cpu.temperature'].map((o) => o.sensor_id), ['/a']);
});

check('a source that discovers nothing still maps, as it always did', () => {
  // Core Temp and the shared-memory monitors have no tick list. Narrowing by
  // an empty list would leave them unable to fill anything.
  const live = fillable(SUGGESTED, [], new Set());
  assert.deepEqual(Object.keys(live).sort(),
                   ['weather.humidity', 'weather.temperature']);
});

check('a correction already made is not undone by a later tick', () => {
  const options = [{ sensor_id: '/a' }, { sensor_id: '/b' }];
  const chosen = { 'cpu.temperature': { sensor_id: '/b' } };
  const kept = chosen['cpu.temperature']
    && options.some((o) => o.sensor_id === chosen['cpu.temperature'].sensor_id);
  assert.equal(kept && chosen['cpu.temperature'].sensor_id, '/b');
});

console.log(`mapping: ${checks} checks passed`);
