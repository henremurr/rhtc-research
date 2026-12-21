const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

test('strategic equity filter preserves Peak and account filters', () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const fields = {'#symbol-filter': {value: ''}, '#symbol-peak-filter': {value: 'strategic-equity'}, '#symbol-order-by': {value: 'symbol'}};
  const rows = [
    {symbol: 'INTC', peak: 'AI/I', strategic_equity: {status: 'Closed', exposure: 'Direct', qualifies: true}},
    {symbol: 'LHX', peak: 'DS/I', strategic_equity: {status: 'Closed', exposure: 'Related', qualifies: false}},
    {symbol: 'LMT', peak: 'DS/I', strategic_equity: null},
  ];
  const ctx = vm.createContext({$: (key) => fields[key], state: {watchlist: rows}, compareManagerRows: (a,b) => a.symbol.localeCompare(b.symbol), safe: String});
  vm.runInContext(source.slice(source.indexOf('function strategicEquityMarkup('), source.indexOf('function renderSymbolList(')), ctx);
  assert.deepEqual(Array.from(ctx.getFilteredSymbolRows(), r => r.symbol), ['INTC']);
  assert.equal(ctx.strategicEquityMarkup(rows[1]), '');
  assert.equal(ctx.strategicEquityMarkup(rows[2]), '');
  fields['#symbol-peak-filter'].value = 'DS/I';
  assert.deepEqual(Array.from(ctx.getFilteredSymbolRows(), r => r.symbol), ['LHX', 'LMT']);
  fields['#symbol-peak-filter'].value = 'strategic-equity';
  fields['#symbol-filter'].value = 'INT';
  assert.deepEqual(Array.from(ctx.getFilteredSymbolRows(), r => r.symbol), ['INTC']);
});

test('company profile displays Y, reviewed N, and unavailable distinctly', () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const ctx = vm.createContext({safe: String});
  vm.runInContext(source.slice(source.indexOf('function renderStrategicEquityFact('), source.indexOf('function renderCompanyOverview(')), ctx);
  assert.match(ctx.renderStrategicEquityFact({strategic_equity: {qualifies: true}}), /data-flag="Y">Y/);
  assert.match(ctx.renderStrategicEquityFact({strategic_equity: {qualifies: false}}), /data-flag="N">N/);
  assert.match(ctx.renderStrategicEquityFact({strategic_equity: null, strategic_equity_as_of: '2026-12-21'}), /data-flag="N">N/);
  assert.match(ctx.renderStrategicEquityFact({}), /data-flag="—"/);
});
