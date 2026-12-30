const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

test('reports reconcile premium and assignment across accounts, with distinct cost bases', () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const controls = new Map();
  const accounts = ['Fidelity Brokerage', 'Fidelity IRA'];
  const state = {
    accounts, peaks: [], rows: [],
    watchlist: [
      {symbol: 'ABC', account: accounts[0], quantity: 200, share_price: 10},
      {symbol: 'ABC', account: accounts[1], quantity: 100, share_price: 20},
      {symbol: 'ABC', account: 'Schwab PRCA', quantity: 900, share_price: 40},
    ],
  };
  const call = (account, quantity, premium, expiry = '2026-12-18') => ({
    row: {symbol: 'ABC', expiry, strike: 25, bid: 1, ask: 2, price: 22, recordedCall: {account}},
    quantity, incomeCents: premium,
  });
  const calls = [call(accounts[0], 2, 10001), call(accounts[1], 1, 5002)];
  const context = vm.createContext({
    state, calls, fmt: (value, digits = 2) => Number(value).toFixed(digits), safe: String,
    $: selector => {
      if (!controls.has(selector)) controls.set(selector, {clientWidth: 270});
      return controls.get(selector);
    },
    ResizeObserver: class { observe() {} },
    contractLabel: row => row.expiry,
    visibleScreenerCalls: calls,
    isLevelModel: () => false,
  });
  vm.runInContext(
    source.slice(source.indexOf('function hasPositiveQuantity('), source.indexOf('function belongsToAccountGroup(')) +
    source.split('\n').find(line => line.startsWith('function symbolPositionCost(')) + '\n' +
    source.slice(source.indexOf('function screenerDollars('), source.indexOf("$('#rows').addEventListener('change'")),
    context,
  );

  context.updateScreenerTotals([{symbol: 'ABC', price: 22}, {symbol: 'ABC', price: 22}]);
  assert.equal(controls.get('#screener-holding-cost').textContent, '$4000.00');
  assert.equal(controls.get('#screener-holding-current').textContent, '$6600.00');
  assert.equal(controls.get('#screener-holding-recorded').textContent, '$150.03');
  state.watchlist.push({symbol: 'CASH', account: accounts[0], quantity: 13000, share_price: 1.01});
  context.updateScreenerTotals([{symbol: 'ABC', price: 22}, {symbol: 'CASH', price: 67}]);
  assert.equal(controls.get('#screener-holding-cost').textContent, '$17130.00');
  assert.equal(controls.get('#screener-holding-current').textContent, '$19730.00');
  assert.equal(controls.get('#screener-holding-recorded').textContent, '$150.03');
  const timeline = controls.get('#income-timeline-months').innerHTML;
  assert.match(timeline, /Premiums<\/th><td>\$150\.03/);
  assert.match(timeline, /If assigned \(net\)<\/th><td>\$3500\.00/);
  assert.doesNotMatch(timeline, /Fidelity Brokerage|Fidelity IRA/);
  calls[1].row.strike = 4;
  context.updateIncomeTimeline(calls);
  assert.match(controls.get('#income-timeline-months').innerHTML, /If assigned \(net\)<\/th><td>\$1400\.00/);
  calls[1].row.strike = 25;
  const sheet = context.tradeSheetSnapshot();
  assert.equal(sheet.rows.find(row => row[1] === accounts[0])[2], '200');
  assert.equal(sheet.rows.find(row => row[1] === accounts[1])[2], '100');
  assert.equal(sheet.rows.at(-1).slice(7).join(' '), '$4000.00 $150.03 3.75% $3500.00 $3650.03');

  calls.push(call(accounts[0], 0, 3000, null));
  context.updateIncomeTimeline(calls);
  assert.match(controls.get('#income-timeline-months').innerHTML, /Expiration unavailable/);
  assert.match(controls.get('#income-timeline-months').innerHTML, /Premiums<\/th><td>\$30\.00/);
  assert.equal(context.tradeSheetSnapshot().rows.at(-1).slice(7).join(' '), '— $180.03 — — —');
  calls.push(call(accounts[1], 1, 20000, '2029-06-15'));
  const sortedSheet = context.tradeSheetSnapshot();
  assert.equal(sortedSheet.rows.map(row => row[0]).join('|'), 'ABC|ABC|ABC|ABC|Grand total');
  assert.equal(sortedSheet.rows.map(row => row[8]).join('|'), '$200.00|$100.01|$50.02|$30.00|$380.03');
  assert.equal(sortedSheet.total_rows.join(), '4');
  calls.pop();
  assert.equal(controls.get('#screener-holding-pinned').textContent, '$0.00');
  const pin = call(accounts[1], 1, 1234);
  delete pin.row.recordedCall;
  pin.row.savedPin = {account: accounts[1]};
  calls.push(pin);
  context.updateScreenerTotals([{symbol: 'ABC', price: 22}]);
  assert.equal(controls.get('#screener-holding-recorded').textContent, '$180.03');
  const premium = controls.get('#screener-holding-pinned');
  const toggle = controls.get('#screener-forecast');
  const label = controls.get('#screener-premium-label');
  assert.equal(premium.textContent, '$12.34');
  assert.equal(toggle.disabled, true);
  calls[0].row.dte = 14;
  calls[1].row.dte = 0;
  calls[2].row.dte = 100;
  pin.row.dte = 26;
  pin.incomeCents = 1207500;
  context.updateScreenerTotals();
  assert.equal(toggle.disabled, false);
  toggle.onclick();
  assert.equal(toggle.textContent, 'Pinned');
  assert.equal(label.textContent, '52-weeks');
  assert.equal(premium.textContent, '$219765.00');
  const recordedToggle = controls.get('#recorded-forecast');
  const recorded = controls.get('#screener-holding-recorded');
  recordedToggle.onclick();
  assert.equal(recordedToggle.textContent, 'Recorded');
  assert.equal(controls.get('#recorded-premium-label').textContent, '52-weeks');
  assert.equal(recorded.textContent, '$3276.55');
  assert.equal(premium.textContent, '$219765.00');
  calls[0].row.dte = 2;
  context.updateScreenerTotals();
  assert.equal(premium.textContent, '$313950.00');
  toggle.onclick();
  assert.equal(recorded.textContent, '$4680.78');
  recordedToggle.onclick();
  assert.equal(recorded.textContent, '$180.03');
  assert.equal(recordedToggle.textContent, 'Forecast');
  assert.equal(controls.get('#recorded-premium-label').textContent, 'Recorded');
  assert.equal(premium.textContent, '$12075.00');
  assert.equal(label.textContent, 'Pinned');
  assert.equal(toggle.textContent, 'Forecast');
});

test('composite score uses the server-verified FIS eligibility and expires in the browser', () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const context = vm.createContext({});
  vm.runInContext(
    source.split('\n').find(line => line.startsWith('function callScoreValue(')) + '\n' +
    source.slice(source.indexOf('function combinedRhtcScore('), source.indexOf('function fisMarkup(')),
    context,
  );
  const now = new Date().toISOString();
  const assessment = {fis: 90, as_of: now, reviewed_at: now, review_approved: true,
    review_note: 'Evidence reviewed', adjustment: 0.25};
  const row = {stock_score: 4, call_score: 3.5, forward_intelligence: assessment};
  assert.equal(context.combinedRhtcScore(row), 7.5);
  assessment.adjustment_eligible = true;
  assert.equal(context.combinedRhtcScore(row), 7.75);
  assessment.as_of = new Date(Date.now() - 13 * 3600000).toISOString();
  assert.equal(context.combinedRhtcScore(row), 7.5);
  assert.equal(context.combinedRhtcScore({...row, call_score: ' '}), null);
});

test('PDF preview retries the same snapshot after sign-in on Apple mobile', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/dashboard-reports.js'), 'utf8');
  const requests = [];
  let inlinePdf;
  const context = vm.createContext({
    AbortController,
    appleMobile: true,
    printRequest: undefined,
    printStatus: {replaceChildren(...children) { this.children = children; }},
    printButton: {},
    preparedPdfUrl: undefined,
    previewDownload: {},
    document: {createElement: () => ({})},
    URL: {createObjectURL: () => 'blob:retry-pdf'},
    setInlinePrintPdf: url => { inlinePdf = url; },
    fetch: async (url, options) => {
      requests.push({url, body: options.body, credentials: options.credentials});
      return requests.length === 1 ? {status: 401} : {
        status: 200, ok: true, headers: new Headers({'Content-Type': 'application/pdf'}),
        blob: async () => new Blob(['%PDF-']),
      };
    },
  });
  vm.runInContext(source.slice(source.indexOf(' async function prepareTablePdf('),
    source.indexOf('\n }', source.indexOf(' async function prepareTablePdf(')) + 3), context);
  const snapshot = {account: 'Fidelity IRA', rows: [['ABC']]};
  await context.prepareTablePdf(snapshot, 'trade-sheet');
  const [, signIn, , retry] = context.printStatus.children;
  assert.equal(signIn.href, '/options/login');
  assert.equal(retry.textContent, 'Retry PDF');
  assert.equal(context.previewDownload.hidden, true);
  retry.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 2);
  assert.deepEqual(requests[0], requests[1]);
  assert.equal(context.previewDownload.hidden, false);
  assert.equal(inlinePdf, 'blob:retry-pdf');
});

test('custom watchlist accounts include assigned tickers without share details but brokerage filters still require holdings', () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const controls = {'#symbol-filter': {value: ''}, '#symbol-peak-filter': {value: 'account:CyberSecurity'}, '#symbol-order-by': {value: 'symbol'}};
  const panw = {symbol: 'PANW', account: 'CyberSecurity', quantity: null, share_price: null};
  const context = vm.createContext({
    $: selector => controls[selector],
    state: {
      customAccounts: ['CyberSecurity', 'Cloud'],
      watchlist: [
        {symbol: 'PANW', account: null, quantity: null},
        panw,
        {symbol: 'CRWD', account: 'CyberSecurity', quantity: 10, share_price: 20},
        {symbol: 'PANW', account: 'Cloud', quantity: null},
        {symbol: 'PANW', account: 'Fidelity Brokerage', quantity: null},
        {symbol: 'NVDA', account: 'Fidelity Brokerage', quantity: 100, share_price: 10},
      ],
    },
    compareManagerRows: (a, b) => a.symbol.localeCompare(b.symbol),
  });
  for (const name of ['hasPositiveQuantity', 'hasHoldingDetails', 'getFilteredSymbolRows']) {
    const start = source.indexOf('function ' + name + '(');
    assert.notEqual(start, -1);
    vm.runInContext(source.slice(start, source.indexOf('\n', start)), context);
  }
  const rows = () => Array.from(context.getFilteredSymbolRows());
  assert.deepEqual(rows().map(row => row.symbol), ['CRWD', 'PANW']);
  assert.equal(rows().find(row => row.symbol === 'PANW'), panw);
  controls['#symbol-filter'].value = 'panw';
  assert.deepEqual(rows(), [panw]);
  controls['#symbol-filter'].value = '';
  controls['#symbol-peak-filter'].value = 'account:Cloud';
  assert.deepEqual(rows().map(row => row.account), ['Cloud']);
  controls['#symbol-peak-filter'].value = 'account:Fidelity Brokerage';
  assert.deepEqual(rows().map(row => row.symbol), ['NVDA']);
  controls['#symbol-peak-filter'].value = 'Holdings';
  assert.deepEqual(rows().map(row => row.symbol), ['CRWD', 'NVDA']);
  controls['#symbol-peak-filter'].value = 'All';
  assert.equal(rows().length, 6);
});

test('watchlist price sorting uses market quotes, keeps unavailable quotes last, and reorders after async refresh', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const row = (symbol, share_price) => ({symbol, share_price});
  const data = [row('PANW', 1), row('GEN', 999), row('NET', 2), row('NOQUOTE', 5), row('GEN', 8)];
  let rows = data.map(item => ({dataset: item}));
  let editing = false;
  const order = {value: 'price-asc'};
  const cache = new Map();
  const requests = [];
  const list = {
    querySelector: () => editing ? {} : null,
    querySelectorAll: () => rows,
    append: (...sorted) => { rows = sorted; },
  };
  const context = vm.createContext({
    $: selector => ({'#symbol-order-by': order, '#symbol-list': list, '#symbols-modal': {classList: {contains: () => true}}})[selector],
    watchlistLastQuoteCache: cache, watchlistLastQuoteRequest: null,
    AbortController, URLSearchParams,
    updateWatchlistLastPriceDisplay() {},
    fetch: (url, options) => new Promise(resolve => requests.push({url, options, resolve})),
  });
  vm.runInContext(source.slice(source.indexOf('function compareSymbolRows('), source.indexOf('function canAddCoveredCall(')), context);
  vm.runInContext(source.slice(source.indexOf('function cancelWatchlistLastPrices('), source.indexOf('function strategicEquityMarkup(')), context);
  const pending = context.refreshWatchlistLastPrices(data);
  assert.equal(requests.length, 1);
  requests[0].resolve({ok: true, json: async () => ({prices: {PANW: 500.95, GEN: 32.82, NET: 396.92, NOQUOTE: null}})});
  await pending;
  const symbols = () => rows.map(item => item.dataset.symbol);
  assert.deepEqual(symbols(), ['GEN', 'GEN', 'NET', 'PANW', 'NOQUOTE']);
  assert.deepEqual(Array.from(data.slice().sort((a,b) => context.compareManagerRows(a,b,'price-desc')), item => item.symbol), ['PANW','NET','GEN','GEN','NOQUOTE']);
  order.value = 'price-desc';
  context.reorderWatchlistPriceRows();
  assert.deepEqual(symbols(), ['PANW','NET','GEN','GEN','NOQUOTE']);
  editing = true;
  order.value = 'price-asc';
  context.reorderWatchlistPriceRows();
  assert.deepEqual(symbols(), ['PANW','NET','GEN','GEN','NOQUOTE']);
  editing = false;
  order.value = 'symbol';
  context.reorderWatchlistPriceRows();
  assert.deepEqual(symbols(), ['PANW','NET','GEN','GEN','NOQUOTE']);
  order.value = 'price-asc';
  context.reorderWatchlistPriceRows();
  assert.deepEqual(symbols(), ['GEN','GEN','NET','PANW','NOQUOTE']);
});

test('Level sizes custom research calls using Invest while protecting recorded and brokerage calls', () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const messages = [];
  let renders = 0;
  const state = {mode: 'overview', customAccounts: ['CyberSecurity'], watchlist: []};
  const ctx = vm.createContext({state, toast: message => messages.push(message), renderRows: () => renders++,
    fmt: value => value.toFixed(2), coveredCallAvailability: () => ({available: 1}), quantityForPrice: () => 1});
  vm.runInContext(source.slice(source.indexOf('const screenerQuantityOverrides ='), source.indexOf('const visibleScreenerCalls =')), ctx);
  const pin = (symbol, price, account = 'CyberSecurity') => ({symbol, price, savedPin: {account}, expiry: '2027-01-15', strike: 525});
  const invest = {value: '$10,000'};
  ctx.$ = selector => { assert.equal(selector, '#max-spend'); return invest; };
  vm.runInContext(source.slice(source.indexOf('function parseMaxSpend'), source.indexOf('function formatMaxSpend')), ctx);
  const panw = pin('PANW', 500.95), akam = pin('AKAM', 118.59), gen = pin('GEN', 32.82);
  const brokerage = pin('REAL', 50, 'Fidelity IRA');
  const recorded = {...pin('REC', 50), recordedCall: {account: 'CyberSecurity', quantity: 2}};
  const invalid = pin('MISSING', null), unavailable = {...pin('ERR', 50), error: 'No quote'};
  state.watchlist.push(...[panw, akam, gen, brokerage].map(row => ({symbol: row.symbol, account: row.savedPin.account, quantity: 100})));
  ctx.rows = [panw, akam, gen, brokerage, recorded, invalid, unavailable, {symbol: 'CASH', price: 9999}];
  vm.runInContext('displayedScreenerRows = rows; levelDisplayedCalls()', ctx);
  assert.equal(ctx.screenerQuantity(panw), 0);
  assert.equal(ctx.screenerQuantity(akam), 0);
  assert.equal(ctx.screenerQuantity(gen), 3);
  assert.equal(ctx.screenerQuantity(brokerage), 1);
  assert.equal(ctx.isLevelModel(akam), true);
  assert.equal(ctx.isLevelModel(brokerage), false);
  assert.equal(recorded.recordedCall.quantity, 2);
  assert.equal(ctx.isLevelModel(invalid), false);
  assert.equal(ctx.isLevelModel(unavailable), false);
  assert.equal(renders, 1);
  assert.match(messages[0], /1 limited by covered shares/);
  invest.value = '$11,859';
  ctx.levelDisplayedCalls();
  assert.equal(ctx.screenerQuantity(akam), 1);
  invest.value = '';
  ctx.levelDisplayedCalls();
  assert.equal(renders, 2);
});
