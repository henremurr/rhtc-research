const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const source=readFileSync('app/options/static/news-source-manager.js','utf8');
const controls=source.slice(source.indexOf('function govDocumentControls('),source.indexOf('async function govOpenDocument('));
const render=source.slice(source.indexOf('function govRender('),source.indexOf('async function govLoad('));
test('GovInfo renders empty and populated scan results without shadowing payload',()=>{
 const el=()=>({textContent:'',style:{},dataset:{},setAttribute(){},children:[],replaceChildren(){this.children=[]},append(...args){this.children.push(...args)}});
 const actions=[];
 const ctx={govAnalyzed:new Set(),govMarkAnalyzed(){},govPanel:el(),govStatus:el(),govHistory:el(),govRecords:el(),govRun:el(),govOverride:el(),govTest:el(),govBusy:false,govOpenDocument:(url,action)=>actions.push({url,action}),govOverrideLimit:30,govEnabled:el(),govTime:el(),govLimit:el(),govCollections:el(),dateLabel:x=>x,document:{createElement:el,createTextNode:x=>x},node:(tag,text,parent)=>{const e=el();e.textContent=text;parent.append(e);return e}};
 vm.createContext(ctx);vm.runInContext(controls+'\n'+render,ctx);
 const data={configured:true,source_enabled:true,config:{enabled:true,time_pt:'05:00',daily_limit:30,collections:['BILLS']},collections:{BILLS:'Bills'},documents:[],history:[],used_today_utc:30,total:0,reset_at:'2026-12-23T00:00:00Z'};
 ctx.govRender(data);assert.match(ctx.govStatus.textContent,/allowance resets/);assert.equal(ctx.govRun.disabled,true);assert.equal(ctx.govOverride.disabled,false);
 ctx.govRender({...data,running:true});assert.equal(ctx.govOverride.disabled,true);
 ctx.govRender({...data,source_enabled:false});assert.equal(ctx.govOverride.disabled,true);
 ctx.govRender({...data,total:1,used_today_utc:1,documents:[{title:'NASA bill',url:'https://www.govinfo.gov/app/details/BILLS-119hr7273eh',published_at:'2026-12-01',peak:'DS/I',stage:'Bill',tickers:[]}],history:[{started:'2026-12-22',trigger:'scheduled',result:{status:'completed',added:1,collections:{BILLS:{retrieved:500,limit:500,available:900,relevant:10,duplicates:9,added:1,bounded:true}}}}]});
 assert.match(ctx.govHistory.children[2].textContent,/500 retrieved \/ 500 limit · 900 available · 10 relevant · 9 duplicates · 1 new/);
 assert.equal(ctx.govRun.disabled,false);const row=ctx.govRecords.children[1];
 assert.equal(row.children[0].children[0].textContent,'NASA bill');
 const [button,marker]=row.children[1].children;const buttons=[button];assert.equal(marker.hidden,true);
 assert.deepEqual(buttons.map(b=>b.textContent),['Analyze']);
 for(const b of buttons)b.onclick();
 assert.deepEqual(JSON.parse(JSON.stringify(actions)),['analyze'].map(action=>({url:'https://www.govinfo.gov/app/details/BILLS-119hr7273eh',action})));
 ctx.govRender({...data,documents:[{title:'NASA bill',url:'https://www.govinfo.gov/app/details/BILLS-119hr7273eh',published_at:'2026-12-01',peak:'DS/I',stage:'Bill'}],analyzed_urls:['https://www.govinfo.gov/app/details/BILLS-119hr7273eh']});assert.equal(ctx.govRecords.children[1].children[1].children[1].hidden,false);
 ctx.govRender(data);assert.equal(ctx.govRecords.children.length,1);
});

test('Analyze retrieves briefing once and enables printing only after success',async()=>{
 const action=source.slice(source.indexOf('async function govOpenDocument('),source.indexOf('// Build a safe, standalone print preview'));
 const el=()=>({textContent:'',children:[],style:{},setAttribute(){},replaceChildren(){this.children=[]},append(...args){this.children.push(...args)}});
 const calls=[];const ctx={govAnalyzed:new Set(),govMarkAnalyzed(){},govDocBusy:false,govDocPrint:{hidden:true},govDocTitle:el(),govDocLink:el(),govDocBody:el(),govDocStatus:el(),govDocDialog:{open:false,showModal(){this.open=true}},confirm:()=>true,govRequest:async(...args)=>{calls.push(args);return {title:'Bill',briefing:'## Key points\\n- [positive] Evidence',estimated_cost_usd:0.01,partial:false}},document:{createTextNode:x=>x},node:(tag,text,parent)=>{const e=el();e.textContent=text;parent.append(e);return e}};
 vm.createContext(ctx);vm.runInContext(action,ctx);
 await ctx.govOpenDocument('https://www.govinfo.gov/app/details/BILLS-119hr7273eh','analyze');
 assert.equal(ctx.govDocPrint.hidden,false);assert.equal(ctx.govAnalyzed.size,1);assert.equal(calls.length,1);assert.equal(calls[0][2].action,'analyze');assert.match(ctx.govDocStatus.textContent,/0.0100/);
 ctx.govRequest=async()=>{throw Error('failure')};await ctx.govOpenDocument('https://www.govinfo.gov/app/details/BILLS-119hr7273eh','analyze');assert.equal(ctx.govDocPrint.hidden,true);
});

test('EDGAR ticker dropdown marks saved executive reports independently of filing coverage',()=>{
 const edgar=readFileSync('app/options/static/edgar.js','utf8');
 const ctx=vm.createContext({holdingCost:new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})});
 vm.runInContext(edgar.slice(edgar.indexOf('function tickerLabel('),edgar.indexOf('function render(d){')),ctx);
 const d={holding_costs:{RKLB:120049,BW:2500,DELL:2000},filing_coverage:{RKLB:{total:11,analyzed:11,latest_sentiment:"positive"},BW:{total:0,analyzed:0},DELL:{total:3,analyzed:2}},executive_saved:['RKLB','DELL','AAPL','NO_TAG'],executive_takeaways:{RKLB:'negative',DELL:'positive',AAPL:'neutral',BW:'positive',NO_TAG:null}};
 assert.equal(ctx.tickerLabel({ticker:'RKLB',held:true},d),'🔴 RKLB · $120,049.00 ✓ 📊 🤔');
 assert.equal(ctx.tickerLabel({ticker:'BW',held:true},d),'BW · $2,500.00 📊');
 assert.equal(ctx.tickerLabel({ticker:'DELL',held:true},d),'🟢 DELL · $2,000.00 ✓ 🤔');
 assert.equal(ctx.tickerLabel({ticker:'AAPL',held:false},d),'⚪ AAPL 🤔');
 assert.equal(ctx.tickerLabel({ticker:'ACLS',held:false},d),'ACLS');
 assert.equal(ctx.tickerLabel({ticker:'NO_TAG',held:false},d),'NO_TAG 🤔');
 assert.equal(ctx.tickerLabel({ticker:'RKLB',held:true},{...d,executive_takeaways:undefined}),'RKLB · $120,049.00 ✓ 📊 🤔');
 assert.equal(ctx.tickerLabel({ticker:'RKLB',held:true},{...d,executive_saved:undefined}),'🟢 RKLB · $120,049.00 ✓ 📊');
 const watch={ticker:"AREC",held:false};
 d.filing_coverage.AREC={total:3,analyzed:2,latest_sentiment:"negative"};
 assert.equal(ctx.tickerLabel(watch,d),"🔴 AREC ✓");
 d.filing_coverage.AREC.analyzed=3;
 assert.equal(ctx.tickerLabel(watch,d),"🔴 AREC ✓ 📊");
 assert.match(edgar,/ticker\.populate\(d\.portfolio\.filter\(p=>eligible\.has\(p\.ticker\)\)\.map\(p=>\[p\.ticker,tickerLabel\(p,d\)\]/);
});

test('EDGAR chart opinions use metric direction and distinguish missing data from neutral',()=>{
 const js=readFileSync('app/options/static/edgar.js','utf8');
 const ctx=vm.createContext({});
 vm.runInContext(js.slice(js.indexOf('const metricNames='),js.indexOf('function explainMetric(')),ctx);
 const assess=(key,...values)=>ctx.assessMetric(key,values.map((v,i)=>({end:'2026-0'+(i+1)+'-01',values:{[key]:v}})).reverse());
 for(const key of vm.runInContext('Object.keys(metricNames)',ctx)){
   assert.equal(assess(key,0,null).rating,'Insufficient data');
   assert.equal(assess(key,0,0).rating,'Neutral');
   const expected=['rd','capex'].includes(key)?'Neutral':['debt','shares','interest'].includes(key)?'Negative':'Positive';
   assert.equal(assess(key,1,2).rating,expected);
 }
 const margin=assess('operating_margin',-5,null,-2);
 assert.match(margin.summary,/3 percentage points/);
 assert.match(margin.detail,/below zero/);
 assert.equal(assess('interest',10,5).rating,'Positive');
});
