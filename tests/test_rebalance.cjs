const test = require("node:test");
const assert = require("node:assert/strict");
const { comparePortfolio, distributionModel } = require("../app/options/static/rebalance.js");
const defaults = {
  gross: 10000,
  apr: 13,
  days: 365,
  debt: 100000,
  equity: 50,
  stress: 10,
  iraReturn: 0,
  stock: { spot: 100 },
};
test("IRA withholding, paydown, leverage and break-even use incremental interest once", () => {
  const m = distributionModel(defaults);
  assert.equal(m.deposit, 6700);
  assert.equal(m.withheld, 3300);
  assert.equal(m.saved, 871);
  assert.equal(m.cases[0].borrowed, 0);
  const x = m.cases[1];
  assert.equal(x.borrowed, 6700);
  assert.equal(x.interest, 871);
  assert.equal(x.flat, -4171);
  assert.equal(x.down, -5511);
  assert.equal(x.up, -2831);
  assert.equal(x.hurdle, 4171 / 13400);
  assert.equal(distributionModel({ ...defaults, debt: 100 }).saved, 13);
});
test("covered upside cannot meet hurdle when fully capped", () => {
  const x = distributionModel({ ...defaults, stock: { spot: 67 }, call: { strike: 70, bid: 1 } }).cases[1];
  assert.equal(x.hurdle, null);
  assert.equal(x.contracts, 2);
  assert.equal(x.up, 600 + 200 - 4171);
});
const old = {
  expiry: "2027-01-15",
  ask: 2,
  strike: 105,
  qty: 2,
  calls: [
    { strike: 110, bid: 3 },
    { strike: 101, bid: 6 },
  ],
};
const snapshot = {
  stocks: {
    AAA: { quantity: 250, free: 50, recorded: [old], spot: 100, calls: [], move: 1 },
    BBB: { quantity: 0, spot: 50, move: 8, calls: [{ strike: 55, bid: 2 }] },
  },
};
const options = {
  turnover: 100,
  cap: 100,
  income: 0.5,
  upside: 0,
  shock: 10,
  reduction: 100,
  closeCalls: true,
};
test("partial calls, self-financing sales, expiry payoff and preserved coverage", () => {
  const plan = comparePortfolio(snapshot, ["BBB"], options);
  assert.equal(plan.writes.length, 0);
  assert.equal(plan.rolls[0].choices.length, 1);
  assert.equal(plan.rolls[0].choices[0].credit, 200);
  assert.equal(plan.trims[0].cash, 24600);
  const x = plan.rotations.find((r) => r.sale === 150);
  assert.equal(x.legs[0].qty, 1);
  assert.equal(x.invested, 14800);
  assert.equal(x.premium, 200);
  assert.ok(Math.abs(x.hold - 1000) < 1e-6);
  for (const row of plan.rotations) {
    assert.ok(row.sale <= 50 + row.legs.reduce((s, l) => s + l.qty * 100, 0));
    assert.ok(row.proceeds >= row.invested + row.debit);
    assert.ok(row.lots * 100 <= row.shares);
  }
  assert.equal(comparePortfolio(snapshot, ["BBB"], { ...options, closeCalls: false }).trims[0].sale, 50);
  assert.equal(comparePortfolio(snapshot, ["BBB"], { ...options, turnover: 10 }).trims[0].sale, 25);
});
