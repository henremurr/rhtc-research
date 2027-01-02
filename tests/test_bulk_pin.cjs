const test = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync('app/options/static/app.js','utf8');
const rowsForPin = require('node:vm').runInNewContext(
  source.slice(source.indexOf('function bulkPinRows'), source.indexOf("$('#pin-best-btn').onclick")) + 'bulkPinRows'
);
test('SATS empty expiration windows skip without discarding available contracts', () => {
  const rows = [{error:'No listed expiration in 0-7 DTE window'}, {error:'No standard call found in 90+ DTE window'}];
  assert.equal(rowsForPin({rows}).length, 0);
  const call = {symbol:'SATS',strike:50};
  assert.deepEqual(rowsForPin({rows:[...rows,call]}), [call]);
});
test('bulk pin keeps provider errors and demo chains distinct from empty windows', () => {
  assert.throws(()=>rowsForPin({rows:[{error:'Provider timeout'}]}), /unavailable/);
  assert.throws(()=>rowsForPin({source:'demo',rows:[]}), /Demo/);
  assert.throws(()=>rowsForPin({}), /Invalid/);
});
