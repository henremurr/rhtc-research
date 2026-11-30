/* RHTC metrics: read-only dashboard, no paid calls on refresh. */
(() => {
"use strict";
const $=id=>document.getElementById(id);
const fmt=(v,n=0)=>v==null||!Number.isFinite(Number(v))?"—":Number(v).toLocaleString(undefined,{maximumFractionDigits:n,minimumFractionDigits:n});
const usd=v=>v==null?"Unavailable":"$"+fmt(v,4);
const date=v=>v==null?"Unavailable":new Date(v*1000).toLocaleString("en-US",{timeZone:"America/Los_Angeles",timeZoneName:"short"});
const pct=(v,l)=>v==null||l==null||l<=0?null:100*v/l;
const tone=(v,amber,red)=>v==null?"":v>=red?"red":v>=amber?"amber":"green";
const node=(tag,value,cls)=>{const e=document.createElement(tag);if(value!=null)e.textContent=value;if(cls)e.className=cls;return e};
const sum=(rows,k)=>rows.reduce((n,r)=>n+(r[k]||0),0);
const knownCost=(r,k,c)=>r[c]>0?usd(r[k]):"Unavailable";
const tokens=r=>r.token_known?fmt(r.input_tokens+r.output_tokens):"—";
const label=(r,k)=>r[k]==null?"—":fmt(r[k]);
let snapshot=null,controller=null,sequence=0,pdfFile=null,pdfUrl=null;
function card(target,title,value,note="",color="",ratio=null){
 const e=node("section",null,"card");e.append(node("h3",title),node("div",value,"value "+color));
 if(ratio!=null){const meter=node("div",null,"meter");meter.setAttribute("role","meter");meter.setAttribute("aria-label",title);meter.setAttribute("aria-valuemin","0");meter.setAttribute("aria-valuemax","100");meter.setAttribute("aria-valuenow",String(Math.min(100,Math.max(0,ratio))));const bar=node("span",null,color);bar.style.width=Math.min(100,Math.max(0,ratio))+"%";meter.append(bar);e.append(meter)}
 if(note)e.append(node("p",note,"note"));target.append(e);
}
function table(target,headers,rows){
 target.replaceChildren();const t=node("table"),head=node("thead"),hr=node("tr");headers.forEach(h=>{const th=node("th",h);th.scope="col";hr.append(th)});head.append(hr);t.append(head);
 const body=node("tbody");if(!rows.length){const tr=node("tr"),td=node("td","No recorded data for this period.");td.colSpan=headers.length;tr.append(td);body.append(tr)}
 rows.forEach(row=>{const tr=node("tr");row.forEach((v,i)=>{const td=node("td",v);if(i===0)td.style.textAlign="left";tr.append(td)});body.append(tr)});t.append(body);target.append(t);
}
function chart(target,title,series,unit=""){
 const box=node("section",null,"chart");box.append(node("h3",title));const points=series.flatMap(s=>s.values).filter(p=>p.v!=null&&Number.isFinite(p.v));
 if(!points.length){box.append(node("p","Awaiting recorded measurements.","muted"));target.append(box);return}
 const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");svg.setAttribute("viewBox","0 0 400 170");svg.setAttribute("role","img");svg.setAttribute("aria-label",title);
 const add=(tag,attrs,txt)=>{const e=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>e.setAttribute(k,String(v)));if(txt!=null)e.textContent=txt;svg.append(e);return e};
 const lo=Math.min(...points.map(p=>p.t)),hi=Math.max(...points.map(p=>p.t)),max=Math.max(0.000001,...points.map(p=>p.v));const x=t=>45+340*(hi===lo?.5:(t-lo)/(hi-lo));const y=v=>135-115*v/max;
 [0,.5,1].forEach(f=>{add("line",{x1:45,x2:385,y1:y(max*f),y2:y(max*f),class:"axis"});add("text",{x:41,y:y(max*f)+3,"text-anchor":"end"},fmt(max*f,max<1?3:1))});
 series.forEach(s=>{let segment=[];const flush=()=>{if(segment.length>1)add("polyline",{points:segment.map(p=>x(p.t)+","+y(p.v)).join(" "),fill:"none",stroke:s.color,"stroke-width":2});if(segment.length===1)add("circle",{cx:x(segment[0].t),cy:y(segment[0].v),r:3,fill:s.color});segment=[]};
 s.values.forEach(p=>{if(p.v==null||!Number.isFinite(p.v)){flush();return}segment.push(p)});flush()});
 const short=t=>new Date(t*1000).toLocaleString("en-US",{timeZone:"America/Los_Angeles",month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
 add("text",{x:45,y:154},short(lo));if(hi!==lo)add("text",{x:385,y:154,"text-anchor":"end"},short(hi));
 box.append(svg);const legend=node("div",null,"legend");series.forEach(s=>{const e=node("span",s.name+(unit?" ("+unit+")":""));e.style.setProperty("--series",s.color);legend.append(e)});box.append(legend);target.append(box);
}
const colors=["#45ae8b","#e4ad54","#6999de","#cb80cf","#df7770","#8e9baa","#a5b94e","#55b9c5","#be926f"];
function render(d){
 const s=d.summary||{},h=d.history||[],target=$("efficiency"),ch=$("charts");target.replaceChildren();ch.replaceChildren();
 $("scope").textContent=d.note+" Collection began: "+date(d.collection_started)+".";
 const cost=s.cost_known===s.scans&&s.scans>0?s.estimated_usd:null;
 card(target,"Research Acquisition Efficiency Score",s.score==null?"No data":fmt(s.score,1)+" / 100","Novelty and high-relevance novelty","",s.score);
 card(target,"Estimated search charges",cost==null?"Unavailable":"$"+fmt(cost,6),fmt(s.cost_known)+" / "+fmt(s.scans)+" scans priced; excludes infrastructure");
 card(target,"New articles",fmt(s.novel),fmt(s.retrieved)+" unique retrieved per scan");
 card(target,"New high-relevance articles",fmt(s.novel_high),"New canonical URLs with relevance score ≥ 4");
 card(target,"Research yield per paid request",fmt(s.high_relevance_new_per_paid_request,2),"Includes free corporate acquisition; not causal attribution");
 card(target,"Cost per new high-relevance article",s.estimated_usd_per_high_relevance_new==null?"Unavailable":"$"+fmt(s.estimated_usd_per_high_relevance_new,6),"Estimated search charges only");
 card(target,"Article novelty",s.novelty_pct==null?"No data":fmt(s.novelty_pct,1)+"%", "New / retrieved","",s.novelty_pct);
 card(target,"Completed scans",fmt(s.scans),s.scans?fmt(s.elapsed_seconds/s.scans,1)+" seconds average duration":"No recorded scans");
 const series=(name,key,color,filter=()=>true)=>({name,color,values:h.map(r=>({t:r.stamp,v:filter(r)?r[key]:null}))});
 chart(ch,"RAES trend",[series("RAES","score",colors[0])],"0–100");
 chart(ch,"Article yield",[series("New","novel",colors[0]),series("New high relevance","novel_high",colors[1])],"articles");
 chart(ch,"Estimated search charges",[series("Estimated USD","estimated_usd",colors[2],r=>r.cost_known===r.scans)],"USD");
 chart(ch,"Cost per new high-relevance article",[series("Estimated USD","estimated_usd_per_high_relevance_new",colors[3])],"USD");
 chart(ch,"Research yield per paid request",[series("New high relevance / paid request","high_relevance_new_per_paid_request",colors[4])]);
 chart(ch,"Scan duration",[ {name:"Average seconds",color:colors[5],values:h.map(r=>({t:r.stamp,v:r.scans?r.elapsed_seconds/r.scans:null}))} ],"seconds");
 table($("scans"),["Completed (PT)","RAES","Retrieved","New","New high relevance","Paid requests","Estimated USD","Seconds"],(d.recent_scans||[]).map(r=>[date(r.stamp),fmt(r.score,1),fmt(r.retrieved),fmt(r.novel),fmt(r.novel_high),fmt(r.paid_requests),r.estimated_usd==null?"Unavailable":"$"+fmt(r.estimated_usd,6),fmt(r.elapsed_seconds,1)]));
 $("status").textContent="Updated "+date(d.end)+" · "+$("period").selectedOptions[0].textContent;
}
async function refresh(){
 const serial=++sequence;if(controller)controller.abort();controller=new AbortController();const selected=$("period").value;
 $("status").textContent="Refreshing recorded metrics…";$("refresh").disabled=true;
 try{const res=await fetch("/options/api/research-efficiency?period="+encodeURIComponent(selected),{cache:"no-store",credentials:"same-origin",signal:controller.signal});if(!res.ok)throw Error(res.status===401?"Sign in again to access metrics.":"Metrics temporarily unavailable ("+res.status+").");const data=await res.json();if(serial!==sequence)return;snapshot=data;render(data);$("preview").disabled=false}
 catch(e){if(serial===sequence&&e.name!=="AbortError"){$("status").textContent=e.message+" Previous readings, if shown, are stale.";$("preview").disabled=true}}
 finally{if(serial===sequence)$("refresh").disabled=false}
}
function clearPdf(){if(pdfUrl)URL.revokeObjectURL(pdfUrl);pdfUrl=null;pdfFile=null}
async function preview(){
 if(!snapshot)return;const captured=snapshot;const dlg=$("report-preview");clearPdf();const heading=node("h1","Research Acquisition Efficiency");const stamp=node("p","RHTC Three Peaks Research · "+$("period").selectedOptions[0].textContent+" · "+date(captured.end),"muted");
 $("preview-content").replaceChildren(heading,stamp,$("report").cloneNode(true));$("preview-content").querySelectorAll("[id]").forEach(e=>e.removeAttribute("id"));
 $("pdf-status").textContent="Preparing branded PDF…";$("download").disabled=true;$("print").disabled=true;dlg.showModal();
 try{const res=await fetch("/options/api/research-efficiency/pdf",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({period:captured.period,end:captured.end})});if(!res.ok||!res.headers.get("content-type")?.includes("application/pdf"))throw Error("PDF generation failed");const blob=await res.blob();if(!dlg.open)return;pdfFile=new File([blob],"RHTC_Research_Efficiency.pdf",{type:"application/pdf"});pdfUrl=URL.createObjectURL(blob);$("pdf-status").textContent="PDF ready. Preview uses scrollable HTML for mobile."; $("print").disabled=false;$("download").disabled=false}
 catch(e){$("pdf-status").textContent=e.message+". You can print the HTML preview instead.";$("print").disabled=false}
}
$("period").addEventListener("change",refresh);$("refresh").addEventListener("click",refresh);$("preview").addEventListener("click",preview);
$("close-preview").addEventListener("click",()=>$("report-preview").close());
$("report-preview").addEventListener("close",clearPdf);
$("fullscreen").addEventListener("click",()=>{const on=$("report-preview").classList.toggle("full");$("fullscreen").setAttribute("aria-pressed",String(on));$("fullscreen").textContent=on?"Exit full screen":"Full screen"});
$("download").addEventListener("click",()=>{if(!pdfUrl)return;const a=node("a");a.href=pdfUrl;a.download=pdfFile.name;a.click()});
$("print").addEventListener("click",async()=>{if(!pdfFile){window.print();return}if(navigator.share&&navigator.canShare?.({files:[pdfFile]})){try{await navigator.share({files:[pdfFile]});return}catch(e){if(e.name==="AbortError")return}}const w=window.open(pdfUrl,"_blank");if(!w)window.print()});
setInterval(()=>{if($("auto").checked&&!document.hidden&&!$("report-preview").open&&!$("refresh").disabled)refresh()},30000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden&&$("auto").checked&&!$("report-preview").open)refresh()});
refresh();
})();