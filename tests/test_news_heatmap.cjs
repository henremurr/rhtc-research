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
  vm.runInContext(source.slice(source.indexOf('let topicMapStories=[];'),source.indexOf('function renderTopicTile(')),ctx);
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

test('ticker grid renders every matched symbol and count, even when many stories are unmatched',()=>{
  const elements=new Map();
  function element(){
    return {children:[],style:{setProperty(){}},setAttribute(k,v){this[k]=v;},
      append(...children){this.children.push(...children);},replaceChildren(...children){this.children=children;},
      addEventListener(k,fn){this[k]=fn;}};
  }
  const map=element();
  const ctx=vm.createContext({
    $:id=>{if(!elements.has(id))elements.set(id,element());return elements.get(id);},
    state:{watchlist:[{symbol:'T000',quantity:2},{symbol:'T001',quantity:0}]},
    renderNewsTopicMap:()=>{},document:{createElement:element},updateTopicMapSelection:()=>{},
  });
  vm.runInContext(source.slice(source.indexOf('let topicMapStories=[];'),source.indexOf('function renderTopicTile(')),ctx);
  const counts=new Map([['No ticker matched',5000],...Array.from({length:130},(_,i)=>['T'+String(i).padStart(3,'0'),i===1?4:1])]);
  ctx.renderTickerMap(counts,map);
  assert.equal(map.children[0]['data-holding'],'true');
  assert.equal(map.children[1]['data-holding'],undefined);
  assert.equal(map.children[0]['data-outside-watchlist'],undefined);
  assert.equal(map.children[1]['data-outside-watchlist'],undefined);
  assert.equal(map.children[2]['data-outside-watchlist'],'true');
  assert.equal(map.children.length,130);
  assert.equal(map.children[0].children[0].textContent,'T000');
  assert.equal(map.children[0].children[1].textContent,'1');
  assert.equal(map.children[129].children[0].textContent,'T129');
  assert.equal(elements.get('#news-unmatched-tickers').textContent,'No ticker matched · 5,000');
  map.children[0].click();
  assert.equal(map.children[0]['aria-pressed'],'true');
  assert.equal(vm.runInContext("selectedNewsGroups.has('T000')",ctx),true);
  vm.runInContext("newsTickerOrder='count'",ctx);
  ctx.renderTickerMap(counts,map);
  assert.equal(map.children.length,130);
  assert.equal(map.children[0].children[0].textContent,'T001');
  assert.equal(map.children[1].children[0].textContent,'T000');
  assert.equal(map.children[1]['aria-pressed'],'true');
  assert.equal(map.children[129].children[0].textContent,'T129');
  assert.equal(elements.get('#news-unmatched-tickers').textContent,'No ticker matched · 5,000');
  vm.runInContext("newsTickerOrder='ticker'",ctx);
  ctx.renderTickerMap(counts,map);
  assert.equal(map.children[0].children[0].textContent,'T000');
  assert.equal(map.children[0]['aria-pressed'],'true');
  ctx.renderTickerMap(new Map([['No ticker matched',10]]),map);
  assert.equal(map.children.length,0);
  assert.equal(elements.get('#news-unmatched-tickers').hidden,false);
  ctx.renderTickerMap(new Map([['MU',1]]),map);
  assert.equal(elements.get('#news-unmatched-tickers').hidden,true);
});

test('multiple ticker accounts restrict all list actions to union of positive share holdings',()=>{
  const ctx=vm.createContext({state:{watchlist:[
    {symbol:'MU',account:'Fidelity IRA',quantity:100},{symbol:'MU',account:'Schwab PRCA',quantity:200},
    {symbol:'NVDA',account:'Schwab PRCA',quantity:0.5},{symbol:'OKLO',account:'Fidelity Brokerage',quantity:100},
    {symbol:'CASH',account:'Fidelity IRA',quantity:1000},{symbol:'AMD',account:'',quantity:100},
    {symbol:'OKLO',account:'Fidelity IRA',quantity:0},
    {symbol:'AVAV',account:'Fidelity IRA'},{symbol:'ONDS',account:'Schwab PRCA',quantity:null},
    {symbol:'UMAC',account:'Fidelity IRA',quantity:''},{symbol:'USAR',account:'Fidelity IRA',quantity:0},
    {symbol:'PL',account:'Fidelity IRA',quantity:-1},{symbol:'BW',account:'Fidelity IRA',quantity:'bad'},
    {symbol:'TEST',account:'Fidelity IRA',quantity:true}
  ]}});
  vm.runInContext(source.slice(source.indexOf('let topicMapStories=[];'),source.indexOf('function renderTopicTile(')),ctx);
  vm.runInContext(`topicMapStories=[
    {url:'one',topic:'AI',tickers:['MU','OKLO']},
    {url:'two',topic:'AI',tickers:['MU','NVDA']},
    {url:'three',topic:'Energy',tickers:['OKLO']},
    {url:'four',topic:'AI',tickers:['AMD','AVAV','ONDS','UMAC','USAR','PL','BW','TEST']},
    {url:'five',topic:'Other topics',tickers:[]}
  ];newsMapGrouping='ticker';selectedNewsTickerAccounts.add('Schwab PRCA');selectedNewsTickerAccounts.add('Fidelity IRA');`,ctx);
  assert.deepEqual(Array.from(vm.runInContext('newsAccountTickerSet()',ctx)).sort(),['MU','NVDA']);
  assert.deepEqual(Array.from(ctx.newsStoriesInAccountScope(),story=>story.url),['one','two']);
  assert.deepEqual(Array.from(vm.runInContext("newsGroupNames(topicMapStories[0],'ticker',newsAccountTickerSet())",ctx)),['MU']);
  vm.runInContext("selectedNewsGroups.add('MU');selectedNewsGroups.add('NVDA');",ctx);
  assert.deepEqual(Array.from(ctx.storiesInSelectedNewsGroups(),story=>story.url),['one','two']);
  vm.runInContext("selectedNewsTickerAccounts.clear();selectedNewsTickerAccounts.add('Vanguard 401k')",ctx);
  assert.equal(ctx.newsStoriesInAccountScope().length,0);
  vm.runInContext("newsMapGrouping='topic'",ctx);
  assert.equal(ctx.newsStoriesInAccountScope().length,5);
  vm.runInContext("newsMapGrouping='ticker';selectedNewsTickerAccounts.clear()",ctx);
  assert.equal(ctx.newsStoriesInAccountScope().length,5);
});

test('brief scope combines selected peak, topic and ticker, respecting selected accounts',()=>{
  const ctx=vm.createContext({$:()=>({value:'DS/I'}),selectedTopicFilters:new Set(['Aerospace']),newsMapGrouping:'ticker',topicMapMode:'map',selectedNewsGroups:new Set(['RKLB']),newsAccountTickerSet:()=>new Set(['RKLB','PL'])});
  vm.runInContext(source.slice(source.indexOf('function currentNewsBriefScope('),source.indexOf('async function analyzeNewsStory(')),ctx);
  const plain=x=>JSON.parse(JSON.stringify(x));
  assert.deepEqual(plain(ctx.currentNewsBriefScope()),{peak:'DS/I',topics:['Aerospace'],tickers:['RKLB']});
  assert.deepEqual(plain(ctx.currentNewsBriefScope('ticker',new Set(),new Set(['PL','RKLB']))),{peak:'DS/I',topics:['Aerospace'],tickers:['PL','RKLB']});
  assert.deepEqual(plain(ctx.currentNewsBriefScope('topic',new Set(['Aerospace']),null)),{peak:'DS/I',topics:['Aerospace'],tickers:[]});
});

test('brief sentiment colors only list markers, strips metadata, and defaults to neutral',()=>{
  const ctx=vm.createContext({});
  vm.runInContext(source.slice(source.indexOf('function newsBriefBullet('),source.indexOf('function renderAnalysis(')),ctx);
  const escape=x=>x.replace(/</g,'&lt;');
  assert.equal(ctx.newsBriefListItem('[POSITIVE] Award',escape),'<li class="brief-positive" title="positive">Award</li>');
  assert.equal(ctx.newsBriefListItem('[NEGATIVE] Delay',escape),'<li class="brief-negative" title="negative">Delay</li>');
  assert.equal(ctx.newsBriefListItem('Monitor <data>',escape),'<li class="brief-neutral" title="neutral">Monitor &lt;data></li>');
  assert.match(source,/body\[data-theme="dark"\] \.brief-neutral::marker\{color:#fff\}/);
  assert.match(source,/list\.map\(item=>newsBriefListItem\(item\.text,renderInline/);
});

test('brief removes adjacent citation labels from presentation while keeping raw evidence',()=>{
  const ctx=vm.createContext({});
  vm.runInContext(source.slice(source.indexOf('function stripNewsBriefCitations('),source.indexOf('function printNewsSummary(')),ctx);
  const raw='Contract awarded [S0001][S0002]. Watch progress [S0001, S0002].';
  assert.equal(ctx.stripNewsBriefCitations(raw),'Contract awarded. Watch progress.');
  assert.equal(ctx.stripNewsBriefCitations('Fuel supply improved [S0001] but risk remains.'),'Fuel supply improved but risk remains.');
  assert.match(raw,/\[S0001\]/);
  assert.match(source,/escapeHtml\(stripNewsBriefCitations\(value\)\)/);
});

test('summary displays precise estimated cost without misrepresenting unavailable usage',()=>{
  const ctx=vm.createContext({});
  vm.runInContext(source.slice(source.indexOf('function newsSummaryCostLabel('),source.indexOf('function printNewsSummary(')),ctx);
  assert.equal(ctx.newsSummaryCostLabel(0.01234),'Estimated OpenAI cost: $0.0123');
  assert.equal(ctx.newsSummaryCostLabel(0.000001),'Estimated OpenAI cost: <$0.0001');
  assert.equal(ctx.newsSummaryCostLabel(null),'Estimated OpenAI cost: unavailable');
  assert.equal(ctx.newsSummaryCostLabel(0),'Estimated OpenAI cost: $0.0000');
});

test('ticker account menu expands the news panel rather than being clipped on small result sets',()=>{
  const template=fs.readFileSync('app/options/templates/index.html','utf8');
  assert.match(template,/id="news-ticker-account-control"><span>Accounts<\/span><details id="news-ticker-accounts"/);
  assert.match(template,/#news-ticker-account-control\{height:auto;/);
  assert.match(template,/#news-ticker-accounts>\.news-relevance-options\{position:static;/);
  assert.match(template,/#news-ticker-account-items\{[^}]*overflow-y:auto;[^}]*touch-action:pan-y/);
});

test('custom research accounts include watchlist-only symbols in news and mixed account selections',()=>{
  const ctx=vm.createContext({state:{customAccounts:['CyberSecurity'],watchlist:[
    {symbol:'PANW',account:'CyberSecurity'},{symbol:'CRWD',account:'CyberSecurity',quantity:null},
    {symbol:'FTNT',account:'CyberSecurity',quantity:0},{symbol:'CASH',account:'CyberSecurity',quantity:100},
    {symbol:'PANW',account:'',quantity:0},{symbol:'MU',account:'Fidelity IRA',quantity:100},
    {symbol:'NVDA',account:'Fidelity IRA'},{symbol:'NET',account:'',quantity:0}
  ]}});
  vm.runInContext(source.slice(source.indexOf('let topicMapStories=[];'),source.indexOf('function renderTopicTile(')),ctx);
  vm.runInContext(`topicMapStories=[
    {url:'panw',topic:'Cybersecurity',tickers:['PANW','NVDA']},
    {url:'crwd',topic:'Cybersecurity',tickers:['CRWD','FTNT']},
    {url:'mu',topic:'AI',tickers:['MU']},
    {url:'nvda',topic:'AI',tickers:['NVDA']},
    {url:'net',topic:'Cybersecurity',tickers:['NET']},
    {url:'general',topic:'Cybersecurity',tickers:[]}
  ];newsMapGrouping='ticker';selectedNewsTickerAccounts.add('CyberSecurity');`,ctx);
  assert.deepEqual(Array.from(vm.runInContext('newsAccountTickerSet()',ctx)).sort(),['CRWD','FTNT','PANW']);
  assert.deepEqual(Array.from(ctx.newsStoriesInAccountScope(),s=>s.url),['panw','crwd']);
  assert.deepEqual(Array.from(vm.runInContext("newsGroupNames(topicMapStories[0],'ticker',newsAccountTickerSet())",ctx)),['PANW']);
  vm.runInContext("selectedNewsGroups.add('CRWD');selectedNewsGroups.add('FTNT');",ctx);
  assert.deepEqual(Array.from(ctx.storiesInSelectedNewsGroups(),s=>s.url),['crwd']);
  vm.runInContext("selectedNewsGroups.clear();selectedNewsTickerAccounts.add('Fidelity IRA');",ctx);
  assert.deepEqual(Array.from(vm.runInContext('newsAccountTickerSet()',ctx)).sort(),['CRWD','FTNT','MU','PANW']);
  assert.deepEqual(Array.from(ctx.newsStoriesInAccountScope(),s=>s.url),['panw','crwd','mu']);
  vm.runInContext("selectedNewsTickerAccounts.delete('CyberSecurity');",ctx);
  assert.deepEqual(Array.from(ctx.newsStoriesInAccountScope(),s=>s.url),['mu']);
});

test('industry groups keep company classifications intact and ignore story vocabulary',()=>{
  const ctx=vm.createContext({});
  vm.runInContext(source.slice(source.indexOf('function classifyNewsTickers'),source.indexOf('async function renderNewsClasses')),ctx);
  const names=['AAA','BBB','CCC','DDD','AAA'];
  const context={AAA:{industry:'Electric Utilities',analysis:'Press release'},
    BBB:{industry:' electric  utilities '},CCC:{industry:'Semiconductors'},DDD:{analysis:'Utilities'}};
  const groups=ctx.classifyNewsTickers(names,context,10);
  assert.deepEqual(Array.from(groups,g=>g.label),['Electric Utilities','Semiconductors','Industry unavailable']);
  assert.equal(groups[0].members.join(','),'AAA,BBB');
  const capped=ctx.classifyNewsTickers(names,context,2);
  assert.equal(capped[1].label,'Other industries');
  assert.match(capped[1].breakdown,/Semiconductors/);
  assert.equal(capped[1].members.join(','),'CCC,DDD');
  assert.equal(ctx.classifyNewsTickers(names,context,1)[0].members.length,4);
  assert.equal(ctx.classifyNewsTickers(names,{},10).length,1);
  assert.equal(ctx.classifyNewsTickers([],{},5).length,0);
  const many=Object.fromEntries(Array.from({length:22},(_,i)=>["T"+i,{industry:"Industry "+i}]));
  assert.equal(ctx.classifyNewsTickers(Object.keys(many),many,15).length,15);
  assert.equal(ctx.classifyNewsTickers(Object.keys(many),many,Infinity).length,22);
});

test('industry browsing leaves tickers unselected and ticker picks retain only industries sharing stories',()=>{
  const ctx=vm.createContext({});
  vm.runInContext(source.slice(source.indexOf('let topicMapStories=[];'),source.indexOf('async function renderNewsClasses')),ctx);
  vm.runInContext(`newsMapGrouping='ticker';
    topicMapStories=[{tickers:['A','B']},{tickers:['C']}];
    const groups=classifyNewsTickers(['A','B','C'],{A:{industry:'Tech'},B:{industry:'Power'},C:{industry:'Media'}},10);
    groups.forEach(g=>toggleNewsIndustry(g.label));`,ctx);
  assert.equal(vm.runInContext('selectedNewsGroups.size',ctx),0);
  vm.runInContext("selectedNewsGroups.add('A');narrowNewsIndustries(groups)",ctx);
  assert.deepEqual(Array.from(vm.runInContext('selectedNewsIndustries',ctx)).sort(),['Power','Tech']);
  vm.runInContext("toggleNewsIndustry('Media')",ctx);
  assert.equal(vm.runInContext('selectedNewsGroups.size',ctx),0);
});
