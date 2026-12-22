const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const source=readFileSync('app/options/static/news-source-manager.js','utf8');
const render=source.slice(source.indexOf('function govRender('),source.indexOf('async function govLoad('));
test('GovInfo renders empty and populated scan results without shadowing payload',()=>{
 const el=()=>({textContent:'',children:[],replaceChildren(){this.children=[]},append(...args){this.children.push(...args)}});
 const ctx={govPanel:el(),govStatus:el(),govHistory:el(),govRecords:el(),govRun:el(),govOverride:el(),govTest:el(),govBusy:false,govDocumentControls:(url,parent)=>parent.append({url}),govOverrideLimit:30,govEnabled:el(),govTime:el(),govLimit:el(),govCollections:el(),dateLabel:x=>x,document:{createElement:el,createTextNode:x=>x},node:(tag,text,parent)=>{const e=el();e.textContent=text;parent.append(e);return e}};
 vm.createContext(ctx);vm.runInContext(render,ctx);
 const data={configured:true,source_enabled:true,config:{enabled:true,time_pt:'05:00',daily_limit:30,collections:['BILLS']},collections:{BILLS:'Bills'},documents:[],history:[],used_today_utc:30,total:0,reset_at:'2026-12-23T00:00:00Z'};
 ctx.govRender(data);assert.match(ctx.govStatus.textContent,/allowance resets/);assert.equal(ctx.govRun.disabled,true);assert.equal(ctx.govOverride.disabled,false);
 ctx.govRender({...data,running:true});assert.equal(ctx.govOverride.disabled,true);
 ctx.govRender({...data,source_enabled:false});assert.equal(ctx.govOverride.disabled,true);
 ctx.govRender({...data,total:1,used_today_utc:1,documents:[{title:'NASA bill',url:'https://www.govinfo.gov/app/details/BILLS-119hr7273eh',published_at:'2026-12-01',peak:'DS/I',stage:'Bill',tickers:[]}],history:[{started:'2026-12-22',trigger:'scheduled',result:{status:'completed',added:1,collections:{BILLS:{retrieved:500,limit:500,available:900,relevant:10,duplicates:9,added:1,bounded:true}}}}]});
 assert.match(ctx.govHistory.children[2].textContent,/500 retrieved \/ 500 limit · 900 available · 10 relevant · 9 duplicates · 1 new/);
 assert.equal(ctx.govRun.disabled,false);assert.equal(ctx.govRecords.children[1].children[0].textContent,'NASA bill');
});
