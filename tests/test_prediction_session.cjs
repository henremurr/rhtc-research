const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const js = fs.readFileSync('app/options/static/prediction_markets.js','utf8');
const html = fs.readFileSync('app/options/templates/passkey_login.html','utf8');
function destination(search) {
  return vm.runInNewContext(html.slice(html.indexOf('const connectPath'), html.indexOf(';',html.indexOf('location.replace('))+1),
    {base:'/options', URLSearchParams, location:{search,replace:path=>path}});
}
test('expired market requests prompt once and passkey returns to heat map', async()=>{
  const redirects=[];
  const ctx={heatMode:true,location:{replace:url=>redirects.push(url)},fetch:async()=>({status:401})};
  vm.runInNewContext(js.slice(0,js.indexOf('const footer')),ctx);
  for(const path of ['heat-map','heat-map/contract'])
    await assert.rejects(ctx.marketFetch(path),/sign in again/);
  assert.equal(redirects.length,1);
  assert.equal(destination(new URL(redirects[0],'https://example.org').search),'/options/prediction-markets#heat-map');
  assert.equal(destination('?next=https://example.org'),'/options/');
  assert.equal(destination('?next=/options/api/youtube/connect'),'/options/api/youtube/connect');
});
test('other responses pass through unchanged', async()=>{
  for(const status of [200,403,500]){
    const response={status};
    const ctx={fetch:async()=>response};
    vm.runInNewContext(js.slice(0,js.indexOf('const footer')),ctx);
    assert.equal(await ctx.marketFetch('heat-map'),response);
  }
});
