(() => {
const dialog=document.getElementById('news-source-dialog'), list=document.getElementById('source-list'), status=document.getElementById('source-status');
const node=(tag,text,parent)=>{const el=document.createElement(tag);el.textContent=text;parent.append(el);return el};
const schedulePanel=document.getElementById('source-scheduler');
const scheduleField=k=>document.getElementById('source-schedule-'+k);
const scheduleStatus=scheduleField('status'),scheduleHistory=scheduleField('history');
function scheduleVisibility(){const timed=scheduleField('mode').value==='times';scheduleField('times-label').hidden=!timed;scheduleField('frequency-label').hidden=timed;}
scheduleField('mode').onchange=scheduleVisibility;
const dateLabel=v=>v?new Date(v).toLocaleString('en-US',{timeZone:'America/Los_Angeles'}):'None';
async function scheduleRequest(method='GET',body){
 const r=await fetch('/options/api/news/schedule',{method,headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});
 const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);return d;
}
function showSchedule(d,config=true){
 if(config){scheduleField('enabled').value=String(d.config.enabled);scheduleField('mode').value=d.config.mode;scheduleField('times').value=d.config.times.join(', ');scheduleField('frequency').value=String(d.config.interval_minutes);scheduleVisibility();}
 scheduleStatus.textContent=(d.running?'Scanning':(d.history[0]?.status||'Idle'))+' | Last successful: '+dateLabel(d.last_scan)+' | Next: '+dateLabel(d.next_scan)+' PT';
 scheduleField('now').disabled=d.running;
 scheduleHistory.replaceChildren();
 for(const h of d.history){const result=h.result||{};const duration=h.finished?Math.round((Date.parse(h.finished)-Date.parse(h.started))/1000)+'s':'Running';node('p',dateLabel(h.started)+' PT · '+(result.origin==='scheduler'?'Manual (Scheduler)':result.origin==='feed'?'Manual (News Feed)':h.trigger)+' · '+h.status+' · '+duration+(h.status==='completed'?' | Retrieved '+result.retrieved+' | New '+result.added+' | High '+result.high_relevance+' | Duplicates '+result.duplicates+' | Estimated API cost '+(result.estimated_api_cost==null?'N/A':'$'+Number(result.estimated_api_cost).toFixed(4)):result.error?' | '+result.error:''),scheduleHistory);}
}
async function refreshSchedule(config=true){try{showSchedule(await scheduleRequest(),config)}catch(e){scheduleStatus.textContent='Schedule unavailable: '+e.message;}}
schedulePanel.addEventListener('toggle',()=>{if(schedulePanel.open)refreshSchedule();});
scheduleField('refresh').onclick=()=>refreshSchedule(false);
scheduleField('save').onclick=async()=>{try{showSchedule(await scheduleRequest('PUT',{enabled:scheduleField('enabled').value==='true',mode:scheduleField('mode').value,interval_minutes:Number(scheduleField('frequency').value),times:scheduleField('times').value.split(',').map(t=>t.trim()).filter(Boolean)}));}catch(e){scheduleStatus.textContent='Save failed: '+e.message;}};
document.getElementById('source-retry-failed').onclick=async()=>{if(typeof window.rhtcScanNews==='function'){await window.rhtcScanNews('','scheduler',true);await load();}};
scheduleField('now').onclick=async()=>{scheduleField('now').disabled=true;scheduleStatus.textContent='Scanning…';try{if(typeof window.rhtcScanNews==='function'){await window.rhtcScanNews('','scheduler');}else{const r=await fetch('/options/api/news/scan?origin=scheduler',{method:'POST'});if(!r.ok)throw Error('HTTP '+r.status);}await load();if(typeof loadNews==='function')await loadNews({quiet:true});}catch(e){scheduleStatus.textContent='Scan failed: '+e.message;}finally{await refreshSchedule(false);}};
setInterval(()=>{if(dialog.open&&schedulePanel.open)refreshSchedule(false);},15000);
// GovInfo is independent of the paid news scan and never calls AI automatically.
const govPanel=document.createElement('details');govPanel.id='govinfo-control';
schedulePanel.after(govPanel);
node('summary','Government & Regulatory Intelligence — GovInfo',govPanel);
const govStatus=node('p','Loading…',govPanel);govStatus.setAttribute('role','status');govStatus.setAttribute('aria-live','polite');
const govFields=node('div','',govPanel);govFields.className='source-filter-grid';
const govInput=(title,type)=>{const label=node('label',title+' ',govFields);const input=document.createElement('input');input.type=type;label.append(input);return input;};
const govEnabled=govInput('Automatic daily scan','checkbox');
const govTime=govInput('Pacific scan time','time');
const govLimit=govInput('Normal requests per UTC day (1–30)','number');govLimit.min='1';govLimit.max='30';
const govCollections=node('fieldset','',govPanel);node('legend','Collections',govCollections);
const govButtons=node('div','',govPanel);govButtons.className='source-filter-grid';
const govButton=title=>{const b=node('button',title,govButtons);b.type='button';b.className='news-search-submit';return b;};
const govSave=govButton('Save GovInfo schedule'),govRun=govButton('Run GovInfo now'),govOverride=govButton('Run now — override daily limit'),govTest=govButton('Test GovInfo API'),govRefresh=govButton('Refresh GovInfo');
node('p','Up to 500 records per collection (4,000 across all eight). Initial lookback: 90 days; subsequent updates: 7 days. No paid AI calls during ingestion. Publication dates are not funding awards or scheduled event dates.',govPanel);
node('p','Manual override: up to 30 requests per confirmed run, even after the normal daily allowance is exhausted. GovInfo provider limits still apply; all requests are counted.',govPanel);
const govHistory=node('div','',govPanel),govRecords=node('div','',govPanel);
let govBusy=false,govOverrideLimit=30;
async function govRequest(path,method='GET',body){
 const r=await fetch('/options/api/news/govinfo/'+path,{method,headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});
 const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);return d;
}

// On-demand document controls; text is always inserted as text, never HTML.
const govDocDialog=document.createElement('dialog');
govDocDialog.id='govinfo-document-dialog';
govDocDialog.style.cssText='width:min(92vw,1000px);max-height:85dvh;overflow:auto;background:#171f28;color:#e5eaf0;border:1px solid #d5b56b;border-radius:12px;padding:20px;';
document.body.append(govDocDialog);
const govDocBar=node('div','',govDocDialog);govDocBar.className='source-filter-grid';
const govDocClose=node('button','Close / return',govDocBar);govDocClose.type='button';govDocClose.className='news-search-submit';govDocClose.onclick=()=>govDocDialog.close();
const govDocPrint=node('button','Print preview',govDocBar);govDocPrint.type='button';govDocPrint.className='news-search-submit';govDocPrint.hidden=true;govDocPrint.onclick=()=>govPrintPreview();
const govDocLink=node('a','Open official GovInfo record',govDocBar);govDocLink.target='_blank';govDocLink.rel='noopener noreferrer';
const govDocTitle=node('h3','GovInfo document',govDocDialog);
const govDocStatus=node('p','',govDocDialog);govDocStatus.setAttribute('role','status');
const govDocBody=node('div','',govDocDialog);govDocBody.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.5;';
let govDocBusy=false;
let govAnalyzed=new Set();
function govMarkAnalyzed(){for(const marker of document.querySelectorAll('.govinfo-analyzed-mark'))marker.hidden=!govAnalyzed.has(marker.dataset.govinfoUrl);for(const button of document.querySelectorAll('.govinfo-analysis-button'))button.textContent=govAnalyzed.has(button.dataset.govinfoUrl)?'View analysis':'Analyze';}
function govDocumentControls(url,parent){
 const controls=node('div','',parent);controls.className='govinfo-document-controls';
 controls.style.cssText='display:flex;gap:8px;flex-wrap:wrap;margin:8px 0;';
 const button=node('button',govAnalyzed.has(url)?'View analysis':'Analyze',controls);button.type='button';button.className='news-search-submit govinfo-analysis-button';button.dataset.govinfoUrl=url;
 button.onclick=()=>govOpenDocument(url,govAnalyzed.has(url)?'briefing':'analyze');
 const marker=node('span','✓',controls);marker.className='govinfo-analyzed-mark';marker.style.cssText='color:#54d88a;font-weight:bold;font-size:1.3em;align-self:center';marker.dataset.govinfoUrl=url;marker.title='Analysis completed for this document version';marker.setAttribute('aria-label','Analysis completed');marker.hidden=!govAnalyzed.has(url);
}
async function govOpenDocument(url,action){
 if(govDocBusy)return;
 if(action==='analyze'&&!confirm('Create or reuse a full-document economic impact briefing? Long documents may need multiple AI requests; existing spending limits apply. No web searches.'))return;
 govDocBusy=true;govDocPrint.hidden=true;
 govDocTitle.textContent='GovInfo document';govDocLink.href=url;govDocBody.replaceChildren();
 govDocStatus.textContent=action==='briefing'?'Opening saved analysis…':action==='analyze'?'Reviewing full document and portfolio implications…':'Retrieving official document…';
 if(!govDocDialog.open)govDocDialog.showModal();
 try{
  let result;
  try{result=await govRequest('document','POST',{url,action});}
  catch(e){
   if(!/daily limit reached/i.test(e.message)||!confirm('GovInfo daily allowance exhausted. Override for one official text request? Provider limits still apply.'))throw e;
   result=await govRequest('document','POST',{url,action,override:true});
  }
  govDocTitle.textContent=result.title;
  const saveState=result.saved?'Full text saved to RHTC':'Official text retrieved on demand';
  if(action==='analyze'||action==='briefing'){
   const cost=result.estimated_cost_usd;
   govDocStatus.textContent=(result.cached?'Cached briefing · $0 additional AI cost':'Estimated AI cost: '+(cost==null?'unavailable':'$'+Number(cost).toFixed(4)))+' · '+saveState+' · Complete retrieved text reviewed'+(result.sections_reviewed?' · '+result.sections_reviewed+' section(s) · '+Number(result.reviewed_characters).toLocaleString()+' characters':'');
   for(const raw of result.briefing.split('\n')){
    const line=raw.replace(/\*\*/g,'');
    if(/^##\s/.test(line)){node('h4',line.replace(/^##\s+/,''),govDocBody);continue;}
    if(!line.trim())continue;
    const flag=line.match(/^\s*(?:[-*•]\s*)?\[(positive|negative|neutral)\]\s*/i);
    const p=node('p','',govDocBody);
    if(flag){const bullet=node('span','● ',p);bullet.style.color=({positive:'#65d79a',negative:'#ff6871',neutral:'#fff'})[flag[1].toLowerCase()];bullet.setAttribute('aria-label',flag[1]);p.append(document.createTextNode(line.slice(flag[0].length)));}
    else p.textContent=line;
   }
   govDocPrint.hidden=false;govAnalyzed.add(url);govMarkAnalyzed();
  }else{
   govDocStatus.textContent=saveState+' · No paid AI used';
   govDocBody.textContent=result.text;
  }
 }catch(e){govDocStatus.textContent=e.message;}
 finally{govDocBusy=false;}
}
// Build a safe, standalone print preview from the already-rendered briefing. No API call.
function govPrintPreview(){
 if(govDocPrint.hidden)return;
 const preview=window.open('','_blank');
 if(!preview){govDocStatus.textContent+=' · Allow pop-ups to open print preview.';return;}
 const d=preview.document;
 d.title='RHTC GovInfo Briefing';
 const add=(tag,value,parent)=>{const e=d.createElement(tag);e.textContent=value;parent.append(e);return e;};
 const style=add('style','body{margin:32px auto;max-width:850px;padding:0 20px;color:#17202b;background:#fff;font:16px/1.6 Arial,sans-serif}h1{font-size:25px}h3{font-size:20px}h4{font-size:19px;border-bottom:1px solid #ad8a40;margin-bottom:8px}p{margin:8px 0;overflow-wrap:anywhere}button{padding:10px 16px;cursor:pointer;background:#d5b56b;color:#17202b;border:1px solid #ad8a40;border-radius:6px}a{color:#72551a} .meta{color:#526070;font-size:14px}@media print{button{display:none}body{margin:0;padding:0;max-width:none}h4{break-after:avoid}p{break-inside:avoid}}',d.head);
 const print=add('button','Print / Save as PDF',d.body);print.type='button';print.onclick=()=>preview.print();
 add('h1','RHTC · Three Peaks GovInfo Briefing',d.body);
 add('h3',govDocTitle.textContent,d.body);
 const meta=add('p',govDocStatus.textContent,d.body);meta.className='meta';
 const source=add('a','Official GovInfo filing',d.body);source.href=govDocLink.href;source.rel='noopener noreferrer';source.target='_blank';
 const content=d.importNode(govDocBody,true);content.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;';
 for(const marker of content.querySelectorAll('span[aria-label]')){marker.style.color=({positive:'#087e43',negative:'#b51d2a',neutral:'#333'})[marker.getAttribute('aria-label')]||'#333';}
 d.body.append(content);preview.opener=null;
}
// News Feed cards are replaced on each filter/render. Add controls only to stored GovInfo record links.
const govFeed=document.getElementById('news-items');
let govCheckedFeed=false;
function addGovInfoFeedControls(){
 if(!govFeed)return;
 for(const card of govFeed.querySelectorAll('.news-item')){
  const url=card.dataset.newsUrl||'';
  if(!/^https:\/\/www\.govinfo\.gov\/app\/details\/[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)?$/.test(url)||card.querySelector('.govinfo-document-controls'))continue;
  const target=card.querySelector('.news-item-actions');if(target){govDocumentControls(url,target);if(!govCheckedFeed){govCheckedFeed=true;govRequest('analyzed').then(d=>{govAnalyzed=new Set(d.analyzed_urls||[]);govMarkAnalyzed();}).catch(()=>{govCheckedFeed=false;});}}
 }
}
if(govFeed){new MutationObserver(addGovInfoFeedControls).observe(govFeed,{childList:true});addGovInfoFeedControls();}

function govRender(d,config=true){
 govAnalyzed=new Set(d.analyzed_urls||[]);govMarkAnalyzed();
 if(config){
 govEnabled.checked=d.config.enabled;govTime.value=d.config.time_pt;govLimit.value=d.config.daily_limit;
 govCollections.replaceChildren();node('legend','Collections',govCollections);
 for(const [code,name] of Object.entries(d.collections)){const label=node('label', '',govCollections);label.className='govinfo-collection';const cb=document.createElement('input');cb.type='checkbox';cb.value=code;cb.checked=d.config.collections.includes(code);label.append(cb,document.createTextNode(' '+name+'  '));}
 }
 govStatus.textContent=(d.configured?'API key configured':'API key missing')+' · '+(d.source_enabled?'Source enabled':'Source disabled in source list')+' · '+d.used_today_utc+'/'+d.config.daily_limit+' requests today (UTC; normal allowance) · $0 GovInfo API fee · '+d.total+' stored documents'+(d.running?' · Running':'');
 govOverrideLimit=d.override_limit||30;
 govOverride.disabled=govBusy||d.running||!d.configured||!d.source_enabled;
 govRun.disabled=govTest.disabled=govOverride.disabled||d.used_today_utc>=d.config.daily_limit;
 if(d.used_today_utc>=d.config.daily_limit&&d.reset_at)govStatus.textContent+=' · Daily allowance resets '+dateLabel(d.reset_at)+' PT';
 govHistory.replaceChildren();node('h4','Recent scans and API tests',govHistory);
 for(const h of d.history){const r=h.result||{};node('p',dateLabel(h.started)+' PT · '+h.trigger+' · '+(r.status||'running')+' · '+(r.requests??0)+' requests · '+(r.added??0)+' new'+(r.error?' · '+r.error:'')+(h.trigger==='test'?' · '+(r.search_results??0)+' search results':''),govHistory);
 for(const [code,detail] of Object.entries(r.collections||{}))node('p',code+': '+(detail.error||((detail.retrieved??0)+' retrieved'+(detail.limit!=null?' / '+detail.limit+' limit':'')+(detail.available!=null?' · '+detail.available+' available':'')+(detail.relevant!=null?' · '+detail.relevant+' relevant · '+detail.duplicates+' duplicates · '+detail.added+' new':'')+(detail.bounded?' (bounded page)':''))),govHistory);}
 govRecords.replaceChildren();node('h4','Recent official documents',govRecords);
 for(const doc of d.documents){
  const row=node('div','',govRecords);row.className='govinfo-document-row';
  const p=node('p','',row);const a=node('a',doc.title,p);a.href=doc.url;a.target='_blank';a.rel='noopener noreferrer';a.title='Open official filing details on GovInfo';
  p.append(document.createTextNode(' · '+doc.published_at+' · '+doc.peak+' · '+doc.stage+(doc.agency?' · '+doc.agency:'')+(doc.tickers?.length?' · Watchlist: '+doc.tickers.join(', '):'')));
  govDocumentControls(doc.url,row);
 }
}
async function govLoad(config=true){try{govRender(await govRequest('status'),config)}catch(e){govStatus.textContent='GovInfo unavailable: '+e.message;}}
govPanel.addEventListener('toggle',()=>{if(govPanel.open)govLoad();});
setInterval(()=>{if(dialog.open&&govPanel.open&&!govBusy)govLoad(false);},15000);
govRefresh.onclick=()=>govLoad();
govSave.onclick=async()=>{try{const collections=[...govCollections.querySelectorAll('input:checked')].map(c=>c.value);govRender(await govRequest('config','PUT',{enabled:govEnabled.checked,time_pt:govTime.value,daily_limit:Number(govLimit.value),collections}));}catch(e){govStatus.textContent='Save failed: '+e.message;}};
async function govAction(path){
 govBusy=true;govRun.disabled=govTest.disabled=govOverride.disabled=true;govStatus.textContent=path==='test'?'Testing official API…':'Scanning official documents…';
 try{const r=await govRequest(path,'POST');await govLoad(false);govStatus.textContent+=' · '+r.status;if((path==='run'||path==='run-override')&&r.status==='started'){for(let i=0;i<100;i++){await new Promise(resolve=>setTimeout(resolve,5000));const d=await govRequest('status');govRender(d,false);if(!d.running)break;}await load();if(typeof loadNews==='function')await loadNews({quiet:true});}}
 catch(e){govStatus.textContent='GovInfo request failed: '+e.message;}
 finally{govBusy=false;await govLoad(false);}
}
govRun.onclick=()=>govAction('run');govOverride.onclick=()=>{if(confirm('Run GovInfo now with up to '+govOverrideLimit+' requests, overriding the normal daily allowance? All requests remain logged.'))govAction('run-override');};govTest.onclick=()=>govAction('test');
// Phase 3: legislative research over existing GovInfo evidence, no new API calls.
const legPanel=document.createElement('details');legPanel.id='legislation-control';legPanel.style.margin='12px 0';govPanel.after(legPanel);
node('summary','Legislative Intelligence — Bills, Laws & Regulation',legPanel).style.cursor='pointer';
node('p','Follow measures and view stored bill versions, public laws, appropriations, rules and deadlines. Latest stored publication is not a verified current legislative status. Ticker mentions are not funding or equity signals.',legPanel);
const legFields=node('div','',legPanel);legFields.className='source-filter-grid';
function legSelect(label,options){const wrap=node('label',label,legFields),sel=node('select','',wrap);for(const [v,t] of options){const o=node('option',t,sel);o.value=v;}return sel;}
function legInput(label,placeholder){const wrap=node('label',label,legFields),el=node('input','',wrap);el.type='search';el.placeholder=placeholder;el.maxLength=120;return el;}
const legQuery=legInput('Search measures','Bill number, title or keyword');
const legDays=legSelect('Publication window',[['90','Last 90 days'],['30','Last 30 days'],['365','Last year'],['0','All stored']]);
const legPeak=legSelect('Three Peaks',[['','All Peaks'],['AI/I','AI/I'],['EFM/I','EFM/I'],['DS/I','DS/I'],['Cross-Peak','Cross-Peak']]);
const legKind=legSelect('Document type',[['','All types']]);
const legFocus=legSelect('Policy focus',[['','All policy topics']]);
const legStage=legSelect('Latest stored stage',[['','All stages']]);
const legTicker=legInput('Watchlist ticker','e.g. OKLO');legTicker.maxLength=10;
const legFollowed=legSelect('Following',[['false','All measures'],['true','Followed only']]);
const legApply=node('button','Apply / Refresh',legFields);legApply.type='button';legApply.className='news-search-submit';
const legStatus=node('p','',legPanel);legStatus.setAttribute('role','status');legStatus.setAttribute('aria-live','polite');
const legRecords=node('div','',legPanel),legPages=node('div','',legPanel);legPages.className='source-filter-grid';
const legPrev=node('button','Previous page',legPages),legNext=node('button','Next page',legPages);for(const b of [legPrev,legNext]){b.type='button';b.className='news-search-submit';b.disabled=true;}
let legPage=1,legRequestId=0;
function legOptions(select,options,label){const current=select.value;select.replaceChildren();for(const v of ['',...options]){const o=node('option',v||label,select);o.value=v;}select.value=options.includes(current)?current:'';}
function legLink(text,url,parent){const a=node('a',text,parent);a.href=url;a.target='_blank';a.rel='noopener noreferrer';return a;}
async function legLoad(page=1){
 const id=++legRequestId;legStatus.textContent='Loading stored evidence…';legPrev.disabled=legNext.disabled=true;
 const query=new URLSearchParams({days:legDays.value,peak:legPeak.value,kind:legKind.value,focus:legFocus.value,stage:legStage.value,ticker:legTicker.value.trim(),q:legQuery.value.trim(),followed:legFollowed.value,page:String(page)});
 try{
  const d=await govRequest('legislation?'+query);if(id!==legRequestId)return;
  legPage=d.page;legOptions(legKind,d.kinds,'All types');legOptions(legFocus,d.focuses,'All policy topics');legOptions(legStage,d.stages,'All stages');
  const pages=Math.max(1,Math.ceil(d.total/d.page_size));if(legPage>pages){await legLoad(pages);return;}
  legStatus.textContent=d.total+' measures · '+d.followed_count+' followed · '+d.stored_documents+' stored documents reviewed · Page '+legPage+' of '+pages+(d.bounded?' · Bounded to newest 5,000 documents; history may be incomplete':'')+' · $0 additional API cost';
  legRecords.replaceChildren();
  if(!d.measures.length)node('p','No matching stored publications. Adjust filters or run GovInfo.',legRecords);
  for(const g of d.measures){
   const row=node('div','',legRecords);row.style.cssText='border-bottom:1px solid #847450;padding:10px 0;overflow-wrap:anywhere';
   node('strong',g.label,row);
   node('p',g.latest_title,row);
   node('p',g.latest_date+' · '+g.kind+' · '+g.latest_stages.join(' / ')+' · '+g.peaks.join(', ')+(g.tickers.length?' · Watchlist mentions: '+g.tickers.join(', '):''),row);
   if(g.focus.length)node('p',g.focus.join(' · '),row);
   const controls=node('div','',row);controls.style.cssText='display:flex;gap:12px;flex-wrap:wrap;align-items:center';
   const pin=node('button',g.followed?'Unfollow':'Follow measure',controls);pin.type='button';pin.className='news-search-submit';pin.setAttribute('aria-pressed',String(g.followed));
   pin.onclick=async()=>{pin.disabled=true;try{await govRequest('legislation/follow','PUT',{measure_id:g.id,followed:!g.followed});await legLoad(legPage);}catch(e){legStatus.textContent='Follow update failed: '+e.message;pin.disabled=false;}};
   if(g.congress_url)legLink('Verify status on Congress.gov',g.congress_url,controls);
   const history=node('details','',row);node('summary',g.version_count+' stored publication'+(g.version_count===1?'':'s')+' — evidence and dates',history);
   for(const v of g.versions){const line=node('p','',history);legLink(v.title,v.url,line);line.append(document.createTextNode(' · '+v.published_at+' · '+v.stage+(v.modified?' · Modified '+v.modified.slice(0,10):'')));for(const event of v.dates)node('p',event.label+': '+event.date,history);govDocumentControls(v.url,history);}
  }
  legPrev.disabled=legPage<=1;legNext.disabled=legPage>=pages;
 }catch(e){if(id===legRequestId)legStatus.textContent='Legislative tracker unavailable: '+e.message;}
}
legPanel.addEventListener('toggle',()=>{if(legPanel.open)legLoad();});
legApply.onclick=()=>legLoad();legPrev.onclick=()=>legLoad(legPage-1);legNext.onclick=()=>legLoad(legPage+1);
for(const el of [legDays,legPeak,legKind,legFocus,legStage,legFollowed])el.onchange=()=>legLoad();
for(const el of [legQuery,legTicker])el.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();legLoad();}});
// Federal lobbying disclosures: separate, bounded official API; no paid AI.
const ldaPanel=document.createElement('details');ldaPanel.id='lobbying-control';ldaPanel.style.margin='12px 0';legPanel.after(ldaPanel);
node('summary','Government Policy & Strategic Influence — Lobbying Disclosures',ldaPanel).style.cursor='pointer';
const ldaStatus=node('p','Loading…',ldaPanel);ldaStatus.setAttribute('role','status');
const ldaFields=node('div','',ldaPanel);ldaFields.className='source-filter-grid';
function ldaInput(label,type){const wrapper=node('label',label+' ',ldaFields);const field=document.createElement('input');field.type=type;wrapper.append(field);return field;}
const ldaEnabled=ldaInput('Automatic daily scan','checkbox'),ldaTime=ldaInput('Pacific scan time','time'),ldaLimit=ldaInput('Requests per UTC day (1–30)','number');ldaLimit.min='1';ldaLimit.max='30';
const ldaButtons=node('div','',ldaPanel);ldaButtons.className='source-filter-grid';
function ldaButton(label){const b=node('button',label,ldaButtons);b.type='button';b.className='news-search-submit';return b;}
const ldaSave=ldaButton('Save schedule'),ldaRun=ldaButton('Run now'),ldaTest=ldaButton('Test API'),ldaRefresh=ldaButton('Refresh');
node('p','Official federal filings · Rolling two-day lookback with overlap · Up to 25 records per request · $0 provider fee. Coverage is bounded; disclosed lobbying is not proof of an award or policy outcome.',ldaPanel);
const ldaHistory=node('div','',ldaPanel),ldaRecords=node('div','',ldaPanel);
const ldaLink=node('a','OpenSecrets research (external)',ldaPanel);ldaLink.href='https://www.opensecrets.org/';ldaLink.target='_blank';ldaLink.rel='noopener noreferrer';
let ldaBusy=false,ldaWasRunning=false;
async function ldaRequest(path,method='GET',body){
 const r=await fetch('/options/api/news/lobbying/'+path,{method,headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});
 const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);return d;
}
function ldaRender(d,fields=true){
 if(fields){ldaEnabled.checked=d.config.enabled;ldaTime.value=d.config.time_pt;ldaLimit.value=d.config.daily_limit;}
 ldaStatus.textContent=(d.source_enabled?'Source enabled':'Source disabled in source list')+' · '+(d.authenticated?'API key configured':'Anonymous public access')+' · '+d.used_today_utc+'/'+d.config.daily_limit+' requests today (UTC) · '+d.total+' stored filings'+(d.running?' · Running':'');
 ldaRun.disabled=ldaTest.disabled=ldaBusy||d.running||!d.source_enabled||d.used_today_utc>=d.config.daily_limit;
 ldaHistory.replaceChildren();node('h4','Recent scans and tests',ldaHistory);
 for(const h of d.history){const r=h.result||{};node('p',dateLabel(h.started)+' PT · '+h.trigger+' · '+(r.status||'running')+' · '+(r.retrieved??0)+' retrieved'+(r.available!=null?' / '+r.available+' reported available':'')+' · '+(r.matched??0)+' relevant · '+(r.added??0)+' new · '+(r.revised??0)+' revised · '+(r.duplicates??0)+' duplicates'+(r.error?' · '+r.error:''),ldaHistory);}
 ldaRecords.replaceChildren();node('h4','Recent relevant disclosures',ldaRecords);
 for(const doc of d.records){const p=node('p','',ldaRecords);const a=node('a',doc.title,p);a.href=doc.url;a.target='_blank';a.rel='noopener noreferrer';p.append(document.createTextNode(' · '+dateLabel(doc.posted)+' PT · '+doc.peak+' · '+doc.period));node('p',doc.issues,ldaRecords);}
 if(ldaWasRunning&&!d.running){load();if(typeof loadNews==='function')loadNews({quiet:true});}ldaWasRunning=d.running;
}
async function ldaLoad(fields=true){try{ldaRender(await ldaRequest('status'),fields)}catch(e){ldaStatus.textContent='Lobbying status unavailable: '+e.message;}}
ldaPanel.addEventListener('toggle',()=>{if(ldaPanel.open)ldaLoad();});
setInterval(()=>{if(dialog.open&&ldaPanel.open&&!ldaBusy)ldaLoad(false);},10000);
ldaRefresh.onclick=()=>ldaLoad();
ldaSave.onclick=async()=>{try{ldaRender(await ldaRequest('config','PUT',{enabled:ldaEnabled.checked,time_pt:ldaTime.value,daily_limit:Number(ldaLimit.value)}));}catch(e){ldaStatus.textContent='Save failed: '+e.message;}};
async function ldaAction(path){
 if(ldaBusy)return;ldaBusy=true;ldaRun.disabled=ldaTest.disabled=true;ldaStatus.textContent='Contacting official API…';
 try{const r=await ldaRequest(path,'POST');if(r.status==='started')ldaWasRunning=true;ldaBusy=false;await ldaLoad(false);ldaStatus.textContent+=' · '+r.status;}
 catch(e){ldaBusy=false;await ldaLoad(false);ldaStatus.textContent+=' · Request failed: '+e.message;}
}
ldaRun.onclick=()=>ldaAction('run');ldaTest.onclick=()=>ldaAction('test');
// USAspending: separate prime award action intelligence with signed obligations.
const usaPanel=document.createElement('details');usaPanel.id='usaspending-control';usaPanel.style.margin='12px 0';ldaPanel.after(usaPanel);
node('summary','Government Awards & Obligations — USAspending',usaPanel).style.cursor='pointer';
const usaStatus=node('p','Loading…',usaPanel);usaStatus.setAttribute('role','status');
const usaFields=node('div','',usaPanel);usaFields.className='source-filter-grid';
function usaInput(label,type,parent=usaFields){const wrapper=node('label',label+' ',parent);const field=document.createElement('input');field.type=type;wrapper.append(field);return field;}
const usaEnabled=usaInput('Automatic daily scan','checkbox'),usaTime=usaInput('Pacific scan time','time'),usaLimit=usaInput('Requests per UTC day (1–90)','number'),usaDays=usaInput('Action lookback (7–120 days)','number');
usaLimit.min='1';usaLimit.max='90';usaDays.min='7';usaDays.max='120';
const usaButtons=node('div','',usaPanel);usaButtons.className='source-filter-grid';
function usaButton(label,parent=usaButtons){const b=node('button',label,parent);b.type='button';b.className='news-search-submit';return b;}
const usaSave=usaButton('Save schedule'),usaRun=usaButton('Run now'),usaTest=usaButton('Test API'),usaRefresh=usaButton('Refresh');
node('p','Prime contracts, grants and loans. Exact recipient name matches only; verified subsidiaries can be added below. $0 provider fee; no paid AI. Negative obligations reduce spending, loan amounts are separate, and awards are not company revenue. Reporting delays and bounded pages mean totals are not exhaustive.',usaPanel);
const usaCoverage=node('p','',usaPanel);
const usaAliasDetails=node('details','',usaPanel);node('summary','Recipient aliases / unmapped tickers',usaAliasDetails);
const usaMissing=node('p','',usaAliasDetails),usaAliasFields=node('div','',usaAliasDetails);usaAliasFields.className='source-filter-grid';
const usaTickerLabel=node('label','Ticker ',usaAliasFields),usaTicker=document.createElement('select');usaTickerLabel.append(usaTicker);
const usaRecipient=usaInput('Verified legal recipient name','text',usaAliasFields);usaRecipient.maxLength=200;
const usaAliasSave=usaButton('Add alias',usaAliasFields),usaAliasList=node('div','',usaAliasDetails);
node('p','Only add a recipient after verifying its relationship to the listed company. Removing an alias stops future matches and excludes unmatched history from totals; historical news is retained.',usaAliasDetails);
const usaHistory=node('div','',usaPanel),usaTotals=node('div','',usaPanel),usaRecords=node('div','',usaPanel);
const usaOfficial=node('a','USAspending.gov',usaPanel);usaOfficial.href='https://www.usaspending.gov/';usaOfficial.target='_blank';usaOfficial.rel='noopener noreferrer';
let usaBusy=false,usaWasRunning=false;
async function usaRequest(path,method='GET',body){
 const r=await fetch('/options/api/news/usaspending/'+path,{method,headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});
 const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);return d;
}
const usd=v=>v==null?'—':Number(v).toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:2});
function usaRender(d,fields=true){
 if(fields){usaEnabled.checked=d.config.enabled;usaTime.value=d.config.time_pt;usaLimit.value=d.config.daily_limit;usaDays.value=d.config.lookback_days;}
 usaStatus.textContent=(d.source_enabled?'Source enabled':'Source disabled in source list')+' · '+d.used_today_utc+'/'+d.config.daily_limit+' requests today (UTC) · '+d.total+' stored actions'+(d.running?' · Running':'');
 usaRun.disabled=usaTest.disabled=usaBusy||d.running||!d.source_enabled||d.used_today_utc>=d.config.daily_limit;
 usaCoverage.textContent=d.mapped_tickers+' mapped of '+d.universe_tickers.length+' Three Peaks tickers · '+d.unmapped_tickers.length+' unmapped';
 usaMissing.textContent='Unmapped: '+(d.unmapped_tickers.join(', ')||'None');
 const selected=usaTicker.value;usaTicker.replaceChildren();for(const t of d.universe_tickers){const opt=node('option',t,usaTicker);opt.value=t;}if(d.universe_tickers.includes(selected))usaTicker.value=selected;
 usaAliasList.replaceChildren();for(const alias of d.aliases){const row=node('p',alias.ticker+' · '+alias.recipient+' ',usaAliasList);const b=node('button','Remove',row);b.type='button';b.onclick=async()=>{if(!confirm('Remove this verified alias from future matching? Historical news remains.'))return;try{usaRender(await usaRequest('aliases','DELETE',alias),false);}catch(e){usaStatus.textContent=e.message;}};}
 usaHistory.replaceChildren();node('h4','Recent scans and tests',usaHistory);
 for(const h of d.history){const r=h.result||{};node('p',dateLabel(h.started)+' PT · '+h.trigger+' · '+(r.status||'running')+' · '+(r.requests??0)+' requests · '+(r.batches??0)+'/'+(r.batches_total??0)+' recipient batches · '+(r.retrieved??0)+' retrieved · '+(r.matched??0)+' matched · '+(r.added??0)+' new · '+(r.revised??0)+' revised · '+(r.duplicates??0)+' duplicates'+(r.bounded_batches?' · '+r.bounded_batches+' bounded batches':'')+(r.errors?.length?' · '+r.errors.join('; '):''),usaHistory);}
 usaTotals.replaceChildren();node('h4','Observed net obligations by ticker',usaTotals);node('p','Signed actions in the scanned sample only. Uncertain action identities and loans are excluded; no contract ceiling or revenue estimate.',usaTotals);
 if(d.totals.length){const scroller=node('div','',usaTotals);scroller.style.overflowX='auto';const table=node('table','',scroller);table.style.cssText='width:100%;border-collapse:collapse;text-align:left;white-space:nowrap;';const header=node('tr','',table);for(const x of ['Ticker','Type','30-day net',d.config.lookback_days+'-day net','Actions','Excluded'])node('th',x,header);
 const recent=new Map((d.totals_30d||[]).map(x=>[x.ticker+'|'+x.category,x]));for(const t of d.totals){const row=node('tr','',table);for(const x of [t.ticker,t.category,usd(recent.get(t.ticker+'|'+t.category)?.net_obligation),usd(t.net_obligation),String(t.actions),String(t.excluded)]){const cell=node('td',x,row);cell.style.padding='4px 8px';}}}
 else node('p','No matched award actions in the configured lookback.',usaTotals);
 usaRecords.replaceChildren();node('h4','Recently retrieved award actions',usaRecords);
 for(const doc of d.records){const p=node('p','',usaRecords);const a=node('a',doc.ticker+' · '+doc.recipient+' · '+doc.category,p);a.href=doc.official_url;a.target='_blank';a.rel='noopener noreferrer';p.append(document.createTextNode(' · Action '+doc.action_date+' · '+doc.agency+' · Modification '+(doc.mod||'not reported')));
 node('p',(doc.category==='loans'?'Loan value '+usd(doc.loan_value)+' · Subsidy cost '+usd(doc.subsidy_cost):'Signed obligation '+usd(doc.transaction_amount))+(doc.conflicted||doc.identity_uncertain?' · Identity uncertain; excluded from totals':'')+' · '+doc.description,usaRecords);}
 if(usaWasRunning&&!d.running){load();if(typeof loadNews==='function')loadNews({quiet:true});}usaWasRunning=d.running;
}
async function usaLoad(fields=true){try{usaRender(await usaRequest('status'),fields)}catch(e){usaStatus.textContent='USAspending status unavailable: '+e.message;}}
usaPanel.addEventListener('toggle',()=>{if(usaPanel.open)usaLoad();});setInterval(()=>{if(dialog.open&&usaPanel.open&&!usaBusy)usaLoad(false);},10000);
usaRefresh.onclick=()=>usaLoad();usaSave.onclick=async()=>{try{usaRender(await usaRequest('config','PUT',{enabled:usaEnabled.checked,time_pt:usaTime.value,daily_limit:Number(usaLimit.value),lookback_days:Number(usaDays.value)}));}catch(e){usaStatus.textContent='Save failed: '+e.message;}};
usaAliasSave.onclick=async()=>{if(!usaTicker.value||!usaRecipient.value.trim())return;if(!confirm('Confirm that this legal recipient is a verified match for '+usaTicker.value+'.'))return;try{usaRender(await usaRequest('aliases','POST',{ticker:usaTicker.value,recipient:usaRecipient.value.trim()}),false);usaRecipient.value='';}catch(e){usaStatus.textContent=e.message;}};
async function usaAction(path){
 if(usaBusy)return;usaBusy=true;usaRun.disabled=usaTest.disabled=true;usaStatus.textContent='Contacting USAspending…';
 try{const r=await usaRequest(path,'POST');if(r.status==='started')usaWasRunning=true;usaBusy=false;await usaLoad(false);usaStatus.textContent+=' · '+r.status;}
 catch(e){usaBusy=false;await usaLoad(false);usaStatus.textContent+=' · Request failed: '+e.message;}
}
usaRun.onclick=()=>usaAction('run');usaTest.onclick=()=>usaAction('test');
// Cross-source research over stored official evidence, no model or external API calls.
const crossPanel=document.createElement('details');crossPanel.id='cross-source-control';crossPanel.style.margin='12px 0';usaPanel.after(crossPanel);
node('summary','Cross-Source Intelligence — Government & Corporate Evidence',crossPanel).style.cursor='pointer';
node('p','Same-ticker evidence is an association, not proof of influence, funding, causation or a stock signal. Explicit bill/law citations and shared-topic context are shown separately.',crossPanel);
const crossFields=node('div','',crossPanel);crossFields.className='source-filter-grid';
function crossSelect(label,options){const w=node('label',label,crossFields),sel=node('select','',w);for(const [v,t] of options){const o=node('option',t,sel);o.value=v;}return sel;}
const crossDays=crossSelect('Evidence window',[['90','Last 90 days'],['30','Last 30 days'],['7','Last 7 days'],['180','Last 180 days'],['365','Last year']]);
const crossPeak=crossSelect('Three Peaks',[['','All Peaks'],['AI/I','AI/I'],['EFM/I','EFM/I'],['DS/I','DS/I']]);
const crossScope=crossSelect('Scope',[['false','Master Universe'],['true','Current holdings only']]);
const crossTicker=crossSelect('Company evidence',[['','Select a ticker']]);
const crossRefresh=node('button','Refresh stored evidence',crossFields);crossRefresh.type='button';crossRefresh.className='news-search-submit';
const crossStatus=node('p','',crossPanel);crossStatus.setAttribute('role','status');crossStatus.setAttribute('aria-live','polite');
const crossCoverage=node('details','',crossPanel);node('summary','Source coverage & scan status',crossCoverage);const crossCoverageBody=node('div','',crossCoverage);
const crossDetail=node('div','',crossPanel);const crossMatrix=node('div','',crossPanel);
let crossSeq=0;
function crossEvidence(e,parent,labels){
 const r=node('div','',parent);r.style.cssText='border-bottom:1px solid #847450;padding:8px 0;overflow-wrap:anywhere';
 const p=node('p','',r);legLink(e.title,e.url,p);p.append(document.createTextNode(' · '+e.date+' · '+labels[e.source]));
 node('p',e.basis+(e.stage?' · '+e.stage:'')+(e.period?' · Reporting period '+e.period:''),r);
 if(e.source==='awards')node('p',(e.category==='loans'?'Loan value '+usd(e.loan_value)+' · Subsidy '+usd(e.subsidy_cost):'Signed action obligation '+usd(e.amount))+(e.mod?' · Mod '+e.mod:'')+(e.agency?' · '+e.agency:''),r);
 if(e.detail)node('p',e.detail,r);
}
function crossRender(d){
 const chosen=crossTicker.value;crossTicker.replaceChildren();const blank=node('option','Select a ticker',crossTicker);blank.value='';
 for(const m of [...d.matrix].sort((a,b)=>a.ticker.localeCompare(b.ticker))){const o=node('option',m.ticker+(m.held?' · Held':''),crossTicker);o.value=m.ticker;}
 if(d.matrix.some(m=>m.ticker===chosen))crossTicker.value=chosen;
 crossStatus.textContent=d.cutoff+' – '+d.as_of+' · '+d.matrix.length+' current tickers · '+d.matrix.filter(m=>m.source_count>=2).length+' with evidence in 2+ sources · $0 additional API cost';
 crossCoverageBody.replaceChildren();
 for(const [key,v] of Object.entries(d.coverage))node('p',d.sources[key]+': '+(v.available?v.records_reviewed+' stored records reviewed':'No stored source table')+(v.bounded?' · Bounded to '+d.source_limit:'')+(v.enabled===false?' · Source disabled, historical evidence only':'')+(v.last_scan?' · Last scan '+dateLabel(v.last_scan.started)+' PT · '+v.last_scan.status:' · No recorded scan'),crossCoverageBody);
 crossDetail.replaceChildren();
 if(d.detail){
  const t=d.detail;node('h3',t.ticker+' — Evidence timeline',crossDetail);
  node('p','Observed net contract obligations: '+usd(t.net_obligations.contracts)+' · Grant obligations: '+usd(t.net_obligations.grants)+' · '+t.excluded_awards+' uncertain/conflicted award actions excluded. Not cash received, revenue, or exhaustive totals.',crossDetail);
  node('p',t.total_events+' attributed records · '+t.sec_cached_text_checked+' cached SEC texts checked for explicit bill/law citations (up to '+d.sec_text_limit+' texts, '+d.sec_chars.toLocaleString()+' characters each; '+t.sec_text_truncated+' truncated).',crossDetail);
  const bill=node('details','',crossDetail);bill.open=true;node('summary','Exact shared bill / public-law identifiers ('+t.link_count+')',bill);
  if(!t.links.length)node('p','No explicit bill or public-law identifier shared with stored GovInfo publications in this window.',bill);
  for(const g of t.links){
   node('h4',g.policy_id.replaceAll(':',' '),bill);node('p',g.publication_count+' stored policy publications · '+g.reference_count+' issuer/client/recipient citations; links identify a referenced measure, not an outcome.',bill);
   for(const e of g.references)crossEvidence(e,bill,d.sources);for(const e of g.publications)crossEvidence(e,bill,d.sources);
  }
  const timeline=node('details','',crossDetail);timeline.open=true;node('summary','Company-attributed records ('+t.events.length+' of '+t.total_events+')',timeline);
  if(!t.events.length)node('p','No attributed official records in this bounded window. This is not evidence of absence.',timeline);
  for(const e of t.events)crossEvidence(e,timeline,d.sources);
  const context=node('details','',crossDetail);node('summary','Related-sector policy context (up to 10 of '+t.context_count+')',context);
  for(const e of t.context)crossEvidence(e,context,d.sources);
 }
 crossMatrix.replaceChildren();node('h4','Company evidence coverage',crossMatrix);node('p','Counts of stored directly attributed records; multiple source types are not a confidence, probability or investment score. Click a ticker to inspect evidence.',crossMatrix);
 const scroll=node('div','',crossMatrix);scroll.style.overflowX='auto';const table=node('table','',scroll);table.style.cssText='width:100%;border-collapse:collapse;text-align:left;white-space:nowrap';
 const header=node('tr','',table);for(const s of ['Ticker','Peaks','GovInfo','LDA','Awards','EDGAR','Sources'])node('th',s,header);
 for(const m of d.matrix){const row=node('tr','',table);const cell=node('td','',row);const b=node('button',m.ticker+(m.held?' ✓':''),cell);b.type='button';b.className='news-search-submit';b.onclick=()=>{crossTicker.value=m.ticker;crossLoad();};for(const v of [m.peaks.join(', '),m.counts.govinfo,m.counts.lobbying,m.counts.awards,m.counts.edgar,m.source_count+'/4']){const c=node('td',String(v),row);c.style.padding='4px 8px';}}
}
async function crossLoad(){
 const seq=++crossSeq;crossStatus.textContent='Reading stored official evidence…';
 const qs=new URLSearchParams({days:crossDays.value,peak:crossPeak.value,held:crossScope.value,ticker:crossTicker.value});
 try{const r=await fetch('/options/api/news/cross-source?'+qs);const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);if(seq!==crossSeq)return;if(d.detail&&!d.matrix.some(m=>m.ticker===d.detail.ticker)){crossTicker.value='';await crossLoad();return;}crossRender(d);}
 catch(e){if(seq===crossSeq)crossStatus.textContent='Cross-source view unavailable: '+e.message;}
}
crossPanel.addEventListener('toggle',()=>{if(crossPanel.open)crossLoad();});
crossRefresh.onclick=()=>crossLoad();for(const el of [crossDays,crossTicker])el.onchange=()=>crossLoad();for(const el of [crossPeak,crossScope])el.onchange=()=>{crossTicker.value='';crossLoad();};
// Phase 5: early-warning evidence and prospective validation, never trade signals.
const stratPanel=document.createElement('details');stratPanel.id='strategic-signals-control';stratPanel.style.margin='12px 0';crossPanel.after(stratPanel);
node('summary','Predictive Strategic Intelligence — Early Warnings & Validation',stratPanel).style.cursor='pointer';
node('p','Experimental 30-day federal award follow-up hypothesis: recent positive obligation activity plus directly attributed policy or lobbying evidence. Not a price forecast, recommendation or probability. Missing records do not establish absence.',stratPanel);
const stratFields=node('div','',stratPanel);stratFields.className='source-filter-grid';
function stratSelect(label,options){const wrap=node('label',label,stratFields),sel=node('select','',wrap);for(const [v,t] of options){const o=node('option',t,sel);o.value=v;}return sel;}
const stratPeak=stratSelect('Three Peaks',[['','All Peaks'],['AI/I','AI/I'],['EFM/I','EFM/I'],['DS/I','DS/I']]);
const stratScope=stratSelect('Scope',[['false','Master Universe'],['true','Current holdings only']]);
const stratFilter=stratSelect('Indicator',[['all','All tickers'],['flagged','Any review indicator'],['hypothesis','Award follow-up hypothesis'],['negative','Deobligation review']]);
const stratRefresh=node('button','Refresh indicators',stratFields),stratMaintain=node('button','Capture / evaluate due cohorts',stratFields);
for(const b of [stratRefresh,stratMaintain]){b.type='button';b.className='news-search-submit';}
const stratStatus=node('p','',stratPanel);stratStatus.setAttribute('role','status');stratStatus.setAttribute('aria-live','polite');
const stratCoverage=node('details','',stratPanel);node('summary','Evidence coverage',stratCoverage);const stratCovBody=node('div','',stratCoverage);
const stratValidation=node('details','',stratPanel);stratValidation.open=true;node('summary','Prospective validation — observed USAspending actions',stratValidation);const stratValBody=node('div','',stratValidation);
const stratRows=node('div','',stratPanel);let stratData=null,stratSeq=0;
function stratPct(v){return v==null?'N/A':(v*100).toFixed(1)+'%';}
function stratRenderRows(){
 if(!stratData)return;const d=stratData;stratRows.replaceChildren();
 const rows=d.rows.filter(r=>stratFilter.value==='all'||(stratFilter.value==='flagged'&&r.flags.length)||(stratFilter.value==='hypothesis'&&r.hypothesis)||(stratFilter.value==='negative'&&r.signal_inputs.negative_actions));
 node('h4',rows.length+' of '+d.rows.length+' tickers · '+rows.filter(r=>r.hypothesis).length+' follow-up flags',stratRows);
 if(!rows.length)node('p','No matching indicators in stored evidence.',stratRows);
 for(const r of rows){
  const f=r.signal_inputs,entry=node('details','',stratRows);entry.style.cssText='padding:8px 0;border-bottom:1px solid #847450;overflow-wrap:anywhere';
  node('summary',r.ticker+(r.held?' ✓ Held':'')+' · '+r.peaks.join(', ')+' · '+(r.flags.length?r.flags.join(' / '):'No observed review indicator'),entry);
  node('p','30-day positive actions '+f.positive_actions+' · Negative actions '+f.negative_actions+' · Direct policy/lobbying '+f.policy_30d+' · SEC filings last 7d '+f.sec_7d+' · '+r.source_count+'/4 sources with attributed records',entry);
  node('p','Observed net obligations — contracts '+usd(f.net_obligations.contracts)+' · grants '+usd(f.net_obligations.grants)+(r.mapped?'':' · No current verified recipient mapping; not eligible for validation')+' · '+r.excluded_awards+' uncertain actions excluded',entry);
  for(const [key,label] of [['positive','Positive signed actions'],['negative','Negative signed actions'],['policy','Direct policy or lobbying evidence'],['sec','Recent SEC metadata']]){
   if(!f.evidence[key].length)continue;node('h4',label,entry);for(const e of f.evidence[key])crossEvidence(e,entry,d.sources);
  }
 }
}
function stratRender(d){
 stratData=d;stratStatus.textContent=d.cutoff+' – '+d.as_of+' · 30-day evidence window · '+d.schedule_pt+' PT daily local maintenance · $0 extra API/AI cost';
 stratCovBody.replaceChildren();for(const [k,v] of Object.entries(d.coverage))node('p',d.sources[k]+': '+(v.available?v.records_reviewed+' records reviewed':'No stored table')+(v.bounded?' · Bounded sample':'')+(v.enabled===false?' · Disabled':'')+(v.last_scan?' · Last scan '+dateLabel(v.last_scan.started)+' PT · '+v.last_scan.status:' · No recorded scan'),stratCovBody);
 stratValBody.replaceChildren();node('p','All eligible mapped Three Peaks tickers (independent of view filters); frozen cohorts at least 30 days apart. Outcome: a verified positive contract/grant action dated within the next 30 days, observed after a minimum 14-day reporting lag. Evaluation requires a documented full unbounded scan with unchanged recipient mapping. No retroactive cohorts, inferred probabilities or market-return backtests.',stratValBody);
 if(!d.cohorts.length)node('p','No eligible cohort captured yet. Capture starts when local awards, policy and lobbying sources have recorded scans and unbounded stored evidence.',stratValBody);
 for(const c of d.cohorts){
  const item=node('div','',stratValBody);item.style.cssText='border-bottom:1px solid #847450;padding:8px 0';
  node('strong',c.day+' · '+c.flagged+' flagged / '+c.eligible+' mapped · '+(c.evaluation?.status||'Pending validation'),item);
  node('p','Outcome window ends '+c.horizon_end+' · Earliest evaluation '+c.earliest_evaluation+' · '+c.version,item);
  if(c.evaluation){const e=c.evaluation;node('p',e.evaluated+' evaluated · '+e.excluded+' excluded · '+e.observed_positive+' observed positive · Base rate '+stratPct(e.base_rate)+(e.reason?' · '+e.reason:''),item);
   if(e.evaluated)for(const [label,m] of [['Hypothesis',e.hypothesis],['Prior-positive-action baseline',e.persistence]])node('p',label+': TP '+m.tp+' · FP '+m.fp+' · TN '+m.tn+' · FN '+m.fn+' · Precision '+stratPct(m.precision)+' · Recall '+stratPct(m.recall),item);
  }else node('p','Waiting for outcome window and qualifying coverage. No validated accuracy yet.',item);
 }
 stratRenderRows();
}
async function stratLoad(){
 const seq=++stratSeq;stratStatus.textContent='Reading observed evidence…';try{const r=await fetch('/options/api/news/strategic-signals?'+new URLSearchParams({peak:stratPeak.value,held:stratScope.value}));const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);if(seq===stratSeq)stratRender(d);}catch(e){if(seq===stratSeq)stratStatus.textContent='Strategic intelligence unavailable: '+e.message;}
}
stratPanel.addEventListener('toggle',()=>{if(stratPanel.open)stratLoad();});stratRefresh.onclick=()=>stratLoad();stratPeak.onchange=stratScope.onchange=()=>stratLoad();stratFilter.onchange=stratRenderRows;
stratMaintain.onclick=async()=>{stratMaintain.disabled=true;try{const r=await fetch('/options/api/news/strategic-signals/maintain',{method:'POST'});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'HTTP '+r.status);await stratLoad();stratStatus.textContent+=' · '+(d.captured?'New prospective cohort captured':'No new cohort due or eligible')+' · '+d.evaluated+' cohort(s) evaluated';}catch(e){stratStatus.textContent='Maintenance failed: '+e.message;}finally{stratMaintain.disabled=false;}};
const filterIds=['search','type','peak','status'];
const filters=Object.fromEntries(filterIds.map(k=>[k,document.getElementById('source-filter-'+k)]));
let sourceCards=[];
function sourceType(source){
 const label=String(source.credibility||'').toLowerCase();
 if((source.company_newsrooms||[]).length || /corporate|company|official newsroom/.test(label))return 'company';
 if(/government|regulat/.test(label))return 'government';
 if(/scientific|research|preprint|peer.review/.test(label))return 'research';
 if(/editorial/.test(label))return 'editorial';
 return 'other';
}
const sortControl=document.getElementById('source-sort');
const expand=document.getElementById('source-expand');
expand.onclick=()=>{const expanded=dialog.classList.toggle('source-expanded');expand.setAttribute('aria-pressed',String(expanded));expand.textContent=expanded?'Exit full screen':'⛶ Full screen';};
function sortSourceCards(){
 const alpha=(a,b)=>String(a.name||a.domain).localeCompare(String(b.name||b.domain),undefined,{sensitivity:'base'})||String(a.domain).localeCompare(String(b.domain));
 const metric=(s,k)=>s.periods?.['30']?.[k]??-1;
 const compare=(a,b)=>{
 switch(sortControl.value){
 case 'name-desc':return -alpha(a,b);
 case 'recent':return (b.last_success||0)-(a.last_success||0);
 case 'volume':return metric(b,'retrieved')-metric(a,'retrieved');
 case 'relevance':return metric(b,'high_pct')-metric(a,'high_pct');
 case 'failures':return metric(b,'failures')-metric(a,'failures');
 case 'peak':return String(a.peak).localeCompare(String(b.peak));
 case 'type':return sourceType(a).localeCompare(sourceType(b));
 default:return alpha(a,b);
 }};
 sourceCards.sort((a,b)=>compare(a.source,b.source)||alpha(a.source,b.source));
 for(const {card} of sourceCards)list.append(card);
}
sortControl.addEventListener('change',sortSourceCards);
function applySourceFilters(){
 const query=filters.search.value.trim().toLowerCase();
 let shown=0;
 for(const {source,card} of sourceCards){
 const haystack=[source.name,source.domain,source.website,source.credibility,...(source.feeds||[]),...(source.company_newsrooms||[]).flatMap(c=>[c.symbol,c.company,c.website,c.newsroom])].join(' ').toLowerCase();
 const state=filters.status.value;
 const matches=(!query||query.split(/\s+/).every(term=>haystack.includes(term)))&&(!filters.type.value||sourceType(source)===filters.type.value)&&(!filters.peak.value||source.peak===filters.peak.value)&&(!state||(state==='enabled'&&Boolean(source.enabled))||(state==='disabled'&&!source.enabled)||(state==='failed'&&Boolean(source.enabled)&&source.retrieval_status==='Retrieval failure')||(state==='failure-history'&&Number(source.periods?.['30']?.failures)>0));
 card.hidden=!matches;if(matches)shown++;
 }
 document.getElementById('source-filter-count').textContent='Showing '+shown+' of '+sourceCards.length+' sources'+(shown===0?' — no matching sources':'');
}
for(const k of filterIds)filters[k].addEventListener(k==='search'?'input':'change',applySourceFilters);
document.getElementById('source-filter-clear').onclick=()=>{for(const k of filterIds)filters[k].value='';applySourceFilters();};
async function load(){
status.textContent='Loading sources…';
try{
const response=await fetch('/options/api/news/sources');if(!response.ok)throw Error('HTTP '+response.status);
const data=await response.json();list.replaceChildren();sourceCards=[];status.textContent=data.note;const coverage=data.corporate_coverage||{};status.textContent+=' · Corporate coverage: '+Object.entries(coverage).map(([key,value])=>key.replaceAll('_',' ')+': '+value).join(' · ');
for(const source of data.sources){
const card=node('section','',list);card.style.cssText='border-top:1px solid #888;padding:12px 0;overflow-wrap:anywhere';sourceCards.push({source,card});
node('h3',source.name,card);const link=node('a',source.website,card);link.href=source.website;link.target='_blank';link.rel='noopener noreferrer';
for(const company of source.company_newsrooms||[]){
 const line=node('p',company.symbol+' — '+company.company+' · ',card);
 if(company.newsroom){
  const newsroom=node('a','Official newsroom',line);newsroom.href=company.newsroom;
  newsroom.target='_blank';newsroom.rel='noopener noreferrer';
 }else node('span','Newsroom not confirmed; website search only',line);
 const editor=node('details','',card);
 node('summary','Edit media URL or retest',editor);
 const form=node('form','',editor);
 const label=node('label','Media URL ',form);
 const url=node('input','',label);
 url.type='url';url.required=true;url.maxLength=2000;url.value=company.newsroom||'';
 url.placeholder='https://publisher.com/newsroom';
 url.style.cssText='width:min(100%,36rem);margin:4px 8px 4px 0';
 const retest=node('button','Save and retest',form);
 retest.className='news-search-submit';
 const result=node('p','',form);result.setAttribute('role','status');
 form.onsubmit=async event=>{
  event.preventDefault();
  retest.disabled=true;result.textContent='Retesting '+company.symbol+'…';
  try{
   const response=await fetch('/options/api/news/sources/watchlist/'+encodeURIComponent(company.symbol)+'/newsroom',{
    method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:url.value.trim()})
   });
   const data=await response.json();
   if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'HTTP '+response.status);
   await load();
   status.scrollIntoView({block:'nearest'});
   status.textContent=company.symbol+' retest: '+data.status.replaceAll('_',' ')+' · '+data.articles+' recent articles'+(data.reason?' · '+data.reason:'');
  }catch(e){result.textContent='Retest failed: '+e.message;}
  finally{retest.disabled=false;}
 };
 const health=company.retrieval_health;
 if(health){
  const detail=node('p',health.status.replaceAll('_',' ')+' · '+health.articles+' articles · '+health.consecutive_failures+' consecutive failures'+(health.reason?' · '+health.reason:''),card);
  detail.style.color=health.status==='failed'?'#ef4444':health.status==='extraction_failed'?'#e4bc55':health.status==='successful'?'#22c55e':'inherit';
 }
}
for(const feed of source.feeds)node('p','RSS: '+feed,card);
if(!source.feeds.length)node('p','Search discovery; no configured direct RSS',card);
const label=node('label','Enabled ',card), toggle=node('input','',label);toggle.type='checkbox';toggle.checked=Boolean(source.enabled);
const peak=node('select','',card);for(const value of ['All','AI/I','EFM/I','DS/I']){const option=node('option',value,peak);option.value=value;}peak.value=source.peak;
const credibility=node('input','',card);credibility.value=source.credibility;credibility.maxLength=100;credibility.setAttribute('aria-label','Credibility classification');
const save=node('button','Save',card);save.className='news-search-submit';
if(source.domain==='api.perplexity.ai'){toggle.disabled=peak.disabled=credibility.disabled=save.disabled=true;}
save.onclick=async()=>{save.disabled=true;try{const r=await fetch('/options/api/news/sources/'+encodeURIComponent(source.domain),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:toggle.checked,peak:peak.value,credibility:credibility.value})});if(!r.ok)throw Error('HTTP '+r.status);Object.assign(source,{enabled:toggle.checked,peak:peak.value,credibility:credibility.value});sortSourceCards();applySourceFilters();status.textContent='Saved '+source.name;}catch(e){status.textContent='Save failed: '+e.message;}finally{save.disabled=false;}};
node('p','Last successful retrieval: '+(source.last_success?new Date(source.last_success*1000).toLocaleString():'Not observed'),card);
const retrieval=node('p','Retrieval status: '+(source.retrieval_status||'Not yet attempted'),card);
retrieval.style.color=source.retrieval_status==='Retrieval failure'?'#ef4444':source.retrieval_status==='Retrieved successfully'?'#22c55e':'inherit';
node('p','Last attempted retrieval: '+(source.last_attempt?new Date(source.last_attempt*1000).toLocaleString():'Not observed'),card);
for(const days of ['1','7','30']){const m=source.periods[days];const pct=v=>v===null?'N/A':v+'%';node('p',(days==='1'?'24h':days+'d')+' | Retrieved '+m.retrieved+' | High '+pct(m.high_pct)+' | Duplicate '+pct(m.duplicates_pct)+' | Irrelevant '+pct(m.irrelevant_pct)+' | Requests '+m.attempts+' | Failures '+m.failures+' | Average '+(m.avg_ms===null?'N/A':m.avg_ms+' ms')+' | Cost: '+(m.api_cost===null?'not attributed':'USD '+m.api_cost.toFixed(4)+' estimated'),card);}
}
sortSourceCards();applySourceFilters();
}catch(e){status.textContent='Unable to load sources: '+e.message;}
}
document.getElementById('open-news-sources').onclick=()=>{dialog.showModal();load();};
document.getElementById('menu-news-sources').onclick=()=>{document.getElementById('guide-menu-toggle').click();dialog.showModal();load();};
document.getElementById('source-close').onclick=()=>dialog.close();
document.getElementById('source-refresh').onclick=load;
document.getElementById('source-print').onclick=()=>window.print();
const syncButton=document.getElementById('source-watchlist-sync'), progress=document.getElementById('source-watchlist-progress'), coverage=document.getElementById('source-watchlist-coverage');
async function watchlistTargets(){const response=await fetch('/options/api/news/sources/watchlist');if(!response.ok)throw Error('HTTP '+response.status);return (await response.json()).tickers;}
async function showCoverage(){const targets=await watchlistTargets();coverage.replaceChildren();const confirmed=targets.filter(t=>t.newsroom).length;node('p',confirmed+' of '+targets.length+' unique tickers have identified newsroom URLs.',coverage);for(const target of targets){const line=node('p',target.symbol+' — '+(target.company||'')+' ',coverage);if(target.newsroom){const a=node('a',target.newsroom,line);a.href=target.newsroom;a.target='_blank';a.rel='noopener noreferrer';}else node('span',target.website?'Website only; newsroom unresolved':'Not resolved',line);}}
document.getElementById('source-watchlist-list').onclick=async()=>{coverage.hidden=!coverage.hidden;if(!coverage.hidden){try{await showCoverage()}catch(e){progress.textContent='Coverage unavailable: '+e.message;}}};
syncButton.onclick=async()=>{syncButton.disabled=true;let done=0,failed=0,found=0;try{const targets=await watchlistTargets();const pending=targets.filter(t=>!t.newsroom);for(const target of pending){progress.textContent='Discovering '+target.symbol+' ('+(done+1)+'/'+pending.length+')';try{const r=await fetch('/options/api/news/sources/watchlist/'+encodeURIComponent(target.symbol),{method:'POST'});if(!r.ok)throw Error('HTTP '+r.status);const result=await r.json();if(result.newsroom)found++;}catch(e){failed++;}done++;await new Promise(resolve=>setTimeout(resolve,1100));}await load();if(!coverage.hidden)await showCoverage();progress.textContent='Completed '+done+' lookups; '+found+' new newsroom URLs; '+failed+' failed requests. Review coverage for unresolved companies.';}catch(e){progress.textContent='Sync interrupted: '+e.message;}finally{syncButton.disabled=false;}};

const addButton=document.getElementById('source-add'), form=document.getElementById('source-add-form'), urlInput=document.getElementById('source-new-url');
function showAdd(show){form.hidden=!show;addButton.setAttribute('aria-expanded',String(show));if(show)urlInput.focus();}
addButton.onclick=()=>showAdd(form.hidden);
document.getElementById('source-add-cancel').onclick=()=>showAdd(false);
form.onsubmit=async event=>{
event.preventDefault();const submit=form.querySelector('[type=submit]');submit.disabled=true;
try{const response=await fetch('/options/api/news/sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:urlInput.value.trim(),enabled:true,peak:document.getElementById('source-new-peak').value,credibility:document.getElementById('source-new-credibility').value.trim()})});const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Invalid source (HTTP '+response.status+')');form.reset();showAdd(false);await load();status.textContent='Added '+data.domain+' — enabled for future news scans.';}catch(e){status.textContent='Add failed: '+e.message;}finally{submit.disabled=false;}
};
})();
