const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

test('switching watchlist filters cancels outstanding prices and drops queued tickers', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../app/options/static/app.js'), 'utf8');
  const requests = [];
  const cache = new Map();
  let modalOpen = false;
  const ctx = vm.createContext({
    $: () => ({classList: {contains: () => modalOpen}}),
    AbortController, URLSearchParams, watchlistLastQuoteCache: cache, watchlistLastQuoteRequest: null,
    updateWatchlistLastPriceDisplay() {},
    fetch: (url, {signal}) => new Promise(resolve => requests.push({url, signal, resolve})),
  });
  vm.runInContext(source.slice(source.indexOf('function cancelWatchlistLastPrices('),
    source.indexOf('function getFilteredSymbolRows(')), ctx);
  await ctx.refreshWatchlistLastPrices([{symbol: 'HPE'}]);
  assert.equal(requests.length, 0);
  modalOpen = true;
  const broad = ctx.refreshWatchlistLastPrices(Array.from({length: 51}, (_, i) => ({symbol: 'T' + i})));
  const filtered = ctx.refreshWatchlistLastPrices([{symbol: 'HPE'}, {symbol: 'HPE'}, {symbol: 'RKLB'}]);
  assert.equal(requests[0].signal.aborted, true);
  assert.equal(new URL(requests[1].url, 'https://test').searchParams.get('symbols'), 'HPE,RKLB');
  requests[0].resolve({ok: true, json: async () => ({prices: {T0: 1}})});
  requests[1].resolve({ok: true, json: async () => ({prices: {HPE: 41.46, RKLB: 47.35}})});
  await Promise.all([broad, filtered]);
  assert.equal(requests.length, 2);
  assert.equal(cache.has('T0'), false);
  assert.equal(cache.get('RKLB').price, 47.35);
});
