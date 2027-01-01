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
