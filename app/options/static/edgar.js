(() => {
const list=document.getElementById("source-list");
if(!list)return;
const node=(tag,parent,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;parent.append(el);return el};
const panel=document.createElement("details");panel.id="edgar-panel";panel.style.margin="16px 0";
list.before(panel);node("summary",panel,"SEC EDGAR — Corporate Intelligence").style.fontWeight="700";
const controls=node("div",panel);controls.style.cssText="display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:12px 0";
const input=(name,type)=>{const label=node("label",controls,name+" ");const el=node("input",label);el.type=type;return el};
const enabled=input("Daily scan","checkbox"),time=input("Pacific time","time"),limit=input("Requests per UTC day","number"),lookback=input("Filing lookback (days)","number");
limit.min=1;limit.max=600;lookback.min=1;lookback.max=90;
const status=node("p",panel);status.setAttribute("role","status");
const button=(parent,label,fn)=>{const b=node("button",parent,label);b.type="button";b.className="btn";b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){status.textContent=e.message}finally{b.disabled=false}};return b};
async function request(path="",body,method="POST"){const r=await fetch("/options/api/news/edgar"+path,body===undefined?{}:{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});if(path.startsWith("?")&&body===undefined&&[502,503,504].includes(r.status))throw Object.assign(Error("EDGAR request failed ("+r.status+")"),{status:r.status});
let d;try{d=await r.json()}catch(_){throw Error("EDGAR response unavailable (HTTP "+r.status+"). Refresh or reopen the filing; do not submit repeatedly.")}if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"EDGAR request failed ("+r.status+")");return d}
function limitMenu(name){
 const select=node("select",node("label",controls,name+" "));
 select.required=true;
 return select;
}
const fullTextLimit=limitMenu("SEC download limit (MB)");
const aiLimit=limitMenu("Extended AI limit (characters)");
for(let mb=1;mb<=32;mb++)fullTextLimit.add(new Option(String(mb),String(mb)));
fullTextLimit.selectedIndex=-1;
function loadAiLimit(saved){
 const choices=new Set([240000,250000,500000,750000,1000000,1250000,1500000,1750000,2000000,saved]);
 aiLimit.replaceChildren();
 for(const value of [...choices].sort((a,b)=>a-b)){
  aiLimit.add(new Option(value.toLocaleString("en-US"),String(value)));
 }
 aiLimit.value=String(saved);
}
button(controls,"Save settings",async()=>{
 if(!fullTextLimit.reportValidity()||!aiLimit.reportValidity())return;
 await request("/settings",{enabled:enabled.checked,scan_time:time.value,daily_limit:Number(limit.value),lookback:Number(lookback.value),full_text_limit_mb:Number(fullTextLimit.value),extended_filing_chars:Number(aiLimit.value)});
 await load(true);
});
node("small",controls,"SEC downloads 1–32 MB. Standard analysis covers 240,000 characters. Extended and override filing analysis allow 240,000–2,000,000. Larger filings may cost more.");
button(controls,"Run now",async()=>{await request("/run?trigger=manual",{});status.textContent="Scan started. No paid AI used.";setTimeout(()=>load(false),1500)});
button(controls,"Run now — override",async()=>{if(!confirm("Allow one scan up to the configured request limit, even if today's allowance is used? SEC rate limits still apply."))return;await request("/run?trigger=override",{});status.textContent="Override scan started.";setTimeout(()=>load(false),1500)});
button(controls,"Test SEC API",async()=>{const d=await request("/run?trigger=test",{});await load(false);status.textContent="SEC API test: "+d.status+" · "+d.requests+" requests · "+(d.errors||[]).join("; ")});
button(controls,"Refresh",()=>load(true));
node("p",panel,"Issuer filings and XBRL are free. Scheduled retrieval uses no paid AI. Form 4 filings are alerts, not confirmed purchases/sales. Quarterly values use direct quarterly facts; missing values are not zero. Ticker amounts are total recorded position cost (quantity × cost/share, selected accounts). ✓ Filing analysis available. 📊 No outstanding stored filings (includes holdings with zero retrieved). SEC coverage may be incomplete. 🤔 Saved executive assessment available (View saved summary). 🟢 Positive, 🔴 negative, ⚪ neutral takeaway from the latest saved executive assessment or, if none, the most recent analyzed filing.");
const history=node("div",panel), filters=node("div",panel);filters.style.cssText="display:flex;flex-wrap:wrap;gap:12px;align-items:flex-start";
function multiFilter(name,changed){
 const menu=node("details",filters);
 const summary=node("summary",menu);
 summary.style.cssText="cursor:pointer;padding:6px 12px;border:1px solid #728191;border-radius:16px";
 const list=node("div",menu);
 list.style.cssText="max-height:16rem;overflow:auto;padding:6px";
 const selected=new Set(), all=name==="Account"?"All":"All tickers";
 let choices=[];
 function update(){
  const label=selected.size===1?([...selected][0]||"No account"):selected.size+" selected";
  summary.textContent=name+" · "+(selected.size?label:all);
  for(const input of list.querySelectorAll("input"))
   input.checked=input.dataset.all?!selected.size:selected.has(input.value);
 }
 function option(value,label){
  const row=node("label",list);
  row.style.cssText="display:flex;gap:8px;align-items:center;min-height:34px;cursor:pointer";
  const box=node("input",row);box.type="checkbox";if(value===null)box.dataset.all="true";box.value=value??"";
  node("span",row,label);
  box.onchange=()=>{
   if(value===null)selected.clear();
   else if(box.checked)selected.add(value);
   else selected.delete(value);
   update();changed();
  };
 }
 update();
 return {selected,get value(){return [...selected].join(",")},
  reset(){selected.clear();menu.open=false;update()},
  populate(items){
   if(JSON.stringify(items)===JSON.stringify(choices)&&list.childElementCount)return;
   choices=items;
   const scroll=list.scrollTop;
   list.replaceChildren();option(null,all);
   for(const [value,label] of items)option(value,label);
   update();list.scrollTop=scroll;
  }};
}
function filterSelect(name){
 const select=node("select",filters);
 select.title=name;
 select.setAttribute("aria-label",name);
 return select;
}
const peak=filterSelect("Peak");
const account=multiFilter("Account",()=>{ticker.reset();ticker.populate([]);filtersChanged()});
const sentimentFilter=filterSelect("Ticker sentiment");
const ticker=multiFilter("Ticker",filtersChanged);
const analysis=filterSelect("Analysis");
const form=filterSelect("Form");
const holdingCost=new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"});
const opt=(select,value,label)=>{const o=node("option",select,label);o.value=value;return o};
opt(peak,"","All");
for(const [value,label] of [["","All"],["positive","🟢 Positive"],["neutral","⚪ Neutral"],["negative","🔴 Negative"]])
 opt(sentimentFilter,value,label);
sentimentFilter.onchange=()=>{ticker.reset();ticker.populate([]);filtersChanged()};
const standardPeaks=["AI/I","EFM/I","DS/I"];
for(const name of standardPeaks)opt(peak,name,name);
for(const label of ["All","Analyzed","Unanalyzed","No executive summary","Positive","Negative","Neutral"]){
 opt(analysis,label==="All"?"":label.toLowerCase(),label);
}
opt(form,"","All forms");
[
 ["10-K","Annual report"],
 ["10-Q","Quarterly report"],
 ["8-K","Major company events"],
 ["4","Insider ownership changes"],
 ["3","Initial insider holdings"],
 ["5","Annual insider transactions"],
 ["20-F","Foreign issuer annual report"],
 ["40-F","Canadian issuer annual report"],
 ["6-K","Foreign issuer updates"],
 ["S-1","Securities registration"],
 ["S-3","Short-form registration"],
 ["424B5","Prospectus supplement"],
 ["DEF 14A","Definitive proxy statement"],
 ["SC 13D","Major ownership disclosure"],
 ["SC 13G","Short-form ownership disclosure"]
].forEach(([code,description])=>opt(form,code,code+" — "+description));
const financials=node("div",panel);
const filingHeader=node("div",panel);filingHeader.style.cssText="display:flex;flex-wrap:wrap;align-items:center;gap:12px";
node("h3",filingHeader,"Recent official filings");
const scope=filterSelect("Filing scope");
for(const [value,label] of [["holding","Holding"],["watchlist","Watchlist"],["all","All scope"]])opt(scope,value,label);
scope.value="all";
const batchButton=node("button",filingHeader,"Analyze all");batchButton.type="button";batchButton.className="news-search-submit";
const overrideBatch=node("button",filingHeader,"Analyze all — override");overrideBatch.type="button";overrideBatch.className="news-search-submit";overrideBatch.title="Confirm one batch with additional SEC requests and extended-length filing analysis";
const executiveBatch=node("button",filingHeader,"Executive summary");
const executiveOverride=node("button",filingHeader,"Executive summary — override");
for(const control of [executiveBatch,executiveOverride]){
 control.type="button";control.className="news-search-submit";
 control.onclick=()=>previewBatch(control===executiveOverride,true);
}
const batchPrompt=node("div",panel);batchPrompt.hidden=true;
const batchMessage=node("p",panel);batchMessage.setAttribute("role","status");batchMessage.setAttribute("aria-live","polite");batchMessage.hidden=true;
const stopBatch=node("button",panel,"Stop after current filing");stopBatch.type="button";stopBatch.className="news-search-submit";stopBatch.hidden=true;
let batchState={}, batchPending=false;
function batchQuery(){return "?peak="+encodeURIComponent(peak.value)+"&sentiment="+sentimentFilter.value+"&analysis="+encodeURIComponent(analysis.value)+"&ticker="+encodeURIComponent(ticker.value)+[...account.selected].map(a=>"&account="+encodeURIComponent(a)).join("")+"&form="+encodeURIComponent(form.value)+"&scope="+encodeURIComponent(scope.value)}
function clearBatchPrompt(){batchPrompt.replaceChildren();batchPrompt.hidden=true}
function showBatchMessage(message){batchMessage.hidden=!message;batchMessage.textContent=message}
function renderBatch(b){
 batchState=b||{};const active=batchState.state==="running";
 executiveBatch.disabled=executiveOverride.disabled=batchButton.disabled=overrideBatch.disabled=active||batchPending;batchButton.textContent=active&&!batchState.executive?"Working…":"Analyze all";
 for(const control of [executiveBatch,executiveOverride]){
  const override=control===executiveOverride;
  const running=active&&batchState.executive&&batchState.override===override;
  control.textContent=running?"Working…":override?"Executive summary — override":"Executive summary";
  control.classList.toggle("edgar-working",!!running);
 }
 stopBatch.textContent=batchState.executive?"Stop after current ticker":"Stop after current filing";
 stopBatch.hidden=!active;stopBatch.disabled=!!batchState.stop_requested;
 if(!batchState.total)return;
 const processed=batchState.completed+batchState.failed+batchState.skipped+(batchState.deferred||0);
 const label=active?(batchState.stop_requested?stopBatch.textContent.replace("Stop ","Stopping "):"Working"):(batchState.state==="completed"?"Batch finished":"Batch stopped");
 if(batchState.executive){
  showBatchMessage("Executive summary"+(batchState.override?" — override":"")+" · "+label+
   (batchState.current?" · "+batchState.current:"")+" · "+processed+" of "+batchState.total+" tickers · "+
   batchState.completed+" saved · "+batchState.failed+" failed · "+batchState.skipped+" already saved · "+
   batchState.deferred+" deferred · Estimated AI cost (saved summaries only) $"+batchState.estimated_cost_usd.toFixed(4)+
   (batchState.unknown_cost?" · "+batchState.unknown_cost+" unknown cost":"")+(batchState.last_error?" · Last issue: "+batchState.last_error:""));
  if(active)clearBatchPrompt();
  return;
 }
 showBatchMessage(label+" ("+batchState.scope+" · "+(batchState.ticker||"All tickers")+" · "+(batchState.form||"All forms")+") · "+processed.toLocaleString()+" of "+batchState.total.toLocaleString()+" filings"+(batchState.override?" · Override SEC requests: "+batchState.override_requests+"/"+batchState.override_limit+(batchState.character_limit?" · AI text limit: "+batchState.character_limit.toLocaleString()+" characters":""):"")+" · "+batchState.completed+" saved · "+batchState.failed+" failed"+(batchState.skipped?" · "+batchState.skipped+" already saved":"")+(batchState.deferred?" · "+batchState.deferred+" deferred (identical request in progress). Check Unanalyzed later.":"")+" · Estimated AI cost (saved briefings only): $"+batchState.estimated_cost_usd.toFixed(4)+(batchState.unknown_cost?" · "+batchState.unknown_cost+" unknown cost":"")+(batchState.last_error?" · Last issue: "+batchState.last_error:""));
 if(active)clearBatchPrompt();
}
async function previewBatch(override=false,executive=false){
 const endpoint=executive?"/executive-batch":"/analysis-batch";
 if(batchPending||batchState.state==="running")return;
 batchPending=true;executiveBatch.disabled=executiveOverride.disabled=batchButton.disabled=overrideBatch.disabled=true;clearBatchPrompt();
 const q=batchQuery();
 try{
  const preview=await request(endpoint+"-preview"+q+"&override="+override);
  if(q!==batchQuery())return;
  batchPrompt.hidden=false;
  if(executive){
   node("p",batchPrompt,preview.count+" eligible tickers · "+preview.saved+" already saved · "+
    preview.incomplete+" need more filing analyses · "+preview.unavailable+" unavailable or over the size limit.");
   if(!preview.count)return;
   node("p",batchPrompt,"Generate one paid executive summary per matching ticker across all pages? Each uses up to six quarters and all stored filings for that issuer. "+
    (override?"Override allows "+preview.partial+" partial summaries. Unanalyzed filings contribute metadata only. ":"Only fully reviewed filing sets are included. ")+
    "No new SEC requests. AI spending limits apply. Cost varies with evidence length.");
   const names=node("p",batchPrompt,preview.tickers.join(", "));
   names.style.cssText="max-height:7rem;overflow:auto";
  }else{
  if(!preview.count){node("p",batchPrompt,"No matching unanalyzed filings.");return}
  const scopeName=scope.options[scope.selectedIndex].textContent;
  node("p",batchPrompt,"Analyze "+preview.count.toLocaleString()+" unanalyzed unique filings across all pages ("+scopeName+" · "+(peak.value||"All peaks")+(sentimentFilter.value?" · "+sentimentFilter.selectedOptions[0].text:"")+" · "+([...account.selected].map(a=>a||"No account").join(", ")||"All accounts")+" · "+(ticker.value||"All tickers")+" · "+(form.value||"All forms")+")? This creates paid AI briefings. Cost depends on filing length; existing analyses are free to view. Standard SEC rate and AI spending limits apply."+(override?" Override grants up to "+preview.override_limit.toLocaleString()+" additional SEC requests shared across this batch and allows full-document analysis up to "+preview.character_limit.toLocaleString()+" characters per filing. Longer filings require more paid AI requests; filings above this ceiling are not truncated. Already saved analyses will not be rerun.":" Extended filings require Analyze all — override or individual approval."));
  }
  const confirmBatch=button(batchPrompt,(executive?(override?"Confirm override — summarize ":"Confirm summarize "):override?"Confirm override — analyze ":"Confirm analyze ")+preview.count.toLocaleString(),async()=>{
    if(q!==batchQuery()){clearBatchPrompt();return}
    batchPending=true;executiveBatch.disabled=executiveOverride.disabled=batchButton.disabled=overrideBatch.disabled=true;clearBatchPrompt();showBatchMessage("Starting batch…");
    try{renderBatch(await request(endpoint+"-start"+q+"&token="+encodeURIComponent(preview.token)+"&override="+override+(override&&!executive?"&override_limit="+preview.override_limit+"&character_limit="+preview.character_limit:""),{}));await load(false)}
    catch(e){await load(false);showBatchMessage(e.message)}
    finally{batchPending=false;executiveBatch.disabled=executiveOverride.disabled=batchButton.disabled=overrideBatch.disabled=batchState.state==="running"}
  });confirmBatch.className="news-search-submit";
  button(batchPrompt,"Cancel",async()=>clearBatchPrompt()).className="news-search-submit";
 }catch(e){showBatchMessage(e.message)}
 finally{batchPending=false;executiveBatch.disabled=executiveOverride.disabled=batchButton.disabled=overrideBatch.disabled=batchState.state==="running"}
}
batchButton.onclick=()=>previewBatch(false);
overrideBatch.onclick=()=>previewBatch(true);
stopBatch.onclick=async()=>{
 stopBatch.disabled=true;
 try{renderBatch(await request("/analysis-batch-stop",{}))}
 catch(e){showBatchMessage(e.message);stopBatch.disabled=false}
};
const filings=node("div",panel),page=node("div",panel);page.style.cssText="display:flex;align-items:center;flex-wrap:wrap;gap:12px;margin:12px 0";let loadedPortfolio="", offset=0, data=null, busy=false, pending=false, pendingConfig=false;
function filtersChanged(){clearBatchPrompt();offset=0;load(false)}
peak.onchange=()=>{
 account.reset();account.populate([]);
 ticker.reset();ticker.populate([]);
 filtersChanged();
};
analysis.onchange=form.onchange=scope.onchange=filtersChanged;
const metricNames={revenue:"Revenue",gross_margin:"Gross margin",operating_margin:"Operating margin",net_income:"Net income",eps:"Diluted EPS",cash_flow:"Operating cash flow",capex:"Capex",fcf:"Free cash flow",cash:"Cash",debt:"Reported long-term debt",shares:"Shares outstanding",rd:"R&D",interest:"Interest expense"};
const fmt=(x,k)=>x==null?"—":k.endsWith("margin")?x.toFixed(1)+"%":k==="eps"?x.toFixed(2):Intl.NumberFormat("en-US",{notation:"compact",maximumFractionDigits:2}).format(x);
let financeView="List", financeMetric="revenue";

function rdShare({rd,revenue}){
  return Number.isFinite(rd)&&Number.isFinite(revenue)&&revenue>0
    ? (100*rd/revenue).toFixed(1)+"% of revenue" : "Revenue share unavailable";
}

function rdTrend(a,b){
  const neutral=detail=>({rating:"Neutral",stroke:"#dfbf66",detail});
  if(![a.rd,b.rd,a.revenue,b.revenue].every(Number.isFinite)||a.rd<=0||b.rd<0||a.revenue<=0||b.revenue<=0)
    return neutral("There is too little comparable data to measure R&D growth against sales.");
  if(b.rd<=a.rd)return neutral("Flat or lower R&D spending alone does not show whether the business is improving.");
  if(b.rd*a.revenue<=a.rd*b.revenue)
    return {rating:"Positive",stroke:"#43ca89",detail:"Sales grew at least as fast as R&D spending."};
  if(![a.operating_margin,b.operating_margin].every(Number.isFinite))
    return neutral("R&D took a larger share of sales, but operating margin data is incomplete.");
  if(b.operating_margin<a.operating_margin)
    return {rating:"Negative",stroke:"#ed6168",detail:"R&D took a larger share of sales while operating margin fell."};
  return neutral("R&D took a larger share of sales while operating margin held steady or improved.");
}

function drawQuarterLine(plot, periods, key=financeMetric) {
  plot.replaceChildren();
  const points=[...periods].sort((a,b)=>a.end.localeCompare(b.end));
  const values=points.map(p=>p.values[key]).filter(Number.isFinite);
  if(!values.length){
    node("p",plot,"No reported values for these quarters.");
    return;
  }
  const money=key!=="shares" && !key.endsWith("margin");
  const label=v=>Number.isFinite(v)
    ? (v<0?"−":"")+(money?"$":"")+fmt(Math.abs(v),key)
    : "Not reported";
  const readout=node("div",plot);
  readout.setAttribute("aria-live","polite");
  readout.style.cssText="margin:14px 0 4px;color:#edcf82;font:600 16px system-ui;text-align:center";
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 360 252");
  svg.style.cssText="display:block;width:100%;max-width:620px;margin:auto;font:12px system-ui;fill:#d0d8e1";
  plot.append(svg);
  function add(tag,attrs,text){
    const el=document.createElementNS(svg.namespaceURI,tag);
    for(const [name,value] of Object.entries(attrs))el.setAttribute(name,value);
    if(text!==undefined)el.textContent=text;
    svg.append(el);
    return el;
  }
  const min=Math.min(...values), max=Math.max(...values);
  const raw=Math.max((max-min || Math.abs(max) || 1)/4,key.endsWith("margin") ? .1 : .01);
  const power=10**Math.floor(Math.log10(raw));
  const step=power*[1,2,5,10].find(n=>n*power>=raw);
  const bottom=Math.floor(min/step)-(min===max?1:0);
  const top=Math.ceil(max/step)+(min===max?1:0);
  const y=v=>16+166*(top-v/step)/(top-bottom);
  for(let i=bottom;i<=top;i++){
    const h=y(i*step);
    add("line",{x1:68,x2:344,y1:h,y2:h,stroke:i?"#414c58":"#97a4b1"});
    add("text",{x:62,y:h+4,"text-anchor":"end"},label(i*step));
  }
  add("path",{d:"M68 16V182H344",stroke:"#85929f",fill:"none"});
  const start=Date.parse(points[0].end), span=Date.parse(points.at(-1).end)-start;
  const coords=points.map(p=>{
    const x=span?78+260*(Date.parse(p.end)-start)/span:208;
    const v=p.values[key];
    add("text",{transform:"translate("+x+" 198) rotate(-47)","text-anchor":"end"},p.end);
    return {x,v,end:p.end};
  });
  const reverseColors=["debt","interest","shares"].includes(key);
  for(let i=1;i<coords.length;i++){
    const a=coords[i-1], b=coords[i];
    if(!Number.isFinite(a.v)||!Number.isFinite(b.v))continue;
    const favorable=reverseColors ? b.v<a.v : b.v>a.v;
    const stroke=key==="rd" ? rdTrend(points[i-1].values,points[i].values).stroke : b.v===a.v ? "#dfbf66" : favorable ? "#43ca89" : "#ed6168";
    add("line",{x1:a.x,y1:y(a.v),x2:b.x,y2:y(b.v),stroke,"stroke-width":3});
  }
  const cursor=add("line",{y1:12,y2:186,stroke:"#dfbf66","stroke-dasharray":"3 4"});
  for(const [index,{x,v,end}] of coords.entries()){
    if(Number.isFinite(v))add("circle",{cx:x,cy:y(v),r:4.5,fill:"#efce78",stroke:"#191f26","stroke-width":1.5});
    const title=end+" · "+label(v)+(key==="rd"&&Number.isFinite(v)?" · "+rdShare(points[index].values):"");
    const hit=add("rect",{x:x-21,y:0,width:42,height:215,fill:"transparent",role:"button",tabindex:0,"aria-label":title,cursor:"pointer"});
    const show=()=>{
      readout.textContent=title;
      cursor.setAttribute("x1",x);
      cursor.setAttribute("x2",x);
    };
    hit.onclick=hit.onfocus=hit.onpointerenter=show;
    hit.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();show()}};
    show();
  }
}

// Definition, interpretation of a rise, interpretation of a fall, preferred direction.
const metricGuide={
 revenue:["Sales before expenses.","Sales grew, though costs may have risen too.","Sales fell, putting pressure on growth.",1],
 gross_margin:["The percentage of sales left after direct costs.","More of each sales dollar remained after direct costs.","Direct costs consumed more of each sales dollar.",1],
 operating_margin:["Operating profit as a percentage of sales. Very small sales can produce extreme margins.","Operating results improved per dollar of sales.","Operating results weakened per dollar of sales.",1],
 net_income:["Profit after expenses and taxes, including one-time items.","The bottom line improved.","The bottom line weakened.",1],
 eps:["Earnings per diluted share. Both profit and share count affect it.","Earnings improved per share.","Earnings weakened per share.",1],
 cash_flow:["Cash generated or used by operations, including working capital changes.","Operating cash generation improved.","Operating cash generation weakened.",1],
 capex:["Spending on long-lived assets.","More investment uses cash now but may expand capacity.","Lower spending preserves cash but may delay investment.",0],
 fcf:["Operating cash flow less capital spending.","More cash was available after investment, or the shortfall narrowed.","Less cash was available after investment, or the shortfall widened.",1],
 cash:["Cash reserves at the reporting date.","The liquidity cushion grew. Check whether borrowing funded it.","The liquidity cushion shrank. Check for investment or debt repayment.",1],
 debt:["Reported long-term borrowing, excluding obligations outside this measure.","Higher debt adds repayment obligations.","Lower debt reduces long-term obligations, unless debt shifted to short-term maturities.",-1],
 shares:["The number of shares outstanding.","More shares can dilute existing owners unless the change reflects a split.","Fewer shares can increase ownership per share unless a reverse split explains the change.",-1],
 rd:["Research and development expense.","More spending may support innovation but raises current costs.","Lower spending reduces current costs but may slow development.",0],
 interest:["The expense of servicing borrowing.","Higher financing costs weigh on earnings.","Lower financing costs ease pressure on earnings.",-1]
};

function assessMetric(key,periods){
  const points=periods.filter(p=>Number.isFinite(p.values[key])).sort((a,b)=>a.end.localeCompare(b.end));
  const margin=key.endsWith("margin");
  const amount=v=>(v<0?"−":"")+(margin||key==="shares"?"":"$")+fmt(Math.abs(v),key);
  const describe=p=>amount(p.values[key])+" ("+p.end+")";
  if(points.length<2)return {rating:"Insufficient data",detail:points.length?
    "Only one reported value, "+describe(points[0])+".":"No reported values in the displayed periods."};
  const first=points[0],previous=points.at(-2),last=points.at(-1);
  const value=last.values[key],change=value-previous.values[key];
  const [,rise,fall,preferred]=metricGuide[key];
  const score=Math.sign(change)*preferred;
  const trend=key==="rd"?rdTrend(previous.values,last.values):null;
  const rating=trend?trend.rating:score>0?"Positive":score<0?"Negative":"Neutral";
  const move=change===0?"Unchanged":change>0?"Up":"Down";
  let detail=change===0?"The latest two reported values were equal.":change>0?rise:fall;
  if(trend)detail=trend.detail+" "+rdShare(last.values)+".";
  if(value<0&&["operating_margin","gross_margin","eps","net_income","cash_flow","fcf"].includes(key))
    detail+=" The latest value remains below zero.";
  if(points.length>2){
    const net=value-first.values[key];
    detail+=" Across "+points.length+" readings, the latest value is "+(net===0?"equal to":net>0?"above":"below")+" the first, "+describe(first)+".";
  }
  if(points.length<periods.length)detail+=" Some periods lack data.";
  const delta=margin&&change?" by "+Number(Math.abs(change).toFixed(4))+" percentage points":"";
  return {rating,detail,summary:move+delta+" · "+describe(previous)+" → "+describe(last)};
}

function explainMetric(key,facts){
  const dialog=node("dialog",document.body);
  dialog.style.cssText="box-sizing:border-box;width:min(680px,94vw);max-height:85dvh;overflow:auto;background:#151e29;color:#e3e9f0;border:1px solid #d4b76b;border-radius:12px;padding:0 20px 18px;line-height:1.5";
  dialog.setAttribute("aria-label",metricNames[key]+" explanation");
  const bar=node("div",dialog);
  bar.style.cssText="display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;background:#151e29;gap:10px";
  node("h3",bar,metricNames[key]).style.color="#edcf82";
  const close=node("button",bar,"Close");
  close.type="button";close.className="btn";close.style.minHeight="44px";
  close.onclick=()=>dialog.close();
  dialog.onclose=()=>dialog.remove();
  node("div",dialog,metricGuide[key][0]);
  node("p",dialog,"Ratings reflect the latest change between reported values. Neutral means flat or open to interpretation. Dates and chart scales can differ across tickers.");
  for(const symbol of comparison){
    const {rating,summary,detail}=assessMetric(key,facts.get(symbol)||[]);
    const row=node("section",dialog);
    row.style.cssText="border-top:1px solid #435163;padding:12px 0";
    node("strong",row,symbol+" · "+rating).style.color=sentimentColors[rating.toLowerCase()]||"#bdc7d4";
    if(summary)node("div",row,summary).style.cssText="color:#edcf82;margin:4px 0";
    node("div",row,detail);
  }
  dialog.showModal();
}

const collapsedMetrics=new Set(Object.keys(metricNames));
let comparison=[], comparisonSeed="", comparisonScroll=[0,0];

function renderComparison(d){
  const symbols=d.portfolio.map(p=>p.ticker);
  const seed=JSON.stringify([peak.value,sentimentFilter.value,[...account.selected],[...ticker.selected]]);
  if(seed!==comparisonSeed){
    comparisonSeed=seed;
    comparison=ticker.selected.size<=4?[...ticker.selected]:[];
    comparisonScroll=[0,0];
  }
  comparison=comparison.filter(symbol=>symbols.includes(symbol));
  const facts=new Map(d.financials.map(f=>[f.ticker,f.periods.slice(0,6)]));
  node("p",financials,"Choose 1–4 tickers from the selected accounts. Each chart uses its own scale and up to six reported quarters.");
  const controls=node("div",financials);
  controls.style.cssText="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px";
  const grid=node("div",financials);
  grid.setAttribute("aria-label","Quarterly charts by ticker");
  grid.setAttribute("role","region");
  grid.tabIndex=0;
  grid.style.cssText="display:grid;max-height:70vh;overflow:auto;gap:1px;background:#414c58;border-radius:8px";
  grid.onscroll=()=>{comparisonScroll=[grid.scrollLeft,grid.scrollTop]};
  function refresh(){
    controls.replaceChildren();
    for(let i=0;i<Math.min(4,comparison.length+1);i++){
      const select=node("select",controls);
      select.setAttribute("aria-label","Comparison ticker "+(i+1));
      select.style.cssText="min-height:44px;padding:6px;font-size:16px;border-radius:6px;background:#171e27;color:#eee;border:1px solid #596674";
      opt(select,"",comparison[i]?"Remove ticker":"+ Add ticker");
      for(const symbol of symbols){
        if(symbol===comparison[i]||!comparison.includes(symbol))opt(select,symbol,symbol);
      }
      select.value=comparison[i]||"";
      select.onchange=()=>{
        if(select.value)comparison[i]=select.value;
        else comparison.splice(i,1);
        comparisonScroll=[0,0];
        refresh();
        controls.children[Math.min(i,controls.children.length-1)].focus({preventScroll:true});
      };
    }
    grid.replaceChildren();
    if(!comparison.length)return;
    grid.style.gridTemplateColumns="repeat("+comparison.length+",minmax(240px,1fr))";
    for(const symbol of comparison){
      const header=node("strong",grid,symbol);
      header.style.cssText="position:sticky;top:0;z-index:1;background:#171e27;color:#edcf82;text-align:center;padding:10px";
    }
    for(const [key,label] of Object.entries(metricNames)){
      const strip=node("div",grid);
      strip.style.cssText="grid-column:1/-1;background:#293440";
      const actions=node("div",strip);
      actions.style.cssText="position:sticky;left:0;display:flex;width:fit-content;align-items:center";
      const heading=node("button",actions);
      heading.type="button";
      heading.style.cssText="grid-column:1/-1;background:#293440;color:#eee;padding:8px 12px;min-height:44px;border:0;text-align:left;cursor:pointer;font:inherit;font-weight:bold";
      const caption=node("span",heading);

      const arrow=node("span",caption);
      arrow.setAttribute("aria-hidden","true");
      arrow.style.color="#edcf82";
      node("span",caption,label);
      const explain=node("button",actions,"Explain");
      explain.type="button";
      explain.setAttribute("aria-label","Explain "+label);
      explain.setAttribute("aria-haspopup","dialog");
      explain.style.cssText="min-height:44px;padding:0 12px;color:#edcf82;background:transparent;border:0;font:inherit;font-weight:600;cursor:pointer;text-decoration:underline;text-underline-offset:3px";
      explain.onclick=()=>explainMetric(key,facts);
      const cells=[];
      function updateRow(){
        const collapsed=collapsedMetrics.has(key);
        arrow.textContent=collapsed?"▶  ":"▼  ";
        heading.setAttribute("aria-expanded",String(!collapsed));
        for(const cell of cells)cell.hidden=collapsed;
      }
      heading.onclick=()=>{
        if(collapsedMetrics.has(key))collapsedMetrics.delete(key);
        else collapsedMetrics.add(key);
        updateRow();
      };
      for(const symbol of comparison){
        const cell=node("div",grid);
        cell.style.cssText="background:#222;color:#ddd;text-align:center;padding:4px;min-width:0";
        cell.setAttribute("aria-label",symbol+" · "+label);
        cells.push(cell);
        drawQuarterLine(cell,facts.get(symbol)||[],key);
      }
      updateRow();
    }
    grid.scrollLeft=comparisonScroll[0];
    grid.scrollTop=comparisonScroll[1];
  }
  refresh();
}

function financeControls(periods,chart){
  const select=node("select",chart);
  select.setAttribute("aria-label","Financial metric");
  select.style.cssText="width:100%;min-height:44px;font-size:16px;background:#171e27;color:#eee;border:1px solid #596674;border-radius:6px;padding:6px";
  for(const [key,label] of Object.entries(metricNames))node("option",select,label).value=key;
  select.value=financeMetric;
  const plot=node("div",chart);
  select.onchange=()=>{financeMetric=select.value;drawQuarterLine(plot,periods)};
  drawQuarterLine(plot,periods);
}

function renderFinance(d){financials.replaceChildren();const head=node("div",financials);head.style.cssText="display:flex;align-items:center;gap:12px;flex-wrap:wrap";node("h3",head,"Quarterly financial comparison");const f=d.financials.find(f=>f.ticker===ticker.value);if(ticker.selected.size===1){const symbol=ticker.value;button(head,d.executive_running===symbol?"Working…":"Executive summary",async()=>executiveDialog(symbol)).className="news-search-submit";if(d.executive_saved?.includes(symbol))button(head,"View saved summary",async()=>briefing(await request("/executive-saved?ticker="+encodeURIComponent(symbol)))).className="news-search-submit"}
const group=node("div",financials);
group.setAttribute("role","group");
group.setAttribute("aria-label","Quarterly financial view");
group.style.cssText="display:flex;flex-wrap:wrap;gap:4px;margin:12px 0";
for(const mode of ["List","Chart","Compare"]){
  const b=node("button",group,mode);
  b.type="button";
  const active=mode===financeView;
  b.setAttribute("aria-pressed",String(active));
  b.style.cssText="cursor:pointer;min-height:44px;min-width:86px;border:1px solid #b79a50;border-radius:6px;font:600 15px system-ui;"+(active?"background:#d9b960;color:#15191f":"background:#191f26;color:#e2c477");
  b.onclick=()=>{financeView=mode;renderFinance(d)};
}
if(financeView==="Compare"){renderComparison(d);return}
if(ticker.selected.size!==1){node("p",financials,"Select one ticker or use Compare for up to four tickers.");return}
if(!f||!f.periods.length){node("p",financials,"No comparable quarterly US-GAAP facts stored yet.");return}node("p",financials,"Updated "+new Date(f.checked).toLocaleString()+" · USD except shares and margins.");
for(const a of f.alerts){const p=node("p",financials,"● "+a.label+" "+a.change+a.unit+" · "+a.end);p.style.color="#ff8181"}
if(financeView==="Chart")financeControls(f.periods.slice(0,6),node("div",financials));
else {
const box=node("div",financials);box.style.overflowX="auto";const table=node("table",box);table.style.width="100%";let row=node("tr",table);node("th",row,"Metric");for(const p of f.periods.slice(0,6))node("th",row,p.end);
for(const [k,label] of Object.entries(metricNames)){row=node("tr",table);node("th",row,label);for(const p of f.periods.slice(0,6))node("td",row,fmt(p.values[k],k))}
}
const a=node("a",financials,"Official XBRL facts");a.href=f.source;a.target="_blank";a.rel="noopener";
}

const filingControls=new Map();
const sentimentColors={positive:"#64d99b",negative:"#ff747d",neutral:"#fff"};
function renderAnalysisControl(f,b,r){
 b.classList.toggle("edgar-working",Boolean(f.analysis_running));
 b.textContent=f.analysis_running?"Working…":f.analyzed?"View analysis":"Analyze";
 b.title=f.analysis_running?"Analysis is running in the background; click to check progress":"";
 const marker=r.querySelector(".edgar-takeaway");
 const sentiment=f.analyzed&&!f.analysis_running&&Object.hasOwn(sentimentColors,f.takeaway_sentiment)?f.takeaway_sentiment:null;
 marker.hidden=!sentiment;
 if(sentiment){marker.style.color=sentimentColors[sentiment];marker.title="Takeaway: "+sentiment;marker.setAttribute("aria-label",marker.title)}else{marker.removeAttribute("aria-label");marker.title="";}
 const old=r.querySelector(".edgar-check");
 if(f.analyzed&&!f.analysis_running&&!old){const check=node("span",r," ✓");check.className="edgar-check";check.style.color="#64d99b"}
 else if(old&&(!f.analyzed||f.analysis_running))old.remove();
}
function setFilingState(accession,state,sentiment){
 const wasAnalyzed=data?.filings?.some(f=>f.accession===accession&&f.analyzed);
 for(const f of data?.filings||[]){if(f.accession!==accession)continue;f.analysis_running=state==="running";f.analyzed=state==="completed";f.takeaway_sentiment=f.analyzed?sentiment:null}
 for(const {f,b,r} of filingControls.get(accession)||[]){f.analysis_running=state==="running";f.analyzed=state==="completed";f.takeaway_sentiment=f.analyzed?sentiment:null;renderAnalysisControl(f,b,r)}
 if(state==="completed"&&!wasAnalyzed)load(false);
}
function analysisDialog(f,onState){
 const modal=node("dialog",document.body);modal.style.cssText="width:min(900px,92vw);max-height:85dvh;overflow:auto;background:#151e29;color:#e3e9f0;border:1px solid #d4b76b;border-radius:12px;padding:24px";
 const close=button(modal,"Close / return",async()=>modal.close());
 node("h2",modal,f.ticker+" "+f.form+" — "+f.company);
 const msg=node("p",modal,"Checking saved analysis…");msg.setAttribute("role","status");msg.setAttribute("aria-live","polite");
 const actions=node("div",modal);actions.style.cssText="display:flex;gap:8px;flex-wrap:wrap";
 const link=node("a",modal,"Open official SEC filing");link.href=f.url;link.target="_blank";link.rel="noopener";link.style.color="#d4b76b";
 const q="?accession="+encodeURIComponent(f.accession);
 let closed=false, pollFailures=0, started=Date.now();
 modal.addEventListener("close",()=>{closed=true;modal.remove()});modal.showModal();
 const control=(label,fn)=>{const b=button(actions,label,fn);b.className="news-search-submit";return b};
 const confirmStart=(extended=false,override=false)=>{
   actions.replaceChildren();
   msg.textContent=extended?"Analyze the complete extended filing (up to "+data.config.extended_filing_chars.toLocaleString()+" characters)? More AI requests may be needed; spending limits still apply.":override?"Override the SEC request allowance for this analysis? Provider and AI spending limits still apply.":"Retrieve the official filing and create a paid, full-text AI briefing?";
   control("Confirm analyze",async()=>{actions.replaceChildren();msg.textContent="Starting filing analysis…";started=Date.now();onState("running");
      try{await update(await request("/analysis-start"+q+"&extended="+extended+"&override="+override,{}),extended,override)}catch(e){msg.textContent=e.message;control("Check status",()=>check(extended,override))}
   });control("Cancel",async()=>modal.close());
 };
 async function update(d,extended=false,override=false){
   onState(d.state,d.takeaway_sentiment);
   if(closed)return;
   actions.replaceChildren();
   if(d.state==="completed"){modal.close();briefing(d.result);load(false);return}
   if(d.state==="running"){msg.textContent=(d.phase||"Analyzing filing")+"… "+Math.floor((Date.now()-started)/1000)+"s. You may close this window and reopen Analyze to check progress.";setTimeout(()=>check(extended,override),2000);return}
   if(d.state==="failed"){msg.textContent=d.error||"Analysis failed. No automatic retry was made.";
      if(!extended&&/exceeds the 240,000-character analysis limit/.test(d.error||""))control("Analyze extended filing",async()=>confirmStart(true,override));
      else if(!override&&/daily request allowance exhausted/i.test(d.error||""))control("Override request allowance",async()=>confirmStart(extended,true));
      else control("Try again",async()=>confirmStart(extended,override));return}
   msg.textContent="No saved analysis. Start only if you want to create a paid briefing.";
   if(f.analyzed){msg.textContent="Saved analysis unavailable. Refresh the filing list.";return}
   confirmStart();
 }
 async function check(extended=false,override=false){if(closed)return;try{const d=await request("/analysis-status"+q);pollFailures=0;await update(d,extended,override)}catch(e){if(closed)return;msg.textContent=e.message;actions.replaceChildren();if(++pollFailures<3)setTimeout(()=>check(extended,override),3000);else control("Check status",()=>check(extended,override))}}
 check();
}
function executiveDialog(symbol){
 const modal=node("dialog",document.body);modal.style.cssText="width:min(900px,92vw);max-height:85dvh;overflow:auto;background:#151e29;color:#e3e9f0;border:1px solid #d4b76b;border-radius:12px;padding:24px";
 button(modal,"Close / return",async()=>modal.close()).className="news-search-submit";
 node("h2",modal,symbol+" — Executive financial assessment");
 const msg=node("p",modal,"Checking stored financial metrics and filing coverage…");msg.setAttribute("role","status");msg.setAttribute("aria-live","polite");
 const actions=node("div",modal);actions.style.cssText="display:flex;gap:8px;flex-wrap:wrap";
 const q="?ticker="+encodeURIComponent(symbol);let closed=false,failures=0;
 modal.addEventListener("close",()=>{closed=true;modal.remove()});modal.showModal();
 const control=(label,fn)=>{const b=button(actions,label,fn);b.className="news-search-submit";return b};
 async function show(d){
  if(closed)return;
  actions.replaceChildren();
  if(d.state==="completed"){modal.close();briefing(d.result);load(false);return}
  const coverage=d.quarters+" displayed quarters · "+d.reviewed+" of "+d.filings+" stored filings analyzed (all forms)";
  if(d.state==="running"){
   msg.textContent="Working… "+coverage+". You can close this window and reopen Executive summary to check progress.";
   setTimeout(check,2000);return;
  }
  msg.textContent=coverage+(d.missing?" · "+d.missing+" filing(s) metadata only. Analyze them first for complete filing coverage.":" · Ready for synthesis.")+(d.error?" · "+d.error:"")+" Creating a new summary uses paid AI.";
  const generate=async(partial)=>{
   actions.replaceChildren();msg.textContent="Starting executive summary…";
   try{const started=await request("/executive-start"+q+"&fingerprint="+encodeURIComponent(d.fingerprint)+"&allow_partial="+partial,{});load(false);await show(started)}
   catch(e){msg.textContent=e.message;control("Check coverage",check)}
  };
  control("Generate local assessment (free)",async()=>{actions.replaceChildren();msg.textContent="Preparing local financial assessment…";try{const saved=await request("/executive-local"+q+"&fingerprint="+encodeURIComponent(d.fingerprint),{});modal.close();briefing(saved);load(false)}catch(e){msg.textContent=e.message;control("Check coverage",check)}});
  if(d.missing){
   control("Analyze "+d.missing+" missing filings (paid)",async()=>{
    const batchQ=q+"&form=&scope=all";
    try{
     const preview=await request("/analysis-batch-preview"+batchQ);
     if(preview.count!==d.missing){msg.textContent="Filing coverage changed or a saved filing needs individual review. Check coverage before starting.";actions.replaceChildren();control("Check coverage",check);return}
     actions.replaceChildren();
     msg.textContent="Create "+preview.count+" paid filing briefings first? Existing SEC and AI budget limits apply.";
     control("Confirm analyze "+preview.count,async()=>{
      actions.replaceChildren();msg.textContent="Starting filing analyses…";
      try{renderBatch(await request("/analysis-batch-start"+batchQ+"&token="+encodeURIComponent(preview.token),{}));modal.close();await load(false)}
      catch(e){msg.textContent=e.message;control("Check coverage",check)}
     });control("Cancel",check);
    }catch(e){msg.textContent=e.message;control("Check coverage",check)}
   });
   control("Generate partial summary (paid)",()=>generate(true));
  }else control("Generate executive summary (paid)",()=>generate(false));
 }
 async function check(){if(closed)return;try{const d=await request("/executive-status"+q);failures=0;await show(d)}catch(e){if(closed)return;msg.textContent=e.message;actions.replaceChildren();if(++failures<3)setTimeout(check,3000);else control("Check coverage",check)}}
 check();
}
function briefingContent(parent,body,printing=false){
const doc=parent.ownerDocument;
const add=(tag,text)=>{const el=doc.createElement(tag);if(text!==undefined)el.textContent=text;parent.append(el);return el};
const colors=printing?{positive:"#146b40",negative:"#b32635",neutral:"#414b56"}:sentimentColors;
for(const line of body.split("\n")){
if(!line.trim())continue;
const heading=line.match(/^\s*#{1,6}\s+(.+)$/);if(heading){add("h3",heading[1]);continue}
const match=line.match(/^\s*[-*]?\s*\[(positive|negative|neutral)\]\s*/i);
const plainBullet=line.match(/^\s*[-*]\s+/);
const p=add("p");
if(match||plainBullet){const bullet=doc.createElement("span");bullet.textContent="● ";bullet.style.color=colors[match?match[1].toLowerCase():"neutral"];if(match)bullet.setAttribute("aria-label",match[1]+" ");p.append(bullet,doc.createTextNode(line.slice((match||plainBullet)[0].length)));p.className="briefing-bullet"}else p.textContent=line;
}}
function briefingMetadata(d){return "Estimated AI cost: "+(d.estimated_cost_usd==null?"unavailable":"$"+d.estimated_cost_usd.toFixed(4))+(d.cached?" · saved briefing (no new AI cost)":"")+(d.local?" · Rules-based assessment; no AI synthesis":" · "+d.sections_reviewed+(d.kind==="executive"?" evidence section(s) reviewed":" section(s) reviewed"))+(d.saved_at?" · Saved "+new Date(d.saved_at).toLocaleString():"")+(d.stale?" · Prior evidence snapshot — current evidence has changed or is unavailable.":"")}
function printBriefing(d){
const w=window.open("","_blank");if(!w)throw Error("Allow popups to open print preview.");
const doc=w.document;doc.title=d.title;doc.documentElement.lang="en";
const add=(tag,parent,text)=>{const el=doc.createElement(tag);if(text!==undefined)el.textContent=text;parent.append(el);return el};
add("meta",doc.head).name="viewport";doc.head.lastChild.content="width=device-width, initial-scale=1";
add("style",doc.head,"@page{size:letter;margin:.68in}*{box-sizing:border-box}body{font:11pt/1.5 Arial,Helvetica,sans-serif;color:#17202b;background:#fff;max-width:8.5in;margin:24px auto;padding:0 .5in;overflow-wrap:anywhere}header{display:flex;align-items:center;gap:16px;border-bottom:2px solid #b2934a;padding-bottom:12px;margin-bottom:22px}header img{width:72px;height:72px;object-fit:contain}header strong{font-size:15pt;letter-spacing:.1em}header p{font-size:9pt;letter-spacing:.12em;margin:2px 0;color:#566273}h1{font-size:22pt;line-height:1.2;margin:0 0 12px}h3{font-size:13pt;color:#937125;border-bottom:1px solid #d8c79f;padding-bottom:5px;margin:20px 0 8px;break-after:avoid;page-break-after:avoid}p{margin:0 0 9px}.briefing-bullet{padding-left:14px;text-indent:-14px}.metadata{color:#566273;font-size:9pt;margin-bottom:8px}a{color:#785b1b}footer{border-top:1px solid #b2934a;margin-top:24px;padding-top:8px;font-size:9pt;color:#566273;letter-spacing:.06em}.toolbar{display:flex;justify-content:flex-end;margin-bottom:16px}.toolbar button{font:inherit;background:#e5c877;color:#17202b;border:1px solid #b2934a;border-radius:5px;padding:8px 14px;cursor:pointer}@media(max-width:600px){body{padding:0 18px;margin:16px auto}}@media print{body{max-width:none;margin:0;padding:0;print-color-adjust:exact;-webkit-print-color-adjust:exact}.toolbar{display:none}header,h1{break-after:avoid;page-break-after:avoid}p{orphans:2;widows:2}a{text-decoration:underline}}");
const b=doc.body;const toolbar=add("div",b);toolbar.className="toolbar";const btn=add("button",toolbar,"Print / Save as PDF");btn.type="button";btn.onclick=()=>w.print();
const header=add("header",b);const logo=add("img",header);logo.src=new URL("/options/static/rhtc-news-summary-logo.png",window.location.origin).href;logo.alt="Rocking Horse Trading Company";logo.width=72;logo.height=72;
const brand=add("div",header);add("strong",brand,"RHTC");add("p",brand,"THREE PEAKS · RESEARCH BRIEF");
add("h1",b,d.title);add("p",b,d.scope).className="metadata";add("p",b,briefingMetadata(d)).className="metadata";
briefingContent(add("main",b),d.briefing,true);
if(d.url){const a=add("a",add("p",b),d.kind==="executive"?"Official XBRL facts":"Official SEC filing");a.href=d.url;a.target="_blank";a.rel="noopener"}
add("footer",b,"RHTC · AI/I · EFM/I · DS/I");w.opener=null;
}
function briefing(d){const modal=node("dialog",document.body);modal.style.cssText="width:min(900px,92vw);max-height:90vh;overflow:auto;background:#151e29;color:#e3e9f0;border:1px solid #d4b76b;border-radius:12px;padding:24px";
button(modal,"Close / return",async()=>modal.close());button(modal,"Print preview",async()=>printBriefing(d));
node("h2",modal,d.title);node("p",modal,briefingMetadata(d));node("p",modal,d.scope);
briefingContent(modal,d.briefing);
if(d.url){const a=node("a",modal,d.kind==="executive"?"Open official XBRL facts":"Open official SEC filing");a.href=d.url;a.target="_blank";a.rel="noopener"}modal.addEventListener("close",()=>modal.remove());modal.showModal()}
const stockButton=document.getElementById("stock-edgar-btn");
const stockPanel=document.getElementById("stock-edgar-results");

async function stockData(symbol,start=0){
 const d=await request("?ticker="+encodeURIComponent(symbol)+"&scope=all&offset="+start);
 return {
  financial:d.financials.find(f=>f.ticker===symbol),
  summary:d.executive_saved?.includes(symbol),
  filings:d.filings.filter(f=>f.ticker===symbol),
  next:d.more?start+100:null
 };
}

const metricMeaning={
 revenue:"Revenue is what the company earned from sales before expenses.",
 gross_margin:"Gross margin shows how much of each sales dollar remains after the direct costs of goods or services.",
 operating_margin:"Operating margin shows how much of each sales dollar remains after running the business, before interest and taxes.",
 net_income:"Net income is the profit or loss after all expenses and taxes.",
 eps:"Diluted EPS is profit or loss per share, allowing for potential extra shares from options and similar rights.",
 cash_flow:"Operating cash flow shows how much cash the core business generated or used.",
 capex:"Capex is money spent on long-lasting assets such as buildings and equipment.",
 fcf:"Free cash flow is cash from operations left after spending on long-lasting assets. A negative figure means that spending exceeded operating cash flow.",
 cash:"Cash shows how much money the company had on hand at the end of the period.",
 debt:"Long-term debt shows how much the company reported owing on longer-term borrowing.",
 shares:"Shares outstanding are shares held by investors. More shares can reduce each existing share’s slice of ownership.",
 rd:"R&D is spending on developing or improving products and technology.",
 interest:"Interest expense is the cost of borrowing money."
};

function explainQuarterChart(periods,key){
 const reported=periods.filter(p=>Number.isFinite(p.values[key]));
 const first=reported[0], last=reported.at(-1), previous=reported.at(-2);
 const value=p=>p.values[key];
 const dollars=key!=="shares"&&!key.endsWith("margin");
 const amount=p=>(value(p)<0?"−":"")+(dollars?"$":"")+fmt(Math.abs(value(p)),key);
 const describe=p=>amount(p)+" on "+p.end;
 const notes=[metricMeaning[key]];
 if(key==="rd"){
  const share=rdShare(last.values);
  notes.push(share.endsWith("of revenue")?"R&D accounted for "+share+" on "+last.end+".":"The share of revenue is unavailable for "+last.end+".");
  if(previous&&periods.indexOf(last)===periods.indexOf(previous)+1){
   const trend=rdTrend(previous.values,last.values);
   const color={Positive:"Green",Negative:"Red",Neutral:"Gold"}[trend.rating];
   notes.push(color+" segment — "+trend.detail);
  }
 }
 if(!previous){
  notes.push("Only one value is available ("+describe(last)+"), so there’s no trend to compare.");
 }else{
  const from=value(previous), to=value(last);
  const move=to>from?"rose":to<from?"fell":"held steady";
  const profit=["net_income","eps","operating_margin"].includes(key);
  const change=profit&&from<0&&to>0?"The company went from a loss to a profit":
    profit&&from>0&&to<0?"The company went from a profit to a loss":
    profit&&from<0&&to<0&&to!==from?(to>from?"The loss narrowed":"The loss grew"):
    metricNames[key]+" "+move;
  notes.push(change+", from "+describe(previous)+" to "+describe(last)+".");
  if(first!==previous){
   const relation=to>value(first)?"above":to<value(first)?"below":"equal to";
   notes.push("That’s "+relation+" the first reported value of "+describe(first)+".");
  }
 }
 if(last!==periods.at(-1))notes.push("No figure is available for the latest period ending "+periods.at(-1).end+".");
 return notes.join(" ");
}

function chartDataControl(heading,card,periods,key){
 const button=node("button",heading,"Data");
 button.type="button";
 button.setAttribute("aria-label","Data for "+metricNames[key]);
 button.setAttribute("aria-expanded","false");
 const panel=node("div",card);
 panel.className="quarter-data";
 panel.hidden=true;
 button.onclick=()=>{
  panel.hidden=!panel.hidden;
  button.setAttribute("aria-expanded",String(!panel.hidden));
  if(panel.hidden||panel.firstChild)return;
  const inputs={
   gross_margin:["gross_profit","revenue"],
   operating_margin:["operating_income","revenue"],
   fcf:["cash_flow","capex"],
   rd:["revenue","rd_share","operating_margin"]
  };
  const names={...metricNames,gross_profit:"Gross profit",operating_income:"Operating income",rd_share:"R&D / revenue"};
  const table=node("table",panel);
  table.setAttribute("aria-label",metricNames[key]+" quarterly data");
  const headers=node("tr",node("thead",table));
  for(const title of ["Date","Line item","Value"])node("th",headers,title).scope="col";
  for(const {end,values} of [...periods].reverse()){
   const body=node("tbody",table);
   const items=[key,...(inputs[key]||[])];
   for(const item of items){
    const row=node("tr",body);
    if(item===key){
     const date=node("th",row,end);
     date.scope="rowgroup";
     date.rowSpan=items.length;
    }
    node("th",row,names[item]).scope="row";
    const v=values[item];
    let text="Not reported";
    if(item==="rd_share")text=rdShare(values).replace(" of revenue","");
    else if(Number.isFinite(v)){
     if(item.endsWith("margin"))text=fmt(v,item);
     else text=v.toLocaleString("en-US",{style:item==="shares"?"decimal":"currency",currency:"USD",
       minimumFractionDigits:item==="eps"?2:0,maximumFractionDigits:item==="eps"?4:2});
    }
    node("td",row,text);
   }
  }
 };
}

function stockCharts(parent,f,printing=false){
 const periods=(f?.periods||[]).slice(0,6).sort((a,b)=>a.end.localeCompare(b.end));
 const metrics=Object.entries(metricNames).filter(([k])=>periods.some(p=>Number.isFinite(p.values[k])));
 if(!metrics.length){node("p",parent,"No quarterly figures stored for this ticker.");return}
 node("p",parent,"Updated "+new Date(f.checked).toLocaleString()+" · USD except shares and margins. Gaps indicate missing data.");
 for(const a of f.alerts||[])node("p",parent,"● "+a.label+" "+a.change+a.unit+" · "+a.end);
 const grid=node("div",parent);
 grid.className="stock-edgar-grid";
 for(const [key,label] of metrics){
  const card=node("article",grid);
  const heading=node("h3",card);
  if(printing)heading.textContent=label;
  else{
   const toggle=node("button",heading,label);
   toggle.type="button";
   toggle.title="Explain this chart";
   toggle.setAttribute("aria-expanded","false");
   const explanation=node("p",card,explainQuarterChart(periods,key));
   explanation.hidden=true;
   chartDataControl(heading,card,periods,key);
   toggle.onclick=()=>{
    explanation.hidden=!explanation.hidden;
    toggle.setAttribute("aria-expanded",String(!explanation.hidden));
   };
  }
  drawQuarterLine(node("div",card),periods,key);
  if(printing){
   card.querySelectorAll("rect[role=button]").forEach(hit=>hit.remove());
   card.dataset.series=JSON.stringify({label,dates:periods.map(p=>p.end),
   values:periods.map(p=>p.values[key]??null),ticks:periods.map(p=>fmt(p.values[key],key))});
  }
 }
 if(f.source){const link=node("a",parent,"Official XBRL facts");link.href=f.source;link.target="_blank";link.rel="noopener"}
}

async function savedReport(parent,symbol,filing,printing=false){
 const body=node("div",parent,"Loading saved report…");
 try{
  const report=filing?(await request("/analysis-status?accession="+encodeURIComponent(filing.accession))).result:
   await request("/executive-saved?ticker="+encodeURIComponent(symbol));
  if(!report?.briefing){body.textContent="No saved report available.";return}
  body.replaceChildren();
  node("p",body,briefingMetadata(report));
  briefingContent(body,report.briefing,printing);
 }catch(error){body.textContent="Saved report unavailable. "+error.message}
}

function stockAction(parent,label,action){
 const b=node("button",parent,label);
 b.type="button";b.className="refresh-btn";b.onclick=action;
 return b;
}

stockButton?.addEventListener("click",async()=>{
 const symbol=window.stockQuoteContext?.symbol;
 stockPanel.replaceChildren();
 stockPanel.hidden=!stockPanel.hidden||!symbol;
 stockButton.setAttribute("aria-expanded",String(!stockPanel.hidden));
 if(stockPanel.hidden)return;
 const root=node("div",stockPanel);
 const bar=node("div",root);bar.className="edgar-toolbar";
 node("h3",bar,symbol+" · SEC EDGAR");
 const content=node("div",root,"Loading EDGAR data…");
 try{
  const data=await stockData(symbol);
  if(!root.isConnected)return;
  root.dataset.symbol=symbol;
  content.replaceChildren();
  function disclosure(label,render,open=false){
   const view=node("div",content);
   view.hidden=!open;
   const b=stockAction(bar,label,()=>{
    view.hidden=!view.hidden;
    b.setAttribute("aria-expanded",String(!view.hidden));
    if(!view.hidden&&!view.childNodes.length)render(view);
   });
   b.setAttribute("aria-expanded",String(open));
   if(open)render(view);
  }
  disclosure("Executive summary",view=>{
   node("h3",view,"Executive summary");
   if(data.summary)savedReport(view,symbol);
   else node("p",view,"No saved executive summary for "+symbol+".");
  });
  disclosure("Filing analyses",view=>{
   function page(d){
    for(const filing of d.filings){
     const row=node("div",view);row.className="stock-edgar-row";
     const a=node("a",row,filing.form+" · "+filing.filed+" · "+filing.company);
     a.href=filing.url;a.target="_blank";a.rel="noopener";
     if(!filing.analyzed){node("span",row,"No saved analysis");continue}
     const detail=node("div",view);detail.hidden=true;
     detail.dataset.filing=JSON.stringify({accession:filing.accession,form:filing.form,filed:filing.filed});
     const toggle=stockAction(row,"View analysis",()=>{
      detail.hidden=!detail.hidden;
      toggle.textContent=detail.hidden?"View analysis":"Hide analysis";
      toggle.setAttribute("aria-expanded",String(!detail.hidden));
      if(!detail.hidden&&!detail.childNodes.length)savedReport(detail,symbol,filing);
     });
    }
    if(d.next!==null){
     const more=stockAction(view,"More filings",async()=>{
      more.disabled=true;
      try{const next=await stockData(symbol,d.next);more.remove();page(next)}
      catch(error){more.disabled=false;more.textContent="Retry loading filings"}
     });
    }
   }
   page(data);
   if(!view.childNodes.length)node("p",view,"No stored filings for "+symbol+".");
  });
  disclosure("Charts",view=>stockCharts(view,data.financial),true);
 }catch(error){content.textContent=error.message}
});

window.stockEdgarReport=async symbol=>{
 const root=document.createElement("div");
 const selected=stockPanel.firstElementChild?.dataset.symbol===symbol
  ?Array.from(stockPanel.querySelectorAll("[data-filing]")).filter(el=>!el.closest("[hidden]")).map(el=>JSON.parse(el.dataset.filing))
  :[];
 const data=await stockData(symbol);
 stockCharts(root,data.financial,true);
 node("h3",root,"Executive summary");
 const summary=data.summary?savedReport(root,symbol,null,true):node("p",root,"No saved executive summary.");
 if(!selected.length){
  let page=data;
  while(!page.filings.some(f=>f.analyzed)&&page.next!==null)page=await stockData(symbol,page.next);
  const latest=page.filings.find(f=>f.analyzed);
  if(latest)selected.push(latest);
 }
 if(!selected.length)node("p",root,"No saved filing analysis.");
 for(const filing of selected){
  node("h3",root,"Filing analysis · "+filing.form+" · "+filing.filed+" · "+filing.accession);
  await savedReport(root,symbol,filing,true);
 }
 await summary;
 return root.innerHTML;
};

function tickerLabel(p,d){
 const coverage=d.filing_coverage?.[p.ticker];
 const complete=Number.isInteger(coverage?.total)&&(p.held||coverage.total>0)&&coverage.total>=0&&coverage.analyzed===coverage.total;
 const saved=d.executive_saved?.includes(p.ticker);
 const sentiment=saved?d.executive_takeaways?.[p.ticker]:coverage?.latest_sentiment;
 const dots={positive:"🟢 ",negative:"🔴 ",neutral:"⚪ "};
 const dot=Object.hasOwn(dots,sentiment)?dots[sentiment]:"";
 return dot+p.ticker+(p.held?" · "+(Number.isFinite(d.holding_costs?.[p.ticker])?holdingCost.format(d.holding_costs[p.ticker]):"Cost unavailable"):"")+(coverage?.analyzed>0?" ✓":"")+(complete?" 📊":"")+(saved?" 🤔":"");
}
function renderFilters(d){
loadedPortfolio=JSON.stringify([peak.value,sentimentFilter.value,analysis.value,form.value,scope.value,...account.selected]);
const currentPeak=peak.value;
const peaks=[...new Set([...(d.peaks||[]),...standardPeaks,currentPeak].filter(Boolean))];
if(JSON.stringify(peaks)!==peak.dataset.choices){
 peak.dataset.choices=JSON.stringify(peaks);
 peak.replaceChildren();opt(peak,"","All");
 for(const name of peaks)opt(peak,name,name);
 peak.value=currentPeak;
}
account.populate(d.accounts.map(a=>[a,a||"No account"]));
const eligible=new Set(d.ticker_choices);
const previous=ticker.value;
for(const symbol of ticker.selected)if(!eligible.has(symbol))ticker.selected.delete(symbol);
ticker.populate(d.portfolio.filter(p=>eligible.has(p.ticker)).map(p=>[p.ticker,tickerLabel(p,d)]));
if(previous!==ticker.value)filtersChanged();

}
function render(d){data=d;renderBatch(d.batch);history.replaceChildren();
renderFilters(d);
status.textContent=(d.running?"Scanning…":"Idle")+" · "+d.used+"/"+d.config.daily_limit+" EDGAR requests today (UTC) · $0 paid AI during scans";
for(const h of d.history){node("p",history,new Date(h.started).toLocaleString()+" · "+h.trigger+" · "+h.status+" · "+(h.requests||0)+" requests · "+(h.new||0)+" new · "+(h.scanned||0)+"/"+(h.watchlist||0)+" issuers · "+(h.financials||0)+" financial histories"+(h.unmapped?.length?" · Unmapped: "+h.unmapped.join(", "):"")+(h.errors?.length?" · "+h.errors.join("; "):""))}
renderFinance(d);filingControls.clear();filings.replaceChildren();
const heldTickers=new Set(d.portfolio.filter(p=>p.held).map(p=>p.ticker));
for(const f of d.filings){const held=heldTickers.has(f.ticker);const r=node("div",filings);r.style.cssText="border-bottom:1px solid #66717b;padding:12px 0";const marker=node("span",r,"● ");marker.className="edgar-takeaway";marker.setAttribute("role","img");marker.hidden=true;const a=node("a",r,f.ticker+" · "+f.form+" · "+f.company);a.href=f.url;a.target="_blank";a.rel="noopener";a.style.color=held?"var(--call-alternative-ink, #a7ddff)":"#d4b76b";node("span",r," · "+f.filed+(f.period?" · period "+f.period:"")+(held?" · Holding":"")+(f.items?" · items "+f.items:""));const b=button(r,"Analyze",async()=>analysisDialog(f,(state,sentiment)=>setFilingState(f.accession,state,sentiment)));b.className="news-search-submit";b.style.marginLeft="8px";
if(!filingControls.has(f.accession))filingControls.set(f.accession,[]);filingControls.get(f.accession).push({f,b,r});renderAnalysisControl(f,b,r);}
if(!d.filings.length)node("p",filings,"No matching filings for the selected filters.");
offset=d.offset??offset;
page.replaceChildren();if(offset>0)button(page,"Previous 100",()=>{offset=Math.max(0,offset-100);return load(false)}).className="news-search-submit";
const range=node("span",page,d.filings.length?(offset+1).toLocaleString()+"–"+(offset+d.filings.length).toLocaleString()+" of "+d.total.toLocaleString()+" filings":"0 of "+d.total.toLocaleString()+" filings");
range.setAttribute("role","status");range.style.fontVariantNumeric="tabular-nums";
if(d.more)button(page,"Next 100",()=>{offset+=100;return load(false)}).className="news-search-submit";
}
function filingQuery(){return batchQuery()+"&offset="+offset}
async function load(setConfig){
 if(busy){pending=true;pendingConfig=pendingConfig||setConfig;return}
 busy=true;
 const query=filingQuery();
 try{
  let d;
  for(let attempt=0; ;attempt++){
   try{d=await request(query);break}
   catch(e){
    if(![502,503,504].includes(e.status)||attempt>=2||!panel.open)throw e;
    status.textContent=e.message+" · Retrying…";
    if(attempt===0&&loadedPortfolio!==JSON.stringify([peak.value,sentimentFilter.value,analysis.value,form.value,scope.value,...account.selected])){
     try{
      const options=await request("/filters"+query);
      if(query===filingQuery())renderFilters(options);
     }catch{ /* Keep existing choices while the status request retries. */ }
    }
    await new Promise(resolve=>setTimeout(resolve,1500*(attempt+1)));
    if(!panel.open||query!==filingQuery())return;
   }
  }
  if(setConfig||!data){
   enabled.checked=d.config.enabled;time.value=d.config.scan_time;
   limit.value=d.config.daily_limit;lookback.value=d.config.lookback;fullTextLimit.value=d.config.full_text_limit_mb;loadAiLimit(d.config.extended_filing_chars);
  }
  if(query===filingQuery())render(d);
 }catch(e){status.textContent=e.message}
 finally{
  busy=false;
  if(pending){const refreshConfig=pendingConfig;pending=false;pendingConfig=false;load(refreshConfig)}
 }
}
window.mountIntelligence?.({panel,node,stockData,stockCharts,savedReport,request,stockAction,holdingCost});
panel.addEventListener("toggle",()=>{if(panel.open)load(true)});setInterval(()=>{if(panel.open&&panel.closest("dialog")?.open&&(batchState.state==="running"||data?.running||data?.analysis_running||data?.executive_running||data?.filings?.some(f=>f.analysis_running)))load(false)},5000);
})();
