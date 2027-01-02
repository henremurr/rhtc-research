const test = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync('app/options/static/app.js','utf8');
const rowsForPin = require('node:vm').runInNewContext(
  source.slice(source.indexOf('function bulkPinRows'), source.indexOf("$('#pin-best-btn').onclick")) + 'bulkPinRows'
);
test('SATS empty expiration windows skip without discarding available contracts', () => {
  const rows = [{error:'No listed expiration in 0-7 DTE window'}, {error:'No standard call found in 90+ DTE window'}];
  assert.equal(rowsForPin({rows}).length, 0);
  const call = {symbol:'SATS',strike:50};
  assert.deepEqual(rowsForPin({rows:[...rows,call]}), [call]);
});
test('bulk pin keeps provider errors and demo chains distinct from empty windows', () => {
  assert.throws(()=>rowsForPin({rows:[{error:'Provider timeout'}]}), /unavailable/);
  assert.throws(()=>rowsForPin({source:'demo',rows:[]}), /Demo/);
  assert.throws(()=>rowsForPin({}), /Invalid/);
});

test('Pin best checks a blank Bullish row despite a saved IRA pin and skips on repeat', async () => {
  const button={}, status={}, writes=[];
  const pinnedCalls=new Map([['ADI:IRA',{account:'IRA',strike:110}]]);
  const ctx={
    $:selector=>selector==='#pin-best-btn'?button:status,
    state:{accounts:['Bullish'],watchlist:['IRA','Bullish'].map(account=>({symbol:'ADI',account,quantity:100,share_price:100}))},
    pinnedCalls,updatedPins:new Set(),displayedScreenerRows:[{symbol:'ADI'}],
    coveredCallAvailability:()=>({available:1}),recordedCallRows:()=>[],
    eligibleHoldingCalls:calls=>calls.map(call=>({call})),
    incomeForRow:()=>100,incomePerDte:()=>10,refreshPinnedQuotes:async()=>{},
    fetch:async(url,options)=>{
      if(options.method==='PUT') writes.push(JSON.parse(options.body));
      return {ok:true,json:async()=>options.body?JSON.parse(options.body):
        {rows:[{expiry:'2099-01-01',strike:120,price:105,bid:1,ask:2,dte:10}]}};
    }
  };
  require('node:vm').runInNewContext(
    source.slice(source.indexOf('function matchesScreenerAccount('),source.indexOf('function belongsToAccountGroup'))+
    source.slice(source.indexOf('function bestDailyPin')),ctx);
  await button.onclick();
  assert.equal(writes[0].account,'Bullish');
  assert.equal(pinnedCalls.get('ADI:IRA').strike,110);
  assert.equal(pinnedCalls.get('ADI:Bullish').strike,120);
  await button.onclick();
  assert.equal(writes.length,1);
  assert.match(status.textContent,/Already pinned 1/);
});
