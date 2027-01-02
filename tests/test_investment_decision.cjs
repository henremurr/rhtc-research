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
test('confidence separates missing data, risks and disagreement', () => {
  const rising = series(50,52,55);
  function check(data, prices, signal, expected) {
    const d = decide(prices,data,signal);
    assert.deepEqual([d.outlook,d.quality,d.confidence],expected);
    assert.ok(d.explanation);
  }
  check(financial,rising,'Opportunity',['Bullish','Complete','High']);
  check(financial,rising,'Risk',['Bullish','Complete','Moderate']);
  check(financial,series(55,52,50),'Change',['Neutral','Complete','Low']);
  check(null,rising,'Change',['Neutral','Insufficient','Low']);
  check(financial,series(50,52),'Change',['Neutral','Insufficient','Low']);
  const partial = structuredClone(financial);
  delete partial.periods[1].values.debt;
  check(partial,rising,'Change',['Bullish','Partial','Moderate']);
  Object.assign(partial.periods[1].values,{operating_margin:8});
  check(partial,series(50,55,52),'Opportunity',['Neutral','Partial','Low']);
  Object.assign(partial.periods[1].values,{revenue:8,debt:1});
  check(partial,series(55,52,50),'Change',['Bearish','Complete','High']);
});
test('opposing or mixed patterns temper a bullish decision', () => {
  for (const scan of [{direction:-1},{mixed:true,direction:0}]) {
    const d = decide({...series(50,52,55),scan},financial,'Opportunity');
    assert.equal(d.outlook,'Neutral');
    assert.equal(d.confidence,'Low');
    assert.equal(d.add,false);
  }
});

test('Auto Assign combines current signals and skips missing readings', () => {
  const rate = require('node:vm').runInNewContext(source.split('function showDecision')[0] + 'briefingRating');
  const indicators = {rsi:58.8, macd:32.682, signal:25.433, spread:1};
  assert.equal(rate({direction:0, indicators}, 'Neutral'), 'like');
  assert.equal(rate({direction:-1, indicators}, 'Bearish'), 'neutral');
  assert.equal(rate({direction:-1, indicators:{rsi:52,spread:-1}}, 'Bearish'), 'dislike');
  assert.equal(rate({direction:0, indicators:{rsi:null,spread:null}}, 'Neutral'), null);
});
