"use strict";
const $=id=>document.getElementById(id);
const form=$("policy"), headers={"Content-Type":"application/json","X-RHTC-Action":"prediction-schedule"};
let dirty=false,busy=false,state=null,loaded=false,fetching=false;
const fmt=x=>x?new Date(x).toLocaleString():"Not scheduled";
const num=x=>x==null?"Unavailable":Number(x).toLocaleString();
function node(tag,text){const n=document.createElement(tag);n.textContent=text;return n;}
function field(parent,key,value){const p=node("div","");p.className="state-row";p.append(node("strong",key),node("span",value));parent.append(p);}
function card(title){const c=node("div","");c.className="card";c.append(node("h3",title));return c;}
function render(d){
 state=d;
 const cards=[];
 for(const [name,p] of Object.entries(d.providers)){
  const c=card(name==="polymarket"?"Polymarket":"Kalshi");
  field(c,"Status",p.running?"Running":d.policy[name+"_enabled"]?"Automatic":"Paused");
  field(c,"Last complete scan",fmt(p.last_scan));field(c,"Catalog size",num(p.count));field(c,"Last scan minimum",num(p.last_volume));
  if(p.pending_volume!=null)field(c,"Active / resumable scan minimum",num(p.pending_volume));
  field(c,"Next eligible scan",p.running?"After current scan":fmt(p.next_due));
  field(c,"Last scan state",p.status.state??"Unavailable");cards.push(c);
 }
 const r=d.research,c=card("AI research");field(c,"Status",r.running?"Running":d.policy.research_enabled?"Automatic":"Paused");field(c,"Last attempt",fmt(r.last_attempt));field(c,"Next eligible cycle",r.running?"After current cycle":fmt(r.next_due));field(c,"Last result",r.status.state+(r.status.reason?" · "+r.status.reason:""));field(c,"Today’s requests",num(r.usage.requests)+" / "+num(r.usage.request_limit));cards.push(c);
 $("states").replaceChildren(...cards);
 if(!dirty){for(const [key,value] of Object.entries(d.policy)){const i=form.elements.namedItem(key);if(i.type==="checkbox")i.checked=value;else i.value=String(value);}}
 loaded=true;toggle();
}
function toggle(){
 $("save").disabled=busy||!loaded;$("pause").disabled=busy||!loaded;
 const selected=$("source").value;
 $("run").disabled=busy||!loaded||(selected==="all"?Object.values(state.providers).every(p=>p.running):state.providers[selected].running);
 $("research-run").disabled=busy||!loaded||state.research.running;
}
async function fetchJSON(path,options={}){const res=await fetch("/options/api/"+path,{cache:"no-store",...options});const data=await res.json().catch(()=>({}));if(!res.ok)throw Error(typeof data.detail==="string"?data.detail:"Request failed ("+res.status+")");return data;}
async function reload(){if(fetching)return;fetching=true;try{render(await fetchJSON("prediction-schedule"));if(!busy)$("notice").textContent=dirty?"Unsaved changes":"Schedule loaded.";}catch(e){$("notice").textContent=e.message;}finally{fetching=false;}}
function policy(){return Object.fromEntries([...form.elements].filter(x=>x.name).map(x=>[x.name,x.type==="checkbox"?x.checked:Number(x.value)]));}
async function save(p){busy=true;toggle();try{const d=await fetchJSON("prediction-schedule",{method:"PUT",headers,body:JSON.stringify(p)});dirty=false;render(d);$("notice").textContent="Schedule saved. New settings apply to future runs.";}catch(e){$("notice").textContent=e.message;}finally{busy=false;toggle();}}
form.addEventListener("input",()=>{dirty=true;$("notice").textContent="Unsaved changes";});
form.addEventListener("submit",e=>{e.preventDefault();save(policy());});
$("pause").onclick=()=>{if(!confirm("Pause future automatic discovery and AI research? Existing scans continue."))return;save({...state.policy,polymarket_enabled:false,kalshi_enabled:false,research_enabled:false});};
$("source").onchange=toggle;$("reload").onclick=reload;
async function run(path){busy=true;toggle();try{const result=await fetchJSON(path,{method:"POST",headers});$("notice").textContent=result.status==="running"?"Already running; existing work retained.":"Run queued. Status updates automatically.";const d=await fetchJSON("prediction-schedule");render(d);}catch(e){$("notice").textContent=e.message;}finally{busy=false;toggle();}}
$("run").onclick=()=>{if(dirty){$("notice").textContent="Save your schedule changes first, or reopen this page to discard them.";return;}run("prediction-markets/refresh?"+new URLSearchParams({provider:$("source").value}));};
$("research-run").onclick=()=>run("prediction-markets/research/run");
// Preserve the previous page and its browser history when arriving from RHTC.
$("return-previous").addEventListener("click",event=>{
 if(event.defaultPrevented||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
 try{
  const previous=new URL(document.referrer);
  const here=new URL(window.location.href);
  if(previous.origin===here.origin&&(previous.pathname==="/"||previous.pathname.startsWith("/options/"))&&previous.pathname!==here.pathname&&window.history.length>1){
   event.preventDefault();
   window.history.back();
  }
 }catch(_){/* Direct visits fall back to the Prediction markets link. */}
});
reload();setInterval(()=>{if(!document.hidden&&!busy)reload();},15000);
