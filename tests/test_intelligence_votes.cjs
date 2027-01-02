const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const js = fs.readFileSync('app/options/static/intelligence.js','utf8');
test('legacy reviews stay neutral, votes persist, switch and clear', () => {
  let saved = JSON.stringify({S:['old']});
  const ctx = {localStorage:{getItem:()=>saved,setItem:(_,v)=>saved=v}};
  vm.runInNewContext(js.slice(js.indexOf('const savedKey'),js.indexOf('let initial;')),ctx);
  const row = {ticker:'S',evidence:[{id:'old'}]};
  const vote = () => ctx.currentVote(ctx.reviewed().S,row.evidence);
  assert.equal(vote(),undefined);
  ctx.saveVote(row,'like');
  assert.equal(vote(),'like');
  ctx.saveVote(row,'neutral');
  assert.equal(vote(),'neutral');
  ctx.saveVote(row,'neutral');
  assert.equal(ctx.reviewed().S,undefined);
  ctx.saveVote(row,'neutral');
  assert.equal(vote(),'neutral');
  ctx.saveVote(row,'dislike');
  assert.equal(vote(),'dislike');
  row.evidence.push({id:'new'});
  assert.equal(vote(),null);
  ctx.saveVote(row,'dislike');
  assert.equal(vote(),'dislike');
  ctx.saveVote(row,'dislike');
  assert.equal(ctx.reviewed().S,undefined);
});

test('tile share counts respect account selection and retain watchlist labels', () => {
  const ctx = {
    applied: ['All Peaks'],
    state: {savedFilters: [], watchlist: [
      {symbol:'S', account:'A', quantity:'1000'},
      {symbol:'S', account:'B', quantity:1},
      {symbol:'W', quantity:0},
    ]},
    matchesScreenerAccounts: (item, accounts) => accounts.includes(item.account),
  };
  vm.runInNewContext(js.slice(js.indexOf('function scopeShares'),js.indexOf('const picker = section(controls, "Signal')),ctx);
  const label = symbol => ctx.tileOwnership(ctx.scopeShares().shares.get(symbol), symbol==='S');
  assert.equal(label('S'), '1,001 shares');
  assert.equal(label('W'), 'Watchlist');
  ctx.applied = ['account:B'];
  assert.equal(label('S'), '1 share');
  assert.equal(ctx.scopeShares().shares.has('W'), false);
  ctx.applied = ['account:A','account:B'];
  assert.equal(label('S'), '1,001 shares');
});

test('clear all clears only displayed tickers and keeps Interesting stars and review IDs', () => {
  let saved = JSON.stringify({OLD:['legacy']});
  const ctx = {localStorage:{getItem:()=>saved,setItem:(_,v)=>saved=v}};
  vm.runInNewContext(js.slice(js.indexOf('const savedKey'),js.indexOf('let initial;')),ctx);
  for (const ticker of ['like','neutral','dislike','interesting']) {
    ctx.saveVote({ticker,evidence:[{id:'seen'}]},ticker);
  }
  ctx.saveVote({ticker:'HIDDEN',evidence:[{id:'other'}]},'like');
  ctx.clearShownVotes(['like','neutral','dislike','interesting'].map(ticker => ({ticker})));
  assert.deepEqual(JSON.parse(saved), {interesting:{ids:['seen'],vote:'interesting'},HIDDEN:{ids:['other'],vote:'like'},OLD:['legacy'],like:{ids:['seen']},neutral:{ids:['seen']},dislike:{ids:['seen']}});
});
