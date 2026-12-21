const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync('app/options/static/dashboard-review.js', 'utf8');
const template = fs.readFileSync('app/options/templates/index.html', 'utf8');
test('decision summary and empty state identify the review scope, not the screener account', () => {
  const account = {value: 'All Accounts'};
  const header = {};
  const messages = [];
  const ctx = vm.createContext({
    account, find: () => header,
    decisionList: {querySelector: () => null}, automatedChecks: 0,
    visibleDecisions: [], dismissedDecisions: new Set(), decisionItem: () => {},
    compactList: (id, items, draw, empty) => messages.push(empty)
  });
  vm.runInContext(source.slice(source.indexOf('  function decisionAccountLabel('),
    source.indexOf('  async function screenDecisions(')), ctx);
  // Exercise the same header update used when switching the Review account.
  const updateHeader = source.match(/find\('review-decision-account'\)\.textContent = decisionAccountLabel\(scope\);/)[0];
  for (const [scope, label, message] of [
    ['All Accounts', 'All Accounts', 'No decisions need attention across all accounts.'],
    ['Schwab PRCA', 'Schwab PCRA', 'No decisions need attention for Schwab PCRA.'],
    ['Fidelity Brokerage', 'Fidelity Brokerage', 'No decisions need attention for Fidelity Brokerage.'],
    ['No account', 'Unassigned holdings', 'No decisions need attention for unassigned holdings.'],
    ['Fidelity IRA', 'Fidelity IRA', 'No decisions need attention for Fidelity IRA.'],
  ]) {
    account.value = scope;
    ctx.scope = scope;
    vm.runInContext(updateHeader, ctx);
    ctx.drawDecisions();
    assert.equal(header.textContent, label);
    assert.equal(messages.pop(), message);
  }
  assert.match(template, /Decisions and Triggers · <span id="review-decision-account">All Accounts<\/span>/);
});
