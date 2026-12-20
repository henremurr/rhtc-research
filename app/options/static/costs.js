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
