// How a source is named and what it stores, on the settings page.
// The page has one section per source; these are the rules every section
// relies on.
import assert from 'node:assert/strict';

const KINDS = {
  'open-meteo': { source: 'weather', needs: 'coords' },
  exchange: { source: 'fx', needs: 'currencies', choices: [{ code: 'GBP' }] },
  coretemp: { source: 'coretemp', needs: '' },
  hass: { source: 'hass', needs: 'url', token: true },
};

// Mirrors sourceName, sourceTitle, baseOf, bindingPath and entryFrom in
// js/settings.js.
function sourceName(entry) {
  const info = KINDS[entry.kind] || {};
  const base = info.source || entry.kind;
  return base.charAt(0).toUpperCase() + base.slice(1) + (entry.instance || 1);
}
function baseOf(entry) {
  const head = String(entry.url || '').split(':')[0].trim().toUpperCase();
  return /^[A-Z]{3}$/.test(head) ? head : '';
}
function sourceTitle(entry) {
  const where = (KINDS[entry.kind] || {}).choices ? baseOf(entry) : entry.url;
  return where ? `${sourceName(entry)} (${where})` : sourceName(entry);
}
function bindingPath(entry, sensorId) {
  const name = (KINDS[entry.kind] || {}).source || entry.kind;
  let tail = String(sensorId).replace(/^\/+/, '');
  if (tail.startsWith(`${name}/`)) tail = tail.slice(name.length + 1);
  return `/${name}${entry.instance || 1}/${tail}`;
}
function entryFrom(kind, fields, instance) {
  const info = KINDS[kind] || {};
  const entry = { kind, instance: instance || 0, url: '' };
  if (info.choices) entry.url = fields.base || '';
  else if (info.needs) entry.url = fields.url || '';
  if (info.token) entry.token = fields.token || '';
  return entry;
}
function shortly(hint) {
  const stop = hint.indexOf('. ');
  return stop > 0 ? hint.slice(0, stop + 1) : hint;
}
function restOf(hint) {
  const stop = hint.indexOf('. ');
  return stop > 0 ? hint.slice(stop + 2) : '';
}

// 1. A source is called what its paths start with, so the heading and the
//    binding agree: Weather2 supplies /weather2/...
assert.equal(sourceName({ kind: 'open-meteo', instance: 2 }), 'Weather2');
assert.equal(sourceName({ kind: 'exchange', instance: 1 }), 'Fx1');
assert.equal(sourceName({ kind: 'coretemp', instance: 1 }), 'Coretemp1');

// 2. The title says which one, by where it reads from.
assert.equal(sourceTitle({ kind: 'open-meteo', instance: 2, url: '14.5995, 120.9842' }),
             'Weather2 (14.5995, 120.9842)');
assert.equal(sourceTitle({ kind: 'coretemp', instance: 1, url: '' }), 'Coretemp1',
             'a source with no address got empty brackets');

// 3. A rates source is titled by its base, never by a list of thirty codes.
assert.equal(sourceTitle({ kind: 'exchange', instance: 1,
                           url: 'GBP: AUD, BRL, CAD, CHF, CNY, CZK, DKK' }),
             'Fx1 (GBP)');

// 4. A rates source's address is its base and nothing else. With the ticked
//    codes in it too, the next look at the source asked only for those, and a
//    currency once unticked could never be ticked again.
assert.equal(entryFrom('exchange', { base: 'GBP' }, 1).url, 'GBP');

// 5. A source with nothing to address does not carry one over from the boxes.
assert.equal(entryFrom('coretemp', { url: '51.5, -0.13' }, 1).url, '');

// 6. The page names a reading exactly as the server does.
assert.equal(bindingPath({ kind: 'open-meteo', instance: 3 }, '/weather/temperature_2m'),
             '/weather3/temperature_2m');
assert.equal(bindingPath({ kind: 'exchange', instance: 1 }, '/fx/USD'), '/fx1/USD');
assert.equal(bindingPath({ kind: 'coretemp', instance: 2 }, '/coretemp/temperature/max'),
             '/coretemp2/temperature/max');

// 7. The add list shows a kind's first sentence on its row and the rest once
//    it is opened, so nothing is said twice and nothing is lost.
{
  const hint = 'Real weather, no account and no key. Give a latitude and longitude.';
  assert.equal(shortly(hint), 'Real weather, no account and no key.');
  assert.equal(restOf(hint), 'Give a latitude and longitude.');
  assert.equal(`${shortly(hint)} ${restOf(hint)}`, hint);
  assert.equal(restOf('One sentence only.'), '');
}

console.log('sources: 7 checks passed');
