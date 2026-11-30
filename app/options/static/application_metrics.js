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
 const r=d.resource||{},rs=d.resource_summary||{},pred=d.prediction||{},eff=pred.efficiency||{},limits=pred.limits||{},st=pred.storage||{};
 ["capacity","performance","costs","charts","prediction","coverage"].forEach(id=>$(id).replaceChildren());
 $("scope").textContent=d.scope+" Collection began: "+date(d.collection_started)+".";
 const cpu=pct(r.cpu_cores,r.cpu_limit),mem=pct(r.memory_gb,r.memory_limit_gb),disk=pct(r.disk_used_gb,r.disk_total_gb);
 card($("capacity"),"CPU utilization",fmt(r.cpu_cores,3)+" / "+fmt(r.cpu_limit,1)+" cores","Average "+fmt(rs.cpu_avg,3)+" · peak "+fmt(rs.cpu_max,3)+" cores",tone(cpu,60,80),cpu);
 card($("capacity"),"Memory utilization",fmt(r.memory_gb,2)+" / "+fmt(r.memory_limit_gb,2)+" GB","Average "+fmt(rs.memory_avg,2)+" · peak "+fmt(rs.memory_max,2)+" GB",tone(mem,60,80),mem);
 card($("capacity"),"Persistent volume",disk==null?"Unavailable":fmt(disk,2)+"%",fmt(r.disk_free_mib,2)+" MiB free",tone(disk,70,85),disk);
 card($("capacity"),"Network receive / transmit",fmt(r.rx_bytes==null?null:r.rx_bytes/1e6,2)+" / "+fmt(r.tx_bytes==null?null:r.tx_bytes/1e6,2)+" MB","Container lifetime counters");
 const calls=sum(d.routes,"requests"),errors=sum(d.routes,"errors"),avg=calls?d.routes.reduce((n,x)=>n+(x.avg_ms||0)*x.requests,0)/calls:null,err=pct(errors,calls);
 card($("performance"),"Application HTTP requests",calls?fmt(calls):"No observations","Selected period · excludes metrics polling and static assets");
 card($("performance"),"Mean application response",avg==null?"Unavailable":fmt(avg/1000,2)+" s","All measured routes, including long-running AI operations",tone(avg,1000,3000));
 card($("performance"),"Application HTTP errors",err==null?"Unavailable":fmt(err,2)+"%",fmt(errors)+" recorded errors · "+fmt(sum(d.routes,"cancelled"))+" cancellations",tone(err,1,5));
 card($("performance"),"Maximum response latency",calls?fmt(Math.max(...d.routes.map(x=>x.max_ms||0))/1000,2)+" s":"Unavailable","Application-side timing; not proxy latency");
 const ai=d.providers.filter(x=>["OpenAI","Perplexity"].includes(x.provider));
 const oa=ai.find(x=>x.provider==="OpenAI");
 card($("costs"),"OpenAI recorded tokens",oa?tokens(oa):"No observations",oa?fmt(oa.requests)+" requests · "+fmt(oa.token_unknown)+" unmetered responses":"No provider usage recorded in selected period");
 const perplexity=d.models.filter(x=>x.provider==="Perplexity");
 const searches=perplexity.filter(x=>x.operation==="Search");
 const sonar=perplexity.filter(x=>x.operation==="Chat");
 card($("costs"),"Perplexity Search requests",fmt(sum(searches,"requests")),"Search is metered per request");
 card($("costs"),"Perplexity Sonar recorded tokens",sum(sonar,"token_known")?fmt(sum(sonar,"input_tokens")+sum(sonar,"output_tokens")):"No token counts reported",fmt(sum(sonar,"requests"))+" requests · "+fmt(sum(sonar,"token_unknown"))+" unmetered responses");
 card($("costs"),"Provider-reported charges",sum(d.providers,"reported_count")?usd(sum(d.providers,"reported_usd")):"No charges reported","Charges recorded from API responses");
 const priced=sum(d.providers,"estimated_count"), requests=sum(d.providers,"requests");
 card($("costs"),"Estimated API charges",priced?usd(sum(d.providers,"estimated_usd")):"No priced requests",fmt(priced)+" / "+fmt(requests)+" requests estimated · model tokens and priced API calls");
 card($("costs"),"Estimated Railway usage",rs.hosting_metered_samples?usd(rs.hosting_estimated_usd):"Awaiting metered samples",fmt(rs.hosting_metered_samples)+" / "+fmt(rs.samples)+" samples priced · measured components only");
 const news=d.corporate_news||{};
 if(news.attempts!=null){
  const failure=pct(news.failures,news.attempts);
  card($("performance"),"Corporate news source attempts",fmt(news.attempts),"Selected period · source scans, not unique companies");
  card($("performance"),"Corporate news failure rate",failure==null?"No observations":fmt(failure,1)+"%",fmt(news.failures)+" failed attempts",tone(failure,10,25));
  card($("performance"),"Corporate news recoveries",fmt(news.recoveries),"Failed to successful or no recent news");
  card($("performance"),"Corporate article candidates",fmt(news.article_candidates),"Before final deduplication · mean "+fmt(news.avg_ms,1)+" ms per source");
 }
 const integrity=d.coverage_integrity||{}, efficiency=d.acquisition_efficiency||{};
 card($("performance"),"News coverage integrity",integrity.status||"No data",fmt(integrity.observations)+" observations · "+fmt(integrity.invalid_observations)+" invalid");
 card($("performance"),"Research acquisition efficiency",efficiency.score==null?"No data":fmt(efficiency.score,1)+"/100","Novelty + high-relevance novelty; not investment return");
 card($("performance"),"New high-relevance articles",fmt(efficiency.novel_high),fmt(efficiency.novel)+" new · "+fmt(efficiency.paid_requests)+" paid requests");
 card($("performance"),"Estimated search cost per new high-relevance article",efficiency.estimated_usd_per_high_relevance_new==null?"Unavailable":"$"+Number(efficiency.estimated_usd_per_high_relevance_new).toFixed(6),"Search charges only; not total research cost");
 const coverage=d.corporate_coverage_history||[];
 if(coverage.length){
  const last=coverage[coverage.length-1];
  card($("performance"),"Latest full-scan corporate coverage",fmt(pct(last.successful+last.no_recent,last.total),1)+"%",fmt(last.successful)+" retrieved · "+fmt(last.no_recent)+" no recent · "+fmt(last.restricted)+" restricted (subset of failures)");
  const host=$("performance");
  const panel=document.createElement("div");
  panel.style.cssText="grid-column:1/-1;padding:12px;border:1px solid #666;border-radius:8px";
  const heading=document.createElement("h3");heading.textContent="Historical corporate coverage";panel.appendChild(heading);
  for(const point of coverage.slice(-20)){
   const row=document.createElement("div");row.style.cssText="margin:8px 0";
   const label=document.createElement("div");label.textContent=new Date(point.stamp*1000).toLocaleString()+" · "+fmt(pct(point.successful+point.no_recent,point.total),1)+"% non-failing";row.appendChild(label);
   const bar=document.createElement("div");bar.style.cssText="display:flex;height:8px;border-radius:4px;overflow:hidden";
   for(const [key,color] of [["successful","#22965a"],["no_recent","#8993a1"],["extraction_failed","#cc8a32"],["failed","#c34f50"]]){const part=document.createElement("span");part.style.width=(point.total?100*point[key]/point.total:0)+"%";part.style.background=color;part.title=key.replaceAll("_"," ")+": "+point[key];bar.appendChild(part);}
   row.appendChild(bar);panel.appendChild(row);
  }
  host.appendChild(panel);
 }
 const pheads=["Provider","Requests","Errors","429","Input tokens","Output tokens","Cached*","Reasoning*","Unmetered AI","Reported USD","Estimated USD","Unknown cost","Mean ms"];
 const pfields=r=>[label(r,"requests"),label(r,"errors"),label(r,"rate_limited"),r.token_known?label(r,"input_tokens"):"—",r.token_known?label(r,"output_tokens"):"—",r.token_known?label(r,"cached_tokens"):"—",r.token_known?label(r,"reasoning_tokens"):"—",label(r,"token_unknown"),knownCost(r,"reported_usd","reported_count"),knownCost(r,"estimated_usd","estimated_count"),label(r,"cost_unknown"),fmt(r.avg_ms,1)];
 const providers=[...new Set([...d.provider_names,...d.providers.map(x=>x.provider)])].map(p=>[p,...pfields(d.providers.find(x=>x.provider===p)||{})]);
 table($("providers"),pheads,providers);
 table($("models"),["Workflow","Provider","Provider model","Operation",...pheads.slice(1)],d.models.map(x=>[x.workflow,x.provider,x.model,x.operation,...pfields(x)]));
 table($("routes"),["Route","Requests","Errors","Cancelled","Mean ms","Maximum ms","<1s","1–3s","3–10s","≥10s"],d.routes.map(x=>[x.operation,label(x,"requests"),label(x,"errors"),label(x,"cancelled"),fmt(x.avg_ms,1),fmt(x.max_ms,1),label(x,"fast"),label(x,"medium"),label(x,"slow"),label(x,"very_slow")]));
 const rh=d.resource_history,th=d.traffic_history,ch=$("charts");
 const rsSeries=(key,name,color)=>({name,color,values:rh.map(x=>({t:x.stamp,v:x[key]}))});
 chart(ch,"CPU history",[rsSeries("cpu_cores","CPU",colors[0])],"cores");chart(ch,"Memory history",[rsSeries("memory_gb","Memory",colors[1])],"GB");chart(ch,"Storage utilization",[rsSeries("storage_pct","Storage",colors[2])],"%");
 const times=[...new Set(th.map(x=>x.stamp))].sort((a,b)=>a-b);
 const series=(provider,key,color,filter=()=>true)=>({name:provider,color,values:times.map(t=>{const x=th.find(r=>r.stamp===t&&r.provider===provider);return {t,v:x&&filter(x)?x[key]:null}})});
 chart(ch,"AI tokens by provider",["OpenAI","Perplexity"].map((p,i)=>series(p,"tokens",colors[i],x=>x.token_known>0)),"tokens");
 chart(ch,"External API requests",d.provider_names.map((p,i)=>series(p,"requests",colors[i])),"requests");
 chart(ch,"Application response latency",[series("Application","avg_ms",colors[4])],"ms");
 chart(ch,"Reported provider charges",d.provider_names.map((p,i)=>series(p,"reported_usd",colors[i],x=>x.reported_count>0)),"USD");
 chart(ch,"Estimated provider charges",d.provider_names.map((p,i)=>series(p,"estimated_usd",colors[i],x=>x.estimated_count>0)),"USD");
 const ah=d.audit_history||[];
 chart(ch,"Prediction catalog records",["Polymarket","Kalshi"].map((p,i)=>({name:p,color:colors[i],values:ah.map(x=>({t:x.stamp,v:x.ingestion?.[p]?.completed_count??null}))})),"records");
 const req=pct(eff.all_requests,limits.requests),tok=pct(eff.all_recorded_tokens,limits.tokens);
 card($("prediction"),"Prediction daily requests",fmt(eff.all_requests)+" / "+fmt(limits.requests),"UTC daily budget · latest audit",tone(req,75,90),req);
 card($("prediction"),"Prediction daily tokens",fmt(eff.all_recorded_tokens)+" / "+fmt(limits.tokens),"UTC daily budget · separate from provider totals",tone(tok,75,90),tok);
 card($("prediction"),"Research efficiency",fmt(eff.reviews_per_successful_request,2),"Reviews per successful request");
 card($("prediction"),"Tokens per metered review",fmt(eff.tokens_per_metered_review,2),"Latest audit · completion "+fmt(eff.completion_pct,1)+"%");
 const screen=eff.screening||{};
 if(screen.as_of){
  card($("prediction"),"Contracts screened",fmt(screen.received),"Latest screening · "+date(screen.as_of));
  card($("prediction"),"Filtered as low relevance",fmt(screen.filtered),"Distinct events skipped");
  card($("prediction"),"Duplicate contracts grouped",fmt(screen.duplicates),"Latest screening");
  card($("prediction"),"Prior reviews reused",fmt(screen.reused),"Distinct events with cached reviews");
  card($("prediction"),"Eligible for AI review",fmt(screen.eligible),"Distinct events after screening");
 }
 card($("prediction"),"Events submitted in completed batches",fmt(eff.submitted),"UTC day · repeated submissions counted");
 const storageSize=x=>Object.values(x.storage?.database_mib||{}).reduce((total,v)=>total+v,0);
 const samples=ah.filter(x=>x.storage?.database_mib&&Number(x.stamp)<=Number(pred.stamp)).sort((a,b)=>a.stamp-b.stamp);
 const latest=samples.at(-1), anchor=latest&&samples.filter(x=>x.stamp<=latest.stamp-86400).at(-1);
 if(anchor)card($("prediction"),"Prediction database growth",fmt((storageSize(latest)-storageSize(anchor))*86400/(latest.stamp-anchor.stamp),1)+" MiB/day","Observed from audit samples");
 card($("prediction"),"Infrastructure audit",pred.state||"Unavailable",fmt(pred.check_count)+" checks · "+date(pred.stamp),pred.state==="pass"?"green":pred.state==="fail"?"red":"amber");
 for(const [provider,cleanup] of Object.entries(st.cleanup||{})){
  card($("prediction"),provider+" reusable space",fmt(cleanup.reusable_mib,1)+" MiB",
    fmt(cleanup.snapshots_removed)+" snapshot rows and "+fmt(cleanup.index_rows_removed)+" index rows removed");
 }
 const candidates=st.cleanup?.Polymarket?.low_relevance_reviews;
 if(candidates!=null)card($("prediction"),"Zero-relevance review candidates",fmt(candidates),"Review records identified for inspection");
 const ingest=Object.entries(pred.ingestion||{}).map(([name,x])=>{const b=pred.benchmark?.providers?.[name]||{};return [name,x.state||"—",label(x,"completed_count"),label(x,"pages"),x.last_completed||"—",fmt(b.page_read_ms,2),label(b,"sample_payload_bytes"),fmt(st.database_mib?.[name],2)]});
 table($("ingestion"),["Provider","State","Records","Pages","Last completed (UTC)","100-row read ms","Sample bytes","Database MiB"],ingest);
 table($("databases"),["Database and sidecars","MiB"],Object.entries(r.database_sizes||{}).sort((a,b)=>b[1]-a[1]).map(([k,v])=>[k,fmt(v,2)]));
 card($("coverage"),"Resource samples",fmt(rs.samples),"Five-minute collection interval");
 card($("coverage"),"Dropped telemetry events",fmt(d.dropped_events),"Lifetime recorded drops, not selected period",d.dropped_events?"red":"green");
 card($("coverage"),"Collector queue depth",fmt(d.queue_depth),"Buffered events flush approximately every 10 seconds");
 card($("coverage"),"Latest resource sample",date(r.stamp),"Current gauge snapshot");
 $("status").textContent="Updated "+date(d.end)+" · "+$("period").selectedOptions[0].textContent+" · * cached/reasoning totals include only reported detail; missing detail is not known zero.";
}
async function refresh(){
 const serial=++sequence;if(controller)controller.abort();controller=new AbortController();const selected=$("period").value;
 $("status").textContent="Refreshing recorded metrics…";$("refresh").disabled=true;
 try{const res=await fetch("/options/api/application-metrics?period="+encodeURIComponent(selected),{cache:"no-store",credentials:"same-origin",signal:controller.signal});if(!res.ok)throw Error(res.status===401?"Sign in again to access metrics.":"Metrics temporarily unavailable ("+res.status+").");const data=await res.json();if(serial!==sequence)return;snapshot=data;render(data);$("preview").disabled=false}
 catch(e){if(serial===sequence&&e.name!=="AbortError"){$("status").textContent=e.message+" Previous readings, if shown, are stale.";$("preview").disabled=true}}
 finally{if(serial===sequence)$("refresh").disabled=false}
}
function clearPdf(){if(pdfUrl)URL.revokeObjectURL(pdfUrl);pdfUrl=null;pdfFile=null}
async function preview(){
 if(!snapshot)return;const captured=snapshot;const dlg=$("report-preview");clearPdf();const heading=node("h1","Application Metrics and Cost Accounting");const stamp=node("p","RHTC Three Peaks Research · "+$("period").selectedOptions[0].textContent+" · "+date(captured.end),"muted");
 $("preview-content").replaceChildren(heading,stamp,$("report").cloneNode(true));$("preview-content").querySelectorAll("[id]").forEach(e=>e.removeAttribute("id"));
 $("pdf-status").textContent="Preparing branded PDF…";$("download").disabled=true;$("print").disabled=true;dlg.showModal();
 try{const res=await fetch("/options/api/application-metrics/pdf",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({period:captured.period,end:captured.end})});if(!res.ok||!res.headers.get("content-type")?.includes("application/pdf"))throw Error("PDF generation failed");const blob=await res.blob();if(!dlg.open)return;pdfFile=new File([blob],"RHTC_Application_Metrics.pdf",{type:"application/pdf"});pdfUrl=URL.createObjectURL(blob);$("pdf-status").textContent="PDF ready. Preview uses scrollable HTML for mobile."; $("print").disabled=false;$("download").disabled=false}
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