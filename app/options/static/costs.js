'use strict';
const el=id=>document.getElementById(id), form=el('policy'), money=x=>'$'+x.toFixed(3);
const labels={normal:'Restrict at USD/day',daily:'Daily maximum USD',monthly:'Monthly maximum USD',ttl_minutes:'Cache minutes',batch:'Fact checks per scan',search_usd:'OpenAI USD/search',unknown_usd:'Unpriced AI allowance USD'};
function add(parent,tag,text=''){
 const node=document.createElement(tag);node.textContent=text;parent.append(node);return node;
}
function cards(id,values){
 const host=el(id);host.replaceChildren();
 for(const [name,value] of Object.entries(values))add(add(host,'div',name),'strong',value);
}
function show(d,edit){
 const p=d.policy,active=p.override_until>Date.now()/1000;
 const sum=k=>d.rows.reduce((v,r)=>v+r[k],0);
 el('notice').textContent=d.status+(active?' · Manual override until '+new Date(p.override_until*1000).toLocaleString():'')+
   ' · '+money(d.totals.Today)+' of '+money(p.daily)+' today · '+money(d.totals.Month)+' of '+money(p.monthly)+' this month'+
   (sum('deferred')?' · Requests deferred. Check module limits and budgets.':'');
 cards('totals',Object.fromEntries(Object.entries({...d.totals,'Month forecast':d.forecast}).map(([k,v])=>[k,money(v)])));
 cards('activity',{'Requests':sum('requests'),'Searches incl. holds':sum('searches'),'Cache hits':sum('hits'),'Hit rate':(100*sum('hits')/Math.max(1,sum('hits')+sum('requests'))).toFixed(1)+'%','Duplicates blocked':sum('duplicates'),'Deferred':sum('deferred'),'Search capacity avoided':sum('prevented'),'Estimated cache savings':money(sum('avoided')),'Open or uncertain':money(sum('held')),'Unpriced responses':sum('unpriced')});
 const body=el('rows');body.replaceChildren();
 for(const r of d.rows){
  const tr=add(body,'tr');
  for(const v of [r.provider,r.model,r.module,r.origin,money(r.usd),r.reported?money(r.billed):'—',r.requests,r.searches,r.hits,r.input,r.cached,r.output,r.reasoning,r.retries])add(tr,'td',v);
 }
 const days={};for(const r of d.days)days[r.day]=(days[r.day]||0)+r.usd;
 const history=el('history');history.replaceChildren();
 for(const day of Object.keys(days).sort().reverse()){
  const row=add(history,'div',day);row.className='bar';
  const bar=add(row,'meter');bar.max=Math.max(p.daily,...Object.values(days));bar.value=days[day];add(row,'span',money(days[day]));
 }
 el('comparison').textContent='December OpenAI baseline $9.01/day. Target savings at $2/day are about 78%. Measured savings require matched billing periods. Counts of prevented searches are upper bounds.';
 el('audit').textContent=d.audit.map(a=>a.changed+' '+a.settings).join('\n');
 el("reconciled").textContent=d.invoices.map(b=>{
  const match=d.days.find(x=>x.day===b.day&&x.provider===b.provider);
  return b.day+" "+b.provider+" billed "+money(b.usd)+(match?" · bill minus ledger "+money(b.usd-match.usd):" · no ledger match")+(b.provider==="OpenAI"?" · savings vs baseline "+money(180.27/20-b.usd):"");
 }).join("\n");
 if(!edit)return;
 el('fields').replaceChildren();
 for(const [key,label] of Object.entries(labels)){
  const input=add(add(el('fields'),'label',label),'input');
  Object.assign(input,{type:'number',step:'any',name:key,required:true,min:0,value:p[key]});
 }
 form.elements.limits.value=JSON.stringify(p.limits,null,2);
 form.elements.automatic.checked=p.automatic;form.elements.override.checked=active;
}
async function load(save=false,edit=true){
 try{
  const options={cache:'no-store'};
  if(save){
   const f=form.elements,values=Object.fromEntries(Object.keys(labels).map(k=>[k,Number(f[k].value)]));
   Object.assign(options,{method:'PUT',headers:{'Content-Type':'application/json','X-RHTC-Action':'update-costs'},
    body:JSON.stringify({...values,limits:JSON.parse(f.limits.value),automatic:f.automatic.checked,override_until:f.override.checked?Math.floor(Date.now()/1000)+3600:0})});
  }
  const r=await fetch('/options/api/costs',options);
  if(!r.ok)throw Error('Check policy values and sign-in ('+r.status+')');
  show(await r.json(),edit);
  if(save)el('notice').textContent='Policy saved · '+el('notice').textContent;
 }catch(e){el('notice').textContent=e.message;}
}
form.onsubmit=e=>{e.preventDefault();load(true);};el('refresh').onclick=()=>load();load();
setInterval(()=>{if(!document.hidden)load(false,false);},60000);
el('bill').onsubmit=async e=>{
 e.preventDefault();
 const data=Object.fromEntries(new FormData(e.target));data.usd=Number(data.usd);
 try{
  const r=await fetch('/options/api/costs/billing',{method:'POST',headers:{'Content-Type':'application/json','X-RHTC-Action':'update-costs'},body:JSON.stringify(data)});
  if(!r.ok)throw Error('Check sign-in and the closed UTC date.');
  show(await r.json(),false);
 }catch(err){el('reconciled').textContent=err.message;}
};

const periodProvider=el('period-provider'), periodEnd=el('period-end');
const closedDay=new Date(Date.now()).toISOString().slice(0,10);
const yesterday=new Date(Date.parse(closedDay+'T00:00:00Z')-86400000).toISOString().slice(0,10);
periodEnd.max=yesterday;periodEnd.value=yesterday;
const integer=x=>x==null?'—':Number(x).toLocaleString();
const dollars=x=>x==null?'—':Number(x).toLocaleString('en-US',{style:'currency',currency:'USD',minimumFractionDigits:2,maximumFractionDigits:2});
let periodData=null;
function renderPeriods(){
 if(!periodData)return;
 const provider=periodProvider.value, includesOpenAI=provider!=='Perplexity',selected=provider==='All providers'?['OpenAI','Perplexity']:[provider];
 const body=el('period-rows');body.replaceChildren();
 for(const r of periodData.ranges){
  const a=r.activity,covered=includesOpenAI&&a.days>0;
  const bills=selected.map(p=>r.actual[p]).filter(Boolean);
  const ledger=selected.map(p=>r.local[p]).filter(Boolean);
  const sum=(list,k)=>list.reduce((acc,v)=>acc+(v[k]||0),0);
  const actual=bills.length?sum(bills,'usd'):null;
  const fullyCovered=selected.every(p=>r.actual[p]?.days===r.days);
  const coverage=selected.map(p=>p+' '+(r.actual[p]?.days||0)+'/'+r.days+' d').join('; ');
  const activitySuffix=covered?' ('+a.days+'/'+r.days+' d'+(provider==='All providers'?'; OpenAI only':'')+')':'';
  const tr=add(body,'tr');
  for(const v of [r.days===1?'24h':r.days+'d',r.start+' – '+r.end,
   covered?integer(a.inputs+a.outputs)+activitySuffix:'—',
   covered?integer(a.cached)+activitySuffix:'—',covered?integer(a.requests)+activitySuffix:'—',
   actual==null?'—':dollars(actual)+' ('+coverage+')',
   fullyCovered?dollars(actual/r.days):'—',
   ledger.length?dollars(sum(ledger,'estimated')):'—',
   ledger.some(v=>v.token_records)?integer(sum(ledger,'inputs')+sum(ledger,'outputs')):'—',
   ledger.length?integer(sum(ledger,'searches')):'—'])add(tr,'td',v);
 }
 const coverage=(label,c)=>label+': '+(c.days?c.start+' to '+c.end+' · '+c.days+' days · updated '+new Date(c.updated*1000).toLocaleString():'No imported/recorded days');
 el('import-coverage').textContent=coverage('OpenAI Activity',periodData.activity_coverage)+' | '+coverage('OpenAI Cost',periodData.cost_coverage);
}
async function loadPeriods(){
 try{
  const r=await fetch('/options/api/costs/periods?'+new URLSearchParams({end:periodEnd.value}),{cache:'no-store'});
  if(!r.ok)throw Error('Unable to load usage periods ('+r.status+')');
  periodData=await r.json();renderPeriods();
 }catch(e){el('import-coverage').textContent=e.message;}
}
periodProvider.onchange=renderPeriods;periodEnd.onchange=loadPeriods;
el('refresh').addEventListener('click',loadPeriods);
loadPeriods();
let pendingFiles=null,pendingToken=null,csvBusy=false;
const csvResult=el('csv-result'), csvFiles=el('csv-files'), csvConfirm=el('csv-confirm'), csvSave=el('csv-save');
function toggleCSV(){csvSave.disabled=csvBusy||!pendingToken||!csvConfirm.checked;el('csv-preview').disabled=csvBusy;csvFiles.disabled=csvBusy;}
function invalidateCSV(){pendingFiles=null;pendingToken=null;csvConfirm.checked=false;csvResult.replaceChildren();toggleCSV();}
csvFiles.onchange=invalidateCSV;csvConfirm.onchange=toggleCSV;
async function importCSV(confirm){
 csvBusy=true;toggleCSV();
 try{
  if(!confirm){
   const files=Array.from(csvFiles.files);
   if(!files.length||files.length>16||files.reduce((s,f)=>s+f.size,0)>5000000)throw Error('Select up to 16 files, totaling at most 5 MB.');
   pendingFiles=await Promise.all(files.map(f=>f.text()));pendingToken=null;csvConfirm.checked=false;
  }
  const r=await fetch('/options/api/costs/import',{method:'POST',headers:{'Content-Type':'application/json','X-RHTC-Action':'update-costs'},body:JSON.stringify({files:pendingFiles,confirm,token:pendingToken})});
  const d=await r.json();
  if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'CSV import failed ('+r.status+')');
  csvResult.replaceChildren();
  add(csvResult,'p',(confirm?'Import saved. ':'Preview: ')+d.activity_days+' activity days, '+d.cost_days+' cost days, '+integer(d.tokens)+' tokens, '+dollars(d.billed_usd)+' billed. '+d.new+' new, '+d.replace+' replacements, '+d.unchanged+' unchanged. '+d.duplicate_files+' duplicate files skipped; '+d.skipped_open_rows+' open-day rows excluded.');
  for(const f of d.files)add(csvResult,'p',f.kind+' · '+f.days+' days · '+(f.start||'—')+' to '+(f.end||'—')+' · '+f.projects+' identified projects');
  pendingToken=confirm?null:d.token;
  if(confirm){pendingFiles=null;csvConfirm.checked=false;await load(false,false);await loadPeriods();}
 }catch(e){pendingToken=null;csvResult.textContent=e.message;}
 finally{csvBusy=false;toggleCSV();}
}
el('csv-import').onsubmit=e=>{e.preventDefault();importCSV(false);};csvSave.onclick=()=>importCSV(true);
el('bill').addEventListener('submit',()=>setTimeout(loadPeriods,1500));


// Model diagnostics are strictly on demand, never part of refresh or scheduling.
const diagPath='/options/api/costs/model-diagnostics';
let diagBusy=false;
function diagEnable(){
 const ready=!diagBusy&&el('diag-model').options.length>0;
 el('diag-check').disabled=diagBusy;
 el('diag-model').disabled=!ready;
 el('diag-confirm').disabled=!ready;
 el('diag-test').disabled=!ready||!el('diag-confirm').checked;
}
function diagRows(id,records){
 const body=el(id);body.replaceChildren();
 for(const row of records){const tr=add(body,'tr');for(const value of row)add(tr,'td',value??'—');}
}
function diagFailure(d){
 return [d.http_status??(typeof d.status==='number'?d.status:null),d.code,d.request_id].filter(Boolean).join(' · ')||'No provider details returned';
}
function diagRender(d){
 const catalog=new Map(d.models.map(m=>[m.id,m]));
 const select=el('diag-model');select.replaceChildren();
 d.candidates.forEach((m,i)=>{
  if(d.status==='ok'&&catalog.has(m)){const opt=add(select,'option',m);opt.value=m;}
 });
 diagRows('diag-candidates',d.candidates.map((m,i)=>[m,i===0?'Primary':'Fallback '+i,d.status==='ok'?(catalog.has(m)?'Listed':'Not listed'):'Unknown',catalog.get(m)?.shutdown_date??'Not reported']));
 diagRows('diag-models',d.models.map(m=>[m.id,m.shutdown_date??'Not reported']));
 diagRows('diag-errors',d.recent_errors.map(e=>[e.time,e.workflow,e.model,e.status,e.code,e.request_id]));
 el('diag-status').textContent=(d.status==='ok'?d.models.length+' models returned':d.status==='not_configured'?'Production API key is not configured':'Model catalog failed: '+diagFailure(d.failure||{}))+' · '+new Date(d.checked_at).toLocaleString();
}
el('diag-confirm').addEventListener('change',diagEnable);
el('diag-check').addEventListener('click',async()=>{
 if(diagBusy)return;
 diagBusy=true;el('diag-confirm').checked=false;diagEnable();
 el('diag-status').textContent='Checking production model catalog…';el('diag-result').textContent='';
 try{
  const r=await fetch(diagPath,{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);
  diagRender(await r.json());
 }catch(e){el('diag-model').replaceChildren();el('diag-status').textContent='Catalog check failed: '+e.message;}
 finally{diagBusy=false;diagEnable();}
});
el('diag-test').addEventListener('click',async()=>{
 if(diagBusy||!el('diag-confirm').checked||!el('diag-model').value)return;
 const model=el('diag-model').value;diagBusy=true;el('diag-confirm').checked=false;diagEnable();
 el('diag-result').textContent='Working — testing '+model+'…';
 try{
  const r=await fetch(diagPath+'/test',{method:'POST',headers:{'Content-Type':'application/json','X-RHTC-Action':'update-costs'},body:JSON.stringify({model,confirm:true})});
  if(!r.ok)throw Error('HTTP '+r.status);
  const d=await r.json();
  el('diag-result').textContent=(d.status==='success'?'✓ Generation succeeded':d.status==='incomplete'?'Request accepted, but no completed text returned':d.status==='failed'?'Generation failed: '+diagFailure(d):'Test not run: '+d.status)+' · '+model+(d.request_id&&d.status!=='failed'?' · '+d.request_id:'')+(d.input_tokens!=null?' · '+d.input_tokens+' input / '+d.output_tokens+' output tokens':'');
 }catch(e){el('diag-result').textContent='Test request failed: '+e.message+' · No automatic retry.';}
 finally{diagBusy=false;diagEnable();}
});
