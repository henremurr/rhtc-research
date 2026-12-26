const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync('app/options/static/app.js','utf8');
test('budget pauses batch and retry excludes saved checks',async()=>{
  const stories=Array.from({length:13},(_,i)=>({url:'url'+i,title:'Story '+i}));
  const elements={}, $=id=>elements[id]??={querySelector:()=>({replaceChildren(){},append(){}})};
  const calls=[];
  const ctx=vm.createContext({$,topicMapStories:stories,selectedNewsGroups:new Set(),
    storiesInSelectedNewsGroups:()=>stories, window:{confirm:()=>true},toast(){},
    document:{querySelectorAll:()=>[],createElement:()=>({})},
    fetch:async(_,opts)=>{
      calls.push(JSON.parse(opts.body).url);
      const pause=calls.length===2;
      return {ok:!pause,headers:{get:()=>pause?'budget':null},json:async()=>pause?{detail:'Daily limit'}:{rating:'HIGH'}};
    }});
  vm.runInContext(source.slice(source.indexOf('let newsFactCheckRunning='),source.indexOf('function renderNews(items)')),ctx);
  await ctx.checkNewsStories(stories);
  assert.equal(calls.length,2);
  assert.match($('#news-fact-check-status').textContent,/1 fact check saved · 12 deferred.*Daily limit/);
  assert.equal($('#retry-news-checks').hidden,false);
  await $('#retry-news-checks').onclick();
  assert.deepEqual(calls.slice(2),stories.slice(1).map(s=>s.url));
  assert.equal($('#retry-news-checks').hidden,true);
});
