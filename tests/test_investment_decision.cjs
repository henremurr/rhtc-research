const test = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync('app/options/static/price-chart.js','utf8');
const decide = require('node:vm').runInNewContext(source.split('function showDecision')[0] + 'investmentDecision');
const series = (...prices) => ({points: prices.map((price,i) => [i,price])});
const financial = {periods:[
  {end:'2026-06-27',values:{revenue:10,operating_margin:10}},
  {end:'2026-09-26',values:{revenue:12,operating_margin:15,fcf:1,debt:0}},
]};
test('adding requires supportive price and business trends without warning flags', () => {
  const rising = series(50,52,55);
  assert.ok(decide(rising,financial,'Opportunity').add);
  assert.ok(!decide(rising,financial,'Conflict').add);
  assert.ok(!decide(rising,null,'Opportunity').add);
  assert.ok(!decide(series(55,52,50),financial,'Opportunity').add);
});
test('falling prices alone do not trigger a trim review', () => {
  const falling = series(60,58,55);
  assert.ok(!decide(falling,financial,'Change').reduce);
  const weaker = structuredClone(financial);
  Object.assign(weaker.periods[1].values,{revenue:9,operating_margin:8});
  assert.ok(decide(falling,weaker,'Risk').reduce);
});
