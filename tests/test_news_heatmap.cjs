const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync('app/options/static/app.js', 'utf8');
test('switching heatmap grouping clears stale selections and overlapping ticker tiles select each story once',()=>{
  const controls=new Map();
  let rendered=[];
  const ctx=vm.createContext({
    $:id=>{if(!controls.has(id))controls.set(id,{setAttribute(key,value){this[key]=value;}});return controls.get(id);},
    renderNewsTopicMap:items=>rendered=items,
  });
  vm.runInContext(source.slice(source.indexOf('let topicMapStories=[];'),source.indexOf('function renderTopicMapBranch(')),ctx);
  vm.runInContext(`topicMapStories=[
    {url:'one',topic:'AI',tickers:['NVDA','MU','NVDA']},
    {url:'two',topic:'AI',tickers:['MU']},
    {url:'three',topic:'Other topics',tickers:[]}
  ];selectedNewsGroups.add('AI');`,ctx);
  assert.equal(vm.runInContext('storiesInSelectedNewsGroups().length',ctx),2);
  ctx.setNewsMapGrouping('ticker');
  assert.equal(rendered.length,3);
  assert.equal(controls.get('#group-news-ticker')['aria-pressed'],'true');
  assert.equal(vm.runInContext('selectedNewsGroups.size',ctx),0);
  assert.deepEqual(Array.from(ctx.newsGroupNames(rendered[0])),['NVDA','MU']);
  assert.deepEqual(Array.from(ctx.newsGroupNames(rendered[2])),['No ticker matched']);
  vm.runInContext("selectedNewsGroups.add('NVDA');selectedNewsGroups.add('MU');",ctx);
  assert.equal(vm.runInContext('storiesInSelectedNewsGroups().length',ctx),2);
  ctx.setNewsMapGrouping('topic');
  assert.equal(vm.runInContext('selectedNewsGroups.size',ctx),0);
  assert.deepEqual(Array.from(ctx.newsGroupNames(rendered[0])),['AI']);
});
