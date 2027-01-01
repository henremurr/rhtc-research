const test = require('node:test');
const assert = require('node:assert/strict');
const {detectPricePatterns,pricePatterns} = require('../app/options/static/price-patterns.js');
for (const [up,down,shape,pivot,risk] of pricePatterns) {
  for (const direction of [1,-1]) {
    const name = direction===1 ? up : down;
    if (!name) continue;
    test(name + ' requires a crossing and retains historical levels', () => {
      const prices = shape.map(v => 100 + direction*v);
      const trigger = prices[pivot];
      const i = prices.length;
      assert.ok(!detectPricePatterns([...prices,trigger]).some(m => m.i===i && m.name===name));
      const sample = [...prices,trigger+direction];
      const hit = detectPricePatterns(sample).find(m => m.i===i);
      assert.equal(hit?.name,name);
      assert.equal(hit.trigger,trigger);
      assert.equal(hit.stop,prices[risk]);
      assert.equal(hit.direction,direction);
      assert.deepEqual(detectPricePatterns([...sample,40,150]).find(m => m.i===i), hit);
    });
  }
}
test('flat, short, invalid and straight-line series have no breakouts', () => {
  for (const a of [[],[2,3],Array(40).fill(12),[1,3,4,NaN,10,4,5,6],Array.from({length:80},(_,i)=>i+1)])
    assert.deepEqual(detectPricePatterns(a),[]);
});

const {assessPatterns} = require('../app/options/static/price-patterns.js');
test('all 32 setups form, confirm, weaken, fail and expire', () => {
  assert.equal(assessPatterns([]).rows.length,32);
  for (const [up,down,shape,pivot,risk] of pricePatterns) {
    for (const direction of [1,-1]) {
      const name = direction > 0 ? up : down;
      if (!name) continue;
      const prices = shape.map(n => 100 + direction*n);
      const setup = assessPatterns(prices).rows.find(r => r.name === name);
      assert.equal(setup.history.at(-1)?.status,'Forming',name);
      const confirmed = [...prices,prices[pivot]+direction];
      const scan = assessPatterns(confirmed);
      assert.equal(scan.lead.name,name);
      assert.equal(scan.strength,'Strong');
      assert.equal(assessPatterns([...confirmed,prices[pivot]]).hits.at(-1).weight,4.5);
      const failed = assessPatterns([...confirmed,prices[risk],confirmed.at(-1)]);
      assert.equal(failed.hits.find(h => h.name === name).status,'Failed');
      assert.equal(failed.hits.find(h => h.name === name).failureIndex,confirmed.length);
      const old = assessPatterns([...confirmed,...Array(10).fill(confirmed.at(-1))]);
      assert.equal(old.hits.find(h => h.name === name).status,'Expired');
      assert.equal(old.direction,0);
    }
  }
});

const {priceIndicators,breakoutVolume} = require('../app/options/static/price-patterns.js');
test('momentum and moving averages handle warm-up, flat and trending data', () => {
  assert.equal(priceIndicators([1,2]).rsi,null);
  const flat = Array(50).fill(100);
  assert.equal(priceIndicators(flat).rsi,50);
  assert.equal(priceIndicators([...flat,101]).cross,1);
  assert.equal(priceIndicators([...flat,99]).cross,-1);
  const up = priceIndicators(Array.from({length:60},(_,i)=>i+1));
  assert.equal(up.rsi,100);
  assert.equal(up.macd,7);
  assert.equal(up.signal,7);
});
test('breakout volume excludes the breakout and later bars, missing values stay unknown', () => {
  const baseline = Array(20).fill(100);
  assert.equal(breakoutVolume([...baseline,150,999],20),1.5);
  assert.equal(breakoutVolume([...baseline,null],20),null);
  assert.equal(breakoutVolume([null,...baseline],20),null);
  const prices = [...pricePatterns[0][2].map(v=>100+v),109];
  const data = {prior_volumes:baseline,volumes:[...baseline.slice(0,10),50]};
  assert.equal(assessPatterns(prices,data).caution,true);
  assert.equal(assessPatterns(prices).caution,false);
});
