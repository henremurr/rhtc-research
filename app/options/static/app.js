const $ = (s) => document.querySelector(s);
const defaultTickerFilter = $('#peak-filter .peak-filter-choices input[checked]').value;
const state = {peaks:[], query:'', sort:$('#sort').value, rows:[], source:'loading', mode:'overview', selectedOnly:false, costOnly:false, accounts:[defaultTickerFilter.slice(8)], stockScoreFilter:'all', callScoreFilter:'all', displayLimit:300, watchlist:[], customAccounts:[], savedFilters:[], activeSavedFilter:null, editingSymbol:null, migrationOpen:false, editingEnabled:false, legacyWatchlist:null};
const DTE_WINDOWS=['0–7 DTE','8–14 DTE','15–22 DTE','22–28 DTE','29–35 DTE','36–42 DTE','37–49 DTE','48–56 DTE','57–63 DTE','64–70 DTE','70+ DTE'];
const WATCHLIST_KEY='rhtc-options-watchlist';
const watchlistLastQuoteCache=new Map();
let watchlistLastQuoteRequest=null;
const peakMeta = {'AI/I':{label:'AI / Infrastructure',cls:'ai'},'EFM/I':{label:'Energy / Infrastructure',cls:'efm'},'DS/I':{label:'Defense / Space',cls:'defense'},'Other':{label:'Outside the Peaks',cls:'other'}};
// Curated focus symbols; this is not a verified position ledger.
const fmt = (n,d=2) => Number(n||0).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
function changeClass(value){const n=Number(value);return !Number.isFinite(n)||n===0?'':n>0?'positive':'negative'}
function changeText(value,unit){const n=Number(value);if(value===null||value===undefined||value===''||!Number.isFinite(n))return '—';const sign=n>0?'+':n<0?'−':'';return unit==='$'?`${sign}$${fmt(Math.abs(n))}`:`${sign}${fmt(Math.abs(n))}%`}
function parseMaxSpend(value){const raw=String(value??'').replace(/[$,\s]/g,'');return raw===''?NaN:Number(raw)}
function formatMaxSpend(value){return '$'+Math.round(value).toLocaleString('en-US')}
function quantityForPrice(price){const spend=parseMaxSpend($('#max-spend').value);const ceiling=spend/100;const last=Number(price);return Number.isFinite(ceiling)&&Number.isFinite(last)&&last>0?Math.trunc(ceiling/last):1}
function incomeForRow(row, quantity = screenerQuantity(row)){const bid=Number(row.bid),ask=Number(row.ask);if(row.error||!Number.isFinite(bid)||!Number.isFinite(ask))return null;return ((bid+ask)/2)*100*quantity}
function incomePerDte(row, income = row.recordedCall
  ? row.recordedCall.premium
  : Number(row.price) > 0 ? incomeForRow(row) : null){
  if(income==null||income===''||!Number.isFinite(row.dte)||row.dte<=0)return null;
  const amount=Number(income);
  return Number.isFinite(amount)?amount/row.dte:null;
}
function contractLabel(r){const expiry=String(r.expiry||'').replaceAll('-','');const strike=Number(r.strike);if(/^\d{8}$/.test(expiry)&&Number.isFinite(strike)){let value=String(strike);if(value.includes('e'))value=strike.toFixed(8).replace(/0+$/,'').replace(/\.$/,'');if(!value.includes('.'))value+='.0';return `${expiry}-${value}`}return r.contract||`${r.symbol} ${r.expiry} $${r.strike} C`}
function safe(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function safeCitationHref(value) {
  try {
    const url = new URL(String(value ?? ''));
    if ((url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password) {
      return safe(url.href);
    }
  } catch {
    // A citation must be an absolute web URL.
  }
  return '#';
}
function cleanAnalysisText(text){return String(text??'').replace(/\[([^\]]+)\]\(https?:\/\/[^)\s]+\)/g,'$1').replace(/https?:\/\/[^\s<>]+/gi,url=>{let raw=url,suffix='';while(/[.,;:!?)]$/.test(raw)){suffix=raw.slice(-1)+suffix;raw=raw.slice(0,-1)}try{return new URL(raw).host+suffix}catch{return 'source'+suffix}}).replace(/\bwww\.[^\s<>]+/gi,url=>{let raw=url,suffix='';while(/[.,;:!?)]$/.test(raw)){suffix=raw.slice(-1)+suffix;raw=raw.slice(0,-1)}try{return new URL('https://'+raw).host+suffix}catch{return 'source'+suffix}}).replace(/[\u00a0\u2007\u202f]/g,' ').replace(/[\u2010-\u2014\u2212]/g,'-').replace(/[\u2018\u2019]/g,"'").replace(/[\u201c\u201d]/g,'"').replace(/\u2026/g,'...').replace(/\u2248/g,'~').replace(/\u2264/g,'<=').replace(/\u2265/g,'>=').replace(/\u00d7/g,'x')}
function analysisInline(text){return safe(cleanAnalysisText(text)).replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/`([^`]+)`/g,'<code>$1</code>')}
function analysisTotalScore(lines){const source=lines.join(' ');const patterns=[/\bIncome\s*:\s*([1-5])\s*\/\s*5\b/i,/\bUpside cushion\s*:\s*([1-5])\s*\/\s*5\b/i,/\bEvent risk\s*:\s*([1-5])\s*\/\s*5\b/i,/\bLiquidity\s*:\s*([1-5])\s*\/\s*5\b/i];const scores=patterns.map(pattern=>{const match=source.match(pattern);return match?Number(match[1]):null});if(scores.some(score=>score===null))return null;return Math.max(1,Math.min(5,Math.round(scores.reduce((sum,score)=>sum+score,0)/scores.length)))}
function analysisScorecardMarkup(line){const clean=line.replace(/^\*\*|\*\*$/g,'').trim();if(!/^Scorecard\b/i.test(clean))return null;const pattern=/\b(Income|Upside cushion|Event risk|Liquidity)\s*:\s*([1-5])\s*\/\s*5\b/gi;const matches=[...clean.matchAll(pattern)];const labels=new Set(matches.map(match=>match[1].toLowerCase()));if(labels.size!==4)return null;let html='',cursor=0;for(const match of matches){html+=analysisInline(clean.slice(cursor,match.index));const label=match[1],score=Number(match[2]);html+=`${analysisInline(label)}: <span class="analysis-score-token analysis-score-${score}" aria-label="${safe(label)} score: ${score} out of 5">${score}/5</span>`;cursor=match.index+match[0].length}html+=analysisInline(clean.slice(cursor));return `<p class="analysis-scorecard">${html}</p>`}
function newsBriefBullet(value){
  const match=String(value).match(/^\[(POSITIVE|NEGATIVE|NEUTRAL)\]\s*/i);
  return {sentiment:match?match[1].toLowerCase():'neutral',text:match?value.slice(match[0].length):value};
}
function newsBriefListItem(value,render,style=''){
  const {sentiment,text}=newsBriefBullet(value);
  return `<li class="brief-${sentiment}" title="${sentiment}"${style?` style="${style}"`:''}>${render(text)}</li>`;
}
function renderAnalysis(text,newsBrief=false){
  const lines=String(text||'').replace(/\r/g,'').split('\n'),html=[];let list=null,orderedCount=0;const totalScore=analysisTotalScore(lines);
  const closeList=()=>{if(list){html.push(`</${list}>`);list=null}};
  for(const raw of lines){const line=raw.trim();if(!line)continue;const heading=line.match(/^#{1,3}\s+(.+)$/);if(heading){closeList();orderedCount=0;const plain=/^in plain english$/i.test(heading[1].trim());const covered=/^covered-call verdict\b/i.test(heading[1].trim());const badge=covered&&totalScore!==null?` <span class="analysis-total-score analysis-score-${totalScore}" title="Equal-weight average of the four scorecard categories, rounded to the nearest whole number" aria-label="Total score: ${totalScore} out of 5">Total score ${totalScore}/5</span>`:'';html.push(`<h3${plain?' class="plain-verdict-heading"':''}>${analysisInline(heading[1])}${badge}</h3>`);continue}const scorecard=analysisScorecardMarkup(line);if(scorecard){closeList();orderedCount=0;html.push(scorecard);continue}const bullet=line.match(/^[-*]\s+(.+)$/);const numbered=line.match(/^\d+[.)]\s+(.+)$/);if(bullet||numbered){const wanted=numbered?'ol':'ul';if(list!==wanted){closeList();list=wanted;html.push(wanted==='ol'&&orderedCount?`<ol start="${orderedCount+1}">`:`<${list}>`)}if(numbered)orderedCount++;html.push(newsBrief?newsBriefListItem((bullet||numbered)[1],analysisInline):`<li>${analysisInline((bullet||numbered)[1])}</li>`);continue}closeList();orderedCount=0;html.push(`<p>${analysisInline(line)}</p>`)}closeList();return html.join('')}
function setTheme(theme,persist=true){const dark=theme==='dark';document.documentElement.dataset.theme=dark?'dark':'light';const button=$('#theme-toggle');button.textContent=dark?'☀':'☾';button.setAttribute('aria-label',dark?'Switch to light mode':'Switch to dark mode');button.title=dark?'Switch to light mode':'Switch to dark mode';if(persist){try{localStorage.setItem('rhtc-options-theme',dark?'dark':'light')}catch(e){}}}
try{setTheme(localStorage.getItem('rhtc-options-theme')||'dark',false)}catch(e){setTheme('dark',false)}
function toast(msg){const el=$('#toast');el.textContent=msg;el.classList.add('show');setTimeout(()=>el.classList.remove('show'),2800)}
function peakChip(peak){const m=peakMeta[peak]||peakMeta.Other;return `<span class="peak-chip ${m.cls}">${safe(peak)}</span>`}
function peakName(peak){return ({'AI/I':'AI / Infrastructure','EFM/I':'Energy / Infrastructure','DS/I':'Defense / Space','Other':'Outside the Peaks'})[peak]||peak}
function compactPeakName(peak){return ({'AI/I':'AI/I','EFM/I':'EFM/I','DS/I':'DS/I','Other':'Other'})[peak]||peak}
function updateWatchlistCounts(){$('#count-overview').textContent=state.watchlist.length}
function updateStorageNote(){const note=$('#symbol-storage-status');note.textContent=state.editingEnabled?'This shared list is saved on the RHTC server and appears in every browser.':'Shared editing is locked until Railway has a persistent Volume mounted at /data (RHTC_DATA_DIR=/data).';$('#import-browser-list').hidden=!(state.migrationOpen&&Array.isArray(state.legacyWatchlist)&&state.legacyWatchlist.length)}
async function initializeWatchlist(){try{const response=await fetch('/options/api/watchlist');if(!response.ok)throw Error('Watchlist unavailable');const data=await response.json();state.watchlist=data.rows;updateCustomAccounts(data.custom_accounts||[]);updateSavedScreenerFilters(data.saved_filters||[]);state.migrationOpen=Boolean(data.migration_open);state.editingEnabled=Boolean(data.editing_enabled);try{const saved=JSON.parse(localStorage.getItem(WATCHLIST_KEY)||'null');if(state.migrationOpen&&Array.isArray(saved))state.legacyWatchlist=saved}catch(e){}updateWatchlistCounts();updateStorageNote()}catch(e){toast('Could not load the shared RHTC symbol list.');state.watchlist=[];updateWatchlistCounts()}if(state.mode!=='news')ensureScreenerLoaded();else if(newsMapGrouping==='ticker')renderNewsTopicMap(topicMapStories)}
function setSymbolError(message=''){$('#symbol-error').textContent=message}
function hasPositiveQuantity(r){const quantity=Number(r.quantity);return r.quantity!==null&&r.quantity!==undefined&&r.quantity!==''&&Number.isFinite(quantity)}
function hasHoldingDetails(r){return hasPositiveQuantity(r)}
function matchesScreenerAccount(item, account) {
  if (!account || account === 'all') return true;
  if (account === 'No account') return !item.account;
  const name = String(item.account || '');
  return name === account || (['Fidelity', 'Schwab', 'Vanguard'].includes(account) && name.startsWith(account));
}
function matchesScreenerAccounts(item, accounts) {
  return !accounts.length || accounts.some(account => matchesScreenerAccount(item, account));
}
function belongsToAccountGroup(symbol, account) {
  if (!account || account === 'all') return true;
  return state.watchlist.some(item => item.symbol === symbol && hasPositiveQuantity(item) && matchesScreenerAccount(item, account));
}
function stockScoreValue(r){if(r.stock_score===null||r.stock_score===undefined||String(r.stock_score).trim()==='')return null;const score=Number(r.stock_score);return Number.isFinite(score)&&score>=0&&score<=5?score:null}
function isMissingStockScore(r){return stockScoreValue(r)===null}
function matchesStockScoreFilter(r){const filter=state.stockScoreFilter;if(filter==='all')return true;if(filter==='missing')return isMissingStockScore(r);const score=stockScoreValue(r);if(score===null)return false;const lower=Number(filter);return Number.isFinite(lower)&&score>=lower&&(lower===5?score<=5:score<lower+1)}
function callScoreValue(r){if(r.call_score===null||r.call_score===undefined||String(r.call_score).trim()==='')return null;const score=Number(r.call_score);return Number.isFinite(score)&&score>=0&&score<=5?score:null}
function isMissingCallScore(r){return callScoreValue(r)===null}
function matchesCallScoreFilter(r){const filter=state.callScoreFilter;if(filter==='all')return true;if(filter==='missing')return isMissingCallScore(r);const score=callScoreValue(r);if(score===null)return false;const minimum=Number(filter);return Number.isFinite(minimum)&&score>=minimum}
function combinedRhtcScore(row) {
  const stock = typeof row.stock_score === 'boolean' ? NaN : Number(row.stock_score);
  const call = typeof row.call_score === 'boolean' ? null : callScoreValue(row);
  if (!Number.isInteger(stock) || stock < 1 || stock > 5 || call === null) return null;
  const assessment = row.forward_intelligence;
  const now = Date.now();
  const fresh = assessment?.adjustment_eligible === true && [assessment.as_of, assessment.reviewed_at].every(timestamp => {
    const age = now - Date.parse(timestamp);
    return Number.isFinite(age) && age >= 0 && age <= 43200000;
  });
  const adjustment = fresh && [-.25, .25].includes(assessment.adjustment) ? assessment.adjustment : 0;
  return Math.round(Math.max(0, Math.min(10, stock + call + adjustment)) * 100) / 100;
}
function fisMarkup(r){const a=r.forward_intelligence;if(!a)return '';const score=a.fis==null?'Incomplete':Number(a.fis).toFixed(1)+'/100';const expired=!Number.isFinite(Date.parse(a.as_of))||Date.now()-Date.parse(a.as_of)>43200000;const status=expired?'Expired':a.status||'Pending review';return '<button type="button" class="secondary" style="font-size:0.78rem;padding:3px 6px;white-space:normal" data-dashboard-action="openFisReview" data-dashboard-symbol="'+safe(r.symbol)+'" aria-label="Review forward intelligence for '+safe(r.symbol)+'">FIS '+safe(score)+' · '+safe(status)+'</button>'}
function openFisReview(symbol){const r=[...(state.watchlist||[]),...(state.rows||[])].find(x=>x.symbol===symbol&&x.forward_intelligence);if(!r)return;const a=r.forward_intelligence;let dialog=document.getElementById('fis-review-dialog');if(!dialog){dialog=document.createElement('dialog');dialog.id='fis-review-dialog';dialog.style.cssText='width:min(92vw,620px);max-height:85vh;overflow:auto;background:var(--panel,#202020);color:inherit;border:1px solid #777;border-radius:12px;padding:20px';document.body.appendChild(dialog)}dialog.innerHTML='<h2>'+safe(symbol)+' · Forward Intelligence</h2><p><b>FIS:</b> '+safe(a.fis==null?'Incomplete':String(a.fis))+' · '+safe(a.status||'Pending')+'</p><p><b>Event:</b> '+safe(a.event||'')+'</p><p><b>Direction:</b> '+safe(a.direction||'')+'</p><p>'+safe(a.rationale||'')+'</p><p><b>Evidence source:</b> <span style="overflow-wrap:anywhere">'+safe(a.source_url||'')+'</span></p><p><b>Snapshot:</b> '+safe(a.as_of||'')+'</p><p><b>Factors (0–1)</b></p>'+Object.entries(a.factors||{}).map(([k,v])=>'<p>'+safe(k.replace(/_/g,' '))+': '+safe(v==null?'Unknown':String(v))+'</p>').join('')+'<p>Approval attests that you independently checked the cited evidence, materiality and absence of double counting. The adjustment expires after 12 hours from the snapshot.</p><label for="fis-review-note">Review rationale</label><textarea id="fis-review-note" rows="3" maxlength="1000" style="width:100%">'+safe(a.review_note||'')+'</textarea><p id="fis-review-status" role="status"></p><div style="display:flex;gap:8px;flex-wrap:wrap"><button id="fis-approve">Approve</button><button id="fis-reject" class="secondary">Reject</button><button id="fis-close" class="secondary">Close</button></div>';dialog.querySelector('#fis-close').onclick=()=>dialog.close();dialog.querySelector('#fis-approve').disabled=!a.report_id||a.fis==null||a.fis<75||Date.now()-Date.parse(a.as_of)>43200000;dialog.querySelector('#fis-approve').onclick=()=>submitFisReview(symbol,a.report_id,true,dialog);dialog.querySelector('#fis-reject').onclick=()=>submitFisReview(symbol,a.report_id,false,dialog);if(!dialog.open)dialog.showModal()}
async function submitFisReview(symbol,reportId,approved,dialog){const note=dialog.querySelector('#fis-review-note').value.trim(),status=dialog.querySelector('#fis-review-status');if(approved&&!note){status.textContent='A review rationale is required.';return}const buttons=[...dialog.querySelectorAll('button')];buttons.forEach(b=>b.disabled=true);try{const response=await fetch('/options/api/forward-intelligence/'+encodeURIComponent(symbol)+'/review',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({report_id:reportId,approved,note})});const data=await response.json();if(!response.ok)throw Error(data.detail||'Review failed');for(const row of [...(state.rows||[]),...(state.watchlist||[])])if(row.symbol===symbol)row.forward_intelligence=data;dialog.close();renderSymbolList();renderRows()}catch(e){status.textContent=e.message;buttons.forEach(b=>b.disabled=false)}}
function holdingDetails(r){const qty=r.quantity==null||r.quantity===''?'':`${fmt(r.quantity,Number.isInteger(Number(r.quantity))?0:2)} shares`;const price=r.share_price==null||r.share_price===''?'':`$${fmt(r.share_price)}/share`;return [qty,price].filter(Boolean).join(' · ')||'No share details'}
function optionalNumber(input){return input.value.trim()===''?null:Number(input.value)}
function optionalInteger(input){if(input.value.trim()==='')return null;const n=Number(input.value);return Number.isInteger(n)&&n>=0?n:NaN}
function daysToExpiry(value){const match=String(value||'').trim().match(/^(\d{2})(\d{2})(\d{2})$/);if(!match)return null;const year=2000+Number(match[1]),month=Number(match[2]),day=Number(match[3]),expiry=Date.UTC(year,month-1,day),date=new Date(expiry);if(date.getUTCFullYear()!==year||date.getUTCMonth()!==month-1||date.getUTCDate()!==day)return null;const now=new Date(),today=Date.UTC(now.getFullYear(),now.getMonth(),now.getDate());return Math.round((expiry-today)/86400000)}
function symbolYield(r){const premium=Number(r.lt_premium),shares=Number(r.quantity),price=Number(r.share_price),basis=shares*price;if(r.lt_premium==null||r.lt_premium===''||r.quantity==null||r.quantity===''||r.share_price==null||r.share_price===''||!Number.isFinite(premium)||!Number.isFinite(basis)||basis<=0)return null;return premium/basis*100}
function longTermDetails(r){const parts=[];if(r.lt_qty!=null&&r.lt_qty!=='')parts.push(`${r.lt_qty} ct`);if(r.lt_premium!=null&&r.lt_premium!=='')parts.push('premium $' + fmt(r.lt_premium));const yieldPct=symbolYield(r);if(yieldPct!==null)parts.push(`yield ${yieldPct.toFixed(2)}%`);return parts.join(' · ')}
function symbolAccountKey(symbol,account){return `${symbol}\u0000${account||''}`}
function symbolPositionCost(r){const price=Number(r.share_price),quantity=Number(r.quantity);return r.share_price!==null&&r.share_price!==undefined&&r.share_price!==''&&r.quantity!==null&&r.quantity!==undefined&&r.quantity!==''&&Number.isFinite(price)&&Number.isFinite(quantity)?price*quantity:null}
function hasCallDetails(call){return Boolean(call.lt_call||call.lt_expy||call.lt_qty!=null||call.lt_premium!=null)}
function holdingCalls(row){return [row,...(row.additional_calls||[])].filter(hasCallDetails)}
function symbolCallPremium(row){
  return holdingCalls(row).reduce((sum,call)=>sum+Number(call.lt_premium||0),0);
}
function readCallInputs(container,prefix){
  return {
    lt_call:container.querySelector(prefix+'call').value.trim(),
    lt_expy:container.querySelector(prefix+'expy').value.trim(),
    lt_qty:optionalInteger(container.querySelector(prefix+'qty')),
    lt_premium:optionalNumber(container.querySelector(prefix+'premium'))
  };
}
function editWatchlistCall(call,index){
  return `<fieldset class="symbol-extra-call"><legend>Call ${index+1}</legend>
    <label>Strike<input class="extra-call" value="${safe(call.lt_call)}"></label>
    <label>Expiration<input class="extra-expy" placeholder="YYMMDD" maxlength="6" value="${safe(call.lt_expy)}"></label>
    <label>Contracts<input class="extra-qty" type="number" min="0" step="1" value="${safe(call.lt_qty)}"></label>
    <label>Premium $<input class="extra-premium" type="number" min="0" step="any" value="${safe(call.lt_premium)}"></label>
    <button type="button" data-action="remove-call">Remove</button>
  </fieldset>`;
}
function renumberWatchlistCalls(row){
  row.querySelectorAll('.symbol-extra-call legend').forEach((legend,index)=>{legend.textContent=`Call ${index+1}`});
}
function watchlistCallText(call,holding){
  const dte=daysToExpiry(call.lt_expy);
  const details=[call.lt_call&&call.lt_call+' strike',call.lt_expy&&`expires ${call.lt_expy}${dte===null?'':' · dte '+dte}`,longTermDetails({...call,quantity:holding.quantity,share_price:holding.share_price})];
  return details.filter(Boolean).join(' · ');
}
function watchlistCallDetails(call,holding){
  return `<small class="symbol-lt-details">${safe(watchlistCallText(call,holding))}</small>`;
}
function comparePgRows(a,b){const pgA=String(a.pg||'').trim(),pgB=String(b.pg||'').trim();if(!pgA&&!pgB)return a.symbol.localeCompare(b.symbol,undefined,{sensitivity:'base',numeric:true});if(!pgA)return 1;if(!pgB)return -1;return pgA.localeCompare(pgB,undefined,{sensitivity:'base',numeric:true})||a.symbol.localeCompare(b.symbol,undefined,{sensitivity:'base',numeric:true})}
function compareSortValue(a,b){const av=String(a||'').trim(),bv=String(b||'').trim();if(!av&&!bv)return 0;if(!av)return 1;if(!bv)return -1;return av.localeCompare(bv,undefined,{sensitivity:'base',numeric:true})}
function compareSymbolRows(a,b){return a.symbol.localeCompare(b.symbol,undefined,{sensitivity:'base',numeric:true})}
function watchlistEditSharePrice(row){
  if(row.share_price!=null && String(row.share_price).trim()!=='') return row.share_price;
  const last=watchlistLastQuoteCache.get(row.symbol)?.price;
  return Number.isFinite(last) && last>0 ? last : '';
}
function compareWatchlistPrices(a,b,order){
  const av=watchlistLastQuoteCache.get(a.symbol)?.price,bv=watchlistLastQuoteCache.get(b.symbol)?.price;
  const aHas=Number.isFinite(av)&&av>0,bHas=Number.isFinite(bv)&&bv>0;
  const primary=aHas&&bHas?(order==='price-desc'?bv-av:av-bv):aHas?-1:bHas?1:0;
  return primary||compareSymbolRows(a,b);
}
function compareManagerRows(a,b,order){if(order==='price-asc'||order==='price-desc')return compareWatchlistPrices(a,b,order);if(order==='symbol-desc')return compareSymbolRows(b,a);let primary;if(order==='buffett'){const av=Number(a.buffett_score),bv=Number(b.buffett_score),aHas=a.buffett_score!==null&&a.buffett_score!==undefined&&a.buffett_score!==''&&Number.isFinite(av),bHas=b.buffett_score!==null&&b.buffett_score!==undefined&&b.buffett_score!==''&&Number.isFinite(bv);primary=aHas&&bHas?bv-av:aHas?-1:bHas?1:0}else if(order==='ceo-risk'){const av=Number(a.ceo_risk_score),bv=Number(b.ceo_risk_score),aHas=Number.isFinite(av)&&a.ceo_risk_score!==null,bHas=Number.isFinite(bv)&&b.ceo_risk_score!==null;primary=aHas&&bHas?bv-av:aHas?-1:bHas?1:0}else if(order==='rhtc-score'){const av=combinedRhtcScore(a),bv=combinedRhtcScore(b),aHas=av!==null,bHas=bv!==null;primary=aHas&&bHas?bv-av:aHas?-1:bHas?1:0}else primary=order==='pg'?compareSortValue(a.pg,b.pg):order==='tier'?compareSortValue(peakName(a.peak),peakName(b.peak)):order==='expy'?compareSortValue(a.lt_expy,b.lt_expy):order==='account'?compareSortValue(a.account,b.account):compareSymbolRows(a,b);return primary||compareSymbolRows(a,b)}
function canAddCoveredCall(r){const shares=Number(r.quantity),calls=holdingCalls(r).reduce((sum,call)=>sum+Number(call.lt_qty||0),0);return Number.isFinite(shares)&&shares>0&&Number.isFinite(calls)&&calls<Math.floor(shares/100)}
function watchlistCostRatio(amount,cost){
  return cost>0?`${fmt(amount/cost*100)}%`:'—';
}
function updateWatchlistLastPriceDisplay(){
  let currentValue=0,positionCost=0,callPremium=0,hasCurrentValue=false;
  document.querySelectorAll('#symbol-list .symbol-entry:not(.editing)').forEach(entry=>{
    positionCost+=Number(entry.dataset.positionCost)||0;
    callPremium+=Number(entry.dataset.callPremium)||0;
    const cell=entry.querySelector('.symbol-last-price');
    if(!cell)return;
    const quote=watchlistLastQuoteCache.get(entry.dataset.symbol);
    if(!quote||!Number.isFinite(quote.price)){
      cell.textContent='· last —';
      cell.classList.remove('last-up','last-down','last-flat');
      return;
    }
    const quantity=Number(entry.dataset.quantity);
    if(entry.dataset.quantity!==''&&Number.isFinite(quantity)){
      currentValue+=quantity*quote.price;
      hasCurrentValue||=quantity!==0;
    }
    cell.textContent='· last $'+fmt(quote.price);
    cell.classList.remove('last-up','last-down','last-flat');
    const cost=Number(entry.dataset.sharePrice);
    if(entry.dataset.sharePrice===''||!Number.isFinite(cost)){
      cell.classList.add('last-flat');
      return;
    }
    const lastCents=Math.round(quote.price*100),costCents=Math.round(cost*100);
    cell.classList.add(lastCents<costCents?'last-down':lastCents>costCents?'last-up':'last-flat');
  });
  $('#symbol-total-amount').textContent='$'+fmt(positionCost);
  $('#symbol-call-premium-total').textContent='$'+fmt(callPremium);
  $('#symbol-current-value').textContent='$'+fmt(currentValue);
  $('#symbol-premium-cost-ratio').textContent=watchlistCostRatio(callPremium,positionCost);
  $('#symbol-value-cost-ratio').textContent=hasCurrentValue?watchlistCostRatio(currentValue,positionCost):'—';
}
function cancelWatchlistLastPrices(){
  watchlistLastQuoteRequest?.controller.abort();
  watchlistLastQuoteRequest=null;
}
function reorderWatchlistPriceRows(){
  const order=$('#symbol-order-by').value;
  if(order!=='price-asc'&&order!=='price-desc')return;
  const list=$('#symbol-list');
  // Do not move or recreate active edit controls while quotes arrive.
  if(list.querySelector('.symbol-entry.editing'))return;
  const rows=Array.from(list.querySelectorAll('.symbol-entry'));
  const sorted=rows.slice().sort((a,b)=>compareWatchlistPrices(a.dataset,b.dataset,order));
  if(sorted.some((row,index)=>row!==rows[index]))list.append(...sorted);
}
async function refreshWatchlistLastPrices(rows){
  if(!$('#symbols-modal').classList.contains('open'))return;
  const symbols=[...new Set(rows.map(row=>row.symbol))].sort();
  const key=symbols.join(',');
  if(watchlistLastQuoteRequest?.key===key)return;
  cancelWatchlistLastPrices();
  const now=Date.now();
  const needed=symbols.filter(symbol=>{
    const cached=watchlistLastQuoteCache.get(symbol);
    return !cached||now-cached.at>30000;
  });
  if(!needed.length)return;
  const controller=new AbortController();
  const request={key,controller};
  watchlistLastQuoteRequest=request;
  try{
    for(let i=0;i<needed.length;i+=50){
      const batch=needed.slice(i,i+50);
      try{
        const response=await fetch('/options/api/watchlist/last-prices?'+new URLSearchParams({symbols:batch.join(',')}),
          {signal:controller.signal});
        if(!response.ok)throw Error('Quotes unavailable');
        const {prices}=await response.json();
        if(watchlistLastQuoteRequest!==request)return;
        for(const symbol of batch){
          const price=Number(prices[symbol]);
          watchlistLastQuoteCache.set(symbol,{price:Number.isFinite(price)&&price>0?price:null,at:Date.now()});
        }
      }catch{
        if(watchlistLastQuoteRequest!==request)return;
      }
      updateWatchlistLastPriceDisplay();
      reorderWatchlistPriceRows();
    }
  }finally{
    if(watchlistLastQuoteRequest===request)watchlistLastQuoteRequest=null;
  }
}
function strategicEquityMarkup(row){
  const equity=row.strategic_equity;
  if(!equity?.qualifies)return '';
  const title=[equity.classification,equity.exposure,equity.status,equity.details,'As of '+equity.as_of].join(' · ');
  return '<small class="symbol-strategic-equity" title="'+safe(title)+'" aria-label="'+safe(title)+'">US equity · '+safe('Y')+'</small>';
}
function getFilteredSymbolRows(){const query=$('#symbol-filter').value.trim().toUpperCase();const selectedFilter=$('#symbol-peak-filter').value;const sortBy=$('#symbol-order-by').value||'pg';const holdingsOnly=selectedFilter==='Holdings';const callsWritten=selectedFilter==='Show calls written';const addCalls=selectedFilter==='Add calls';const accountTracker=selectedFilter==='Account Tracker';const accountFilter=selectedFilter.startsWith('account:')?selectedFilter.slice(8):null;return state.watchlist.filter(r=>(!query||r.symbol.includes(query))&&(selectedFilter==='All'||(selectedFilter==='strategic-equity'?r.strategic_equity?.qualifies===true:holdingsOnly?hasHoldingDetails(r):callsWritten?holdingCalls(r).length>0:addCalls?((r.account||'')!=='Schwab PRCA'&&canAddCoveredCall(r)):accountTracker?Boolean(String(r.pg||'').trim()):accountFilter!==null?((state.customAccounts.includes(accountFilter)||hasPositiveQuantity(r))&&(accountFilter==='No account'?!r.account:r.account===accountFilter)):r.peak===selectedFilter))).slice().sort((a,b)=>compareManagerRows(a,b,sortBy))}
let residualAuditRequest=0;
async function renderResidualAssignments(){
  const request=++residualAuditRequest;
  cancelWatchlistLastPrices();
  $('#watchlist-screen-controls').hidden=true;
  const list=$('#symbol-list');
  $('#symbol-count').textContent='Checking account assignments…';
  list.textContent='Loading recorded assignments…';
  try{
    const response=await fetch('/options/api/watchlist/residual-assignments',{credentials:'same-origin',cache:'no-store'});
    if(!response.ok)throw Error(await readApiError(response,'Could not examine account assignments.'));
    const data=await response.json();
    if(request!==residualAuditRequest||$('#symbol-peak-filter').value!=='residual-assignments')return;
    const query=$('#symbol-filter').value.trim().toUpperCase();
    const rows=data.rows.filter(r=>!query||r.symbol.includes(query));
    $('#symbol-count').textContent=rows.length+' residual account assignments'+(rows.length!==data.count?' of '+data.count:'');
    list.innerHTML='<div class="symbol-empty">Blank and zero-share assignments can be removed. Tickers remain in the master watchlist. Saved options and invalid quantities require manual review. <button type="button" class="secondary" data-action="refresh-residual">Refresh audit</button></div>'+
      (rows.map(r=>'<div class="symbol-empty" style="font-size:14px;text-align:left" data-residual-symbol="'+safe(r.symbol)+'" data-residual-account="'+safe(r.account)+'"><strong>'+safe(r.symbol)+'</strong> · '+safe(r.account)+' · '+safe(r.reason)+(r.quantity!=null?' ('+safe(r.quantity)+')':'')+' '+(r.blocked?'<small>'+safe(r.blocked)+'</small>':'<button type="button" class="danger" data-action="remove-residual"'+(!state.editingEnabled?' disabled':'')+'>Remove assignment</button>')+'</div>').join('')||'<div class="symbol-empty">No residual assignments found.</div>');
  }catch(error){
    if(request!==residualAuditRequest||$('#symbol-peak-filter').value!=='residual-assignments')return;
    $('#symbol-count').textContent='Audit unavailable';
    list.textContent=error.message;
  }
}
async function removeResidualAssignment(button){
  const entry=button.closest('[data-residual-symbol]');
  if(!entry)return;
  const {residualSymbol:symbol,residualAccount:account}=entry.dataset;
  if(!window.confirm('Remove the residual '+symbol+' assignment from '+account+'? The ticker, other accounts and transaction history are preserved.'))return;
  button.disabled=true;
  try{
    const response=await fetch('/options/api/watchlist/'+encodeURIComponent(symbol)+'/residual-assignment?'+new URLSearchParams({account}),{method:'DELETE',credentials:'same-origin'});
    if(!response.ok)throw Error(await readApiError(response,'Could not remove assignment.'));
    const data=await response.json();
    state.watchlist=data.rows;
    updateWatchlistCounts();
    recentScreens.clear();
    document.dispatchEvent(new Event('rhtc:watchlist-changed'));
    toast('Removed '+symbol+' assignment from '+account+'.');
  }catch(error){toast(error.message)}
  finally{renderSymbolList()}
}
function renderSymbolList(){const residual=$('#symbol-peak-filter').value==='residual-assignments';document.querySelector('.symbol-manager-summary').hidden=residual;document.querySelector('.symbol-order-control').hidden=residual;if(residual){void renderResidualAssignments();return}const query=$('#symbol-filter').value.trim().toUpperCase();const selectedFilter=$('#symbol-peak-filter').value;const sortBy=$('#symbol-order-by').value||'pg';const holdingsOnly=selectedFilter==='Holdings';const callsWritten=selectedFilter==='Show calls written';const addCalls=selectedFilter==='Add calls';const accountTracker=selectedFilter==='Account Tracker';const accountFilter=selectedFilter.startsWith('account:')?selectedFilter.slice(8):null;const symbols=getFilteredSymbolRows();
  $('#watchlist-screen-controls').hidden=symbols.length===0;
  const countLabel=selectedFilter==='strategic-equity'?'strategic equity tickers':holdingsOnly?'holdings with details':callsWritten?'calls written':addCalls?'add call candidates':accountTracker?'PG values':accountFilter!==null?accountFilter:selectedFilter==='All'?'symbols':`${peakName(selectedFilter)} symbols`;const sortLabel=sortBy==='buffett'?'Buffett score':sortBy==='ceo-risk'?'CEO Risk':sortBy==='rhtc-score'?'RHTC Score':sortBy==='pg'?'PG':sortBy==='tier'?'tier':sortBy==='expy'?'expiry':sortBy==='account'?'account':sortBy==='price-asc'?'Price Low-High':sortBy==='price-desc'?'Price High-Low':sortBy==='symbol-desc'?'Ticker Z-A':'Ticker A-Z';$('#symbol-count').textContent=`${symbols.length} ${countLabel} · sorted by ${sortLabel}`;
$('#symbol-list').innerHTML=symbols.map(r=>{const accountKey=r.account||'';const editing=state.editingSymbol===symbolAccountKey(r.symbol,accountKey);if(editing)return `<div class="symbol-entry editing" data-symbol="${safe(r.symbol)}" data-account="${safe(accountKey)}"><input class="symbol-edit-ticker" aria-label="Ticker" maxlength="10" value="${safe(r.symbol)}"><select class="symbol-edit-peak" aria-label="Peak">${peakOptions(r.peak)}</select><input class="symbol-edit-price" aria-label="Share price" type="number" min="0" step="any" placeholder="Share price" value="${safe(watchlistEditSharePrice(r))}"><input class="symbol-edit-quantity" aria-label="Quantity" type="number" min="0" step="any" placeholder="Quantity" value="${safe(String(r.quantity??'').trim()===''?100:r.quantity)}"><select class="symbol-edit-account" aria-label="Account">${accountOptions(r.account)}</select><input class="symbol-edit-pg" aria-label="PG" placeholder="PG" type="text" maxlength="3" value="${safe(r.pg??'')}"><button type="button" data-action="save">Save</button><button type="button" class="secondary" data-action="cancel">Cancel</button><div class="symbol-edit-calls">${holdingCalls(r).map(editWatchlistCall).join('')}</div><button type="button" data-action="add-call">Add call</button></div>`;return `<div class="symbol-entry" data-position-cost="${symbolPositionCost(r)??''}" data-call-premium="${symbolCallPremium(r)??''}" data-quantity="${safe(r.quantity??'')}" data-share-price="${safe(r.share_price??'')}" data-symbol="${safe(r.symbol)}" data-account="${safe(r.account||'')}"><div class="symbol-actions symbol-delete-action"><button type="button" class="danger icon-button" data-action="delete" aria-label="Delete ${safe(r.symbol)}" title="Delete ${safe(r.symbol)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 7h12m-10 0 1 14h6l1-14M9 7V4h6v3m-7 0h8"/></svg></button></div><small class="symbol-pg-details">${safe(r.pg||'—')}</small><button type="button" class="symbol-buffett-score" data-action="buffett-report" aria-label="Open Buffett report for ${safe(r.symbol)}" title="${Number.isFinite(Number(r.buffett_score))&&r.buffett_score!==null&&r.buffett_score!==''?'Open Buffett report · '+Number(r.buffett_score).toFixed(1)+'/100':'Open or create Buffett report'}">${Number.isFinite(Number(r.buffett_score))&&r.buffett_score!==null&&r.buffett_score!==''?Number(r.buffett_score).toFixed(1):'View'}</button><button type="button" class="symbol-ceo-risk-score" data-action="ceo-risk-report" aria-label="Open or create CEO Risk report for ${safe(r.symbol)}" title="${(r.ceo_risk_score!==null&&r.ceo_risk_score!==undefined&&r.ceo_risk_score!==''&&Number.isFinite(Number(r.ceo_risk_score)))?'CEO Risk '+Number(r.ceo_risk_score).toFixed(1)+'/100 · '+safe(r.ceo_risk_rating||''):'Open or create CEO Risk report'}">${r.ceo_risk_score!==null&&r.ceo_risk_score!==undefined&&r.ceo_risk_score!==''&&Number.isFinite(Number(r.ceo_risk_score))?Number(r.ceo_risk_score).toFixed(0):'—'}</button><small class="symbol-rhtc-score" title="RHTC composite score including eligible forward adjustment">${combinedRhtcScore(r)===null?'—':combinedRhtcScore(r).toFixed(2)}${fisMarkup(r)}</small><div class="symbol-description">${'<button type="button" class="buffett-report-ticker" data-action="stock-details" aria-label="Open stock and call details for '+safe(r.symbol)+'" title="Open stock and call details">'+safe(r.symbol)+'</button>'}<div class="symbol-peak-details"><small>${safe(compactPeakName(r.peak))}</small>${strategicEquityMarkup(r)}</div><small class="symbol-account">${safe(r.account||'No account')} · ${safe(accountStatus(r.account))}</small><small class="symbol-holding-details">${safe(holdingDetails(r))}</small><small class="symbol-last-price">· last —</small><div class="symbol-option-details">${holdingCalls(r).map(call=>watchlistCallDetails(call,r)).join('')||'<small>—</small>'}</div></div><div class="symbol-actions"><button type="button" class="icon-button" data-action="edit" aria-label="Edit ${safe(r.symbol)}" title="Edit ${safe(r.symbol)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25Zm17.71-10.04a1 1 0 0 0 0-1.41l-2.51-2.51a1 1 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 2-1.66Z"/></svg></button></div></div>`}).join('')||'<div class="symbol-empty">No symbols match that search.</div>';updateWatchlistLastPriceDisplay();void refreshWatchlistLastPrices(symbols)}
function holdingsReportSnapshot(){
  const filter=$('#symbol-peak-filter').value;
  const account=filter.startsWith('account:')?filter.slice(8):null;
  const headings=['Ticker','Account','Peak','Shares','Cost/share','Last','Position cost','Current value','Covered calls'];
  const dollars=value=>value==null?'—':'$'+fmt(value);
  let cost=0,value=0,premium=0,missingQuotes=0,missingCosts=0;
  const holdings=state.watchlist.filter(row=>hasPositiveQuantity(row)&&(account===null||(row.account||'')===account)).sort(compareSymbolRows);
  const rows=holdings.map(row=>{
    const positionCost=symbolPositionCost(row);
    const last=watchlistLastQuoteCache.get(row.symbol)?.price??null;
    const currentValue=last===null?null:last*Number(row.quantity);
    if(last===null)missingQuotes++;
    if(positionCost===null)missingCosts++;
    cost+=positionCost??0;
    value+=currentValue??0;
    premium+=symbolCallPremium(row);
    const calls=holdingCalls(row).map(call=>watchlistCallText(call,row));
    return [row.symbol,(row.account||'No account')+'\n'+accountStatus(row.account),row.peak,fmt(row.quantity,Number.isInteger(Number(row.quantity))?0:6),
      dollars(row.share_price),dollars(last),dollars(positionCost),dollars(currentValue),calls.join('\n')||'—'];
  });
  const timestamp=new Intl.DateTimeFormat('en-US',{
    dateStyle:'medium',timeStyle:'medium',timeZone:'America/Los_Angeles'
  }).format(new Date());
  const premiumCost=watchlistCostRatio(premium,cost);
  const valueCost=missingQuotes<rows.length?watchlistCostRatio(value,cost):'—';
  const summary=`${rows.length} holdings · Call premium ${dollars(premium)} · Premium/cost ${premiumCost} · Position cost ${dollars(cost)} · Current value ${dollars(value)} · Value/cost ${valueCost}`;
  const note=[missingQuotes?`${missingQuotes} without a last quote`:'',missingCosts?`${missingCosts} without a recorded cost`:''].filter(Boolean).join('; ');
  return {account:account===null?'All accounts':account||'No account',timestamp:timestamp+' PT',headings,rows,summary,note};
}
function peakOptions(selected){return [['','Select Peak'],['AI/I','AI / Infrastructure'],['EFM/I','Energy / Infrastructure'],['DS/I','Defense / Space'],['Other','Outside the Peaks']].map(([value,label])=>`<option value="${value}"${(selected??'')===value?' selected':''}>${label}</option>`).join('')}
function accountStatus(account){return account==='Fidelity Brokerage'?'Taxable · Margin':['Fidelity IRA','Schwab PRCA','Vanguard 401k','Vanguard IRA-M'].includes(account)?'Non-taxable · Cash':'Tax/funding unknown'}
function accountOptions(selected){return [['','No account'],['Fidelity Brokerage','Fidelity Brokerage'],['Fidelity IRA','Fidelity IRA'],['Schwab PRCA','Schwab PRCA'],['Vanguard 401k','Vanguard 401k'],['Vanguard IRA-M','Vanguard IRA-M'],...state.customAccounts.map(name=>[name,name])].map(([value,label])=>`<option value="${safe(value)}"${(selected||'')===value?' selected':''}>${safe(label)}</option>`).join('')}
function openFullscreenModal(backdrop,modal,toggle=null){modal.classList.add('is-fullscreen');backdrop.classList.add('is-fullscreen','open');if(toggle){toggle.setAttribute('aria-label','Exit full screen');toggle.title='Exit full screen';toggle.setAttribute('aria-pressed','true')}}
function resetFullscreenModal(backdrop,modal,toggle=null){modal.classList.remove('is-fullscreen');backdrop.classList.remove('is-fullscreen','open');if(toggle){toggle.setAttribute('aria-label','Enter full screen');toggle.title='Enter full screen';toggle.setAttribute('aria-pressed','false')}}
function openSymbols(prefillTicker=''){state.editingSymbol=null;setSymbolError();$('#symbol-filter').value='';$('#symbol-order-by').value='expy';if(prefillTicker){clearNewSymbolForm();$('#new-symbol').value=prefillTicker}const backdrop=$('#symbols-modal');openFullscreenModal(backdrop,backdrop.querySelector('.modal'));renderSymbolList();if(prefillTicker)requestAnimationFrame(()=>$('#new-symbol').focus())}
const screenerQuantityOverrides = new Map();
const screenerLevelModels = new Map();
let displayedScreenerRows = [];

function screenerCallKey(row) {
  return JSON.stringify([row.symbol, row.expiry, row.strike, row.contract, row.historyAt, row.savedPin?.account, row.recordedCall?.account, row.recordedCall?.index]);
}

function boundedScreenerQuantity(value, ceiling) {
  if (value === '' || !Number.isFinite(Number(value))) return ceiling;
  return Math.min(ceiling, Math.max(0, Math.trunc(Number(value))));
}

function screenerQuantityLimit(row) {
  if (!row.savedPin) return Math.max(0, quantityForPrice(row.price));
  const holding = state.watchlist.find(item => item.symbol === row.symbol &&
    item.account === row.savedPin.account && Number(item.quantity) > 0);
  if(holding&&row.savedPin.assume_hundred&&canAssumeHundredShares(holding))return 1;
  return holding ? coveredCallAvailability(holding).available : 0;
}

function isLevelModel(row) {
  return Boolean(row.savedPin && !row.recordedCall && state.customAccounts?.includes(row.savedPin.account)
    && screenerLevelModels.has(screenerCallKey(row)));
}

function screenerEditableQuantityLimit(row) {
  const covered = screenerQuantityLimit(row);
  return isLevelModel(row) ? Math.max(covered, screenerLevelModels.get(screenerCallKey(row))) : covered;
}

function screenerQuantity(row) {
  return boundedScreenerQuantity(screenerQuantityOverrides.get(screenerCallKey(row)), screenerEditableQuantityLimit(row));
}

function levelDisplayedCalls() {
  if (state.mode === 'history') return;
  const pricedRows = displayedScreenerRows.filter(row => row.symbol !== 'CASH' && Number.isFinite(Number(row.price)) && Number(row.price) > 0);
  const invest = parseMaxSpend($('#max-spend').value);
  if (!Number.isFinite(invest) || invest < 0) {
    toast('Enter a valid nonnegative Invest amount.');
    return;
  }
  const calls = pricedRows.filter(row => row.savedPin && !row.recordedCall && !row.error);
  if (!calls.length) {
    toast('No quoted pinned calls to level.');
    return;
  }
  let capped = 0;
  for (const row of calls) {
    const key = screenerCallKey(row);
    const target = Math.trunc(invest / (Number(row.price) * 100));
    if (state.customAccounts?.includes(row.savedPin.account)) {
      screenerLevelModels.set(key, target);
      screenerQuantityOverrides.set(key, target);
    } else {
      screenerLevelModels.delete(key);
      const quantity = boundedScreenerQuantity(target, screenerQuantityLimit(row));
      if (quantity < target) capped++;
      screenerQuantityOverrides.set(key, quantity);
    }
  }
  renderRows();
  toast('Leveled '+calls.length+' pinned calls using Invest $'+fmt(invest)+(capped?' · '+capped+' limited by covered shares':''));
}

const visibleScreenerCalls = [];

function screenerDollars(cents) {
  return '$' + fmt(cents / 100);
}

const incomeMonthLabel = new Intl.DateTimeFormat('en-US', {
  month: 'short', year: 'numeric', timeZone: 'UTC'
});

const incomeTimelineMonths = $('#income-timeline-months');
let incomeTimelineEntries = [];
let incomeMonthsPerLine = 0;

function renderIncomeTimeline(columns) {
  incomeMonthsPerLine = columns;
  const lines = [];
  for (let start = 0; start < incomeTimelineEntries.length; start += incomeMonthsPerLine) {
    const entries = incomeTimelineEntries.slice(start, start + incomeMonthsPerLine);
    const dates = entries.map(([month]) => {
      const label = callExpirationLabel(month);
      return month === '9999-99' ? `<th scope="col">${label}</th>`
        : `<th scope="col"><time datetime="${month}">${label}</time></th>`;
    }).join('');
    const amountRow = (label, amount) => `<tr><th scope="row">${safe(label)}</th>${
      entries.map(([, totals]) => {
        const cents = amount(totals);
        if (cents == null) return '<td>—</td>';
        const negative = cents < 0;
        return `<td${negative ? ' class="timeline-negative"' : ''}>${negative ? '−' : ''}${screenerDollars(Math.abs(cents))}</td>`;
      }).join('')
    }</tr>`;
    lines.push(`<table aria-label="Income by expiration month">
      <thead><tr><td></td>${dates}</tr></thead>
      <tbody>${amountRow('Premiums', totals => totals.premium)}${amountRow('If assigned (net)', totals => totals.assignment)}</tbody>
    </table>`);
  }
  incomeTimelineMonths.innerHTML = lines.join('');
}

function incomeTimelineColumns() {
  // Reserve room for the row headings and each right-aligned amount column.
  return Math.max(1, Math.floor((incomeTimelineMonths.clientWidth - 150) / 120));
}

const incomeTimelineObserver = new ResizeObserver(() => {
  const columns = incomeTimelineColumns();
  if (columns !== incomeMonthsPerLine) renderIncomeTimeline(columns);
});
incomeTimelineObserver.observe(incomeTimelineMonths);

function callExpirationMonth(expiry) {
  return /^(\d{4}-(?:0[1-9]|1[0-2]))-\d{2}$/.exec(expiry)?.[1] ?? '9999-99';
}

function callExpirationLabel(month) {
  return month === '9999-99' ? 'Expiration unavailable'
    : incomeMonthLabel.format(new Date(month + '-01T00:00:00Z'));
}

function grossAssignmentCents({row, quantity}) {
  if (quantity <= 0) return row.recordedCall ? null : 0;
  const strike = Number(row.strike);
  return Number.isFinite(strike) && strike > 0 ? Math.round(strike * quantity * 100 * 100) : null;
}

function screenerReportHoldings() {
  const accountsBySymbol = new Map(state.rows.map(row => [row.symbol, row.screenerAccounts]));
  const holdings = new Map();
  for (const item of state.watchlist) {
    if (!hasPositiveQuantity(item) || Number(item.quantity) <= 0 || !matchesScreenerAccounts(item, accountsBySymbol.get(item.symbol) ?? state.accounts)) continue;
    if (!holdings.has(item.symbol)) holdings.set(item.symbol, new Map());
    holdings.get(item.symbol).set(item.account || '', item);
  }
  return holdings;
}

function screenerReportHolding(row, positions) {
  const account = row.recordedCall?.account ?? row.savedPin?.account;
  if (account != null) return positions?.get(account);
  return positions?.get('') ?? (positions?.size === 1 ? positions.values().next().value : undefined);
}

function updateIncomeTimeline(calls) {
  const months = new Map();
  const holdings = screenerReportHoldings();
  for (const call of calls) {
    const {row, quantity, incomeCents} = call;
    if (quantity <= 0 && !row.recordedCall) continue;
    const month = callExpirationMonth(row.expiry);
    if (!months.has(month)) months.set(month, {premium: 0, assignment: 0});
    const totals = months.get(month);
    totals.premium += incomeCents;
    const gross = grossAssignmentCents(call);
    const holding = screenerReportHolding(row, holdings.get(row.symbol));
    const basis = isLevelModel(row) ? row.price : holding?.share_price;
    const net = gross === null || basis == null || basis === '' || !Number.isFinite(Number(basis))
      ? null : Math.round((Number(row.strike) - Number(basis)) * quantity * 100 * 100);
    totals.assignment = totals.assignment === null || net === null ? null : totals.assignment + net;
  }
  $('#income-timeline-empty').hidden = months.size > 0;
  $('#income-timeline-note').hidden = months.size === 0;
  incomeTimelineEntries = [...months.entries()].sort(([left], [right]) => left.localeCompare(right));
  renderIncomeTimeline(incomeTimelineColumns());
}

const forecastModes = {Recorded: false, Pinned: false};
function renderPremium(kind, cents, averageDte) {
  const recorded = kind === 'Recorded';
  const toggle = $(recorded ? '#recorded-forecast' : '#screener-forecast');
  const label = $(recorded ? '#recorded-premium-label' : '#screener-premium-label');
  const premium = $(recorded ? '#screener-holding-recorded' : '#screener-holding-pinned');
  const forecast = forecastModes[kind] && averageDte > 0;
  toggle.disabled = !averageDte;
  toggle.textContent = forecast ? kind : 'Forecast';
  toggle.ariaLabel = forecast ? 'Restore ' + kind + ' premium' : 'Forecast ' + kind + ' premium';
  toggle.title = !averageDte ? 'Select a covered call with positive DTE' : forecast
    ? toggle.ariaLabel
    : '52 × ' + kind + ' premium ÷ (' + fmt(averageDte) + ' average DTE ÷ 7)';
  toggle.onclick = () => {
    forecastModes[kind] = !forecast;
    renderPremium(kind, cents, averageDte);
  };
  label.textContent = forecast ? '52-weeks' : kind;
  premium.textContent = screenerDollars(forecast ? Math.round(52 / (averageDte / 7) * cents) : cents);
  premium.title = forecast ? 'Estimate assuming repeated premiums at ' + fmt(averageDte) + ' average DTE'
    : recorded ? 'Total saved premiums for recorded calls shown in the screener'
    : 'Total estimated premiums for pinned calls shown in the screener';
}

function updateScreenerTotals(rows = []) {
  const quotes = new Map(rows.map(row => [row.symbol, Number(row.price)]));
  const holdings = screenerReportHoldings();
  let costCents = 0, currentCents = 0;
  let missingCost = false, missingLast = false;
  for (const [symbol, last] of quotes) {
    for (const holding of holdings.get(symbol)?.values() ?? []) {
      const cost = symbolPositionCost(holding);
      if (cost === null) missingCost = true;
      else costCents += Math.round(cost * 100);
      // CASH is the dashboard's cash-balance entry. Its value is the recorded balance.
      if (symbol === 'CASH') {
        if (cost === null) missingLast = true;
        else currentCents += Math.round(cost * 100);
      } else if (!Number.isFinite(last) || last <= 0) missingLast = true;
      else currentCents += Math.round(Number(holding.quantity) * last * 100);
    }
  }
  let recordedCents = 0, pinnedCents = 0;
  for (const {row, incomeCents} of visibleScreenerCalls) {
    if (row.recordedCall) recordedCents += incomeCents;
    else if (row.savedPin) pinnedCents += incomeCents;
  }
  $('#screener-holding-cost').textContent = missingCost ? '—' : screenerDollars(costCents);
  $('#screener-holding-current').textContent = missingLast ? '—' : screenerDollars(currentCents);
  const calls = visibleScreenerCalls.filter(({row, quantity}) =>
    quantity > 0 && Number.isFinite(row.dte) && row.dte > 0);
  const averageDte = calls.length ? calls.reduce((sum, {row}) => sum + row.dte, 0) / calls.length : 0;
  renderPremium('Recorded', recordedCents, averageDte);
  renderPremium('Pinned', pinnedCents, averageDte);
  $('#trade-sheet-open').disabled = !visibleScreenerCalls.some(({row, quantity}) => quantity > 0 || row.recordedCall);
  updateIncomeTimeline(visibleScreenerCalls);
}

function tradeSheetSnapshot() {
  const calls = visibleScreenerCalls.filter(({row, quantity}) => quantity > 0 || row.recordedCall);
  const holdings = screenerReportHoldings();
  calls.sort((left, right) => right.incomeCents - left.incomeCents
    || left.row.symbol.localeCompare(right.row.symbol, 'en')
    || String(left.row.expiry ?? '').localeCompare(String(right.row.expiry ?? '')));
  const totals = group => {
    let costCents = 0, incomeCents = 0, assignmentCents = 0;
    let missingCost = false, missingStrike = false;
    for (const call of group) {
      const {row, quantity} = call;
      const holding = screenerReportHolding(row, holdings.get(row.symbol));
      incomeCents += call.incomeCents;
      const gross = grossAssignmentCents(call);
      if (gross === null) missingStrike = true;
      else assignmentCents += gross;
      const price = Number(isLevelModel(row) ? row.price : holdings.has(row.symbol) ? holding?.share_price : row.price);
      if (quantity > 0 && Number.isFinite(price) && price > 0) {
        costCents += Math.round(price * quantity * 100 * 100);
      } else {
        missingCost = true;
      }
    }
    const assignedCents = missingStrike || missingCost ? null : assignmentCents - costCents;
    return [
      missingCost ? '—' : screenerDollars(costCents), screenerDollars(incomeCents),
      !missingCost && costCents > 0 ? fmt(100 * incomeCents / costCents) + '%' : '—',
      assignedCents === null ? '—' : screenerDollars(assignedCents),
      assignedCents === null ? '—' : screenerDollars(incomeCents + assignedCents)
    ];
  };
  const rows = calls.map(call => {
    const {row, quantity} = call;
    const holding = screenerReportHolding(row, holdings.get(row.symbol));
    return [
      row.symbol,
      (row.recordedCall?.account || row.savedPin?.account || holding?.account || 'No account')+(isLevelModel(row)?' (Level model)':''),
      holding ? Number(holding.quantity).toLocaleString('en-US', {maximumFractionDigits: 8}) : '—',
      '$' + fmt(row.price),
      contractLabel(row), fmt(quantity, 0),
      row.error ? '—' : '$' + fmt(row.bid) + ' / $' + fmt(row.ask), ...totals([call])
    ];
  });
  const totalRows = [];
  if (calls.length) {
    totalRows.push(rows.length);
    rows.push(['Grand total', '', '', '', '', '', '', ...totals(calls)]);
  }
  const timestamp = new Intl.DateTimeFormat('en-US', {
    dateStyle: 'medium', timeStyle: 'medium', timeZone: 'America/Los_Angeles'
  }).format(new Date()) + ' PT';
  return {
    account: state.accounts.length && !state.peaks.length ? state.accounts.join(', ') : 'All accounts',
    timestamp,
    headings: ['Ticker', 'Account', 'Shares held', 'Last', 'Call contract', 'Contracts', 'Bid / Ask', 'Cost', 'Income', 'Return %', 'Assigned', 'Maximum'],
    rows,
    total_rows: totalRows,
    summary: ''
  };
}

$('#rows').addEventListener('change', event => {
  const input = event.target;
  if (!input.matches('.screener-call-qty')) return;
  const ceiling = Number(input.max);
  const quantity = boundedScreenerQuantity(input.value, ceiling);
  if (quantity === ceiling && !screenerLevelModels.has(input.dataset.callKey)) screenerQuantityOverrides.delete(input.dataset.callKey);
  else screenerQuantityOverrides.set(input.dataset.callKey, quantity);
  renderRows();
});

const headerMountains = $('.header-mountains');
const askMasthead = $('.ask-masthead');
const mastheadRow = askMasthead.parentElement;
const mountainAlignment = new ResizeObserver(() => {
  const art = headerMountains.getBoundingClientRect();
  if (!art.width || !mastheadRow.getClientRects().length) return;
  const row = mastheadRow.getBoundingClientRect();
  // The artwork mask reaches full transparency at 81% of the image height.
  const buttonTop = art.top + art.height * .81 + 6;
  mastheadRow.style.setProperty('--mountain-width', `${art.width}px`);
  mastheadRow.style.setProperty('--mountain-button-top', `${buttonTop - row.top}px`);
});
mountainAlignment.observe(headerMountains);
mountainAlignment.observe(mastheadRow);
mountainAlignment.observe(mastheadRow.parentElement);

const pinnedCalls=new Map();
const updatedPins=new Set();

let pinnedQuotes=new Map();
let recordedQuotes=new Map();
const optionQuoteKey=(symbol,expiry,strike)=>JSON.stringify([symbol,expiry,strike]);
let pinQuoteRequest=0;

async function refreshPinnedQuotes(){
  const request=++pinQuoteRequest;
  try{
    const response=await fetch('/options/api/pinned-calls/quotes',{cache:'no-store'});
    if(!response.ok)throw Error('Pinned quotes unavailable');
    const {quotes,recorded_quotes=[]}=await response.json();
    if(request!==pinQuoteRequest)return;
    pinnedQuotes=new Map(Object.entries(quotes));
    recordedQuotes=new Map(recorded_quotes.map(quote=>[optionQuoteKey(quote.symbol,quote.expiry,quote.strike),quote]));
  }catch{
    if(request!==pinQuoteRequest)return;
    pinnedQuotes.clear();
    recordedQuotes.clear();
  }
  if(state.rows.length&&state.source!=='loading')renderRows();
}

async function loadPinnedCalls(){
  try{
    const response=await fetch('/options/api/pinned-calls',{cache:'no-store'});
    if(!response.ok)throw Error('Saved calls could not be loaded.');
    const {pins}=await response.json();
    for(const [symbol,pin] of Object.entries(pins)){
      if(!updatedPins.has(symbol))pinnedCalls.set(symbol,pin);
    }
    if(state.rows.length&&state.source!=='loading')renderRows();
    void refreshPinnedQuotes();
  }catch(error){
    toast(error.message);
  }
}

function visiblePins(row){
  const accounts=row.screenerAccounts ?? state.accounts;
  return state.watchlist.filter(h=>h.symbol===row.symbol&&hasPositiveQuantity(h)&&matchesScreenerAccounts(h,accounts))
    .map(h=>pinnedCalls.get(row.symbol+':'+h.account)).filter(Boolean);
}

function screenerPinnedRow(row){
  return pinRow(row,visiblePins(row)[0]??null);
}

function pinRow(row,pin){
  const quote=pin&&pinnedQuotes.get(row.symbol+':'+pin.account);
  const matchingQuote=pin&&quote?.expiry===pin.expiry&&quote.strike===pin.strike&&quote.account===pin.account?quote:null;
  const usable=matchingQuote&&!matchingQuote.error;
  return {...row,...(usable?matchingQuote:pin),
    error:usable?null:matchingQuote?.error||'Quote unavailable',
    premium_yield:usable&&row.price>0?100*matchingQuote.bid/row.price:0,
    savedPin:pin,pinSlot:true};
}

function recordedCallRows(row,holdings){
  return holdings.flatMap(holding=>holdingCalls(holding).flatMap((call,index)=>{
      const compact=String(call.lt_expy||'').trim().replace(/^20(\d{2})-(\d{2})-(\d{2})$/, '$1$2$3');
      const dte=daysToExpiry(compact);
      const strike=Number(call.lt_call);
      if(dte===null||dte<0||!Number.isFinite(strike)||strike<=0)return [];
      const expiry='20'+compact.slice(0,2)+'-'+compact.slice(2,4)+'-'+compact.slice(4);
      const quote=recordedQuotes.get(optionQuoteKey(row.symbol,expiry,strike));
      return [{...row,...quote,strike,expiry,dte:quote?.dte??dte,error:quote?.error??(quote?null:'Quote unavailable'),
        premium_yield:quote?.bid>=0&&row.price>0?100*quote.bid/row.price:0,
        recordedCall:{account:holding.account,index,quantity:call.lt_qty,premium:call.lt_premium},pinSlot:true}];
    }));
}

function screenerContractRows(row){
  const pins=visiblePins(row);
  const holdings=state.watchlist.filter(holding=>holding.symbol===row.symbol&&matchesScreenerAccounts(holding,row.screenerAccounts ?? state.accounts));
  const recorded=recordedCallRows(row,holdings);
  const unique=pins.filter(pin=>!recorded.some(call=>call.recordedCall.account===pin.account&&call.expiry===pin.expiry&&call.strike===pin.strike));
  return pins.length||recorded.length ? [...unique.map(pin=>pinRow(row,pin)),...recorded] : [pinRow(row,null)];
}

function groupScreenerRowsByTicker(rows) {
  const groups = new Map();
  for (const row of rows) {
    if (!groups.has(row.symbol)) groups.set(row.symbol, []);
    groups.get(row.symbol).push(row);
  }
  return [...groups.values()].flat();
}

function renderRows(){
  const status=$('#account-status');if(status)status.textContent=state.accounts.length&&!state.peaks.length?state.accounts.map(account=>account+': '+accountStatus(account)).join(' | '):'Fidelity Brokerage: Taxable · Margin | Retirement accounts: Non-taxable · Cash';
  let rows=state.rows.filter(r=>(!state.selectedOnly||state.watchlist.some(item=>item.symbol===r.symbol&&hasPositiveQuantity(item)))&&(!state.costOnly||hasHoldingDetails(r))&&matchesStockScoreFilter(r)&&matchesCallScoreFilter(r));
  if(state.mode!=='history')rows=rows.flatMap(screenerContractRows);
  if(state.mode==='history'){
    const history=JSON.parse(localStorage.getItem('rhtc-option-history')||'[]');
    rows=history.flatMap(s=>s.rows.map(r=>({...r,call_score:r.call_score??r.average_total_score,historyAt:s.at}))).filter(r=>(!state.peaks.length||state.peaks.includes(r.peak))&&r.symbol.toUpperCase().includes(state.query.toUpperCase()));
  }else if(state.sort==='rhtc_score'){
    rows.sort((a,b)=>{const ai=combinedRhtcScore(a),bi=combinedRhtcScore(b);if(ai===null)return bi===null?0:1;if(bi===null)return -1;return bi-ai});
  }else if(state.sort==='income'){
    rows.sort((a,b)=>{const ai=incomeForRow(a),bi=incomeForRow(b);if(ai===null)return bi===null?0:1;if(bi===null)return -1;return bi-ai});
  }else if(state.sort==='income_dte'){
    rows.sort((a,b)=>{
      const left=incomePerDte(a),right=incomePerDte(b);
      if(left===null)return right===null?0:1;
      return right===null?-1:right-left;
    });
  }else if(state.sort==='dte'){
    const dte=row=>Number.isFinite(row.dte)&&(!row.error||row.recordedCall||row.savedPin)?row.dte:Infinity;
    rows.sort((a,b)=>(dte(a)-dte(b))||a.symbol.localeCompare(b.symbol));
  }else if(['premium_yield','open_interest','iv'].includes(state.sort)){
    rows.sort((a,b)=>a.error?(b.error?0:1):b.error?-1:(Number(b[state.sort])||0)-(Number(a[state.sort])||0));
  }
  visibleScreenerCalls.length = 0;
  displayedScreenerRows = [];
  $('#level-displayed-calls-btn').disabled = true;
  if(!rows.length){
    $('#rows').innerHTML='<tr><td colspan="15" class="empty">'+screenerEmptyMarkup()+'</td></tr>';
    updateScreenerTotals();
    $('#showing').textContent='0 rows';
    return;
  }
  const orderedRows=state.mode==='history'?rows.slice().reverse().slice(0,180):rows;
  const limitedRows=orderedRows.slice(0,Number(state.displayLimit)||300);
  const showGroupedRows=state.mode!=='history'&&state.sort!=='income_dte'&&(state.accounts.length!==1||state.peaks.length>0);
  const subset=showGroupedRows?groupScreenerRowsByTicker(limitedRows):limitedRows;
  displayedScreenerRows = subset;
  $('#level-displayed-calls-btn').disabled = state.mode === 'history' || !subset.some(row => row.savedPin && !row.recordedCall && !row.error && Number.isFinite(Number(row.price)) && Number(row.price)>0);
  $('#rows').innerHTML=subset.map((r,index)=>{
    const continuation=showGroupedRows&&subset[index-1]?.symbol===r.symbol;
    const key = screenerCallKey(r);
    const error=r.error,noListedExpiration=Boolean(error&&/No listed expiration/i.test(error)),yieldVal=Number(r.premium_yield||0),qtyValue=r.recordedCall?(r.recordedCall.quantity??null):Number(r.price)>0?screenerQuantity(r):null,income=r.recordedCall?(r.recordedCall.premium??null):incomeForRow(r,qtyValue),incomeClass=income===null?'income-neutral':income>parseMaxSpend($('#max-spend').value)*.02?'income-high':'income-neutral';
    const perDay=incomePerDte(r,income);
    let qty = (r.pinSlot&&error&&!r.recordedCall) || noListedExpiration || qtyValue === null ? '—' : qtyValue.toLocaleString();
    const locked = Boolean(r.savedPin || r.recordedCall);
    if (locked || (income !== null && qtyValue !== null)) {
      if (locked) {
        visibleScreenerCalls.push({row: r, quantity: qtyValue || 0, incomeCents: Math.round((income || 0) * 100)});
      }
      const ceiling = screenerEditableQuantityLimit(r);
      const quantityTitle = isLevelModel(r) ? 'Hypothetical Level quantity for comparison; requires '+(qtyValue*100)+' shares'
        : r.savedPin?.assume_hundred&&ceiling===1
        ? "One modeled contract assuming 100 shares"
        : r.savedPin
        ? ceiling > 0 ? `Maximum ${ceiling} contracts covered by available shares` : 'No confirmed shares available to cover another contract'
        : `Maximum ${ceiling} contracts`;
      if (!r.recordedCall && !error) qty = `<input class="screener-call-qty" type="number" inputmode="numeric" min="0" max="${ceiling}" step="1"
        value="${qtyValue}" data-call-key="${safe(key)}"
        aria-label="Quantity for ${safe(r.symbol)} ${safe(contractLabel(r))}, maximum ${ceiling}"
        title="${quantityTitle}"${ceiling === 0 ? ' readonly' : ''}>`;
    }
    const stockScore=Number.isInteger(Number(r.stock_score))&&Number(r.stock_score)>=1&&Number(r.stock_score)<=5?Number(r.stock_score):null;
    const stockLabel=r.stock_rating_label||({1:'Avoid',2:'Sell',3:'Watch',4:'Grow',5:'Bargain'}[stockScore]||'');
    const stockScoreClass=stockScore===null?'':`analysis-score-${stockScore}`;
    const callScore=r.call_score!==null&&r.call_score!==undefined&&Number.isFinite(Number(r.call_score))?Number(r.call_score):null;
    const callScoreClass=callScore===null?'':`analysis-score-${Math.max(1,Math.min(5,Math.round(callScore)))}`;
    const rhtcScore=combinedRhtcScore(r);
    const rhtcScoreClass=rhtcScore===null?'':rhtcScore<5?'rhtc-score-low':'rhtc-score-high';
    const askYield=Number(r.price)>0&&Number(r.ask)>0?Number(r.ask)/Number(r.price)*100:null;
    const stockCells=continuation ? '<td class="call-set-stock-placeholder" aria-hidden="true"></td>'.repeat(6) : `<td data-label="Ticker"><div class="ticker"><button class="ticker-details-btn" title="View ${safe(r.symbol)} option details" aria-label="View ${safe(r.symbol)} option details" data-dashboard-action="viewChain" data-dashboard-symbol="${safe(r.symbol)}">${safe(r.symbol)}</button></div></td><td data-label="Peak">${peakChip(r.peak)}</td><td data-label="Stock score">${Number(r.stock_report_count)>0?`<button type="button" class="stock-score-pill ${stockScoreClass} stock-score-report-link" title="View the latest stock analysis and saved reports for ${safe(r.symbol)}" aria-label="View stock analysis reports for ${safe(r.symbol)}" data-dashboard-action="viewStockReports" data-dashboard-symbol="${safe(r.symbol)}">${stockScore===null?'—':`${stockScore} · ${safe(stockLabel)}`}</button>`:`<span class="stock-score-pill ${stockScoreClass}">${stockScore===null?'—':`${stockScore} · ${safe(stockLabel)}`}</span>`}</td><td data-label="Call score"><span class="call-score-pill ${callScoreClass}">${callScore===null?'—':`${fmt(callScore)}/5`}</span></td><td data-label="RHTC / 10"><span class="rhtc-score-pill ${rhtcScoreClass}">${rhtcScore===null?'—':`${fmt(rhtcScore)}/10`}</span>${fisMarkup(r)}</td><td data-label="Last"><span class="number ${changeClass(r.change_pct)}">${r.symbol!=='CASH'&&Number(r.price)>0?`${String.fromCharCode(36)}${fmt(r.price)}`:'—'}</span></td>`;
    const contract = r.pinSlot
      ? (r.savedPin || r.recordedCall) ? safe(contractLabel(r)) : '—'
      : noListedExpiration?'None listed':error?'Options data unavailable':safe(contractLabel(r));
    const saved = r.recordedCall || r.savedPin;
    const callStatus = saved
      ? '<small>'+(r.recordedCall?'Recorded':isLevelModel(r)?'Pinned / Level model':saved.assume_hundred?'Pinned / Assuming 100':'Pinned')+' · '+safe(saved.account||'No account')+'</small>'+
        (error?'<small>'+safe(error)+'</small>':'')
      : '';
    return `<tr class="${continuation?'call-set-alternative':'call-set-start'}">${stockCells}<td data-label="Call contract"><div class="contract"><b>${contract}</b>${callStatus}${error&&!r.pinSlot&&!noListedExpiration?`<small>${safe(error)}</small>`:''}${r.historyAt?`<small>Saved ${new Date(r.historyAt).toLocaleDateString()}</small>`:''}</div></td><td data-label="DTE"><span class="number">${r.dte??'—'}</span></td><td data-label="Qty"><span class="number">${qty}</span></td><td data-label="Bid / ask" class="quote">${error?'—':`<span class="bid">$${fmt(r.bid)}</span>/${fmt(r.ask)}`}</td><td data-label="Bid / ask yield"><span class="yield-pill ${yieldVal>1.5?'high':''}">${error?'—':`${fmt(yieldVal)}%/${askYield===null?'—':fmt(askYield)+'%'}`}</span></td><td data-label="Income"><span class="number income-value ${incomeClass}">${income===null?'—':fmt(income)}</span></td><td data-label="I/DTE"><span class="number">${perDay===null?'—':fmt(perDay)}</span></td><td data-label="Volume"><span class="quote-size quote-volume">${error?'—':`${Number(r.bid_size||0).toLocaleString()} × ${Number(r.ask_size||0).toLocaleString()}`}</span></td><td data-label="OI / Vol"><span class="oi">${error?'—':`${Number(r.open_interest||0).toLocaleString()}/${Number(r.volume||0).toLocaleString()}`}</span></td></tr>`
  }).join('');
  if (state.mode === 'history') updateScreenerTotals();
  else {
    const displayedSymbols = new Set(subset.map(row => row.symbol));
    updateScreenerTotals(state.rows.filter(row => displayedSymbols.has(row.symbol)));
  }
  $('#showing').textContent=state.mode==='history'?`Showing ${subset.length} of ${orderedRows.length} saved rows`:`Showing ${subset.length} of ${rows.length} screened rows`;
}
function updateSourceStatus(){const labels={loading:'Loading ...',unavailable:'DATA UNAVAILABLE',tradier_sandbox:'TRADIER SANDBOX · DELAYED',tradier:'TRADIER QUOTES',demo:'DEMO DATA'};$('#source-pill').innerHTML=`<span class="source-dot"></span> ${labels[state.source]||'DEMO DATA'}`;$('#modal-mode').textContent=state.source==='loading'?'Loading ...':state.source==='unavailable'?'Unavailable':state.source==='tradier_sandbox'?'Sandbox · delayed':state.source==='tradier'?'Tradier connected':'Demo';const demoAlert=$('#demo-alert');if(demoAlert)demoAlert.style.display=state.source==='demo'?'flex':'none';}
let rowsLoadSequence=0;
let screenRequested=false;
const recentScreens=new Map();
let activeScreenRequest=null;
const SCREENER_REUSE_MS=30_000;

function ensureScreenerLoaded(){
  if(!screenRequested)void loadRows();
}

function screenerEmptyMarkup(){
  if(state.mode==='history')return 'No saved snapshots on this browser yet. Refresh quotes to start a local history.';
  const symbol=state.query.trim().toUpperCase();
  if(state.mode==='overview'&&validTicker(symbol)){
    if(state.watchlist.some(row=>row.symbol===symbol)){
      return safe(symbol)+' is already on the watchlist. No rows match the current filters.';
    }
    if(state.editingEnabled){
      return 'No symbols match the selected filters. <button type="button" class="refresh-btn" data-add-searched-ticker>Add '+safe(symbol)+' to watchlist…</button>';
    }
  }
  return 'No symbols match the selected filters.';
}

function screenerRequests(){
  const peaks=state.accounts.length||!state.peaks.length?Object.keys(peakMeta):state.peaks;
  const spend=parseMaxSpend($('#max-spend').value);
  const preset=state.activeSavedFilter;
  const exactTicker=preset?.ticker||state.query.trim().toUpperCase();
  const explicitWatchlistSearch=state.watchlist.some(row=>row.symbol===exactTicker);
  function request(peak, accounts){
    const query=new URLSearchParams({peak,q:state.query,sort:['rhtc_score','income_dte'].includes(state.sort)?'income':state.sort,
      limit:'200',stock_only:'true',holdings_only:String(state.costOnly)});
    for(const account of accounts)query.append('accounts',account);
    if(preset)query.set('saved_filter',preset.name);
    if(!explicitWatchlistSearch&&!state.costOnly&&!accounts.length&&Number.isFinite(spend))query.set('max_last',String(spend/100));
    return {url:'/options/api/opportunities?'+query,accounts};
  }
  if(preset)return [request(preset.peak||'All Peaks',state.accounts)];
  const requests=peaks.filter(peak=>!state.accounts.length||state.peaks.includes(peak)).map(peak=>request(peak,[]));
  if(state.accounts.length)requests.push(...peaks.map(peak=>request(peak,state.accounts)));
  return requests;
}

function showScreen(screen, sort){
  state.rows=screen.rows.slice();
  if (!['rhtc_score','income'].includes(sort)) {
    state.rows.sort((a,b)=>{
      if(sort==='ticker_az'||sort==='ticker_za'){
        const order=String(a.symbol||'').toUpperCase().localeCompare(String(b.symbol||'').toUpperCase());
        return sort==='ticker_za'?-order:order;
      }
      const av=Number(a[sort]),bv=Number(b[sort]);
      const left=Number.isFinite(av)?av:0,right=Number.isFinite(bv)?bv:0;
      return sort==='dte'?left-right:right-left;
    });
  }
  state.source=screen.source;
  updateSourceStatus();
  renderRows();
}

async function loadRows({snapshot=false,reuse=false}={}){
  screenRequested=true;
  const requests=screenerRequests();
  const sort=state.sort;
  const key=requests.map(({url})=>url).join('\n');
  if(reuse&&activeScreenRequest?.key===key)return;
  const load=++rowsLoadSequence;
  activeScreenRequest?.controller.abort();
  activeScreenRequest=null;
  const btn=$('#refresh');
  const icon=$('.refresh-icon');
  const cached=recentScreens.get(key);
  if(reuse&&cached&&$('#screener-refresh-warning').hidden&&Date.now()-cached.at<SCREENER_REUSE_MS){
    btn.disabled=false;
    icon.classList.remove('spin');
    showScreen(cached,sort);
    return;
  }
  const controller=new AbortController();
  activeScreenRequest={key,controller};
  if(!reuse)void refreshPinnedQuotes();
  btn.disabled=true;
  icon.classList.add('spin');
  state.source='loading';
  updateSourceStatus();
  $('#rows').innerHTML='<tr><td colspan="15" class="loading"><span class="watchlist-loading" role="status">Loading watchlist…</span></td></tr>';
  visibleScreenerCalls.length = 0;
  updateScreenerTotals();
  try{
    const rowsBySymbol=new Map();
    let source='demo';
    for(const {url,accounts} of requests){
      const res=await fetch(url,{signal:controller.signal});
      if(!res.ok){
        const body=await res.json().catch(()=>null);
        const detail=typeof body?.detail==='string' ? ' · '+body.detail.slice(0,240) : '';
        throw Error('Server returned HTTP '+res.status+detail);
      }
      const data=await res.json();
      if(load!==rowsLoadSequence)return;
      for(const row of data.rows||[]){
        const previous=rowsBySymbol.get(row.symbol);
        if(!previous)rowsBySymbol.set(row.symbol,{...row,screenerAccounts:accounts});
      }
      if(data.source)source=data.source;
    }
    const rows=[...rowsBySymbol.values()];
    const failed=rows.filter(row=>row.quote_failed);
    if(failed.length && failed.length===rows.length)throw Error(failed[0].error + ' for all requested tickers');
    const screen={rows,source,at:Date.now()};
    showScreen(screen,sort);
    const warning=$('#screener-refresh-warning');
    warning.hidden=!failed.length;
    warning.textContent=failed.length
      ? 'Quotes failed for '+failed.length+' of '+rows.length+' tickers. '+failed[0].error+'. Refresh quotes to retry.'
      : '';
    if(!failed.length){
      recentScreens.delete(key);
      recentScreens.set(key,screen);
      if(recentScreens.size>8)recentScreens.delete(recentScreens.keys().next().value);
      if(snapshot)saveSnapshot();
    }
  }catch(error){
    if(load!==rowsLoadSequence)return;
    const warning=$('#screener-refresh-warning');
    warning.hidden=false;
    const older=cached ? ' Showing the last successful quotes for these filters.' : '';
    warning.textContent='Quote refresh failed. '+(error.message||'The request could not finish')+'.'+older+' Refresh quotes to retry.';
    if(cached){
      showScreen(cached,sort);
    }else{
      state.rows=[];
      state.source='unavailable';
      updateSourceStatus();
      renderRows();
    }
  }finally{
    if(load===rowsLoadSequence){
      activeScreenRequest=null;
      btn.disabled=false;
      icon.classList.remove('spin');
    }
  }
}
function saveSnapshot(){const rows=state.rows.map(screenerPinnedRow).filter(hasAnalyzableCallData);if(!rows.length)return;const history=JSON.parse(localStorage.getItem('rhtc-option-history')||'[]');history.push({at:new Date().toISOString(),rows:rows.map(({symbol,peak,price,change,change_pct,strike,expiry,dte,bid,ask,premium_yield,delta,iv,open_interest,volume,bid_size,ask_size,quote_time,contract,share_price,quantity,call_score,stock_score,stock_rating_label})=>({symbol,peak,price,change,change_pct,strike,expiry,dte,bid,ask,premium_yield,delta,iv,open_interest,volume,bid_size,ask_size,contract,share_price,quantity,call_score,stock_score,stock_rating_label}))});localStorage.setItem('rhtc-option-history',JSON.stringify(history.slice(-12)))}
let expectedMoveView=0;
let expiryMove=null;

function quoteHoldingRows(symbol,accounts){
  return state.watchlist.filter(row=>row.symbol===symbol&&Number(row.quantity)>0&&matchesScreenerAccounts(row,accounts));
}

function canSelectHolding(row){
  return Boolean(row.account&&Number(row.share_price)>0&&coveredCallAvailability(row).available>0);
}

function renderQuoteHoldings(symbol, accounts){
  const panel=$('#detail-holding-prices');
  const rows=quoteHoldingRows(symbol,accounts);
  panel.hidden=!rows.length;
  const price=value=>Number.isFinite(Number(value))&&Number(value)>0?'$'+fmt(Number(value)):'Unavailable';
  const expiry=value=>{
    const text=String(value||'');
    return /^\d{6}$/.test(text)?'20'+text.slice(0,2)+'-'+text.slice(2,4)+'-'+text.slice(4):text;
  };
  panel.innerHTML=rows.length?'<h3>Your holdings</h3>'+rows.map(row=>{
    const strikes=holdingCalls(row).filter(call=>price(call.lt_call)!=='Unavailable').map(call=>
      '<li><b>'+price(call.lt_call)+'</b>'+(call.lt_expy?' · '+safe(expiry(call.lt_expy)):'')+'</li>');
    const coverageMessage=coveredCallCoverageMessage(row);
    return '<div class="quote-holding-row"><div><strong>'+safe(row.account||'No account')+'</strong><span>'+
      safe(Number(row.quantity).toLocaleString('en-US'))+' shares</span>'+
      (coverageMessage?'<span>'+safe(coverageMessage)+'</span>':'')+
      '<label class="holding-cover-choice"><input type="radio" name="holding-cover-choice" value="'+safe(row.account||'')+'" aria-label="Use '+safe(row.account||'unassigned')+' shares to cover the call" disabled>Use for covered call</label>'+
      '</div><div><span>Recorded share price</span><b>'+
      price(row.share_price)+'</b></div><div><span>Saved call strikes</span>'+
      (strikes.length?'<ul>'+strikes.join('')+'</ul>':'<b>Unavailable</b>')+'</div></div>';
  }).join(''):'';
}

function coveredCallAvailability(holding){
  const shares=Number(holding.quantity);
  let reserved=0;
  for(const call of holdingCalls(holding)){
    const expiry=String(call.lt_expy||'').trim().replace(/^20(\d{2})-(\d{2})-(\d{2})$/, '$1$2$3');
    const days=daysToExpiry(expiry);
    if(days!==null&&days<0)continue;
    const contracts=Number(call.lt_qty);
    if(!(contracts>0&&Number.isFinite(contracts)))return {available:0,unknown:true};
    reserved+=Math.ceil(contracts)*100;
  }
  return {available:Math.max(0,Math.floor((shares-reserved)/100)),shares,reserved};
}

function coveredCallCoverageMessage(holding){
  if(Number(holding.quantity)<100)return 'A standard covered call needs at least 100 shares in this account.';
  if(!holding.account)return 'Assign this holding to an account to use it for a covered call.';
  if(!(Number(holding.share_price)>0))return 'Record the share cost to use this holding for a covered call.';
  const coverage=coveredCallAvailability(holding);
  if(coverage.available>0)return '';
  if(coverage.unknown)return holding.account+' has a saved call with no valid contract quantity. Check the saved call in Watchlist Manager to confirm available shares.';
  return holding.account+' has '+coverage.shares.toLocaleString('en-US')+' shares. Saved calls reserve '+coverage.reserved.toLocaleString('en-US')+' shares, leaving '+Math.max(0,coverage.shares-coverage.reserved).toLocaleString('en-US')+' available. A new standard covered call needs 100 available shares in this account.';
}

function canAssumeHundredShares(holding){
  const quantity=Number(holding.quantity);
  return Boolean(holding.account)&&Number(holding.share_price)>0&&quantity>0&&quantity<100;
}

function eligibleHoldingCalls(calls, holding, quote, annualRate, financedPerShare, modelRoll=false, assumeHundred=false){
  const valuation=earningsValuation(quote,quote.prior_earnings,quote.next_earnings);
  const last=Number(quote.price);
  const basis=Number(holding.share_price);
  const nextDate=Date.parse(quote.next_earnings?.date);
  const splitDate=quote.upcoming_split?.date;
  const available=assumeHundred&&canAssumeHundredShares(holding)?1:
    modelRoll?Math.floor(Number(holding.quantity)/100):coveredCallAvailability(holding).available;
  if(available<1||!(last>0)||!(basis>0))return [];
  const alternatives=[];
  for(const call of calls){
    const {bid,ask,strike,dte,expiry}=call;
    if(!(dte>0&&bid>0&&ask>=bid&&strike>=Math.max(last,basis))|| (splitDate&&splitDate<=expiry))continue;
    const weeks=Math.max(1,dte/7);
    const interest=financedPerShare*annualRate/100*dte/365;
    const targetDays=Number.isFinite(nextDate)?Math.max(1,dte+(nextDate-Date.parse(expiry))/86400000):91;
    const forecast=valuation?last+(valuation.central-last)*Math.min(1,dte/targetDays):last;
    const netBid=bid-interest;
    const assignmentProceeds=strike+netBid;
    if(strike<forecast||netBid<=0||assignmentProceeds+1e-8<basis)continue;
    alternatives.push({call,contracts:Math.min(available,Number(call.bid_size)||available),recorded_share_price:basis,
      forecast_share_price:forecast,earnings_target:valuation?.central??null,
      margin_apr:annualRate,financed_per_share:financedPerShare,interest_per_share:interest,
      weekly_net_per_share:netBid/weeks,assignment_proceeds_per_share:assignmentProceeds,
      scenario_pl_per_share:Math.min(strike,forecast)+netBid-basis});
  }
  return alternatives;
}

const holdingCallYieldOnCost=entry=>100*entry.call.bid/entry.recorded_share_price;
const holdingCallRankings={
  weekly:{score:entry=>entry.weekly_net_per_share,description:'Highest weekly net bid'},
  premium:{score:entry=>entry.call.bid,description:'Highest bid per contract'},
  yield:{score:holdingCallYieldOnCost,description:'Highest gross bid yield on recorded share cost'},
};

function bestHoldingCall(alternatives,score){
  return alternatives.reduce((best,entry)=>{
    if(!best||score(entry)>score(best)||score(entry)===score(best)&&entry.call.dte<best.call.dte)return entry;
    return best;
  },null);
}

const callComparisonKey=call=>call.expiry+' '+call.strike;
const callComparisonLimit=24;

function holdingCallMatrixMarkup(alternatives,metric,selectedPin,comparisonKeys,choosingComparisons){
  if(!alternatives.length)return '<p>No positively quoted calls meet the strike, forecast, and net premium requirements.</p>';
  const expiries=new Map(), strikes=new Map();
  alternatives.forEach(({call},index)=>{
    expiries.set(call.expiry,call.dte);
    if(!strikes.has(call.strike))strikes.set(call.strike,new Map());
    strikes.get(call.strike).set(call.expiry,index);
  });
  const columns=[...expiries].sort(([a],[b])=>a.localeCompare(b));
  const headings=columns.map(([expiry,dte])=>'<th scope="col">'+Number(dte)+' DTE<small>'+safe(expiry)+'</small></th>').join('');
  const rows=[...strikes].sort(([a],[b])=>a-b).map(([strike,quotes])=>{
    const cells=columns.map(([expiry,dte])=>{
      const index=quotes.get(expiry);
      if(index===undefined)return '<td>—</td>';
      const entry=alternatives[index];
      const premium=entry.call.bid*100;
      const value=metric==='income'?'$'+fmt(entry.contracts*premium):
        metric==='yield'?fmt(holdingCallYieldOnCost(entry))+'%':'$'+fmt(premium);
      const selected=selectedPin?.strike===strike&&selectedPin.expiry===expiry;
      const comparison=comparisonKeys.has(callComparisonKey(entry.call));
      const label=value+' '+metric+', '+dte+' DTE, expires '+expiry+', $'+fmt(strike)+' strike'+
        (comparison?' · comparison alternative, select to make primary':'')+(choosingComparisons&&selected?' · selected call':'');
      return '<td><button type="button" class="refresh-btn" data-call-alternative="'+index+'" data-comparison-alternative="'+String(comparison)+
        '" aria-pressed="'+String(selected||choosingComparisons&&comparison)+'" aria-label="'+safe(label)+'">'+value+'</button></td>';
    }).join('');
    return '<tr><th scope="row">$'+fmt(strike)+'</th>'+cells+'</tr>';
  }).join('');
  return '<table aria-label="Covered call '+metric+' by strike and days to expiration"><thead><tr><th scope="col">Strike</th>'+
    headings+'</tr></thead><tbody>'+rows+'</tbody></table>';
}

function coveredCallTotalPremium({call,contracts}){
  return call.bid*100*contracts;
}

function coveredCallPremiumPerDay(entry){
  const {call}=entry;
  return call.dte>0?coveredCallTotalPremium(entry)/call.dte:null;
}

const coveredCallSortColumns={
  premiumPerDay:{label:'Premium / DTE',value:coveredCallPremiumPerDay},
  dte:{label:'DTE',value:entry=>entry.call.dte,ascending:true},
  premium:{label:'Premium',value:coveredCallTotalPremium},
  income:{label:'Gross income',value:coveredCallTotalPremium},
  yield:{label:'Gross yield',value:holdingCallYieldOnCost},
  interest:{label:'Interest',value:entry=>entry.interest_per_share*100*entry.contracts,ascending:true},
  assignment:{label:'Net assignment',value:entry=>entry.assignment_proceeds_per_share*100*entry.contracts},
};

const defaultCoveredCallSort={key:'premiumPerDay',ascending:false};

function coveredCallComparisonMarkup(entries,sort,pinnedCall,pinDisabled){
  const [baseline,...alternatives]=entries;
  const sortColumn=coveredCallSortColumns[sort.key];
  if(sortColumn){
    const direction=sort.ascending?1:-1;
    alternatives.sort((a,b)=>{
      const first=sortColumn.value(a),second=sortColumn.value(b);
      if(first===null||second===null)return Number(first===null)-Number(second===null);
      return direction*(first-second);
    });
  }
  const sortHeader=key=>{
    const active=sort.key===key;
    const direction=sort.ascending?'ascending':'descending';
    const indicator=active?(sort.ascending?'↑':'↓'):'↕';
    return '<th scope="col"'+(active?' aria-sort="'+direction+'"':'')+'><button type="button" data-call-sort="'+key+'">'+
      coveredCallSortColumns[key].label+' <span aria-hidden="true">'+indicator+'</span></button></th>';
  };
  const sortOptions=Object.entries(coveredCallSortColumns).map(([key,{label}])=>
    '<option value="'+key+'"'+(sort.key===key?' selected':'')+'>'+label+'</option>').join('');

  const money=value=>(value<0?'−':'')+'$'+fmt(Math.abs(value));
  const rows=[baseline,...alternatives].map((entry,index)=>{
    const {call,contracts}=entry;
    const premiumPerDay=coveredCallPremiumPerDay(entry);
    const premium=money(coveredCallTotalPremium(entry));
    const key=callComparisonKey(call);
    const pinned=pinnedCall&&key===callComparisonKey(pinnedCall);
    const pinButton='<button type="button" class="refresh-btn" data-pin-comparison="'+safe(key)+
      '"'+(pinDisabled?' disabled':'')+(pinned?' aria-disabled="true"':'')+'>'+(pinned?'Pinned':'Pin call')+'</button>';
    return '<tr><th scope="row"><span>'+(index===0?'Selected call':'Alternative '+index)+'</span><strong>'+
      money(call.strike)+' · '+safe(call.expiry)+'</strong>'+
      '<div class="covered-call-row-actions">'+pinButton+
      (index===0?'':'<button type="button" class="refresh-btn" data-remove-comparison="'+safe(key)+
        '" aria-label="Remove alternative '+index+' from comparison">Remove</button>')+
      '</div></th><td>'+(premiumPerDay===null?'—':money(premiumPerDay))+'</td><td>'+Number(call.dte)+'</td><td>'+contracts+'</td><td>'+
      premium+'</td><td>'+premium+'</td><td>'+fmt(holdingCallYieldOnCost(entry))+'%</td><td>'+
      money(coveredCallSortColumns.interest.value(entry))+'</td><td>'+
      money(coveredCallSortColumns.assignment.value(entry))+'</td></tr>';
  }).join('');
  return '<p>Premium / DTE is the total bid premium divided by days to expiration.</p>'+
    '<div class="covered-call-comparison-order"><label for="covered-call-order">Order by</label><select id="covered-call-order" data-call-order>'+
    sortOptions+'<option value=""'+(sort.key?'':' selected')+'>Chain order</option></select>'+
    '<button type="button" class="refresh-btn" data-reverse-call-order'+(sortColumn?'':' disabled')+'>'+
    (sortColumn?(sort.ascending?'Low to high ↑':'High to low ↓'):'Sort direction')+'</button></div>'+
    '<div class="covered-call-comparison-scroll" role="region" aria-label="Covered-call comparison table" tabindex="0">'+
    '<table aria-label="Covered-call comparison"><thead><tr><th scope="col">Contract</th>'+sortHeader('premiumPerDay')+sortHeader('dte')+
    '<th scope="col">Contracts</th>'+['premium','income','yield','interest'].map(sortHeader).join('')+
    sortHeader('assignment')+'</tr></thead><tbody>'+rows+'</tbody></table></div>';
}

function setupHoldingCallPicker(symbol,quote,accounts,view){
  const panel=$('#holding-call-picker');
  const holdings=quoteHoldingRows(symbol,accounts);
  if(!holdings.length)return;
  const availableHoldings=holdings.filter(canSelectHolding);
  const assumeHoldings=holdings.filter(canAssumeHundredShares);
  const rollHoldings=holdings.filter(row=>row.account&&Number(row.share_price)>0&&Number(row.quantity)>=100);
  const canModelRoll=rollHoldings.some(row=>Math.floor(Number(row.quantity)/100)>coveredCallAvailability(row).available);
  const savedCalls=()=>recordedCallRows({...quote,symbol},holdings);
  const saved=savedCalls();
  function accountOptions(eligible){
    return (eligible.length?'':'<option value="" selected>No available holdings</option>')+holdings.map((row,index)=>{
      const available=eligible.includes(row);
      return '<option value="'+index+'"'+(available?'':' disabled')+'>'+safe(row.account||'No account')+(Number(row.share_price)>0?' · $'+fmt(row.share_price)+'/share':'')+(available?'':' · Unavailable')+'</option>';
    }).join('');
  }
  panel.hidden=false;
  panel.innerHTML='<h3>Covered call for your holding</h3><form id="holding-call-controls" class="stock-analysis-actions">'+
    '<label>Holding account <select name="account">'+accountOptions(availableHoldings)+'</select></label>'+
    (assumeHoldings.length?'<label class="holding-roll-toggle"><input type="checkbox" name="assumeHundred" aria-describedby="holding-assume-note"> Assume 100</label>':'')+
    (canModelRoll?'<label class="holding-roll-toggle"><input type="checkbox" name="modelRoll" aria-describedby="holding-roll-note"> Model a roll</label>':'')+
    '<label data-margin>Margin APR (%) <input name="apr" type="number" min="0" max="100" step="any" value="12.5"></label>'+
    '<label data-margin>Borrowed per share ($) <input name="financed" type="number" min="0" step="any" placeholder="50% of recorded share price"></label>'+
    '<button type="submit" name="ranking" value="weekly" class="refresh-btn">Best call</button>'+
    '<button type="submit" name="ranking" value="premium" class="refresh-btn">Best premium</button>' +
    '<button type="submit" name="ranking" value="yield" class="refresh-btn">Best yield</button>'+
    '<button type="button" class="refresh-btn" data-dashboard-action="hideDetail">Return to dashboard</button>'+
    (saved.length>1?'<label>Saved call <select name="savedCall">'+saved.map((call,index)=>
      '<option value="'+index+'">'+safe(call.recordedCall.account||'No account')+' · $'+fmt(call.strike)+' · '+safe(call.expiry)+'</option>'
    ).join('')+'</select></label>':'')+
    (saved.length?'<button type="button" name="useSavedCall" class="refresh-btn">Use saved call</button>':'')+'</form>'+
    '<p class="detail-quote-source" id="holding-assume-note" hidden>Models one contract on 100 assumed shares at the recorded share price. Saved pins are marked Pinned / Assuming 100.</p>'+
    '<p class="detail-quote-source" id="holding-roll-note" hidden>Roll model uses all current shares in the selected account, assuming existing calls are closed. Premiums exclude the cost to close those calls. Pinning is disabled.</p>'+
    '<p class="detail-quote-source" data-pin-status role="status" hidden></p>'+
    '<p class="detail-quote-source" role="status"></p>'+
    '<fieldset class="covered-call-matrix"><legend>Call alternatives</legend>'+
    '<div class="covered-call-matrix-actions"><button type="submit" form="holding-call-controls" name="browseCalls" class="refresh-btn">Load alternatives</button>'+
    '<div class="covered-call-matrix-metrics" role="group" aria-label="Matrix cell value">'+
    '<button type="button" class="refresh-btn" data-call-metric="premium" aria-pressed="true">Premium</button>'+
    '<button type="button" class="refresh-btn" data-call-metric="income" aria-pressed="false">Income</button>'+
    '<button type="button" class="refresh-btn" data-call-metric="yield" aria-pressed="false">Yield</button></div>'+
    '<span data-call-metric-note>Bid premium per 100-share contract</span>'+
    '<div class="covered-call-matrix-selection-actions" role="group" aria-label="Selected call actions">'+
    '<div class="covered-call-alternatives-actions" role="group" aria-labelledby="covered-call-alternatives-label">'+
    '<span id="covered-call-alternatives-label">Alternatives</span>'+
    '<button type="button" form="holding-call-controls" name="allComparisons" class="refresh-btn" disabled>All</button>'+
    '<button type="button" form="holding-call-controls" name="chooseComparisons" class="refresh-btn" aria-pressed="false" disabled>Select</button></div>'+
    '<button type="button" form="holding-call-controls" name="compareCalls" class="refresh-btn covered-call-compare-button" disabled>Compare</button>'+
    '<button type="button" form="holding-call-controls" name="focusCall" class="refresh-btn" disabled>Focus selected call</button>'+
    '<button type="button" form="holding-call-controls" name="pinCall" class="refresh-btn" disabled>Pin call</button>'+
    '<button type="button" form="holding-call-controls" name="unpinCall" class="refresh-btn" disabled>Unpin call</button>'+
    '</div></div><p class="detail-quote-source" data-comparison-status role="status" hidden></p>'+
    '<div class="covered-call-matrix-scroll" role="region" aria-label="Call alternatives matrix" tabindex="0" hidden></div></fieldset>';
  const form=panel.querySelector('form'),status=panel.querySelector('[role="status"]:not([data-pin-status])'),fields=form.elements;
  const pinStatus=panel.querySelector('[data-pin-status]');
  const matrix=panel.querySelector('.covered-call-matrix');
  const matrixScroll=panel.querySelector('.covered-call-matrix-scroll');
  const comparisonStatus=panel.querySelector('[data-comparison-status]');
  const comparisonPanel=$('#covered-call-comparison');
  const comparisonContent=$('#covered-call-comparison-content');
  const comparisonPinStatus=$('#covered-call-comparison-pin-status');
  comparisonPinStatus.textContent='';
  const analysisPanel=$('#selected-call-analysis');
  const coverageChoices=[...$('#detail-holding-prices').querySelectorAll('[name="holding-cover-choice"]')];
  const modelingRoll=()=>Boolean(fields.modelRoll?.checked);
  const assumingHundred=()=>Boolean(fields.assumeHundred?.checked);
  const modelingOnly=()=>modelingRoll()||assumingHundred();
  const eligibleHoldings=()=>assumingHundred()?assumeHoldings:modelingRoll()?rollHoldings:availableHoldings;
  function disableCoverageChoices(disabled){
    coverageChoices.forEach(choice=>{choice.disabled=disabled||!eligibleHoldings().some(holding=>holding.account===choice.value);});
  }
  for(const choice of coverageChoices){
    choice.addEventListener('change',()=>{
      const index=holdings.findIndex(holding=>holding.account===choice.value);
      if(index===-1||!eligibleHoldings().includes(holdings[index]))return;
      fields.account.value=String(index);
      updateInputs();
    });
  }
  let selectedPin=null,financingHolding=null,pinPending=false;
  let chainPromise=null,chainRequestedAt=0,chainData=null;
  let alternatives=[],matrixMetric='premium',choosingComparisons=false;
  const comparisonKeys=new Set();
  let comparisonSort=defaultCoveredCallSort;
  const selectedHolding=()=>fields.account.value===''?null:holdings[Number(fields.account.value)];
  const currentPin=()=>pinnedCalls.get(symbol+':'+selectedHolding()?.account)??null;
  const financing=()=>[fields.apr.disabled?0:Number(fields.apr.value),fields.financed.disabled?0:Number(fields.financed.value)];
  function revealSelectedAlternative(focus=false){
    const button=matrixScroll.querySelector('[data-call-alternative][data-comparison-alternative="false"][aria-pressed="true"]');
    if(!button||matrixScroll.hidden)return;
    const bounds=matrixScroll.getBoundingClientRect();
    const cell=button.getBoundingClientRect();
    const header=matrixScroll.querySelector('thead');
    const left=bounds.left+matrixScroll.clientLeft+header.rows[0].cells[0].offsetWidth;
    const top=bounds.top+matrixScroll.clientTop+header.offsetHeight;
    const right=bounds.left+matrixScroll.clientLeft+matrixScroll.clientWidth;
    const bottom=bounds.top+matrixScroll.clientTop+matrixScroll.clientHeight;
    // Scroll this grid alone, allowing for its sticky strike and expiration headers.
    if(cell.left<left||cell.right>right)matrixScroll.scrollLeft+=(cell.left+cell.right-left-right)/2;
    if(cell.top<top||cell.bottom>bottom)matrixScroll.scrollTop+=(cell.top+cell.bottom-top-bottom)/2;
    if(focus)button.focus({preventScroll:true});
  }
  function renderAlternatives(reveal=true){
    if(matrixScroll.hidden)return;
    matrixScroll.innerHTML=holdingCallMatrixMarkup(alternatives,matrixMetric,selectedPin,comparisonKeys,choosingComparisons);
    if(reveal)revealSelectedAlternative();
  }
  function closeComparison(){
    comparisonPanel.hidden=true;
    comparisonContent.replaceChildren();
    comparisonPinStatus.textContent='';
    analysisPanel.hidden=false;
  }
  function updateComparisonControls(){
    fields.allComparisons.disabled=!selectedPin||alternatives.length<2;
    fields.chooseComparisons.disabled=!selectedPin;
    fields.chooseComparisons.setAttribute('aria-pressed',String(choosingComparisons));
    fields.compareCalls.disabled=!selectedPin||!comparisonKeys.size;
    fields.compareCalls.textContent=comparisonKeys.size?'Compare ('+comparisonKeys.size+')':'Compare';
    comparisonStatus.hidden=!choosingComparisons&&!comparisonKeys.size;
    const count=comparisonKeys.size>callComparisonLimit?String(comparisonKeys.size):
      comparisonKeys.size+' of '+callComparisonLimit;
    comparisonStatus.textContent=count+' alternatives selected.'+
      (choosingComparisons?' Tap an unmarked cell to add it, or a blue cell to make it the selected call.':'');
  }
  function clearComparison(){
    choosingComparisons=false;
    comparisonKeys.clear();
    comparisonSort=defaultCoveredCallSort;
    closeComparison();
    updateComparisonControls();
  }
  fields.allComparisons.addEventListener('click',()=>{
    const selectedKey=callComparisonKey(selectedPin);
    comparisonKeys.clear();
    for(const {call} of alternatives){
      const key=callComparisonKey(call);
      if(key!==selectedKey)comparisonKeys.add(key);
    }
    updateComparisonControls();
    renderAlternatives(false);
    if(!comparisonPanel.hidden)renderComparison();
  });
  fields.chooseComparisons.addEventListener('click',()=>{
    choosingComparisons=!choosingComparisons;
    updateComparisonControls();
    renderAlternatives(false);
  });
  function renderComparison(){
    const baseline=alternatives.find(({call})=>selectedPin&&callComparisonKey(call)===callComparisonKey(selectedPin));
    const entries=alternatives.filter(({call})=>comparisonKeys.has(callComparisonKey(call)));
    if(!baseline||!entries.length){closeComparison();return false;}
    const scrollLeft=comparisonContent.querySelector('.covered-call-comparison-scroll')?.scrollLeft??0;
    const pin=currentPin();
    const accountPin=pin?.account===selectedHolding()?.account?pin:null;
    comparisonContent.innerHTML=coveredCallComparisonMarkup([baseline,...entries],comparisonSort,accountPin,pinPending||modelingRoll());
    comparisonContent.querySelector('.covered-call-comparison-scroll').scrollLeft=scrollLeft;
    analysisPanel.hidden=true;
    comparisonPanel.hidden=false;
    return true;
  }
  fields.compareCalls.addEventListener('click',()=>{
    choosingComparisons=false;
    updateComparisonControls();
    renderAlternatives(false);
    if(renderComparison())comparisonPanel.querySelector('h3').focus();
  });
  function orderComparison(key,reverse){
    comparisonSort={key,ascending:reverse?!comparisonSort.ascending:Boolean(coveredCallSortColumns[key]?.ascending)};
    renderComparison();
  }
  comparisonContent.onchange=event=>{
    if(!event.target.matches('[data-call-order]'))return;
    orderComparison(event.target.value,false);
    comparisonContent.querySelector('[data-call-order]').focus({preventScroll:true});
  };
  comparisonContent.onclick=async event=>{
    const header=event.target.closest('[data-call-sort]');
    const reverse=event.target.closest('[data-reverse-call-order]');
    if(header||reverse){
      const key=header?.dataset.callSort??comparisonSort.key;
      orderComparison(key,key===comparisonSort.key);
      const selector=header?'[data-call-sort="'+key+'"]':'[data-reverse-call-order]';
      comparisonContent.querySelector(selector).focus({preventScroll:true});
      return;
    }
    const pinButton=event.target.closest('[data-pin-comparison]');
    if(pinButton){
      const holding=selectedHolding();
      const entry=alternatives.find(({call})=>callComparisonKey(call)===pinButton.dataset.pinComparison);
      if(!holding||!entry||pinButton.getAttribute('aria-disabled')==='true'||matrix.disabled)return;
      const previousPin=currentPin();
      const saved=await changePin({account:holding.account,expiry:entry.call.expiry,strike:entry.call.strike},false);
      if(!saved||view!==expectedMoveView)return;
      if(callComparisonKey(entry.call)!== (selectedPin&&callComparisonKey(selectedPin))){
        if(previousPin?.account===holding.account&&alternatives.some(({call})=>callComparisonKey(call)===callComparisonKey(previousPin))){
          comparisonKeys.add(callComparisonKey(previousPin));
        }
        selectAlternative(entry,'Pinned from the call comparison.',true);
        pinStatus.hidden=false;
      }
      if(view===expectedMoveView&&!comparisonPanel.hidden){
        [...comparisonContent.querySelectorAll('[data-pin-comparison]')]
          .find(button=>button.dataset.pinComparison===pinButton.dataset.pinComparison)?.focus({preventScroll:true});
      }
      return;
    }
    const button=event.target.closest('[data-remove-comparison]');
    if(!button||!comparisonKeys.delete(button.dataset.removeComparison))return;
    updateComparisonControls();
    renderAlternatives(false);
    if(renderComparison())comparisonContent.querySelector('[data-remove-comparison]').focus();
    else fields.chooseComparisons.focus();
  };
  $('#close-call-comparison').onclick=()=>{
    closeComparison();
    fields.compareCalls.focus();
  };
  matrix.querySelector('.covered-call-matrix-metrics').addEventListener('click',event=>{
    const button=event.target.closest('[data-call-metric]');
    if(!button||matrix.disabled)return;
    matrixMetric=button.dataset.callMetric;
    for(const toggle of matrix.querySelectorAll('[data-call-metric]')){
      toggle.setAttribute('aria-pressed',String(toggle===button));
    }
    matrix.querySelector('[data-call-metric-note]').textContent={
      premium:'Bid premium per 100-share contract',
      income:'Bid premium × available quoted contracts',
      yield:'Bid premium ÷ recorded cost of 100 shares',
    }[matrixMetric];
    renderAlternatives();
  });
  function updateAlternatives(){
    const holding=selectedHolding();
    matrixScroll.hidden=!chainData||!holding||!form.checkValidity();
    if(matrixScroll.hidden){alternatives=[];return;}
    alternatives=eligibleHoldingCalls(chainData.calls,holding,quote,...financing(),modelingRoll(),assumingHundred());
    renderAlternatives();
  }
  function selectAlternative(entry,reason,swap=false){
    const holding=selectedHolding();
    const previous=selectedPin;
    const keepComparison=swap&&!comparisonPanel.hidden;
    const {call,...economics}=entry;
    const expirations=chainData.expirations;
    const expirationWindow={first:expirations[0],last:expirations.at(-1)};
    renderSelectedCall({...call,source:chainData.source,holding_recommendation:{...economics,account:holding.account},expirationWindow});
    selectedPin={account:holding.account,expiry:call.expiry,strike:call.strike};
    fields.pinCall.disabled=modelingRoll();
    fields.focusCall.disabled=false;
    pinStatus.hidden=true;
    comparisonKeys.delete(callComparisonKey(call));
    if(swap&&previous)comparisonKeys.add(callComparisonKey(previous));
    updateComparisonControls();
    renderAlternatives(false);
    if(keepComparison)renderComparison();
    status.textContent=(chainData.source==='tradier_sandbox'?'Delayed quotes · ':'')+
      '$'+fmt(call.strike)+' call · '+call.expiry+' · '+entry.contracts+' contract(s) · '+
      (entry.earnings_target===null?'Current-price reference $':'Earnings-based expiry scenario $')+fmt(entry.forecast_share_price)+
      ' · Gross premium $'+fmt(call.bid*100)+'/contract'+
      ' · Interest $'+fmt(entry.interest_per_share)+'/share · Net weekly premium $'+fmt(entry.weekly_net_per_share*100)+'/contract'+
      ' · Net assignment proceeds $'+fmt(entry.assignment_proceeds_per_share)+'/share'+
      ' · Scenario P/L $'+fmt(entry.scenario_pl_per_share*100)+'/contract. '+reason+' Shares retain downside risk.';
    revealSelectedAlternative(!keepComparison);
  }
  matrixScroll.addEventListener('click',event=>{
    const button=event.target.closest('[data-call-alternative]');
    if(!button||matrix.disabled||view!==expectedMoveView||!form.reportValidity())return;
    const entry=alternatives[Number(button.dataset.callAlternative)];
    if(!entry)return;
    const key=callComparisonKey(entry.call);
    const swap=comparisonKeys.has(key);
    if(swap||!choosingComparisons){
      selectAlternative(entry,swap?'Swapped with the previously selected call.':'Selected from call alternatives.',swap);
      return;
    }
    if(key===callComparisonKey(selectedPin))return;
    if(comparisonKeys.size>=callComparisonLimit){
      comparisonStatus.textContent=callComparisonLimit+' alternatives selected. Open Compare to remove one.';
      return;
    }
    comparisonKeys.add(key);
    closeComparison();
    updateComparisonControls();
    renderAlternatives(false);
    matrixScroll.querySelector('[data-call-alternative="'+Number(button.dataset.callAlternative)+'"]')?.focus({preventScroll:true});
  });
  function updateInputs(){
    selectedPin=null;
    clearComparison();
    fields.pinCall.disabled=true;
    fields.focusCall.disabled=true;
    pinStatus.hidden=true;
    fields.unpinCall.disabled=!currentPin();
    const holding=selectedHolding();
    coverageChoices.forEach(choice=>{choice.checked=choice.value===holding?.account;});
    for(const button of form.querySelectorAll('[type="submit"]'))button.disabled=!holding;
    fields.browseCalls.disabled=!holding;
    window.stockQuoteContext.holdingStrikeFloor=Number(holding?.share_price)||0;
    const margin=holding?.account==='Fidelity Brokerage';
    if(margin&&financingHolding!==holding){
      fields.financed.value=String(Number(holding.share_price)/2);
      financingHolding=holding;
    }
    for(const field of panel.querySelectorAll('[data-margin]'))field.hidden=!margin;
    for(const input of [fields.apr,fields.financed]){
      input.disabled=!margin;
      input.required=margin;
    }
    renderSelectedCall();
    updateAlternatives();
    status.textContent=!holding?'No holding in this view has 100 confirmed available shares.':(margin?'Borrowed per share defaults to 50% of the recorded share price. Edit it to use a different amount, or enter 0 for cash funding. The planning APR defaults to 12.5%.':'Cash account. No margin interest is included.');
  }
  form.addEventListener('input',event=>{
    if(event.target===fields.savedCall)return;
    if(event.target===fields.modelRoll||event.target===fields.assumeHundred){
      if(event.target.checked){
        const other=event.target===fields.modelRoll?fields.assumeHundred:fields.modelRoll;
        if(other)other.checked=false;
      }
      const previous=selectedHolding();
      const eligible=eligibleHoldings();
      fields.account.innerHTML=accountOptions(eligible);
      if(eligible.includes(previous))fields.account.value=String(holdings.indexOf(previous));
      panel.querySelector('#holding-roll-note').hidden=!modelingRoll();
      panel.querySelector('#holding-assume-note').hidden=!assumingHundred();
      disableCoverageChoices(false);
    }
    updateInputs();
  });
  disableCoverageChoices(false);
  updateInputs();
  fields.useSavedCall?.addEventListener('click',async()=>{
    const index=Number(fields.savedCall?.value||0);
    let call=savedCalls()[index];
    if(!call)return;
    const controls=Array.from(fields).filter(field=>!field.disabled);
    controls.forEach(field=>{field.disabled=true});
    disableCoverageChoices(true);
    matrix.disabled=true;
    try{
      if(call.error){
        status.textContent='Loading saved call quote…';
        await refreshPinnedQuotes();
        if(view!==expectedMoveView)return;
        call=savedCalls()[index];
      }
      selectedPin=null;
      clearComparison();
      renderAlternatives(false);
      pinStatus.hidden=true;
      const holding=holdings.find(row=>row.account===call.recordedCall.account);
      window.stockQuoteContext.holdingStrikeFloor=Number(holding?.share_price)||0;
      renderSelectedCall(call);
      status.textContent='Saved call · '+(call.recordedCall.account||'No account')+' · $'+fmt(call.strike)+' · '+call.expiry+
        (call.recordedCall.quantity==null?'':' · '+call.recordedCall.quantity+' contract(s)')+
        (call.recordedCall.premium==null?'':' · Recorded premium $'+fmt(call.recordedCall.premium))+
        (call.error?' · '+call.error:'');
    }finally{
      controls.forEach(field=>{field.disabled=false});
      fields.pinCall.disabled=!selectedPin||modelingRoll();
      fields.focusCall.disabled=!selectedPin;
      updateComparisonControls();
      matrix.disabled=false;
      disableCoverageChoices(false);
    }
  });
  async function changePin(pin,remove){
    if(!pin||matrix.disabled||(!remove&&modelingRoll()))return;
    pinPending=true;
    comparisonContent.querySelectorAll('[data-pin-comparison]').forEach(button=>{button.disabled=true;});
    const showPinStatus=message=>{
      pinStatus.textContent=message;
      if(view===expectedMoveView&&!comparisonPanel.hidden)comparisonPinStatus.textContent=message;
    };
    const controls=Array.from(fields).filter(field=>!field.disabled);
    controls.forEach(field=>{field.disabled=true});
    disableCoverageChoices(true);
    matrix.disabled=true;
    pinStatus.hidden=false;
    showPinStatus(remove?'Removing pinned call…':'Saving pinned call…');
    try{
      const response=await fetch('/options/api/pinned-calls/'+encodeURIComponent(symbol),{
        method:remove?'DELETE':'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(remove?pin:{...pin,assume_hundred:assumingHundred()})
      });
      const result=await response.json().catch(()=>null);
      if(!response.ok)throw Error(typeof result?.detail==='string'?result.detail:'Could not update the pinned call.');
      const key=symbol+':'+pin.account;
      updatedPins.add(key);
      if(remove){
        pinnedCalls.delete(key);
        pinnedQuotes.delete(key);
      }else{
        pinnedCalls.set(key,result);
        void refreshPinnedQuotes();
      }
      renderRows();
      showPinStatus(remove?'Call unpinned for '+symbol+'.':'Pinned to the first row for '+symbol+'.');
      return true;
    }catch(error){
      showPinStatus(error.message);
      return false;
    }finally{
      pinPending=false;
      controls.forEach(field=>{field.disabled=false});
      matrix.disabled=false;
      disableCoverageChoices(false);
      fields.unpinCall.disabled=!currentPin();
      if(view===expectedMoveView&&!comparisonPanel.hidden)renderComparison();
    }
  }
  fields.focusCall.addEventListener('click',()=>revealSelectedAlternative(true));
  fields.pinCall.addEventListener('click',()=>changePin(selectedPin,false));
  fields.unpinCall.addEventListener('click',()=>changePin(currentPin(),true));
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    const browse=event.submitter===fields.browseCalls;
    const ranking=holdingCallRankings[event.submitter?.value]??holdingCallRankings.weekly;
    const holding=selectedHolding();
    if(!holding)return;
    const coverageMessage=coveredCallCoverageMessage(holding);
    if(!modelingOnly()&&coverageMessage){
      status.textContent=coverageMessage;
      return;
    }
    selectedPin=null;
    clearComparison();
    fields.pinCall.disabled=true;
    fields.focusCall.disabled=true;
    pinStatus.hidden=true;
    matrixScroll.hidden=true;
    renderSelectedCall();
    const controls=Array.from(fields).filter(field=>!field.disabled);
    controls.forEach(field=>{field.disabled=true});
    disableCoverageChoices(true);
    matrix.disabled=true;
    status.textContent='Checking all listed standard calls…';
    let loaded=false;
    try{
      if(browse||Date.now()-chainRequestedAt>60000)chainPromise=null;
      if(!chainPromise)chainRequestedAt=Date.now();
      chainPromise??=fetch('/options/api/chain/'+encodeURIComponent(symbol)+'?all_calls=true').then(async response=>{
        if(!response.ok)throw Error('Full option chain is temporarily unavailable.');
        const data=await response.json();
        if(data.source==='demo')throw Error('Call alternatives require market option quotes.');
        const calls=[...new Map(data.rows.flatMap(row=>[row,...(row.alternative_calls||[])])
          .filter(row=>!row.error).map(call=>[call.expiry+' '+call.strike,call])).values()];
        return {source:data.source,calls,expirations:[...new Set(calls.map(call=>call.expiry))].sort()};
      });
      const data=await chainPromise;
      if(view!==expectedMoveView)return;
      chainData=data;
      loaded=true;
    }catch(error){
      chainPromise=null;
      chainData=null;
      if(view===expectedMoveView)status.textContent=error.message;
    }finally{
      controls.forEach(field=>{field.disabled=false});
      matrix.disabled=false;
      disableCoverageChoices(false);
    }
    if(!loaded)return;
    fields.browseCalls.textContent='Refresh premiums';
    updateAlternatives();
    const best=bestHoldingCall(alternatives,ranking.score);
    if(!best){
      status.textContent='No eligible covered calls for this holding and financing.';
      return;
    }
    if(browse){
      status.textContent='Choose a premium to view and pin its call.';
    }else{
      selectAlternative(best,ranking.description+
        ' among calls meeting the strike and cost floors.');
    }
  });
}

const quoteSignInLink='<a href="/options/login">Sign in again</a> to load current quotes.';

async function fetchQuoteData(path){
  const response=await fetch(path);
  const data=await response.json().catch(()=>null);
  if(!response.ok||!data){
    const error=new Error(typeof data?.detail==='string'?data.detail:'Quote data is unavailable.');
    error.status=response.status;
    throw error;
  }
  return data;
}

function renderExpectedMove(call){
  const panel=$('#detail-expected-move');
  const selectedExpiry=call&&!call.error?call.expiry:null;
  const savedStrike=call?.recordedCall?call.strike:null;
  const data=selectedExpiry&&expiryMove?.expiry===selectedExpiry&&expiryMove.savedStrike===savedStrike?expiryMove.data:null;
  const row=data?.ranges?.find(item=>item.expiry===selectedExpiry&&item.days===item.expiry_days);
  const header='<div class="expected-move-head"><h3>Options-implied range</h3></div>';
  let timeline='';
  if(selectedExpiry&&call.expirationWindow){
    const {first,last}=call.expirationWindow;
    const span=Date.parse(last)-Date.parse(first);
    const position=span>0?100*(Date.parse(selectedExpiry)-Date.parse(first))/span:50;
    timeline='<div class="expiration-timeline"><b>Selected expiry '+safe(selectedExpiry)+' · '+Number(call.dte)+' days out</b>'+
      '<div class="expected-move-track" aria-hidden="true"><i class="expected-move-strike" style="left:'+position.toFixed(2)+'%"></i></div>'+
      '<div class="expiration-timeline-dates"><span>Earliest '+safe(first)+'</span><span>Latest '+safe(last)+'</span></div></div>';
  }
  if(!row){
    const message=!selectedExpiry?'Select a call to see the ±1 standard deviation range through expiration.':
      Number(call.dte)===0?'The range is unavailable for a same-day expiration.':
      !data?'Loading option quotes…':
      data.signIn?quoteSignInLink:
      data.source==='demo'?'Requires market option quotes.':
      data.error?'Options data is temporarily unavailable.':savedStrike?'No usable quote for the saved call or near-the-money pair for '+safe(selectedExpiry)+'.':'No recent near-the-money call and put quotes for '+safe(selectedExpiry)+'.';
    panel.innerHTML=header+timeline+'<p>'+message+'</p>';
  }else{
    const money=value=>'$'+fmt(value);
    const strike=call&&!call.error&&Number(call.strike)>0?Number(call.strike):null;
    const bid=call&&!call.error&&Number(call.bid)>0?Number(call.bid):null;
    const quoteLast=Number(window.stockQuoteContext?.quote?.price);
    const last=quoteLast>0?quoteLast:row.spot;
    const lastLabel=quoteLast>0?'Last price':'Stock reference';
    const recorded=Number(window.stockQuoteContext?.holdingStrikeFloor)||null;
    const prices=[row.lower,row.upper,last,strike,recorded].filter(value=>value!==null);
    const min=Math.min(...prices);
    const max=Math.max(...prices,min+.01);
    const legend=(kind,label,value)=>'<span><i class="expected-move-key-'+kind+'" aria-hidden="true"></i>'+label+' <b>'+money(value)+'</b></span>';
    const position=value=>Math.min(100,Math.max(0,100*(value-min)/(max-min))).toFixed(2)+'%';
    const marker=(name,value)=>'<i class="expected-move-'+name+'" style="left:'+position(value)+'"></i>';
    const expiry=call?.expiry?' · expires '+safe(call.expiry):'';
    const premium=bid===null?'Current bid unavailable':money(bid)+' bid per share · '+money(bid*100)+' per standard contract';
    const cushion=bid===null||row.expiry!==call?.expiry||row.days!==row.expiry_days?'':' · '+money(Math.max(0,row.spot-row.lower-bid))+' per share of modeled downside remains after the bid credit';
    panel.innerHTML=header+timeline+
      '<div class="expected-move-figures"><div><small>Lower</small><b>'+money(row.lower)+'</b></div><div><small>Stock reference</small><b>'+money(row.spot)+'</b></div><div><small>Upper</small><b>'+money(row.upper)+'</b></div></div>'+
      '<div class="expected-move-track" aria-hidden="true"><i class="expected-move-band" style="left:'+position(row.lower)+';right:'+(100-parseFloat(position(row.upper)))+'%"></i>'+marker('spot',last)+(recorded===null?'':marker('recorded',recorded))+(strike===null?'':marker('strike',strike))+'</div>'+
      '<div class="expected-move-legend">'+legend('spot',lastLabel,last)+(recorded===null?'':legend('recorded','Recorded share price',recorded))+(strike===null?'':legend('strike','Call strike',strike))+'</div>'+
      '<p><b>±'+fmt(row.move_pct)+'%</b> over '+row.days+' DTE (calendar days) · one standard deviation</p>'+
      (strike===null?'':'<p class="expected-move-call"><b>Selected call strike '+money(strike)+'</b>'+expiry+' · '+premium+cushion+'</p>')+
      '<p><b>Lower and Upper</b> are the modeled downside and upside prices at the selected call’s expiration. '+
      'Under the normal-return model, about 68% of ending prices fall within this one-standard-deviation range. Actual prices can finish outside it.</p>'+
      '<p class="expected-move-note">'+(data.source==='tradier_sandbox'?'Tradier sandbox · delayed. ':'Tradier. ')+
      'Uses '+fmt(row.iv_pct)+'% annualized implied volatility from the '+money(row.iv_strike)+(row.method.startsWith('saved_call_')?' saved call expiring ':' call and put expiring ')+safe(row.expiry)+' ('+row.expiry_days+' days). '+
      (row.method==='saved_call_mid'?'Volatility estimated from the saved call’s bid/ask midpoint assuming zero interest and dividends.':row.method==='paired_mids'?'Volatility estimated from bid/ask midpoints.':'')+'</p>';
  }

}

async function loadExpiryMove(symbol,expiry,savedStrike,view){
  const request={expiry,savedStrike,data:null};
  const query=new URLSearchParams({expiry});
  if(savedStrike!==null)query.set('saved_strike',savedStrike);
  expiryMove=request;
  try{
    request.data=await fetchQuoteData('/options/api/expected-move/'+encodeURIComponent(symbol)+'?'+query);
  }catch(error){
    request.data={error:true,signIn:error.status===401};
  }
  if(view===expectedMoveView&&expiryMove===request&&window.stockQuoteContext?.call?.expiry===expiry){
    renderExpectedMove(window.stockQuoteContext?.call);
  }
}

function renderSelectedCall(call){
  const x=hasAnalyzableCallData(call)?call:null;
  const context=window.stockQuoteContext;
  if(context)context.call=x;
  const details=$('#selected-call-details');
  details.hidden=!x;
  $('#covered-call-comparison').hidden=true;
  $('#covered-call-comparison-content').replaceChildren();
  $('#selected-call-analysis').hidden=false;
  $('#call-analyze-btn').disabled=!x;
  $('#call-analyze-btn').textContent='✦ Analyze call';
  $('#call-analysis-status').textContent=x?'Uses current-source research and OpenAI API credits.':'';
  $('#call-analysis-results').hidden=true;
  $('#call-analysis-details').replaceChildren();
  $('#call-analysis-sources').replaceChildren();
  if(!x){
    expiryMove=null;
    $('#detail-expected-move').replaceChildren();
    $('#detail-content').replaceChildren();
    const flow=$('#detail-options-flow-content');
    if(flow){
      delete flow.dataset.scope;
      flow.textContent='Select a call to see options volume at its expiration.';
    }
    return;
  }
  const savedStrike=x.recordedCall?x.strike:null;
  if(Number(x.dte)!==0&&(expiryMove?.expiry!==x.expiry||expiryMove.savedStrike!==savedStrike||expiryMove.data?.error)){
    void loadExpiryMove(context.symbol,x.expiry,savedStrike,expectedMoveView);
  }
  renderExpectedMove(x);
  void loadOptionsFlow(context.symbol,x.expiry);
  const source=x.source||context.quote?.source;
  const sourceLabel=source==='tradier_sandbox'?'Tradier sandbox option quote · May be delayed':
    source==='demo'?'Illustrative option quote':'Tradier option quote';
  $('#detail-content').innerHTML=
    '<div class="detail-call-block">'+
      '<div><small>Call strike</small><b>$'+fmt(x.strike)+'</b></div>'+
      '<div><small>Expiration date</small><b>'+safe(x.expiry)+'</b></div>'+
      '<div><small>Days to expiration</small><b>'+Number(x.dte)+' days</b></div>'+
      '<div><small>Call bid / ask</small><b>$'+fmt(x.bid)+' / $'+fmt(x.ask)+'</b></div>'+
      '<div><small>Bid yield</small><b>'+fmt(x.premium_yield)+'%</b></div>'+
      '<div><small>Delta / IV</small><b>'+fmt(x.delta,2)+' / '+fmt(x.iv,1)+'%</b></div>'+
      '<div><small>Bid / ask size</small><b>'+Number(x.bid_size||0).toLocaleString()+' / '+Number(x.ask_size||0).toLocaleString()+'</b></div>'+
      '<div><small>Open interest / volume</small><b>'+Number(x.open_interest||0).toLocaleString()+' / '+Number(x.volume||0).toLocaleString()+'</b></div>'+
      '<div><small>Quote timestamp</small><b>'+safe(quoteTimestamp(x.quote_time))+'</b></div>'+
      '<p class="detail-quote-source">'+safe(sourceLabel)+'</p>'+
    '</div>';
}
function metricDot(status='neutral'){
  return '<i class="metric-dot '+status+'" role="img" aria-label="'+status+'" title="'+status+'"></i>';
}
function quoteCell(label,value,kind='price',hint=''){
  let shown='—';
  if(value!==null&&value!==undefined&&value!==''&&Number.isFinite(Number(value))){
    const n=Number(value),abs=Math.abs(n);
    const compact=abs>=1e12?fmt(abs/1e12,2)+'T':abs>=1e9?fmt(abs/1e9,2)+'B':abs>=1e6?fmt(abs/1e6,2)+'M':fmt(abs,2);
    shown=kind==='price'?'$'+fmt(n):kind==='percent'?changeText(n,'%'):kind==='percentvalue'?fmt(n,2)+'%':kind==='shares'?compact+' shares':kind==='change'?changeText(n,'$'):kind==='marketcap'?'$'+(abs>=1e12?fmt(abs/1e12,2)+'T':abs>=1e9?fmt(abs/1e9,2)+'B':abs>=1e6?fmt(abs/1e6,2)+'M':fmt(n,0)):kind==='money'?(n<0?'−':'')+'$'+compact:kind==='mspr'?(n<0?'−':n>0?'+':'')+fmt(abs):kind==='margin'?fmt(n,2)+'%':kind==='ratio'?fmt(n,2)+'x':Math.round(n).toLocaleString('en-US');
  }
  const cls=kind==='change'||kind==='percent'||kind==='mspr'?changeClass(value):(kind==='money'||kind==='margin')&&Number(value)<0?'negative':'';
  const title=hint?' title="'+safe(hint)+'"':'';
  const status=['margin','change','percent','mspr'].includes(kind)||label==='Earnings / share (TTM)'
    ? changeClass(value)||'neutral' : 'neutral';
  return '<div class="detail-quote-stat"'+title+'><span>'+metricDot(status)+label+'</span><b class="'+cls+'">'+shown+'</b></div>';
}
function earningsValuation(quote, prior, next){
  const price=Number(quote.price),priorActual=Number(prior?.eps_actual ?? NaN),nextEstimate=Number(next?.eps_estimate ?? NaN);
  const history=Array.isArray(quote.earnings_history)?quote.earnings_history:[];
  const suppliedNtm=quote.next_twelve_month_eps;
  let ntm=suppliedNtm===null||suppliedNtm===undefined||suppliedNtm===''?Number.NaN:Number(suppliedNtm),ntmMethod=quote.next_twelve_month_eps_method||'four quarterly consensus estimates';
  if(!Number.isFinite(ntm)&&history.length>=4&&Number.isFinite(Number(quote.earnings_per_share))&&Number.isFinite(Number(history[history.length-1]?.eps_actual))&&Number.isFinite(nextEstimate)){
    ntm=Number(quote.earnings_per_share)-Number(history[history.length-1].eps_actual)+nextEstimate;
    ntmMethod='TTM EPS less the oldest quarter plus the next-quarter estimate';
  }
  if(!Number.isFinite(ntm)&&Number.isFinite(nextEstimate)){
    ntm=nextEstimate*4;
    ntmMethod='next-quarter estimate annualized; lower-confidence fallback';
  }
  if(price>0&&priorActual>0&&nextEstimate>0&&ntm>0){
    const currentForwardPe=price/ntm,trailingPe=Number(quote.price_earnings_ratio);
    const reasonableForwardPe=Number.isFinite(trailingPe)&&trailingPe>0?Math.max(currentForwardPe*.85,Math.min(trailingPe,currentForwardPe*1.10)):currentForwardPe*1.10;
    const constantMultiple=price*(nextEstimate/priorActual);
    const central=ntm*reasonableForwardPe;
    return {price, ntm, ntmMethod, reasonableForwardPe, constantMultiple, central};
  }
  return null;
}
function renderEarningsEvents(quote={}){
  const prior=quote.prior_earnings&&typeof quote.prior_earnings==='object'?quote.prior_earnings:null;
  const next=quote.next_earnings&&typeof quote.next_earnings==='object'?quote.next_earnings:null;
  const dateLabel=value=>value?new Date(value+'T00:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}):'Unavailable';
  const amount=(value,unit='$')=>{
    if(value===null||value===undefined||value===''||!Number.isFinite(Number(value)))return 'Unavailable';
    const number=Number(value);
    return (number<0?'−':'')+unit+Math.abs(number).toFixed(2);
  };
  const row=(label,event,actual)=>'<div class="earnings-event"><b>'+label+'</b><span>'+dateLabel(event?.date)+'</span><span>EPS '+(actual?'actual ':'estimate ')+amount(actual?event?.eps_actual:event?.eps_estimate)+'</span>'+(actual&&event?.eps_estimate!==null&&event?.eps_estimate!==undefined?'<span>Estimate '+amount(event.eps_estimate)+'</span>':'')+'</div>';
  let cases='';
  const valuation=earningsValuation(quote,prior,next);
  if(valuation){
    const {price,ntm,ntmMethod,reasonableForwardPe,constantMultiple,central}=valuation;
    const targets=[
      ['Cautious',central*.92,'Central value less 8%'],
      ['Central',central,'NTM EPS '+amount(ntm)+' × '+reasonableForwardPe.toFixed(2)+'x forward P/E'],
      ['Optimistic',constantMultiple,'Current price × next EPS / prior actual EPS'],
      ['Strong beat',Math.max(constantMultiple*1.06,central*1.12),'Higher of optimistic +6% or central +12%'],
    ];
    const split=quote.upcoming_split&&typeof quote.upcoming_split==='object'?quote.upcoming_split:null;
    const splitFactor=Number(split?.factor);
    const splitApplies=Number.isFinite(splitFactor)&&splitFactor>0&&splitFactor!==1&&split?.date&&(!next?.date||split.date<=next.date);
    const ratio=value=>Number(value).toLocaleString('en-US',{maximumFractionDigits:3});
    const splitHeading=splitApplies?'<th>After split</th>':'';
    const splitCells=target=>splitApplies?'<td>'+amount(target/splitFactor)+'</td>':'';
    const symbol=String(quote.symbol||'').trim().toUpperCase();
    const targetCell=(target,label)=>symbol?'<button type="button" class="earnings-target-button '+(Number(target)<price?'below-last':'at-or-above-last')+'" data-symbol="'+safe(symbol)+'" data-target="'+Number(target).toFixed(4)+'" data-case="'+safe(label)+'" data-dashboard-action="openWeeklyTargetPath" aria-label="Open 13-week '+safe(label)+' target path for '+safe(symbol)+'">'+amount(target)+'</button>':amount(target);
    const splitNote=splitApplies?'<div class="earnings-split-note"><b>Split adjustment:</b> '+ratio(split.to_factor)+'-for-'+ratio(split.from_factor)+' on '+dateLabel(split.date)+'. Targets after that date are divided by '+ratio(splitFactor)+'.</div>':'';
    cases='<div class="earnings-cases"><h4>Next-quarter price scenarios</h4><div class="earnings-case-inputs">NTM EPS '+amount(ntm)+' · '+safe(ntmMethod)+' · reasonable forward P/E '+reasonableForwardPe.toFixed(2)+'x</div>'+splitNote+'<div class="earnings-cases-wrap"><table><thead><tr><th>Case</th><th>Method</th><th>'+(splitApplies?'Before split':'Price target')+'</th>'+splitHeading+'</tr></thead><tbody>'+targets.map(item=>'<tr><th>'+item[0]+'</th><td>'+item[2]+'</td><td>'+targetCell(item[1],item[0])+'</td>'+splitCells(item[1])+'</tr>').join('')+'</tbody></table></div><small>Select a price target to open its 13-week covered-call path. Mechanical valuation scenarios are not predictions or personalized trade instructions. EPS estimates, option premiums, and valuation multiples can change.</small></div>';
  }
  return '<section class="earnings-events"><h3>Earnings dates and EPS</h3><div class="earnings-events-grid">'+row('Prior reported',prior,true)+row('Next scheduled',next,false)+'</div><small><b>Applies to every ticker.</b> EPS amounts are per share. Price scenarios appear when current price, prior actual EPS, next-quarter EPS estimate, and usable NTM EPS are available; otherwise no target is inferred. Dates and estimates depend on company/Finnhub reporting.</small>'+cases+'</section>';
}
async function openWeeklyTargetPath(button){
  const symbol=String(button?.dataset?.symbol||'').trim().toUpperCase(),target=Number(button?.dataset?.target);
  if(!symbol||!Number.isFinite(target)||target<=0)return;
  const modal=$('#target-path-modal'),status=$('#target-path-status'),content=$('#target-path-content');
  $('#target-path-title').textContent=symbol+' - 13-WEEK COVERED-CALL PATH';
  $('#target-path-subtitle').textContent='Loading weekly call premiums for a $'+target.toFixed(2)+' target…';
  status.textContent='Retrieving listed expirations and call quotes…';
  content.innerHTML='<div class="loading">Building 13 weekly rows…</div>';
  modal.classList.add('open');
  try{
    const response=await fetch('/options/api/target-path/'+encodeURIComponent(symbol)+'?target='+encodeURIComponent(target),{credentials:'same-origin',cache:'no-store'});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Weekly target path is unavailable.');
    const rows=Array.isArray(data.rows)?data.rows:[],last=Number(data.last),returnedTarget=Number(data.target);
    const money=value=>Number.isFinite(Number(value))?'$'+Number(value).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}):'—';
    const dateText=value=>value?new Date(value+'T00:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC'}):'—';
    const source=data.source==='tradier_sandbox'?'Tradier sandbox · delayed':data.source==='tradier'?'Tradier quote':'Illustrative demo data';
    $('#target-path-subtitle').textContent='Last '+money(last)+' → target '+money(returnedTarget)+' · '+source;
    content.innerHTML='<div class="target-path-formula">Week N path price = last + N/13 × (target − last). Premium is the current bid for the nearest strike at the listed expiration closest to each 7-day interval.</div><div class="target-path-table-wrap"><table class="target-path-table"><thead><tr><th>Week</th><th>Path price</th><th>Nearest listed call</th><th>Call premium</th></tr></thead><tbody>'+rows.map(row=>{
      const error=row.error?'<small>'+safe(row.error)+'</small>':'';
      const call=row.strike!==null&&row.strike!==undefined?money(row.strike)+' C<br><small>'+dateText(row.expiry)+' · '+Number(row.dte||0)+' DTE</small>':error||'Unavailable';
      const premium=row.premium_per_contract!==null&&row.premium_per_contract!==undefined?'<b>'+money(row.premium_per_contract)+'</b><small>'+money(row.bid)+' bid/share · '+money(row.ask)+' ask</small>':error||'Unavailable';
      return '<tr><th><b>'+Number(row.week)+'</b><small>'+dateText(row.path_date)+'</small></th><td><b>'+money(row.projected_price)+'</b></td><td>'+call+'</td><td>'+premium+'</td></tr>';
    }).join('')+'</tbody></table></div><p class="target-path-warning">Premiums are present quote snapshots—not forecasts of future option value. Verify the contract, split adjustments, bid/ask spread, liquidity, earnings date, and assignment risk before acting.</p>';
    status.textContent=rows.length+' weekly rows · quotes retrieved '+new Date(data.as_of).toLocaleString('en-US',{timeZone:'America/Los_Angeles',dateStyle:'medium',timeStyle:'short'})+' PT';
  }catch(error){content.innerHTML='<p class="target-path-error">'+safe(error.message)+'</p>';status.textContent='Could not build the weekly target path.'}
}
function closeWeeklyTargetPath(){$('#target-path-modal').classList.remove('open')}
const earningsMonthFormat=new Intl.DateTimeFormat('en-US',{month:'long',timeZone:'UTC'});
const earningsMonthTitle=new Intl.DateTimeFormat('en-US',{month:'long',year:'numeric',timeZone:'UTC'});
const earningsMonthSelect=$('#earnings-month'),earningsYearInput=$('#earnings-year');
let earningsListView=false,earningsEvents=null,earningsMonth;
for(let month=0;month<12;month++){
  earningsMonthSelect.add(new Option(earningsMonthFormat.format(new Date(Date.UTC(2000,month,1))),String(month)));
}
function earningsTickerButton(event){
  const symbol=String(event.symbol||'').trim().toUpperCase();
  const ticker=safe(symbol);
  const held=state.watchlist.some(row=>row.symbol===symbol && Number(row.quantity)>0);
  return '<button type="button" class="earnings-stock-quote-btn'+(held?' is-held':'')+'" data-stock-symbol="'+ticker+
    '" aria-label="Open stock and call details for '+ticker+(held?', current holding':'')+'">'+ticker+'</button>';
}
function renderEarningsMonth(){
  const year=earningsMonth.getUTCFullYear(),month=earningsMonth.getUTCMonth();
  earningsMonthSelect.value=String(month);
  earningsYearInput.value=String(year);
  $('#earnings-prev-month').disabled=year===1900&&month===0;
  $('#earnings-next-month').disabled=year===9999&&month===11;
  $('#earnings-month-title').textContent=earningsMonthTitle.format(earningsMonth);
  const today=new Date();
  const days=new Map();
  const prefix=earningsMonth.toISOString().slice(0,7)+'-';
  for(const event of earningsEvents){
    if(!event.date?.startsWith(prefix))continue;
    const day=Number(event.date.slice(8,10));
    if(!days.has(day))days.set(day,[]);
    days.get(day).push(event);
  }
  const offset=(earningsMonth.getUTCDay()+6)%7;
  const length=new Date(Date.UTC(year,month+1,0)).getUTCDate();
  const weeks=[];
  for(let start=1-offset;start<=length;start+=7){
    const cells=Array.from({length:7},(_,column)=>{
      const day=start+column;
      if(day<1||day>length)return '<td></td>';
      const current=year===today.getFullYear()&&month===today.getMonth()&&day===today.getDate();
      return '<td'+(current?' class="earnings-current-day"':'')+'><time datetime="'+prefix+
        String(day).padStart(2,'0')+'"'+(current?' aria-current="date"':'')+'>'+day+'</time>'+
        '<div class="earnings-day-tickers">'+(days.get(day)||[]).map(earningsTickerButton).join('')+'</div></td>';
    });
    weeks.push('<tr>'+cells.join('')+'</tr>');
  }
  $('#earnings-month-days').innerHTML=weeks.join('');
  $('#earnings-month-empty').hidden=days.size>0;
}
function updateEarningsView(){
  $('#earnings-view-list').setAttribute('aria-pressed',String(earningsListView));
  $('#earnings-view-calendar').setAttribute('aria-pressed',String(!earningsListView));
  $('#earnings-report-content').hidden=!earningsListView||!earningsEvents;
  $('#earnings-month-view').hidden=earningsListView||!earningsEvents;
  $('#earnings-month-heading').hidden=earningsListView||!earningsEvents;
  $('.earnings-month-controls').hidden=earningsListView||!earningsEvents;
  if(!earningsListView&&earningsEvents)renderEarningsMonth();
}
function goToEarningsMonth(year,month){
  earningsMonth=new Date(Date.UTC(year,month,1));
  updateEarningsView();
}
function showCurrentEarningsMonth(){
  const today=new Date();
  goToEarningsMonth(today.getFullYear(),today.getMonth());
}
$('#earnings-view-list').onclick=()=>{earningsListView=true;updateEarningsView();};
$('#earnings-view-calendar').onclick=()=>{earningsListView=false;updateEarningsView();};
$('#earnings-prev-month').onclick=()=>goToEarningsMonth(earningsMonth.getUTCFullYear(),earningsMonth.getUTCMonth()-1);
$('#earnings-next-month').onclick=()=>goToEarningsMonth(earningsMonth.getUTCFullYear(),earningsMonth.getUTCMonth()+1);
$('#earnings-today').onclick=showCurrentEarningsMonth;
earningsMonthSelect.onchange=()=>goToEarningsMonth(earningsMonth.getUTCFullYear(),Number(earningsMonthSelect.value));
earningsYearInput.onchange=()=>{
  if(earningsYearInput.reportValidity())goToEarningsMonth(earningsYearInput.valueAsNumber,earningsMonth.getUTCMonth());
};
for(const selector of ['#earnings-report-content','#earnings-month-view']){
  $(selector).addEventListener('click',event=>{
    const button=event.target.closest('[data-stock-symbol]');
    if(button)viewChain(button.dataset.stockSymbol,[]);
  });
}
async function showEarningsReport(){
  const modal=$('#earnings-report-modal'),status=$('#earnings-report-status'),content=$('#earnings-report-content');
  if(!modal.classList.contains('open')){
    earningsListView=false;
    showCurrentEarningsMonth();
  }
  modal.classList.add('open');
  earningsEvents=null;
  updateEarningsView();
  status.hidden=false;
  status.textContent='Loading saved upcoming earnings and current prices…';
  content.replaceChildren();
  try{
    const response=await fetch('/options/api/earnings-report?include_prices=true',{credentials:'same-origin',cache:'no-store'});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not load the earnings report.');
    const events=(Array.isArray(data.events)?data.events:[]).slice().sort((a,b)=>String(a.date||'').localeCompare(String(b.date||''))||String(a.symbol||'').localeCompare(String(b.symbol||'')));
  const groupedEvents=[];
  for(const event of events){
    const date=event.date?new Date(event.date+'T00:00:00Z'):null;
    if(!date||Number.isNaN(date.getTime())){groupedEvents.push({event,weekKey:'unknown',weekLabel:'Date unavailable'});continue}
    const monday=new Date(date);const day=(monday.getUTCDay()+6)%7;monday.setUTCDate(monday.getUTCDate()-day);
    const sunday=new Date(monday);sunday.setUTCDate(sunday.getUTCDate()+6);
    const fmt=(value,options)=>value.toLocaleDateString('en-US',{...options,timeZone:'UTC'});
    const startMonth=fmt(monday,{month:'short'}),endMonth=fmt(sunday,{month:'short'});
    const range=startMonth===endMonth?startMonth+' '+monday.getUTCDate()+'–'+sunday.getUTCDate():startMonth+' '+monday.getUTCDate()+'–'+endMonth+' '+sunday.getUTCDate();
    groupedEvents.push({event,weekKey:monday.toISOString().slice(0,10),weekLabel:'Week of '+range+', '+monday.getUTCFullYear()});
  }
  const earningsRows=groupedEvents.map((group,index)=>{
      const event=group.event;
      const prior=groupedEvents[index-1];
      const weekHeading=!prior||prior.weekKey!==group.weekKey?'<tr class="earnings-week-heading" data-report-group="week"><th colspan="11" scope="rowgroup">'+safe(group.weekLabel)+'</th></tr>':'';
      const eventDate=event.date?new Date(event.date+'T00:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}):'—';
      const epsValue=Number(event.eps_estimate);
      const epsAvailable=event.eps_estimate!==null&&event.eps_estimate!==undefined&&Number.isFinite(epsValue);
      const eps=epsAvailable?String.fromCharCode(36)+epsValue.toFixed(2):'Unavailable';
      const epsColor=epsAvailable?(epsValue<0?'#d32f2f':epsValue>0?'#58d68d':''):'';
      const last=Number(event.last_price),lastAvailable=Number.isFinite(last)&&last>0;
      const lastText=lastAvailable?'$'+last.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}):'Unavailable';
      const ttmEpsValue=event.ttm_eps==null?NaN:Number(event.ttm_eps);
      const ttmEpsText=Number.isFinite(ttmEpsValue)?'$'+ttmEpsValue.toFixed(2):'—';
      const ttmQuarterAvgValue=Number.isFinite(ttmEpsValue)?ttmEpsValue/4:NaN;
      const ttmQuarterAvgText=Number.isFinite(ttmQuarterAvgValue)?'$'+ttmQuarterAvgValue.toFixed(2):'—';
      const ttmEpsColor=Number.isFinite(ttmEpsValue)?(ttmEpsValue<0?'#d32f2f':ttmEpsValue>0?'#58d68d':''):'';
      const peValue=lastAvailable&&Number.isFinite(ttmEpsValue)&&ttmEpsValue>0?last/ttmEpsValue:NaN;
      const peText=Number.isFinite(peValue)&&peValue>0?peValue.toFixed(1)+'x':Number.isFinite(ttmEpsValue)&&ttmEpsValue<=0?'N/M':'—';
      const compactFundamental=(value,shares=false)=>{
        if(value===null||value===undefined||value==='')return '—';
        const amount=Number(value);if(!Number.isFinite(amount))return '—';
        const abs=Math.abs(amount);
        const scale=abs>=1e12?1e12:abs>=1e9?1e9:abs>=1e6?1e6:abs>=1e3?1e3:1;
        const suffix=scale===1e12?'T':scale===1e9?'B':scale===1e6?'M':scale===1e3?'K':'';
        return (shares?'':'$')+(amount/scale).toFixed(scale===1?0:1)+suffix;
      };
      const earningsText=compactFundamental(event.earnings);
      const sharesText=compactFundamental(event.shares_outstanding,true);
      const revenueText=compactFundamental(event.revenue);
      const earningsNumber=event.earnings==null?NaN:Number(event.earnings);
      const revenueNumber=event.revenue==null?NaN:Number(event.revenue);
      const margin=Number.isFinite(earningsNumber)&&Number.isFinite(revenueNumber)&&revenueNumber>0?earningsNumber/revenueNumber*100:NaN;
      const marginText=Number.isFinite(margin)?margin.toFixed(1)+'%':'—';
      const tickerButton=earningsTickerButton(event);
      const holdingMarker=event.is_holding?'<span class="earnings-holding-marker"> (holding)</span>':'';
      return weekHeading+'<tr><td>'+safe(eventDate)+'</td><td data-label="Ticker">'+tickerButton+holdingMarker+'</td><td data-label="Last">'+safe(lastText)+'</td><td data-label="Shares outstanding" style="color:'+(Number(event.shares_outstanding)<0?'#d32f2f':'')+'">'+safe(sharesText)+'</td><td data-label="Revenue (TTM)" style="color:'+(revenueNumber<0?'#d32f2f':'')+'">'+safe(revenueText)+'</td><td data-label="Earnings (TTM)" style="color:'+(earningsNumber<0?'#d32f2f':'')+'">'+safe(earningsText)+'</td><td data-label="Margin (TTM)" style="color:'+(margin<0?'#d32f2f':'')+'">'+safe(marginText)+'</td><td data-label="P/E (TTM)">'+safe(peText)+'</td><td data-label="EPS (TTM)" style="color:'+ttmEpsColor+'">'+safe(ttmEpsText)+'</td><td data-label="EPS (TTM/4) average" style="color:'+ttmEpsColor+'">'+safe(ttmQuarterAvgText)+'</td><td data-label="qEPS forecast" style="color:'+epsColor+'">'+safe(eps)+'</td></tr>';
    }).join('');
  content.innerHTML=events.length?'<div class="earnings-report-table-wrap" tabindex="0" role="region" aria-label="Upcoming earnings table"><table class="earnings-report-table"><thead><tr><th>Earnings date</th><th>Ticker</th><th>Last</th><th>Shares outstanding</th><th>Revenue (TTM)</th><th>Earnings (TTM)</th><th>Margin (TTM)</th><th>P/E (TTM)</th><th>EPS (TTM)</th><th>EPS (TTM/4) average</th><th>qEPS forecast</th></tr></thead><tbody>'+earningsRows+'</tbody></table></div>':'<p class="earnings-report-empty">No upcoming earnings have been saved yet. Run Analyze Stock on tickers to populate the report.</p>';
    const earningsFootnotes='<section class="earnings-report-footnotes" aria-label="Financial definitions and interpretation">'
      +'<h3>Financial definitions and interpretation</h3>'
      +'<p><b>1. Last (share price):</b> Most recent available quoted or closing price per common share, in US dollars. It is a market price, not revenue or profit, and can change throughout the trading day. A dash or “Unavailable” means no usable quote was returned.</p>'
      +'<p><b>2. Shares outstanding:</b> Number of common shares held by investors, shown in abbreviated units (K = thousand, M = million, B = billion). This is a saved company-fundamentals figure used with trailing EPS to estimate total earnings. New share issuance can dilute existing shareholders; buybacks reduce the share count. The figure is not trading volume or the number of shares held in RHTC accounts.</p>'
      +'<p><b>3. Revenue (TTM):</b> Estimated total sales from products and services over the trailing 12 months, before deducting operating costs, interest, and taxes. In this report, the saved financial metric estimates revenue as trailing revenue per share multiplied by shares outstanding. Higher revenue indicates sales activity, not necessarily profitability; compare growth with the same period a year earlier.</p>'
      +'<p><b>4. Earnings (TTM estimate):</b> Estimated total net income, or loss if negative, over the trailing 12 months after expenses, interest, and taxes. Calculated here as saved trailing earnings per share (EPS) multiplied by saved shares outstanding; it is not independently sourced reported net income. Rising earnings can reflect improved sales, margins, cost controls, or one-time items.</p>'
      +'<p><b>5. Margin (TTM):</b> Estimated net profit as a percentage of sales: Earnings (TTM estimate) ÷ Revenue (TTM) × 100. For example, $2 billion in earnings on $10 billion in revenue gives a 20% margin, or $0.20 in net profit per dollar of sales. A negative margin indicates an estimated net loss; a dash means inputs are missing or revenue is zero or negative. Compare margins over time and with industry peers.</p>'
      +'<p><b>6. P/E (TTM):</b> Price-to-earnings ratio based on trailing annual earnings per share: share price ÷ trailing EPS. For example, $100 per share ÷ $5 trailing EPS = 20x earnings. A higher multiple may reflect growth expectations or a high valuation; a lower multiple may reflect lower expectations or greater risk. Calculated directly from the report’s Last and EPS (TTM) values using their underlying precision. Zero or negative trailing EPS is shown as N/M (not meaningful); missing inputs are shown as a dash.</p>'
      +'<p><b>7. TTM EPS:</b> Trailing 12-month earnings per share from the latest saved Stock Analysis snapshot, covering historical annual results. This is the same EPS input used to calculate Earnings (TTM) = TTM EPS × shares outstanding. A negative value represents a loss per share, and a dash indicates the metric is unavailable. Unlike the next quarterly EPS estimate, it is not a forecast. Reported diluted EPS may use weighted-average diluted shares rather than the current share count.</p>'
      +'<p><b>8. EPS (TTM/4) average:</b> A quarterly baseline calculated as historical TTM EPS divided by four. It approximates the average earnings per share per quarter over the past 12 months; it is not the reported EPS of any specific quarter, and seasonality or recent growth may make it a poor forecast. Negative TTM EPS produces a negative average.</p>'
      +'<p><b>9. qEPS forecast (scheduled earnings):</b> Expected earnings per share for the corresponding reporting quarter, as returned by the earnings-calendar provider. EPS means net earnings attributable to each common share. A negative number forecasts a per-share loss; positive EPS forecasts a per-share profit. This is a forward-looking quarterly estimate, not trailing 12-month EPS; compare it with EPS (TTM/4) average only as a rough baseline, because seasonality and growth can distort that comparison. Actual results may beat or miss the estimate.</p>'
      +'<p><b>Trading interpretation:</b> Revenue measures sales activity; earnings measure profit; profit margin measures how much of sales becomes profit; P/E measures the market price paid for those earnings. Compare revenue and earnings growth together: sales rising faster than earnings may signal margin pressure, while earnings rising faster than sales may signal improving efficiency. Check valuation, cash flow, balance sheet, industry comparisons and earnings expectations before trading.</p>'
      +'<p><b>Timing and data note:</b> TTM means trailing 12 months (historical), while the upcoming EPS estimate is forward-looking for one quarter. Financial values are drawn from the latest saved Stock Analysis snapshot, may cover different update times, and can be stale or missing. Dates and EPS estimates may change. These figures are informational and are not standalone trading signals.</p>'
      +'</section>';
    content.insertAdjacentHTML('beforeend',earningsFootnotes);
    earningsEvents=events;
    updateEarningsView();
    status.textContent='';
    status.hidden=true;
  }catch(error){status.textContent=error.message}
}
const earningsFetchButton=$('#earnings-fetch-watchlist');
earningsFetchButton.addEventListener('click',async()=>{
  const status=$('#earnings-fetch-status');
  const url='/options/api/earnings-report/watchlist-refresh';
  earningsFetchButton.disabled=true;
  earningsFetchButton.textContent='Fetching earnings…';
  status.textContent='';
  try{
    async function readProgress(method){
      const response=await fetch(url,{method,credentials:'same-origin',cache:'no-store'});
      const data=await response.json();
      if(!response.ok)throw Error(data.detail||'Could not fetch watchlist earnings.');
      return data;
    }
    let progress=await readProgress('POST');
    while(progress.state==='running'){
      const percent=Math.floor(100*progress.completed/progress.total);
      earningsFetchButton.textContent='Fetching earnings… '+percent+'%';
      await new Promise(resolve=>setTimeout(resolve,1000));
      progress=await readProgress('GET');
    }
    const dates=progress.dates??0,tickers=progress.tickers??0;
    status.textContent=`Fetched ${dates} earnings ${dates===1?'date':'dates'} for ${tickers} ${tickers===1?'ticker':'tickers'}.`;
    if(progress.state==='failed')status.textContent+=' Finnhub refresh could not finish.';
    else if(progress.failed_windows)status.textContent+=' Some date ranges could not be checked.';
    if($('#earnings-report-modal').classList.contains('open')&&(dates||progress.state==='complete')){
      earningsFetchButton.textContent='Updating calendar…';
      await showEarningsReport();
    }
  }catch(error){
    status.textContent=error.message;
  }finally{
    earningsFetchButton.disabled=false;
    earningsFetchButton.textContent='Fetch watchlist earnings';
  }
});
let earningsReportPdfUrl='';
let earningsReportPdfFile=null;
let earningsReportRunAt=null;
async function printEarningsReport(){
  const content=$('#earnings-report-content'),action=$('#earnings-report-pdf-btn'),status=$('#earnings-report-print-status');
  if(!content?.querySelector('table')){status.textContent='Load the earnings report before previewing.';return}
  action.disabled=true;action.textContent='Preparing preview…';status.textContent='Generating Earnings Calendar PDF…';
  const runAt=new Date();runAt.setMilliseconds(0);
  const title='Earnings Calendar',generatedAt=runAt.toLocaleString('en-US',{dateStyle:'medium',timeStyle:'medium'});
  const bodyText=reportHtmlToText(content.innerHTML);
  try{
    const response=await fetch('/options/api/ticker-report/pdf',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:'RHTC',title,generated_at:generatedAt,sections:[{title:'Upcoming earnings',text:bodyText}]})});
    if(!response.ok){const data=await response.json().catch(()=>({}));throw Error(data.detail||'PDF generation failed ('+response.status+').')}
    const blob=await response.blob();
    if(earningsReportPdfUrl)URL.revokeObjectURL(earningsReportPdfUrl);
    earningsReportPdfUrl=URL.createObjectURL(blob);
    earningsReportPdfFile=new File([blob],'RHTC_Upcoming_Earnings_Report.pdf',{type:'application/pdf'});
    earningsReportRunAt=runAt.toISOString();
    const preview=$('#earnings-preview');
    const pages=$('#earnings-preview-pages'),frame=$('#earnings-preview-frame');
    const isAppleMobile=/iPad|iPhone|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
    if(isAppleMobile){
      // iOS Safari does not reliably scroll a multipage PDF inside an iframe.
      // Keep the original PDF for Print/Save, but preview report content in
      // an independently scrollable document surface.
      pages.innerHTML='<article class="earnings-page-sheet">'
        +'<header class="earnings-page-header">THREE PEAKS | RESEARCH <span style="float:right">Run Date-Time: '+generatedAt+'</span></header>'
        +'<h2>Earnings Calendar</h2>'
        +content.innerHTML
        +'</article>';
      pages.hidden=false;
      frame.hidden=true;
      frame.removeAttribute('src');
      pages.scrollTop=0;
    }else{
      pages.hidden=true;
      pages.replaceChildren();
      frame.hidden=false;
      frame.src=earningsReportPdfUrl;
    }
    const saveStatus=$('#earnings-preview-save-status');if(saveStatus)saveStatus.textContent='';
    preview.showModal();
    status.textContent='';
  }catch(error){status.textContent='Could not preview PDF: '+error.message}
  finally{action.disabled=false;action.textContent='Preview report'}
}
function closeEarningsPreview(){
  const preview=$('#earnings-preview');
  if(preview?.open)preview.close();
  const pages=$('#earnings-preview-pages');
  if(pages){pages.scrollTop=0;pages.replaceChildren();}
  preview?.classList.remove('expanded');
  const button=$('#earnings-preview-expand');if(button)button.textContent='Full screen';
}
function toggleEarningsPreviewFullScreen(){
  const preview=$('#earnings-preview');if(!preview?.open)return;
  const expanded=preview.classList.toggle('expanded');
  $('#earnings-preview-expand').textContent=expanded?'Exit full screen':'Full screen';
}
async function saveEarningsReport(){
  const button=$('#earnings-preview-save'),status=$('#earnings-preview-save-status');
  if(!earningsReportPdfFile){if(status)status.textContent='Preview the report before saving.';return}
  if(button.disabled)return;
  button.disabled=true;button.textContent='Saving…';
  if(status)status.textContent='';
  try{
    const response=await fetch('/options/api/earnings-report/save',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/pdf','X-Report-Run-At':earningsReportRunAt},body:earningsReportPdfFile});
    const data=await response.json().catch(()=>({}));
    if(!response.ok||!data.saved_at||!data.id)throw Error(typeof data.detail==='string'?data.detail:'Database save failed ('+response.status+').');
    if(status)status.textContent='Saved to DB · Run Date-Time: '+new Date(data.saved_at).toLocaleString('en-US',{dateStyle:'medium',timeStyle:'medium'})+' · Report #'+data.id;
  }catch(error){if(status)status.textContent='Unable to save: '+error.message}
  finally{button.disabled=false;button.textContent='Save to DB'}
}
let earningsHistory=[],earningsHistoryIndex=0,earningsHistoryUrl='',earningsHistoryFile=null,earningsHistorySeq=0,earningsHistoryBusy=false;
function closeEarningsHistory(){
  ++earningsHistorySeq;
  const dialog=$('#earnings-history');if(dialog?.open)dialog.close();
  const frame=$('#earnings-history-frame');frame.removeAttribute('src');
  if(earningsHistoryUrl)URL.revokeObjectURL(earningsHistoryUrl);
  earningsHistoryUrl='';earningsHistoryFile=null;
}
function updateEarningsHistoryControls(){
  const has=earningsHistory.length>0;
  $('#earnings-history-prev').disabled=earningsHistoryBusy||!has||earningsHistoryIndex>=earningsHistory.length-1;
  $('#earnings-history-next').disabled=earningsHistoryBusy||!has||earningsHistoryIndex<=0;
  $('#earnings-history-delete').disabled=earningsHistoryBusy||!has;
  $('#earnings-history-purge').disabled=earningsHistoryBusy||!has;
  $('#earnings-history-print').disabled=earningsHistoryBusy||!earningsHistoryFile;
}
async function openEarningsHistory(){
  const dialog=$('#earnings-history');
  if(!dialog.open)dialog.showModal();
  await refreshEarningsHistory(0);
}
async function refreshEarningsHistory(index){
  const status=$('#earnings-history-status');
  earningsHistoryBusy=true;updateEarningsHistoryControls();
  try{
    const response=await fetch('/options/api/earnings-report/saved',{credentials:'same-origin',cache:'no-store'});
    if(!response.ok)throw Error('Could not load report history.');
    const data=await response.json();
    earningsHistory=Array.isArray(data.reports)?data.reports:[];
    earningsHistoryIndex=Math.max(0,Math.min(index,earningsHistory.length-1));
    await viewEarningsHistoryReport();
  }catch(error){status.textContent=error.message}
  finally{earningsHistoryBusy=false;updateEarningsHistoryControls()}
}
async function viewEarningsHistoryReport(){
  const sequence=++earningsHistorySeq,status=$('#earnings-history-status'),frame=$('#earnings-history-frame');
  frame.removeAttribute('src');
  if(earningsHistoryUrl)URL.revokeObjectURL(earningsHistoryUrl);
  earningsHistoryUrl='';earningsHistoryFile=null;updateEarningsHistoryControls();
  const report=earningsHistory[earningsHistoryIndex];
  if(!report){status.textContent='No saved Earnings Calendar reports.';return}
  const label='Report #'+report.id+' · '+new Date(report.saved_at).toLocaleString('en-US',{dateStyle:'medium',timeStyle:'medium'})+' · '+(earningsHistoryIndex+1)+' of '+earningsHistory.length+' (newest first)';
  status.textContent=label+' · Loading…';
  try{
    const response=await fetch('/options/api/earnings-report/saved/'+encodeURIComponent(report.id),{credentials:'same-origin',cache:'no-store'});
    if(!response.ok)throw Error('Could not retrieve report.');
    const blob=await response.blob();
    if(sequence!==earningsHistorySeq)return;
    earningsHistoryFile=new File([blob],'Earnings_Calendar_'+report.id+'.pdf',{type:'application/pdf'});
    earningsHistoryUrl=URL.createObjectURL(blob);
    frame.src=earningsHistoryUrl;status.textContent=label;
  }catch(error){if(sequence===earningsHistorySeq)status.textContent=error.message}
  finally{updateEarningsHistoryControls()}
}
async function navigateEarningsHistory(delta){
  if(earningsHistoryBusy)return;
  const next=earningsHistoryIndex+delta;if(next<0||next>=earningsHistory.length)return;
  earningsHistoryIndex=next;earningsHistoryBusy=true;updateEarningsHistoryControls();
  try{await viewEarningsHistoryReport()}finally{earningsHistoryBusy=false;updateEarningsHistoryControls()}
}
async function removeEarningsHistory(purge){
  if(earningsHistoryBusy||!earningsHistory.length)return;
  const report=earningsHistory[earningsHistoryIndex];
  if(!confirm(purge?'Permanently delete ALL saved Earnings Calendar reports?':'Permanently delete Earnings Calendar report #'+report.id+'?'))return;
  earningsHistoryBusy=true;updateEarningsHistoryControls();
  try{
    const response=await fetch('/options/api/earnings-report/saved'+(purge?'':'/'+encodeURIComponent(report.id)),{method:'DELETE',credentials:'same-origin'});
    if(!response.ok)throw Error('Database deletion failed.');
    await refreshEarningsHistory(purge?0:earningsHistoryIndex);
  }catch(error){$('#earnings-history-status').textContent=error.message}
  finally{earningsHistoryBusy=false;updateEarningsHistoryControls()}
}
let earningsHistoryPrintUrl='',earningsHistoryPrintFile=null;
function previewEarningsHistoryPrint(){
  if(!earningsHistoryFile)return;
  if(earningsHistoryPrintUrl)URL.revokeObjectURL(earningsHistoryPrintUrl);
  earningsHistoryPrintFile=earningsHistoryFile;
  earningsHistoryPrintUrl=URL.createObjectURL(earningsHistoryPrintFile);
  const dialog=$('#earnings-history-print-preview');
  $('#earnings-history-print-frame').src=earningsHistoryPrintUrl;
  $('#earnings-history-download').href=earningsHistoryPrintUrl;
  $('#earnings-history-download').download=earningsHistoryPrintFile.name;
  dialog.showModal();
}
function closeEarningsHistoryPrint(){
  const dialog=$('#earnings-history-print-preview');if(dialog.open)dialog.close();
  dialog.classList.remove('expanded');$('#earnings-history-print-expand').textContent='Full screen';
  $('#earnings-history-print-frame').removeAttribute('src');
  if(earningsHistoryPrintUrl)URL.revokeObjectURL(earningsHistoryPrintUrl);
  earningsHistoryPrintUrl='';earningsHistoryPrintFile=null;
}
function toggleEarningsHistoryPrint(){
  const expanded=$('#earnings-history-print-preview').classList.toggle('expanded');
  $('#earnings-history-print-expand').textContent=expanded?'Exit full screen':'Full screen';
}
async function printSavedEarningsHistory(){
  if(!earningsHistoryPrintFile)return;
  const mobile=/iPad|iPhone|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
  if(mobile&&navigator.share&&navigator.canShare?.({files:[earningsHistoryPrintFile]})){
    try{await navigator.share({files:[earningsHistoryPrintFile]})}catch(error){if(error.name!=='AbortError')window.open(earningsHistoryPrintUrl,'_blank','noopener')}
    return;
  }
  try{const frame=$('#earnings-history-print-frame');frame.contentWindow.focus();frame.contentWindow.print()}catch(error){window.open(earningsHistoryPrintUrl,'_blank','noopener')}
}
function returnFromEarningsHistory(){closeEarningsHistoryPrint();closeEarningsHistory();closeEarningsPreview();closeEarningsReport()}
async function saveOrPrintEarningsPdf(){
  if(!earningsReportPdfFile||!earningsReportPdfUrl)return;
  const isAppleMobile=/iPad|iPhone|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
  if(isAppleMobile&&navigator.share&&navigator.canShare?.({files:[earningsReportPdfFile]})){
    try{await navigator.share({files:[earningsReportPdfFile]})}catch(error){
      if(error.name!=='AbortError'){window.open(earningsReportPdfUrl,'_blank','noopener')}
    }
    return;
  }
  try{
    const frame=$('#earnings-preview-frame');
    if(frame?.contentWindow){frame.contentWindow.focus();frame.contentWindow.print();return}
  }catch(error){}
  window.open(earningsReportPdfUrl,'_blank','noopener');
}
$('#earnings-fullscreen-toggle').addEventListener('click',event=>{
  const backdrop=$('#earnings-report-modal');
  toggleReportFullscreen(backdrop,backdrop.querySelector('.earnings-report-modal'),[event.currentTarget]);
});
function closeEarningsReport(){$('#earnings-report-modal').classList.remove('open')}
async function showOrphanedTickers(){
  $('#orphaned-tickers-title').textContent=$('#orphaned-tickers-btn').textContent.trim();
  const modal=$('#orphaned-tickers-modal'),status=$('#orphaned-tickers-status'),content=$('#orphaned-tickers-content');
  modal.classList.add('open');
  status.textContent='Scanning saved ticker tables…';
  content.innerHTML='';
  content.onclick=event=>{const button=event.target.closest('[data-orphan-symbol]');if(!button)return;const symbol=button.dataset.orphanSymbol;closeOrphanedTickers();openSymbols(symbol)};
  try{
    const response=await fetch('/options/api/watchlist/orphans',{credentials:'same-origin',cache:'no-store'});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not scan for orphaned tickers.');
    const orphans=Array.isArray(data.orphans)?data.orphans:[];
    status.textContent=orphans.length+' orphaned ticker'+(orphans.length===1?'':'s')+' found';
    if(!orphans.length){
      content.innerHTML='<p class="orphaned-tickers-empty">No saved ticker records were found without a matching watchlist entry.</p>';
      return;
    }
    const labels={ticker_earnings:'Earnings',stock_analysis_reports:'Stock analysis reports',buffett_screen_reports:'Buffett reports',ceo_risk_reports:'CEO Risk reports'};
    content.innerHTML='<div class="earnings-report-table-wrap orphaned-tickers-table-wrap"><table class="earnings-report-table orphaned-tickers-table"><thead><tr><th>Ticker</th><th>Saved records by table</th><th>Total</th></tr></thead><tbody>'+orphans.map(orphan=>{
      const details=Object.entries(orphan.tables||{}).map(([table,count])=>'<span class="orphaned-ticker-record">'+safe(labels[table]||table.replace(/_/g,' '))+' <b>'+Number(count||0).toLocaleString()+'</b></span>').join('');
      return '<tr><td><button type="button" class="orphaned-ticker-button" data-orphan-symbol="'+safe(orphan.symbol)+'" aria-label="Add '+safe(orphan.symbol)+' to the watchlist" title="Open Watchlist Manager and prefill this ticker">'+safe(orphan.symbol)+'</button></td><td class="orphaned-ticker-tables">'+details+'</td><td>'+Number(orphan.total_records||0).toLocaleString()+'</td></tr>';
    }).join('')+'</tbody></table></div>';
  }catch(error){
    status.textContent=error.message||'Could not scan for orphaned tickers.';
  }
}
function closeOrphanedTickers(){$('#orphaned-tickers-modal').classList.remove('open')}
function companyPublicHistory(ipo){
  if(!ipo)return 'Finnhub IPO date is unavailable.';
  const date=new Date(String(ipo)+'T00:00:00Z');
  if(!Number.isFinite(date.getTime()))return 'Finnhub IPO date is unavailable.';
  const now=new Date();
  let years=now.getUTCFullYear()-date.getUTCFullYear();
  const beforeAnniversary=now.getUTCMonth()<date.getUTCMonth()||(now.getUTCMonth()===date.getUTCMonth()&&now.getUTCDate()<date.getUTCDate());
  if(beforeAnniversary)years--;
  const since=date.toLocaleDateString('en-US',{month:'short',year:'numeric',timeZone:'UTC'});
  return years>0?'Public since '+since+' · '+years+' '+(years===1?'year':'years')+' listed':'Public since '+since;
}
function cleanCompanyDescription(value){
  let text=String(value||'').replace(/\r/g,'\n').trim();
  text=text
    .replace(/^\s*#{0,6}\s*investor relations\s*#{0,6}\s*(?:(?:corporate|company)\s+overview\s*)?/i,'')
    .replace(/^\s*#{0,6}\s*(?:(?:corporate|company)\s+overview|about(?:\s+us|\s+the\s+company)?)\s*/i,'')
    .replace(/(^|\n)\s*#{1,6}\s*/g,'$1')
    .replace(/\s+#{1,6}\s+/g,' ')
    .replace(/[ \t]+/g,' ')
    .replace(/\n[ \t]+/g,'\n')
    .replace(/\n{3,}/g,'\n\n')
    .trim();
  return text;
}
function companyDescriptionParagraphs(value){
  const text=cleanCompanyDescription(value);
  if(!text)return [];
  const explicit=text.split(/\n{2,}/).map(item=>item.trim()).filter(Boolean);
  if(explicit.length>1)return explicit;
  const sentences=(text.match(/[^.!?]+[.!?]+|[^.!?]+$/g)||[text]).map(item=>item.trim()).filter(Boolean);
  if(sentences.length<2||text.length<300)return [text];
  const paragraphs=[];
  let paragraph='';
  sentences.forEach(sentence=>{
    if(paragraph&&paragraph.length+sentence.length+1>330){paragraphs.push(paragraph);paragraph=sentence}
    else paragraph+=(paragraph?' ':'')+sentence;
  });
  if(paragraph)paragraphs.push(paragraph);
  return paragraphs;
}
function renderStrategicEquityFact(info){
  const reviewed=Object.prototype.hasOwnProperty.call(info,'strategic_equity');
  const flag=info.strategic_equity?.qualifies?'Y':reviewed?'N':'—';
  return '<div class="company-equity-fact"><div class="company-equity-heading"><small>U.S. Government Strategic Equity Investment</small><b class="company-equity-flag" data-flag="'+flag+'">'+flag+'</b></div></div>';
}
function renderCompanyOverview(profile,symbol,quoteName){
  const info=profile&&typeof profile==='object'?profile:{};
  const name=info.name||quoteName||symbol;
  const summary=info.description||(
    info.description_pending
      ? 'Looking up the official company website for a business description…'
      : info.industry
      ? 'Finnhub classifies this company in the '+info.industry+' industry. A fuller business description is unavailable in the profile returned for this ticker.'
      : 'Finnhub did not return a business description for this ticker.'
  );
  const descriptionMarkup=companyDescriptionParagraphs(summary).map((paragraph,index)=>'<p'+(index===0?' class="company-overview-lead"':'')+'>'+safe(paragraph)+'</p>').join('');
  const sourceLinks=(Array.isArray(info.business_sources)?info.business_sources:[]).filter(source=>source&&typeof source.url==='string'&&/^https?:\/\//i.test(source.url)).map(source=>'<a href="'+safe(source.url)+'" target="_blank" rel="noopener noreferrer">'+safe(source.title||'Company source')+' ↗</a>').join('');
  const countryNames={US:'United States',GB:'United Kingdom',CA:'Canada',DE:'Germany',FR:'France',JP:'Japan',CN:'China',AU:'Australia',IL:'Israel',IN:'India',IE:'Ireland',NL:'Netherlands',CH:'Switzerland',KR:'South Korea',TW:'Taiwan'};
  const country=info.country?(countryNames[info.country.toUpperCase()]||info.country):'';
  const headquarters=[info.city,info.state,country].filter(Boolean).join(', ')||'Not available in Finnhub profile';
  const website=typeof info.website==='string'&&(info.website.startsWith('https://')||info.website.startsWith('http://'))?'<a class="company-overview-website" href="'+safe(info.website)+'" target="_blank" rel="noopener noreferrer">Official website ↗</a>':'';
  const sourceRow=sourceLinks?'<div class="company-overview-sources"><small>Official business sources</small>'+sourceLinks+'</div>':'';
  return '<section class="company-overview"><div class="company-overview-heading"><div><small class="company-overview-kicker">Company profile</small><h3>About '+safe(name)+'</h3></div>'+website+'</div><div class="company-overview-description">'+descriptionMarkup+'</div>'+renderStrategicEquityFact(info)+sourceRow+'<div class="company-overview-facts"><div><small>Industry</small><b>'+safe(info.industry||'Not available')+'</b></div><div><small>Headquarters</small><b>'+safe(headquarters)+'</b></div><div><small>Public-market history</small><b>'+safe(companyPublicHistory(info.ipo))+'</b></div></div><small class="company-overview-note">Listing history reflects the IPO date, not the age of the underlying business.</small></section>';
}
async function loadCompanyWebsiteProfile(symbol,quoteName){
  try{
    const response=await fetch('/options/api/company-profile/'+encodeURIComponent(symbol),{credentials:'same-origin',cache:'no-store'});
    const profile=await response.json();
    if(!response.ok)throw Error(profile.detail||'Company profile unavailable.');
    const context=window.stockQuoteContext;
    if(!context||context.symbol!==symbol)return;
    context.quote.company_profile={...(context.quote.company_profile||{}),...profile,description_pending:false};
    $('#detail-company-overview').innerHTML=renderCompanyOverview(context.quote.company_profile,symbol,quoteName);
  }catch(error){
    const context=window.stockQuoteContext;
    if(!context||context.symbol!==symbol)return;
    context.quote.company_profile={...(context.quote.company_profile||{}),description_pending:false};
    $('#detail-company-overview').innerHTML=renderCompanyOverview(context.quote.company_profile,symbol,quoteName);
  }
}
async function analyzeStockQuote(){
  const context=window.stockQuoteContext||{};
  const symbol=context.symbol,quote=context.quote||{};
  const button=$('#stock-analyze-btn'),status=$('#stock-analysis-status'),results=$('#stock-analysis-results');
  if(!symbol){status.textContent='Load a stock quote before analyzing.';return}
  button.disabled=true;status.textContent='Searching current sources and preparing the stock assessment…';
  results.hidden=true;
  try{
    const response=await fetch('/options/api/stock-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,quote})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Stock analysis request failed.');
    const labels={1:'Avoid',2:'Sell',3:'Watch',4:'Grow',5:'Bargain'};
    const rating=Number(data.rating),label=labels[rating]||data.rating_label||'Unrated';
    state.rows=state.rows.map(item=>item.symbol===symbol?{
      ...item,
      ...(Number.isInteger(rating)&&rating>=1&&rating<=5?{stock_score:rating,stock_rating_label:label}:{}),
      stock_report_count:Number(data.report_count)||1,
    }:item);
    state.watchlist=state.watchlist.map(item=>item.symbol===symbol?{...item,stock_report_count:Number(data.report_count)||1}:item);
    updateStockReportsButton(symbol,Number(data.report_count)||1);
    renderRows();
    const summary=$('#stock-analysis-summary');
    summary.innerHTML='<div class="stock-rating stock-rating-'+(Number.isFinite(rating)?rating:0)+'"><span>RHTC rating</span><b>'+(Number.isFinite(rating)?rating+' · ':'')+safe(label)+'</b></div><div class="stock-ranking-scale" aria-label="Rating scale">1 Avoid · 2 Sell · 3 Watch · 4 Grow · 5 Bargain</div>'+renderAnalysisSummary(data.summary||'Summary was not returned.');
    const detailText=String(data.details||'Detailed analysis was not returned.');
    const detailedHeading=/^\s*#{1,3}\s*Detailed analysis\b[^\n]*\n/im.exec(detailText);
    const details=detailedHeading?detailText.slice(detailedHeading.index+detailedHeading[0].length).trim():detailText;
    $('#stock-analysis-details').innerHTML=renderImpactAnalysis(details||'Detailed analysis was not returned.');
    $('#stock-analysis-sources').innerHTML=(data.citations||[]).map(citation=>'<li><a href="'+safeCitationHref(citation.url)+'" target="_blank" rel="noopener noreferrer">'+safe(citation.title||citation.url)+'</a></li>').join('');
    results.hidden=false;results.scrollIntoView({block:'start'});status.textContent=data.citations?.length?'Current-source analysis · '+data.citations.length+' cited sources':'Current-source analysis';
  }catch(error){
    status.textContent=error.message.includes('OPENAI_API_KEY')?'Analysis is not enabled. Add OPENAI_API_KEY to Railway Variables, then redeploy.':error.message;
  }finally{
    button.disabled=false;
  }
}
function updateStockReportsButton(symbol,count){
  if(window.stockQuoteContext?.symbol!==symbol)return;
  const button=$('#stock-reports-btn');
  if(!button)return;
  button.disabled=Number(count)<1;
  button.title=Number(count)>0?'Saved stock reports ('+Number(count)+')':'Saved stock reports';
}
function viewCurrentStockReports(){
  const symbol=window.stockQuoteContext?.symbol;
  if(symbol)viewStockReports(symbol);
}
async function viewCurrentCeoRisk(){
  const context=window.stockQuoteContext;
  if(!context?.symbol)return;
  const {symbol}=context,button=$('#detail-ceo-risk-btn'),panel=$('#detail-ceo-risk-results');
  const status=$('#detail-ceo-risk-status'),content=$('#detail-ceo-risk-content');
  button.disabled=true;
  panel.hidden=false;
  status.textContent='Researching CEO risk…';
  content.replaceChildren();
  try{
    const response=await fetch('/options/api/ceo-risk',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})
    });
    const report=await response.json();
    if(!response.ok)throw Error(typeof report.detail==='string'?report.detail:'CEO Risk research failed.');
    for(const row of state.watchlist||[]){
      if(String(row.symbol||'').toUpperCase()!==symbol)continue;
      row.ceo_risk_score=report.risk_score;
      row.ceo_risk_rating=report.risk_rating;
      row.ceo_risk_updated_at=report.created_at;
      row.ceo_risk_report_count=report.report_count;
    }
    renderSymbolList();
    if(window.stockQuoteContext!==context)return;
    const parts=ceoRiskScreenMarkup(report,symbol);
    content.innerHTML=parts.score+
      '<h4>CEO and company</h4><div class="buffett-report-metrics">'+parts.profile+'</div>'+
      '<h4>Risk factors</h4><ol class="buffett-report-criteria">'+parts.factors+'</ol>'+
      '<h4>Departure and disruption scenarios</h4><ul>'+parts.scenarios+'</ul>'+
      '<h4>Monitor signals</h4><ul>'+parts.signals+'</ul>'+
      (parts.citations?'<h4>Sources</h4><ol class="analysis-sources">'+parts.citations+'</ol>':'');
    status.textContent=report.created_at?'Assessment saved · '+newsTimestamp(report.created_at):'Assessment saved.';
  }catch(error){
    if(window.stockQuoteContext===context)status.textContent=error.message;
  }finally{
    if(window.stockQuoteContext===context)button.disabled=false;
  }
}
function renderAnalysisSummary(text){
  return '<section class="analysis-summary-card" aria-label="Summary"><h3>Summary</h3>'
    +renderAnalysis(text)+'</section>';
}
function renderImpactAnalysis(text,{includeSummary=false}={}){
  const sections=String(text||'').replace(/\r/g,'').split(
    /^[ \t]*(?:#{1,6}[ \t]+)?(?:(?:\d+[.)]|[-*])[ \t]+)?(\*\*|__)?\[ *(Positive|Negative|Neutral) *\](?:\1)?[ \t]+([^\n]+)$/gim
  );
  const intro=sections[0];
  const summary=includeSummary&&intro.match(/^[ \t]*(?:#{1,6}[ \t]+)?(?:\*{1,2}|_{1,2})?\[?Summary\]?(?:\*{1,2}|_{1,2})?[: \t]*$/im);
  const summaryText=summary?intro.slice(summary.index+summary[0].length).trim():'';
  const html=summaryText?[
    renderAnalysis(intro.slice(0,summary.index)),
    renderAnalysisSummary(summaryText)
  ]:[renderAnalysis(summary?intro.slice(0,summary.index):intro)];
  for(let index=1;index<sections.length;index+=4){
    const marker=sections[index];
    const impact=sections[index+1].toLowerCase();
    const heading=sections[index+2].trimEnd();
    const title=marker&&heading.endsWith(marker)?heading.slice(0,-marker.length):heading;
    const label=impact[0].toUpperCase()+impact.slice(1);
    html.push('<h3 class="analysis-impact-heading"><span class="analysis-impact-label '+impact+'">'+label+'</span> '
      +analysisInline(title)+'</h3>'+renderAnalysis(sections[index+3]));
  }
  return html.join('');
}
async function searchTickerNews(){
  const context=window.stockQuoteContext,symbol=context?.symbol;
  const button=$('#ticker-news-btn'),results=$('#ticker-news-results'),content=$('#ticker-news-content'),sources=$('#ticker-news-sources');
  const progress=$('#ticker-news-progress'),status=$('#ticker-news-status');
  if(!symbol||button.disabled)return;
  button.disabled=true;results.hidden=true;progress.hidden=false;
  status.textContent='Researching '+symbol+' news…';
  try{
    const response=await fetch('/options/api/ticker-news',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})});
    const data=await response.json();
    if(window.stockQuoteContext!==context)return;
    if(!response.ok)throw Error(data.detail||'Ticker news search failed.');
    content.innerHTML=renderImpactAnalysis(data.summary||'No current news summary was returned.',{includeSummary:true});
    sources.innerHTML=(data.citations||[]).map(citation=>'<li><a href="'+safeCitationHref(citation.url)+'" target="_blank" rel="noopener noreferrer">'+safe(citation.title||citation.url)+'</a></li>').join('');
    results.hidden=false;results.scrollIntoView({block:'start'});
  }catch(error){
    if(window.stockQuoteContext!==context)return;
    content.textContent=error.message.includes('OPENAI_API_KEY')?'News search is not enabled. Add OPENAI_API_KEY to Railway Variables, then redeploy.':error.message;
    sources.innerHTML='';results.hidden=false;
  }finally{
    if(window.stockQuoteContext===context){
      progress.hidden=true;status.textContent='';button.disabled=false;
    }
  }
}
async function analyzeCallQuote(){
  const context=window.stockQuoteContext||{},call=context.call||{},symbol=context.symbol;
  const button=$('#call-analyze-btn'),status=$('#call-analysis-status'),results=$('#call-analysis-results');
  if(!symbol||!call.strike){status.textContent='Load a covered-call quote before analyzing.';return}
  const row={...(state.rows.find(item=>item.symbol===symbol)||{}),...call,symbol,price:context.quote?.price,change:context.quote?.change,change_pct:context.quote?.change_pct,source:call.source||context.quote?.source};
  const screen=analysisScreenForRow(row);
  if(call.holding_recommendation){
    screen.holding_recommendation=call.holding_recommendation;
    screen.quantity=call.holding_recommendation.contracts;
    screen.estimated_income=call.bid*100*screen.quantity;
  }
  button.disabled=true;button.textContent='Analyzing…';status.textContent='Searching current sources and preparing the covered-call assessment…';results.hidden=true;
  try{
    const response=await fetch('/options/api/symbol-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,screen})});
    const data=await response.json();
    if(window.stockQuoteContext!==context||context.call!==call)return;
    if(!response.ok)throw Error(data.detail||'Call analysis request failed.');
    if(data.call_score!==null&&data.call_score!==undefined&&Number.isFinite(Number(data.call_score))){
      const score=Number(data.call_score);
      state.rows=state.rows.map(item=>item.symbol===symbol?{...item,call_score:score}:item);
      state.watchlist=state.watchlist.map(item=>item.symbol===symbol?{...item,call_score:score,analysis_count:data.analysis_count}:item);
      renderRows();
    }
    $('#call-analysis-details').innerHTML=renderAnalysis(data.analysis||'No call analysis was returned.');
    $('#call-analysis-sources').innerHTML=(data.citations||[]).map(citation=>'<li><a href="'+safeCitationHref(citation.url)+'" target="_blank" rel="noopener noreferrer">'+safe(citation.title||citation.url)+'</a></li>').join('');
    results.hidden=false;
    status.textContent=data.mode==='screen_fallback'?'Quote-based verdict · Current-source research did not finish':(data.citations?.length?'Current-source analysis · '+data.citations.length+' cited sources':'Current-source analysis');
  }catch(error){
    if(window.stockQuoteContext!==context||context.call!==call)return;
    status.textContent=error.message.includes('OPENAI_API_KEY')?'Analysis is not enabled. Add OPENAI_API_KEY to Railway Variables, then redeploy.':error.message;
  }finally{
    if(window.stockQuoteContext===context&&context.call===call){
      button.disabled=false;button.textContent='✦ Analyze call';
    }
  }
}
function reportSection(title,content,note=''){
  return '<section class="ticker-report-section"><h2>'+safe(title)+'</h2>'+(note?'<p class="ticker-report-note">'+safe(note)+'</p>':'')+(content||'<p>Unavailable.</p>')+'</section>';
}
function reportCitationsMarkup(citations){
  const items=(Array.isArray(citations)?citations:[]).filter(item=>item&&typeof item.url==='string'&&/^https?:\/\//i.test(item.url));
  return items.length?'<ol class="ticker-report-citations">'+items.map(item=>'<li><a href="'+safe(item.url)+'">'+safe(item.title||item.url)+'</a></li>').join('')+'</ol>':'<p>No citations were returned.</p>';
}
function reportObjectMarkup(value,depth=0){
  if(value===null||value===undefined||value==='')return '<p>Unavailable.</p>';
  if(typeof value==='string')return renderAnalysis(value);
  if(typeof value==='number'||typeof value==='boolean')return '<p>'+safe(String(value))+'</p>';
  if(Array.isArray(value))return value.length?'<ul>'+value.map(item=>'<li>'+reportObjectMarkup(item,depth+1)+'</li>').join('')+'</ul>':'<p>None reported.</p>';
  if(typeof value==='object'){
    if(depth>5)return '<pre>'+safe(JSON.stringify(value,null,2))+'</pre>';
    const hidden=new Set(['symbol','report_id','created_at','citations']);
    const entries=Object.entries(value).filter(([key,val])=>!hidden.has(key)&&val!==null&&val!==undefined&&val!=='');
    if(!entries.length)return '<p>Unavailable.</p>';
    return '<dl>'+entries.map(([key,val])=>'<div class="ticker-report-field"><dt>'+safe(key.replaceAll('_',' '))+'</dt><dd>'+reportObjectMarkup(val,depth+1)+'</dd></div>').join('')+'</dl>';
  }
  return '<p>'+safe(String(value))+'</p>';
}
function ceoRiskReportMarkup(report){
  const profile=[
    ['Company',report.company_name||'Not identified','CEO',report.ceo_name||'Not identified'],
    ['Assessment date',report.as_of||'Not specified','Confidence',(report.confidence??'—')+'%']
  ];
  const factors=Array.isArray(report.factors)?report.factors:[];
  const scenarios=Array.isArray(report.scenarios)?report.scenarios:[];
  const signals=Array.isArray(report.monitor_signals)?report.monitor_signals:[];
  const factorRows=factors.map(item=>{
    const score=Math.max(0,Math.min(4,Number(item.risk_score)||0));
    const grades=['Low','Limited','Moderate','High','Severe'];
    return '<tr><th>'+safe(item.name||'Risk factor')+'</th><td>'+grades[score]+' · '+score+'/4</td><td>'+safe(item.evidence||'No supporting evidence was saved.')+'</td></tr>';
  }).join('');
  const scenarioRows=scenarios.map(item=>'<tr><td>'+safe(item.event||'Scenario')+'</td><td>'+safe(item.likely_effect||'Not specified')+'</td><td>'+safe(item.recovery_path||'Not specified')+'</td></tr>').join('');
  const weights=Array.isArray(report.factor_weights)?report.factor_weights:[];
  const weightRows=factors.map((item,index)=>'<tr><th>'+safe(item.name||'Risk factor')+'</th><td>'+safe(String(weights[index]??'—'))+'%</td></tr>').join('');
  const fields=rows=>'<table class="ticker-report-data"><tbody>'+rows.map(row=>'<tr><th>'+safe(row[0])+'</th><td>'+safe(row[1])+'</td><th>'+safe(row[2])+'</th><td>'+safe(row[3])+'</td></tr>').join('')+'</tbody></table>';
  return fields(profile)+
    '<h3>Summary</h3><p>'+safe(report.summary||'No summary was returned.')+'</p>'+
    '<h3>Risk factors</h3><table class="ticker-report-data"><thead><tr><th>Factor</th><th>Score</th><th>Evidence</th></tr></thead><tbody>'+factorRows+'</tbody></table>'+
    '<h3>Departure and disruption scenarios</h3><table class="ticker-report-data"><thead><tr><th>Event</th><th>Likely effect</th><th>Recovery path</th></tr></thead><tbody>'+scenarioRows+'</tbody></table>'+
    '<h3>Monitor signals</h3>'+(signals.length?'<ul>'+signals.map(item=>'<li>'+safe(item)+'</li>').join('')+'</ul>':'<p>No monitor signals were returned.</p>')+
    '<h3>Scoring details</h3><p><b>Scale:</b> '+safe(report.scoring_scale||'Weighted 0–100 key-person risk; higher means greater exposure')+'</p>'+
    (weightRows?'<table class="ticker-report-data"><thead><tr><th>Factor weight</th><th>Weight</th></tr></thead><tbody>'+weightRows+'</tbody></table>':'');
}
async function reportJson(url,options={}){
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),90000);
  try{
    const response=await fetch(url,{credentials:'same-origin',cache:'no-store',...options,signal:controller.signal});
    const data=await response.json().catch(()=>({}));
    if(!response.ok){
      const detail=typeof data.detail==='string'?data.detail:data.detail?.[0]?.msg;
      throw Error(detail||('Request failed ('+response.status+').'));
    }
    return data;
  }finally{clearTimeout(timeout)}
}
async function getOrCreateStockReport(symbol,quote){
  let data;
  try{data=await reportJson('/options/api/stock-analysis/reports/'+encodeURIComponent(symbol)+'?offset=0')}
  catch(error){
    if(!/404|No saved stock analysis/i.test(error.message))throw error;
    await reportJson('/options/api/stock-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,quote})});
    data=await reportJson('/options/api/stock-analysis/reports/'+encodeURIComponent(symbol)+'?offset=0');
  }
  return data.report||{};
}
async function getOrCreateCeoRiskReport(symbol){
  let data;
  try{data=await reportJson('/options/api/ceo-risk/reports/'+encodeURIComponent(symbol)+'?offset=0')}
  catch(error){
    if(!/404|No saved CEO Risk/i.test(error.message))throw error;
    await reportJson('/options/api/ceo-risk',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})});
    data=await reportJson('/options/api/ceo-risk/reports/'+encodeURIComponent(symbol)+'?offset=0');
  }
  return data.report||{};
}
let tickerReportPdfUrl='';
function toggleReportFullscreen(backdrop,modal,buttons){
  const active=!modal.classList.contains('is-fullscreen');
  modal.classList.toggle('is-fullscreen',active);
  backdrop.classList.toggle('is-fullscreen',active);
  for(const button of buttons){
    button.setAttribute('aria-pressed',String(active));
    const label=active?'Exit full screen':'Enter full screen';
    button.setAttribute('aria-label',label);
    button.title=label;
    if(button.classList.contains('ticker-report-fullscreen'))button.textContent=label;
  }
}
function closeTickerReportPreview(){
  const report=$('#ticker-print-report'),modal=$('#detail-modal'),button=$('#detail-print-btn');
  report.hidden=true;report.classList.remove('ticker-report-detached');
  document.documentElement.classList.remove('ticker-report-detached');
  modal.querySelector('.detail-modal').classList.remove('report-preview-mode');
  button.hidden=false;button.disabled=false;
  $('#detail-print-status').textContent='';
  button.focus();
}
function reportHtmlToText(markup){
  const root=document.createElement('div');root.innerHTML=markup;
  const blockTags=new Set(['ADDRESS','ARTICLE','BLOCKQUOTE','DD','DIV','DL','DT','FIGCAPTION','H1','H2','H3','H4','LI','OL','P','SECTION','TABLE','TR','UL']);
  const walk=node=>{
    if(node.nodeType===Node.TEXT_NODE)return node.nodeValue||'';
    if(node.nodeType!==Node.ELEMENT_NODE)return '';
    const tag=node.tagName;
    if(tag==='BR')return '\n';
    if(tag==='TABLE'){
      const rows=Array.from(node.querySelectorAll('tr')).map(tr=>{
        const cells=Array.from(tr.children).map(cell=>(cell.innerText||cell.textContent||'').replace(/\s+/g,' ').trim());
        if(tr.dataset.reportGroup==='week')cells[0]='@@RHTC_GROUP@@'+(cells[0]||'');
        return cells.join('\t');
      }).filter(row=>row.replace(/\t/g,'').trim());
      if(!rows.length)return '';
      const firstRow=node.querySelector('tr');
      const hasHeader=!!(firstRow&&firstRow.querySelector('th'));
      return '\n@@RHTC_TABLE:'+(hasHeader?'1':'0')+'@@\n'+rows.join('\n')+'\n@@END_RHTC_TABLE@@\n';
    }
    let value=Array.from(node.childNodes).map(walk).join(' ');
    if(tag==='A'&&node.href)value+=' — '+node.href;
    if(tag==='LI')value='• '+value;
    return blockTags.has(tag)?'\n'+value+'\n':value;
  };
  return walk(root).replace(/[ \t]+\n/g,'\n').replace(/\n{3,}/g,'\n\n').trim();
}
async function printPreparedTickerReport(){
  const report=$('#ticker-print-report'),symbol=String(window.stockQuoteContext?.symbol||'').toUpperCase();
  const action=report?.querySelector('.ticker-report-toolbar button[data-dashboard-action="printPreparedTickerReport"]');
  const toolbar=report?.querySelector('.ticker-report-toolbar');
  if(!symbol||!report||report.hidden||!toolbar||!action||action.disabled)return;
  const note=toolbar.querySelector('span');
  note.setAttribute('role','status');
  note.textContent='Preparing all report sections…';
  action.disabled=true;action.textContent='Generating PDF…';
  let pdfWindow=null;
  try{pdfWindow=window.open('about:blank','_blank');if(pdfWindow){pdfWindow.document.title='Preparing RHTC PDF';pdfWindow.document.body.textContent='Preparing your PDF…'}}catch(error){}
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),120000);
  try{
    const sections=Array.from(report.querySelectorAll('.ticker-report-section')).map(section=>{
      const copy=section.cloneNode(true);
      const heading=copy.querySelector('h2');
      const title=heading?.textContent?.trim()||'Report section';
      heading?.remove();
      const charts=Array.from(copy.querySelectorAll('.stock-edgar-grid article[data-series]'),card=>JSON.parse(card.dataset.series));
      copy.querySelector('.stock-edgar-grid')?.remove();
      return {title,text:reportHtmlToText(copy.innerHTML),charts};
    });
    const title=report.querySelector('.ticker-report-header h1')?.textContent?.trim()||symbol+' Research Report';
    const generatedAt=new Date().toLocaleString('en-US',{dateStyle:'medium',timeStyle:'short'});
    const response=await fetch('/options/api/ticker-report/pdf',{signal:controller.signal,method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,title,generated_at:generatedAt,sections})});
    if(!response.ok){
      const error=await response.json().catch(()=>({}));
      throw Error(error.detail||'PDF generation failed ('+response.status+').');
    }
    const blob=await response.blob();
    if(tickerReportPdfUrl)URL.revokeObjectURL(tickerReportPdfUrl);
    tickerReportPdfUrl=URL.createObjectURL(blob);
    const pages=Number(response.headers.get('X-PDF-Pages'));
    const link=document.createElement('a');
    link.className='refresh-btn ticker-report-pdf-link';
    link.href=tickerReportPdfUrl;
    link.download='RHTC_'+symbol+'_Research_Report.pdf';
    link.textContent='Download PDF';
    const viewLink=document.createElement('a');
    viewLink.className='refresh-btn secondary';viewLink.href=tickerReportPdfUrl;viewLink.target='_blank';viewLink.rel='noopener';viewLink.textContent='Open PDF';
    action.replaceWith(viewLink,link);
    note.textContent=pages>0?'PDF ready · '+pages+(pages===1?' page':' pages'):'PDF ready.';
  }catch(error){
    try{pdfWindow?.close()}catch{}
    action.disabled=false;action.textContent='Generate PDF';
    note.textContent=controller.signal.aborted?'PDF generation timed out. Try again.':'Could not create PDF. '+error.message;
    return;
  }finally{
    clearTimeout(timeout);
  }
  // iPad Safari may display only page one of an embedded PDF.
  // Navigate the whole tab after the preview's download controls are ready.
  try{
    if(pdfWindow&&!pdfWindow.closed)pdfWindow.location.replace(tickerReportPdfUrl);
  }catch{
    note.textContent+=' Select Open PDF to view the report.';
  }
}
async function printTickerReport(){
  const context=window.stockQuoteContext||{},symbol=String(context.symbol||'').toUpperCase(),button=$('#detail-print-btn'),report=$('#ticker-print-report'),modal=$('#detail-modal');
  if(!symbol||!context.quote||!report){toast('Load a stock quote before creating the report.');return}
  button.disabled=true;
  $('#detail-print-status').textContent='Loading ticker data and current-source research. Slow requests time out after 90 seconds.';
  let ready=false;
  try{
    const call=context.call&&hasAnalyzableCallData(context.call)?{...context.call,symbol,price:context.quote.price,change:context.quote.change,change_pct:context.quote.change_pct,source:context.call.source||context.quote.source}:null;
    const callDetails=call?$('#detail-content').innerHTML:'';
    const requests=[
      getOrCreateStockReport(symbol,context.quote).then(data=>({data})).catch(error=>({error})),
      getOrCreateCeoRiskReport(symbol).then(data=>({data})).catch(error=>({error})),
      reportJson('/options/api/ticker-news',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})}).then(data=>({data})).catch(error=>({error})),
      call?reportJson('/options/api/symbol-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,screen:analysisScreenForRow(call)})}).then(data=>({data})).catch(error=>({error})):Promise.resolve({error:new Error('No covered-call contract is selected.')})
    ];
    requests.push(window.stockEdgarReport(symbol).catch(error=>'<p>EDGAR unavailable. '+safe(error.message)+'</p>'));
    const [stock,ceo,news,callReport,edgar]=await Promise.all(requests);
    if(window.stockQuoteContext!==context)return;
    const overview=$('#detail-company-overview').innerHTML;
    const quoteData=$('#detail-quote-content').innerHTML;
    const quoteSource='<p class="detail-quote-source">'+safe(stockQuoteSource(context.quote))+'</p>';
    const earnings=$('#detail-stock-earnings').innerHTML;
    const stockReport=stock.data||{};
    const stockText=stockReport.analysis||[stockReport.summary,stockReport.details].filter(Boolean).join('\n\n');
    const stockMarkup=stock.error
      ?'<p class="ticker-report-unavailable">Stock analysis unavailable: '+safe(stock.error.message)+'</p>'
      :'<div class="ticker-report-rating"><b>'+safe(stockReport.rating_label||'Unrated')+'</b>'+(stockReport.rating!==null&&stockReport.rating!==undefined?' · '+safe(String(stockReport.rating))+'/5':'')+'</div>'+(stockText?renderImpactAnalysis(stockText):'<p>No saved analysis text was returned.</p>')+'<h3>Sources</h3>'+reportCitationsMarkup(stockReport.citations);
    const newsMarkup=news.error
      ?'<p class="ticker-report-unavailable">News unavailable: '+safe(news.error.message)+'</p>'
      :renderImpactAnalysis(news.data.summary||'No current news summary was returned.',{includeSummary:true})+'<h3>Sources</h3>'+reportCitationsMarkup(news.data.citations);
    const callData=callReport.data||{};
    const callMarkup=callReport.error
      ?'<p class="ticker-report-unavailable">Call analysis unavailable: '+safe(callReport.error.message)+'</p>'
      :renderAnalysis(callData.analysis||'No call analysis was returned.')+'<h3>Sources</h3>'+reportCitationsMarkup(callData.citations);
    const ceoReport=ceo.data||{};
    const ceoMarkup=ceo.error
      ?'<p class="ticker-report-unavailable">CEO Risk report unavailable: '+safe(ceo.error.message)+'</p>'
      :'<div class="ticker-report-rating"><b>'+safe(ceoReport.risk_rating||'Unrated')+' CEO Risk · '+safe(String(ceoReport.risk_score??'—'))+'/100</b><span>Confidence '+safe(String(ceoReport.confidence??'—'))+'%</span></div>'+ceoRiskReportMarkup(ceoReport)+'<h3>Sources</h3>'+reportCitationsMarkup(ceoReport.citations);
    const generated=new Date().toLocaleString('en-US',{dateStyle:'medium',timeStyle:'short'});
    const title=$('#detail-title').textContent.trim();
    report.innerHTML='<div class="ticker-report-toolbar"><button class="refresh-btn ticker-report-fullscreen" type="button">Full screen</button><button class="refresh-btn" type="button" data-dashboard-action="printPreparedTickerReport">Generate PDF</button><button class="refresh-btn secondary" type="button" data-dashboard-action="closeTickerReportPreview">Back to quote</button><span>Generate a PDF to open, print, or save to Files.</span></div>'+
      '<header class="ticker-report-header"><div class="ticker-report-brand"><span class="ticker-report-mark">RHTC</span><span>THREE PEAKS · RESEARCH</span></div><p>COMPREHENSIVE TICKER REPORT</p><h1>'+safe(title)+'</h1><small>Prepared '+safe(generated)+' · Quote and research data may have different timestamps.</small></header>'+
      reportSection('Company overview',overview)+
      reportSection('Quote data',quoteData+quoteSource+callDetails)+
      reportSection('Earnings dates and EPS',earnings)+
      reportSection('SEC EDGAR',edgar)+
      reportSection('Stock analysis',stockMarkup,stock.error?'Saved stock analysis was not available.':'Latest saved assessment; created if missing.')+
      reportSection('Current news',newsMarkup,'Current-source search for this ticker.')+
      reportSection('Covered-call analysis',callMarkup,call?'Analysis of the displayed contract.':'No analyzable contract was selected on the quote screen.')+
      reportSection('CEO Risk',ceoMarkup,ceo.error?'Saved CEO Risk report was not available.':'Latest saved assessment; created if missing.')+
      '<footer class="ticker-report-footer">RHTC · Three Peaks Research<br>Source and quote timestamps are shown where supplied. Research is informational and is not a trade instruction.</footer>';
    const panel=modal.querySelector('.detail-modal'),toggle=report.querySelector('.ticker-report-fullscreen');
    const active=panel.classList.contains('is-fullscreen');
    toggle.textContent=active?'Exit full screen':'Full screen';
    toggle.setAttribute('aria-pressed',String(active));
    toggle.onclick=()=>toggleReportFullscreen(modal,panel,[toggle,$('#detail-fullscreen-toggle')]);
    report.hidden=false;modal.querySelector('.detail-modal').classList.add('report-preview-mode');
    button.hidden=true;button.disabled=false;$('#detail-print-status').textContent='';
    modal.querySelector('.detail-modal').scrollTop=0;report.scrollIntoView({block:'start'});
    ready=true;
  }catch(error){
    $('#detail-print-status').textContent='Report preparation failed: '+error.message;
    toast('Could not prepare the report: '+error.message);
  }finally{
    if(!ready){report.hidden=true;modal.querySelector('.detail-modal').classList.remove('report-preview-mode');button.disabled=false}
  }
}

async function loadShortSales(symbol, cell){
  const value=cell.querySelector('b');
  const note=cell.querySelector('small');
  try{
    const response=await fetch('/options/api/short-sales/'+encodeURIComponent(symbol));
    if(!response.ok)throw Error('Short-sales data unavailable');
    const payload=await response.json(),result=payload.short_sales;
    if(!result){
      note.textContent=payload.status==='symbol_missing'?'No volume reported for this ticker':'FINRA feed unavailable';
      return;
    }
    value.textContent=fmt(result.short_volume_pct,2)+'%';
    note.textContent=Number(result.short_volume).toLocaleString('en-US')+' shares · '+result.date;
    cell.title=Number(result.short_volume).toLocaleString('en-US')+' short shares out of '+Number(result.total_volume).toLocaleString('en-US')+' total shares reported to FINRA.';
  }catch{
    note.textContent='Short-sales data unavailable';
  }
}

function marketContextCard(label, content, analyticalValue){
  const card=document.createElement('section');
  card.className='detail-quote-stat detail-market-context';
  const title=document.createElement('h3');
  title.innerHTML=metricDot()+safe(label);
  card.append(title);
  if(analyticalValue)marketContextLine(card,analyticalValue);
  card.append(content);
  return card;
}

function marketContextLine(content, text, tag='small'){
  const line=document.createElement(tag);
  line.textContent=text;
  content.append(line);
  return line;
}

function marketContextSource(content, url, label){
  try{
    const parsed=new URL(url);
    if(parsed.protocol!=='https:'||parsed.username||parsed.password)return;
    const link=marketContextLine(content,label,'a');
    link.href=parsed.href;
    link.target='_blank';
    link.rel='noopener noreferrer';
  }catch{}
}

async function loadMarketContext(symbol, resource, target, render, query='', method='GET', renderUnavailable=false){
  const output=document.createElement('div');
  output.textContent='Loading…';
  output.setAttribute('aria-live','polite');
  target.replaceChildren(output);
  try{
    const response=await fetch('/options/api/'+resource+'/'+encodeURIComponent(symbol)+query,{method});
    if(!response.ok)throw Error('Data temporarily unavailable');
    const result=await response.json();
    output.replaceChildren();
    render(output,result);
  }catch{
    if(renderUnavailable){output.replaceChildren();render(output,null)}
    else output.textContent='Data temporarily unavailable';
  }
}

const marketCount=value=>Number.isFinite(value)?value.toLocaleString('en-US'):'—';

function shortMetric(target,label,value,analyticalValue,status='neutral'){
  const row=marketContextLine(target,'','div');
  row.className='detail-short-metric';
  const name=marketContextLine(row,'','strong');
  name.innerHTML=metricDot(status)+safe(label);
  marketContextLine(row,value,'b');
  marketContextLine(row,analyticalValue);
  return row;
}

const shortPercent=value=>Number.isFinite(value)?fmt(value,2)+'%':'Unavailable';

function renderShortInterest(target, result){
  const shares=Number.isFinite(result?.short_interest_shares)
    ? marketCount(result.short_interest_shares)+' shares short' : 'Reported short interest unavailable';
  marketContextLine(target,shares,'b');
  if(result?.settlement_date)marketContextLine(target,'Settlement '+result.settlement_date);
  const float=shortMetric(target,'Short interest % of float',shortPercent(result?.short_interest_float_pct),'High');
  if(result?.float_as_of)marketContextLine(float,'Float as of '+result.float_as_of);
  if(result?.float_source_url)marketContextSource(float,result.float_source_url,'FMP public float');

  const change=result?.short_interest_change_30d_pct;
  const trend=shortMetric(target,'Short interest % change over 30 days',
    Number.isFinite(change)?changeText(change,'%'):'Unavailable','High',changeClass(-change)||'neutral');
  if(result?.comparison_settlement_date)marketContextLine(trend,'Compared with '+result.comparison_settlement_date);
  trend.title='Compares shares short with the settlement closest to 30 calendar days earlier, within seven days.';
  shortMetric(target,'Days to cover',Number.isFinite(result?.days_to_cover)?fmt(result.days_to_cover,2):'Unavailable','High');
  marketContextSource(target,result?.source_url||'https://www.finra.org/finra-data/browse-catalog/equity-short-interest','FINRA Equity Short Interest');
}

function renderShortSalesAverage(target,result){
  marketContextLine(target,shortPercent(result?.average_short_volume_pct),'b');
  if(result?.end_date)marketContextLine(target,result.start_date+' to '+result.end_date);
  marketContextSource(target,result?.source_url||'https://www.finra.org/finra-data/browse-catalog/short-sale-volume-data','FINRA volume data');
}

function renderStockBorrow(target,result){
  shortMetric(target,'Shares available to borrow',Number.isFinite(result?.shares_available)
    ? marketCount(result.shares_available) : 'Unavailable','Moderate–High');
  shortMetric(target,'Annualized borrowing fee',shortPercent(result?.annual_fee_pct),'Moderate–High');
  if(result?.retrieved_at){
    marketContextLine(target,'Retrieved '+new Date(result.retrieved_at).toLocaleString());
    marketContextSource(target,result.source_url,'IBKR stock loan');
  }else{
    marketContextLine(target,'No IBKR stock-loan data available');
  }
}

function renderOptionsFlow(target, result){
  if(['available','partial'].includes(result.status)){
    marketContextLine(target,marketCount(result.put_volume)+' puts · '+marketCount(result.call_volume)+' calls','b');
    marketContextLine(target,Number.isFinite(result.put_call_ratio)
      ? 'Put/call volume ratio '+fmt(result.put_call_ratio,2) : 'Put/call volume ratio unavailable');
    marketContextLine(target,[result.expiry && 'Expires '+result.expiry,result.session_date && 'Session '+result.session_date].filter(Boolean).join(' · '));
    if(result.source)marketContextLine(target,result.source==='tradier_sandbox'?'Tradier sandbox · delayed':'Tradier');
    if(result.reason)marketContextLine(target,result.reason);
  }else{
    marketContextLine(target,result.reason||'Traded options volume unavailable');
  }
  marketContextLine(target,'Buy-to-open / write-to-open unavailable');
  if(result.buy_write?.reason)marketContextLine(target,result.buy_write.reason);
}

function loadOptionsFlow(symbol,expiry){
  const target=$('#detail-options-flow-content');
  if(!symbol||!target)return;
  const query=expiry?'?'+new URLSearchParams({expiry}):'';
  if(target.dataset.scope===query)return;
  target.dataset.scope=query;
  return loadMarketContext(symbol,'options-flow',target,renderOptionsFlow,query);
}

function renderFundedBacklog(target,result,symbol){
  if(!result?.amount){
    marketContextLine(target,result?.detail||'Funded backlog unavailable in the filings checked');
    const reported=result?.reported_backlog;
    const label={total_backlog:'Reported total backlog',remaining_performance_obligations:'Remaining performance obligations'}[reported?.scope];
    if(label&&reported.amount){
      marketContextLine(target,label,'strong');
      marketContextLine(target,reported.amount,'b');
      if(reported.as_of)marketContextLine(target,'As of '+reported.as_of);
      marketContextSource(target,reported.source_url,reported.source_title||'Issuer disclosure');
    }
    const query=new URLSearchParams({CIK:symbol,owner:'exclude'});
    marketContextSource(target,'https://www.sec.gov/cgi-bin/browse-edgar?'+query,'View issuer filings on SEC EDGAR');
    return;
  }
  marketContextLine(target,String(result.amount),'b');
  if(result.as_of)marketContextLine(target,'As of '+result.as_of);
  const schedule=Array.isArray(result.schedule)?result.schedule:[];
  if(schedule.length){
    marketContextLine(target,'Expected conversion','strong');
    for(const row of schedule){
      marketContextLine(target,[row.period,row.amount].filter(Boolean).join(' · '));
      if(row.source_url&&row.source_url!==result.source_url)marketContextSource(target,row.source_url,'Conversion disclosure');
    }
  }else{
    marketContextLine(target,'Conversion schedule unavailable');
  }
  marketContextSource(target,result.source_url,result.source_title||'Issuer disclosure');
  if(result.evidence){
    const disclosure=document.createElement('details');
    marketContextLine(disclosure,'Disclosure excerpt','summary');
    marketContextLine(disclosure,result.evidence);
    target.append(disclosure);
  }
}

function showStockMarketContext(symbol,grid){
  const interest=document.createElement('div');
  const average=document.createElement('div');
  const borrow=document.createElement('div');
  const flow=document.createElement('div');
  flow.id='detail-options-flow-content';
  marketContextLine(flow,'Select a call to see options volume at its expiration.');
  const backlog=document.createElement('div');
  const search=marketContextLine(backlog,'Check issuer filings','button');
  search.type='button';
  const evidence=document.createElement('div');
  backlog.append(evidence);
  marketContextLine(backlog,'Uses source research and OpenAI API credits.');
  search.onclick=async()=>{
    search.disabled=true;
    try{await loadMarketContext(symbol,'funded-backlog',evidence,(target,result)=>renderFundedBacklog(target,result,symbol),'','POST')}
    finally{search.disabled=false}
  };
  const averageCard=marketContextCard('20-day average short sales %',average,'Moderate');
  averageCard.title='Arithmetic mean of daily short-sale percentages across the latest 20 published FINRA sessions.';
  grid.append(averageCard,marketContextCard('Short interest',interest),marketContextCard('Stock borrow',borrow),
    marketContextCard('Options flow',flow),marketContextCard('Funded backlog',backlog));
  void loadMarketContext(symbol,'short-interest',interest,renderShortInterest,'','GET',true);
  void loadMarketContext(symbol,'short-sales-average',average,renderShortSalesAverage,'','GET',true);
  void loadMarketContext(symbol,'stock-borrow',borrow,renderStockBorrow,'','GET',true);
}

function quoteTimestamp(value){
  if(!value)return 'Unavailable';
  return Number.isFinite(Number(value))&&Number(value)>0?new Date(Number(value)).toLocaleString():String(value);
}

function stockQuoteSource(quote){
  const label=quote.source==='demo'?'Illustrative demo values · Not live market data':
    quote.source==='tradier_sandbox'?'Tradier sandbox stock quote · May be delayed':'Tradier stock quote';
  return label+' · Quote time: '+quoteTimestamp(quote.quote_time);
}

async function viewChain(symbol,accountOverride,{showReports=false,showEarnings=false}={}){
  const view=++expectedMoveView;
  closeStockReportViewer();
  $('#holding-call-picker').hidden=true;
  expiryMove=null;
  const accounts=accountOverride ?? state.rows.find(row=>row.symbol===symbol)?.screenerAccounts ?? state.accounts;
  renderQuoteHoldings(symbol,accounts);
  const modal=$('#detail-modal'),quoteBox=$('#detail-quote-content');
  modal.querySelectorAll('.stock-details-group, .stock-details-section').forEach(section=>{section.open=false});
  if(showEarnings){
    const earnings=$('#detail-stock-earnings');
    earnings.closest('.stock-details-group').open=true;
    earnings.closest('.stock-details-section').open=true;
  }
  $('#detail-title').textContent=symbol+' stock quote and covered-call screen';
  document.dispatchEvent(new CustomEvent('rhtc:holding-opened', {detail: {symbol, accounts, account: accounts.length===1?accounts[0]:'all'}}));
  $('#detail-subtitle').textContent='Loading stock quote…';
  $('#detail-company-overview').innerHTML='<div class="loading">Loading company overview…</div>';
  $('#detail-stock-earnings').replaceChildren();
  window.stockQuoteContext=null;
  $('#stock-edgar-btn').disabled=true;
  $('#stock-edgar-btn').setAttribute('aria-expanded','false');
  $('#stock-edgar-results').hidden=true;
  $('#stock-edgar-results').replaceChildren();
  renderSelectedCall();
  $('#stock-reports-btn').disabled=true;$('#stock-reports-btn').title='Saved stock reports';
  $('#detail-ceo-risk-btn').disabled=true;
  $('#detail-ceo-risk-results').hidden=true;
  $('#detail-ceo-risk-status').textContent='';
  $('#detail-ceo-risk-content').replaceChildren();
  $('#detail-buffett-btn').disabled=true;
  $('#detail-buffett-results').hidden=true;
  $('#detail-buffett-status').textContent='';
  $('#detail-buffett-content').replaceChildren();
  $('#stock-analyze-btn').disabled=true;$('#stock-analysis-status').textContent='Uses current-source research and OpenAI API credits.';
    $('#stock-analysis-results').hidden=true;$('#stock-analysis-summary').innerHTML='';$('#stock-analysis-details').innerHTML='';$('#stock-analysis-sources').innerHTML='';
  $('#ticker-news-btn').disabled=true;$('#ticker-news-progress').hidden=true;$('#ticker-news-status').textContent='';$('#ticker-news-results').hidden=true;$('#ticker-news-content').innerHTML='';$('#ticker-news-sources').innerHTML='';
  quoteBox.innerHTML='<div class="loading">Retrieving stock quote…</div>';
  openFullscreenModal(modal,modal.querySelector('.detail-modal'),$('#detail-fullscreen-toggle'));
  try{
    const quote=await fetchQuoteData('/options/api/quote/'+encodeURIComponent(symbol));
    if(view!==expectedMoveView)return;
    window.stockQuoteContext={symbol,quote};
    $('#stock-edgar-btn').disabled=false;
    $('#detail-buffett-btn').disabled=false;
    $('#detail-stock-earnings').innerHTML=renderEarningsEvents(quote);
    const stockReportCount=Number(((state.rows||[]).find(row=>row.symbol===symbol)||(state.watchlist||[]).find(row=>row.symbol===symbol))?.stock_report_count)||0;
    updateStockReportsButton(symbol,stockReportCount);
    $('#stock-analyze-btn').disabled=false;
    $('#detail-ceo-risk-btn').disabled=false;
    $('#ticker-news-btn').disabled=false;
    $('#detail-title').textContent=quote.description?symbol+' · '+quote.description:symbol+' stock quote and covered-call screen';
    $('#detail-subtitle').textContent=stockQuoteSource(quote);
    const companyProfile=quote.company_profile&&typeof quote.company_profile==='object'?{...quote.company_profile}:{};
    if(Object.prototype.hasOwnProperty.call(quote,'strategic_equity')){companyProfile.strategic_equity=quote.strategic_equity;companyProfile.strategic_equity_as_of=quote.strategic_equity_as_of;quote.company_profile=companyProfile;}
    if(!companyProfile.description){companyProfile.description_pending=true;quote.company_profile=companyProfile;void loadCompanyWebsiteProfile(symbol,quote.description)}
    $('#detail-company-overview').innerHTML=renderCompanyOverview(companyProfile,symbol,quote.description);
    quoteBox.innerHTML='<div class="detail-quote-stats">'+[
      quoteCell('Last',quote.price),
      quoteCell('Change',quote.change,'change'),
      quoteCell('Change %',quote.change_pct,'percent'),
      quoteCell('Bid',quote.bid),
      quoteCell('Ask',quote.ask),
      quoteCell('Open',quote.open),
      quoteCell('Day high',quote.high),
      quoteCell('Day low',quote.low),
      quoteCell('Volume',quote.volume,'volume'),
      quoteCell('52-H',quote.week_52_high),
      quoteCell('52-L',quote.week_52_low),
      quoteCell('Average volume',quote.average_volume,'volume'),
      quoteCell('Previous close',quote.previous_close),
      quoteCell('Market cap',quote.market_cap,'marketcap'),
      quoteCell('P/E ratio',quote.price_earnings_ratio,'ratio'),
      quoteCell('Earnings / share (TTM)',quote.earnings_per_share,'money'),
      quoteCell('Net margin (TTM)',quote.profit_margin,'margin'),
      quoteCell('Revenue (TTM)',quote.revenue,'money'),
      quoteCell('Shares outstanding',quote.shares_outstanding,'shares'),
      quoteCell('Total debt to capital',quote.total_debt_to_capital,'percentvalue'),
      quoteCell('Insider sentiment (MSPR)',quote.insider_sentiment_mspr,'mspr',quote.insider_sentiment_month?'MSPR range: −100 (net selling) to +100 (net buying). Latest month: '+quote.insider_sentiment_month+'.':'MSPR range: −100 (net selling) to +100 (net buying).')
    ].join('')+'</div>';
    const shortSales=document.createElement('div');
    shortSales.className='detail-quote-stat detail-short-sales';
    shortSales.innerHTML='<span>'+metricDot()+'Daily short sales %</span><b>—</b><small>Loading FINRA data…</small><small>Low in isolation</small><a href="https://www.finra.org/finra-data/browse-catalog/short-sale-volume-data" target="_blank" rel="noopener noreferrer">FINRA volume data</a>';
    const quoteGrid=quoteBox.querySelector('.detail-quote-stats');
    quoteGrid.append(shortSales);
    showStockMarketContext(symbol,quoteGrid);
    void loadShortSales(symbol,shortSales);
    setupHoldingCallPicker(symbol,quote,accounts,view);
    if(showReports&&modal.classList.contains('open')){
      const reports=$('#detail-stock-reports');
      reports.closest('.stock-details-group').open=true;
      reports.closest('.stock-details-section').open=true;
      void viewStockReports(symbol);
      reports.scrollIntoView({block:'nearest'});
    }
  }catch(error){
    if(view!==expectedMoveView)return;
    $('#detail-company-overview').replaceChildren();
    const signedOut=error.status===401;
    quoteBox.innerHTML='<p class="detail-quote-error">'+(signedOut?quoteSignInLink:safe(error.message))+'</p>';
    $('#detail-subtitle').textContent=signedOut?'Your dashboard session has expired.':'Quote details may be incomplete.';
    if(!signedOut)toast(symbol+': '+error.message);
  }
}
function hasAnalyzableCallData(row){
  const hasNumber=value=>value!==null&&value!==undefined&&value!==''&&Number.isFinite(Number(value));
  return Boolean(row)&&!row.error&&hasNumber(row.strike)&&Number(row.strike)>0&&String(row.expiry||'').trim()!==''&&hasNumber(row.bid)&&hasNumber(row.ask);
}
function analysisScreenForRow(row){
  const screen=Object.fromEntries(['price','change','change_pct','strike','expiry','dte','bid','ask','premium_yield','delta','iv','open_interest','volume','bid_size','ask_size','quote_time','source'].filter(key=>row[key]!==undefined).map(key=>[key,row[key]]));
  screen.contract=contractLabel(row);
  screen.quantity=screenerQuantity(row);
  screen.estimated_income=incomeForRow(row);
  screen.ask_yield=Number(row.price)>0&&Number(row.ask)>0?Number(row.ask)/Number(row.price)*100:null;
  return screen;
}
async function analyzeSymbol(symbol){activeNewsStory=null;activeAnalysisCitations=[];
  const modal=$('#symbol-analysis-modal'),body=$('#symbol-analysis-body'),sources=$('#symbol-analysis-sources'),status=$('#symbol-analysis-status');
  const row=state.rows.find(item=>item.symbol===symbol)||{};
  const strike=Number(row.strike),expiry=String(row.expiry||'').trim(),contractParts=[];
  if(Number.isFinite(strike)&&strike>0)contractParts.push(`${fmt(strike)} Call`);
  if(/^\d{4}-\d{2}-\d{2}$/.test(expiry)){const [year,month,day]=expiry.split('-').map(Number);contractParts.push(new Date(Date.UTC(year,month-1,day)).toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}))}
  else if(expiry)contractParts.push(expiry);
  $('#symbol-analysis-title').textContent=contractParts.length?`${symbol} · ${contractParts.join(' · ')}`:`${symbol} · Deep analysis`;
  $('#symbol-analysis-subtitle').textContent=`${peakName(row.peak||'Other')} · Current-source research with citations`;
  stopNewsSpeech(false);resetAnalysisPodcast();$('#analysis-read-btn').hidden=true;$('#analysis-mp3-btn').disabled=true;body.textContent='Searching current sources and preparing the analysis…';sources.innerHTML='';status.textContent='';openFullscreenModal(modal,modal.querySelector('.analysis-modal'),$('#analysis-fullscreen-toggle'));
  const screen=analysisScreenForRow(row);
  try{
    const response=await fetch('/options/api/symbol-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,screen})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Analysis request failed.');
    if(data.call_score!==null&&data.call_score!==undefined&&Number.isFinite(Number(data.call_score))){
      state.rows=state.rows.map(item=>item.symbol===symbol?{...item,call_score:data.call_score}:item);
      state.watchlist=state.watchlist.map(item=>item.symbol===symbol?{...item,call_score:data.call_score,analysis_count:data.analysis_count}:item);
      renderRows();
    }
    body.innerHTML=renderAnalysis(data.analysis||'No analysis was returned.');
    sources.innerHTML=(data.citations||[]).map((citation,index)=>`<li><a href="${safeCitationHref(citation.url)}" target="_blank" rel="noopener noreferrer">${safe(citation.title||citation.url)}</a></li>`).join('');
    status.textContent=data.mode==='screen_fallback'?'Quote-based verdict · Current-source research did not finish':`Generated by ChatGPT${data.citations?.length?` · ${data.citations.length} cited sources`:''}`;
    updateAnalysisSpeechControls();
    $('#analysis-mp3-btn').disabled=false;
  }catch(error){body.textContent=error.message.includes('OPENAI_API_KEY')?'ChatGPT analysis is not enabled on the server yet. Add OPENAI_API_KEY to Railway Variables, then redeploy.':error.message;status.textContent='Analysis unavailable';}
}
let activeBuffettReportSymbol='',activeBuffettReportOffset=0,activeBuffettReportCount=0,activeBuffettReportId=null;
async function createBuffettReport(symbol){
  const response=await fetch('/options/api/buffett-screen',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})});
  const created=await response.json();if(!response.ok)throw Error(created.detail||'Could not create a Buffett report for '+symbol+'.');
  const score=Number(created.buffett_score??created.score_percent),criteria=Array.isArray(created.criteria)?created.criteria:[];
  for(const row of state.watchlist||[])if(String(row.symbol||'').toUpperCase()===symbol){
    row.buffett_pass=created.buffett_pass;row.buffett_score=Number.isFinite(score)?score:null;row.buffett_updated_at=created.buffett_updated_at;row.buffett_report_count=Number(created.report_count)||1;
    row.buffett_criteria_json=JSON.stringify({buffett_pass:created.buffett_pass,buffett_score:row.buffett_score,score_percent:row.buffett_score,criteria:criteria,metrics:created.metrics,citations:created.citations});
  }
  renderSymbolList();
  return created;
}
function buffettReportMarkup(report){
  const reportCriteria=report.criteria||[],criteriaPassed=reportCriteria.filter(item=>Number(item.score)===4||item.pass).length,criteriaTotal=Number(report.criteria_total)||reportCriteria.length||13;
  const scoreValue=Number(report.score_percent),scorePercent=Number.isFinite(scoreValue)?scoreValue:(criteriaPassed/criteriaTotal*100);
  const ratingLabel=String(report.rating_label||((scorePercent<25)?'Avoid':(scorePercent<45)?'Sell':(scorePercent<65)?'Watch':(scorePercent<80)?'Buy':'Bargain'));
  const scoreMarkup='<div class="buffett-overall-score score rating-'+safe(ratingLabel.toLowerCase())+'"><b>'+safe(ratingLabel.toUpperCase())+' · '+scorePercent.toFixed(1)+'/100</b></div>';
  const metrics=report.metrics||{};
  const labels={market_cap_usd:'Market capitalization',cash_and_short_term_investments_usd:'Cash and short-term investments',total_interest_bearing_debt_usd:'Interest-bearing debt',operating_cash_required_usd:'Operating cash reserve',normalized_annual_net_income_usd:'Normalized annual net income',annual_dividend_per_share_usd:'Annual dividend per share',share_price_usd:'Share price',dividend_yield_percent:'Dividend yield',dividend_coverage_earnings:'Dividend coverage · earnings',dividend_coverage_free_cash_flow:'Dividend coverage · free cash flow',gross_margin_percent:'Gross margin',return_on_equity_percent:'Return on equity',net_profit_margin_percent:'Net profit margin',cash_available_after_essential_expenses_severe_drop_usd:'Cash after severe-drop essential expenses',annual_cash_needs_severe_drop_usd:'Annual cash needs · severe-drop case'};
  const metricsMarkup=Object.entries(labels).map(([key,label])=>{const value=metrics[key];let shown='Unavailable';if(value!==null&&value!==undefined&&Number.isFinite(Number(value))){const n=Number(value);shown=key.endsWith('_usd')?'$'+n.toLocaleString('en-US',{maximumFractionDigits:2}):key.endsWith('_percent')?n.toFixed(2)+'%':n.toLocaleString('en-US',{maximumFractionDigits:3})}return '<div class="buffett-metric"><span>'+safe(label)+'</span><b>'+safe(shown)+'</b></div>'}).join('');
  const savedAnalysis=report.saved_stock_analysis||{},sourceReview=report.source_review||[],finnhubStatus=report.finnhub_data_status||{},finnhubFields=report.finnhub_filled_fields||[],secStatus=report.sec_data_status||{};
  const savedReports=Array.isArray(savedAnalysis.reports)?savedAnalysis.reports:(savedAnalysis.found?[savedAnalysis]:[]);
  let reviewHtml=savedAnalysis.found?'<p class="buffett-source-summary">Reviewed '+safe(String(savedAnalysis.report_count||savedReports.length||1))+' saved stock analysis report'+((Number(savedAnalysis.report_count||savedReports.length||1)===1)?'':'s')+' from newest to oldest:</p><ol class="buffett-stock-report-history">'+savedReports.map(item=>'<li>Report '+safe(String(item.report_id||''))+' · '+safe(newsTimestamp(item.created_at))+' · '+safe(item.rating_label||'Unrated')+'</li>').join('')+'</ol>':'<p class="buffett-source-summary">No saved stock analysis was available for this ticker.</p>';
  const secAvailable=Array.isArray(secStatus.available_fields)?secStatus.available_fields:[],secFilled=Array.isArray(secStatus.filled_fields)?secStatus.filled_fields:[];
  const fieldLabel=value=>String(value).replace(/_usd$/,'').replace(/_percent$/,'%').replaceAll('_',' ');
  const secLine='SEC Company Facts: '+safe(secStatus.status||'unavailable')+(secStatus.form?' · '+safe(secStatus.form)+' period ended '+safe(secStatus.period_end||'')+' (filed '+safe(secStatus.filed_date||'')+')':'')+(secStatus.annual_period_end?' · annual statements through '+safe(secStatus.annual_period_end):'')+(secAvailable.length?' · extracted '+safe(String(secAvailable.length))+' fields':'')+(secFilled.length?' · applied: '+safe(secFilled.map(fieldLabel).join(', ')):'')+(secStatus.detail?' · '+safe(secStatus.detail):'');
  reviewHtml+='<p class="buffett-source-summary">'+secLine+'</p>';
  const finnhubLine='Finnhub data: '+safe(finnhubStatus.status||'unavailable')+' · '+safe(String(finnhubStatus.annual_periods||0))+' annual and '+safe(String(finnhubStatus.quarterly_periods||0))+' quarterly periods'+(finnhubFields.length?' · filled missing fields: '+safe(finnhubFields.map(x=>String(x).replace(/_usd$/,'').replace(/_percent$/,'%').replaceAll('_',' ')).join(', ')):'');
  reviewHtml+='<p class="buffett-source-summary">'+finnhubLine+'</p>';
  if(finnhubStatus.detail)reviewHtml+='<p class="buffett-source-summary">'+safe(finnhubStatus.detail)+'</p>';
  reviewHtml+=sourceReview.length?'<div class="buffett-source-review-list">'+sourceReview.map(item=>'<a class="buffett-source-review-item '+(item.status==='reviewed'?'reviewed':'unavailable')+'" href="'+safeCitationHref(item.url)+'" target="_blank" rel="noopener noreferrer" aria-label="Open source: '+safe(item.title||item.url)+'"><span class="buffett-source-link-title">'+safe(item.title||item.url)+'</span><span>'+(item.status==='reviewed'?(item.truncated?'Reviewed first 750 KB':'Fetched and reviewed'):'Could not fetch')+(item.characters?' · '+safe(String(item.characters))+' chars':'')+'</span>'+(item.detail?'<small>'+safe(item.detail)+'</small>':'')+'</a>').join('')+'</div>':'<p class="buffett-source-summary">No source links were stored in the saved analysis.</p>';
  const sourceReviewMarkup=reviewHtml;

  const criterionGrades=['DEFICIENT','WEAK','MIXED','STRONG','FULL STANDARD'];
  const criteriaMarkup=(report.criteria||[]).slice().sort((a,b)=>Number(a.id)-Number(b.id)).map(item=>{const rawScore=Number(item.score),criterionScore=Number.isFinite(rawScore)?Math.max(0,Math.min(4,Math.round(rawScore))):(item.pass?4:0);return '<li class="buffett-criterion '+(criterionScore>=3?'pass':'fail')+' score-'+criterionScore+'"><div><b>'+safe(String(item.id)+'. '+(item.name||''))+'</b><span>'+criterionGrades[criterionScore]+' · '+criterionScore+'/4</span></div><p>'+safe(item.evidence||'No supporting detail was saved.')+'</p></li>'}).join('');
  const citationsMarkup=(report.citations||[]).map(cite=>'<li><a href="'+safeCitationHref(cite.url)+'" target="_blank" rel="noopener noreferrer">'+safe(cite.title||cite.url)+'</a><small> · '+safe(cite.origin||'Source')+(cite.review_status?' · '+safe(cite.review_status):'')+'</small></li>').join('');
  return {score:scoreMarkup,metrics:metricsMarkup,'source-review':sourceReviewMarkup,
    criteria:criteriaMarkup,citations:citationsMarkup};
}
async function viewCurrentBuffettReport(){
  const context=window.stockQuoteContext;
  if(!context?.symbol)return;
  const {symbol}=context,button=$('#detail-buffett-btn'),panel=$('#detail-buffett-results');
  const status=$('#detail-buffett-status'),content=$('#detail-buffett-content');
  button.disabled=true;
  panel.hidden=false;
  status.textContent='Checking for a saved Buffett report…';
  content.replaceChildren();
  try{
    const response=await fetch('/options/api/buffett-screen/reports/'+encodeURIComponent(symbol)+'?offset=0',{cache:'no-store'});
    let report;
    if(response.status===404){
      if(window.stockQuoteContext!==context)return;
      status.textContent='Researching and creating a Buffett report…';
      report=await createBuffettReport(symbol);
    }else{
      const data=await response.json();
      if(!response.ok)throw Error(data.detail||'Saved Buffett report is unavailable.');
      report=data.report;
    }
    if(window.stockQuoteContext!==context)return;
    const sections=buffettReportMarkup(report);
    content.innerHTML=sections.score+
      '<h4>Financial metrics</h4><div class="buffett-report-metrics">'+sections.metrics+'</div>'+
      '<h4>Criteria</h4><ol class="buffett-report-criteria">'+sections.criteria+'</ol>'+
      '<h4>Source review</h4>'+sections['source-review']+
      '<h4>Sources</h4><ol class="analysis-sources">'+sections.citations+'</ol>';
    status.textContent=report.created_at?'Report from '+newsTimestamp(report.created_at):'';
  }catch(error){
    if(window.stockQuoteContext===context)status.textContent=error.message;
  }finally{
    if(window.stockQuoteContext===context)button.disabled=false;
  }
}
async function viewBuffettReports(symbol,offset=0){
  const modal=$('#buffett-report-modal'),status=$('#buffett-report-status');
  activeBuffettReportSymbol=symbol;activeBuffettReportId=null;modal.classList.add('open');status.textContent='Checking for a saved Buffett report…';
  $('#buffett-report-delete').disabled=true;$('#buffett-report-delete-all').disabled=true;
  $('#buffett-report-title').textContent=symbol+' · Buffett screen';
  $('#buffett-report-score').innerHTML='';$('#buffett-report-metrics').innerHTML='';$('#buffett-report-source-review').innerHTML='';$('#buffett-report-criteria').innerHTML='';$('#buffett-report-citations').innerHTML='';
  try{
    let response=await fetch('/options/api/buffett-screen/reports/'+encodeURIComponent(symbol)+'?offset='+encodeURIComponent(offset),{credentials:'same-origin',cache:'no-store'});
    let data=await response.json();
    if(response.status===404&&offset===0){
      status.textContent='No saved Buffett report for '+symbol+'. Creating one now…';
      await createBuffettReport(symbol);
      status.textContent='Buffett report created. Loading saved report…';
      response=await fetch('/options/api/buffett-screen/reports/'+encodeURIComponent(symbol)+'?offset=0',{credentials:'same-origin',cache:'no-store'});
      data=await response.json();
    }
    if(!response.ok)throw Error(data.detail||'Saved Buffett report is unavailable.');
    const report=data.report||{};activeBuffettReportOffset=Number(data.offset)||0;activeBuffettReportCount=Number(data.report_count)||0;activeBuffettReportId=Number(report.report_id)||null;
    $('#buffett-report-delete').disabled=!activeBuffettReportId;$('#buffett-report-delete-all').disabled=activeBuffettReportCount<1;
    $('#buffett-report-meta').textContent='Report '+(activeBuffettReportOffset+1)+' of '+activeBuffettReportCount+' · '+newsTimestamp(report.created_at);
    const sections=buffettReportMarkup(report);
    for(const [section,markup] of Object.entries(sections)){
      $('#buffett-report-'+section).innerHTML=markup;
    }
    $('#buffett-report-previous').disabled=activeBuffettReportOffset>=activeBuffettReportCount-1;
    $('#buffett-report-next').disabled=activeBuffettReportOffset<=0;status.textContent='';
  }catch(error){status.textContent=error.message;$('#buffett-report-previous').disabled=true;$('#buffett-report-next').disabled=true;$('#buffett-report-delete').disabled=true;$('#buffett-report-delete-all').disabled=true}
}
function navigateBuffettReport(direction){if(!activeBuffettReportSymbol)return;const offset=activeBuffettReportOffset+direction;if(offset<0||offset>=activeBuffettReportCount)return;viewBuffettReports(activeBuffettReportSymbol,offset)}
async function deleteBuffettReport(){
  if(!activeBuffettReportSymbol||!activeBuffettReportId)return;
  const symbol=activeBuffettReportSymbol,reportId=activeBuffettReportId;
  if(!confirm('Delete this Buffett report for '+symbol+'? This cannot be undone.'))return;
  const status=$('#buffett-report-status'),button=$('#buffett-report-delete');
  button.disabled=true;status.textContent='Deleting Buffett report…';
  try{
    const response=await fetch('/options/api/buffett-screen/reports/'+encodeURIComponent(symbol)+'/'+encodeURIComponent(reportId),{method:'DELETE',credentials:'same-origin'});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not delete the Buffett report.');
    for(const row of state.watchlist||[])if(row.symbol===symbol)row.buffett_report_count=Number(data.report_count)||0;
    if(Number(data.report_count)>0)await viewBuffettReports(symbol,Math.min(activeBuffettReportOffset,Number(data.report_count)-1));
    else{closeBuffettReportViewer();toast('Deleted the Buffett report. No saved reports remain for '+symbol+'.');}
  }catch(error){status.textContent=error.message;button.disabled=false}
}
async function deleteAllBuffettReports(){
  if(!activeBuffettReportSymbol||activeBuffettReportCount<1)return;
  const symbol=activeBuffettReportSymbol;
  if(!confirm('Delete all '+activeBuffettReportCount+' Buffett reports for '+symbol+'? This cannot be undone.'))return;
  const status=$('#buffett-report-status'),button=$('#buffett-report-delete-all');
  button.disabled=true;status.textContent='Deleting all Buffett reports…';
  try{
    const response=await fetch('/options/api/buffett-screen/reports/'+encodeURIComponent(symbol),{method:'DELETE',credentials:'same-origin'});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not delete Buffett reports.');
    for(const row of state.watchlist||[])if(row.symbol===symbol)row.buffett_report_count=0;
    closeBuffettReportViewer();toast('Deleted '+(Number(data.deleted_count)||0)+' Buffett reports for '+symbol+'.');
  }catch(error){status.textContent=error.message;button.disabled=false}
}
function closeBuffettReportViewer(){$('#buffett-report-modal').classList.remove('open')}

let activeStockReportSymbol='',activeStockReportOffset=0,activeStockReportCount=0,activeStockReportId=null;

let stockReportContext,stockReportLoad;

function openStockReportContext(symbol){
  const context={symbol};
  stockReportContext=context;
  $('#stock-report-ceo-content').replaceChildren();
  $('#stock-report-news-content').replaceChildren();
  $('#stock-report-news-status').textContent='Current news is separate from the saved analysis date.';
  $('#stock-report-load-news').disabled=false;
  void loadStockReportCeo(context);
}

async function loadStockReportCeo(context){
  const status=$('#stock-report-ceo-status'),content=$('#stock-report-ceo-content');
  status.textContent='Loading latest saved CEO Risk assessment…';
  try{
    const response=await fetch('/options/api/ceo-risk/reports/'+encodeURIComponent(context.symbol)+'?offset=0',{cache:'no-store'});
    if(stockReportContext!==context)return;
    if(response.status===404){
      status.textContent='No saved CEO Risk assessment. Use CEO on the Stock Quote screen to create one.';
      return;
    }
    const data=await response.json();
    if(stockReportContext!==context)return;
    if(!response.ok)throw Error(data.detail||'CEO Risk is unavailable.');
    const report=data.report;
    status.textContent='Latest saved assessment · '+newsTimestamp(report.created_at)+' · separate from the selected Stock Analysis.';
    content.innerHTML='<p><b>'+safe(report.risk_rating||'Unrated')+' · '+safe(report.risk_score??'—')+'/100</b></p>'
      +ceoRiskReportMarkup(report)+reportCitationsMarkup(report.citations);
  }catch(error){
    if(stockReportContext===context)status.textContent=error.message||'CEO Risk is unavailable.';
  }
}

$('#stock-report-load-news').addEventListener('click',async event=>{
  const context=stockReportContext;
  if(!context)return;
  const button=event.currentTarget,status=$('#stock-report-news-status'),content=$('#stock-report-news-content');
  button.disabled=true;
  status.textContent='Searching current news…';
  try{
    const data=await reportJson('/options/api/ticker-news',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:context.symbol})
    });
    if(stockReportContext!==context)return;
    status.textContent='Current news · '+newsTimestamp(new Date().toISOString())+' · separate from the saved analysis.';
    content.innerHTML=renderImpactAnalysis(data.summary||'No current news summary was returned.',{includeSummary:true})
      +reportCitationsMarkup(data.citations);
  }catch(error){
    if(stockReportContext===context)status.textContent=error.message||'Ticker news is unavailable.';
  }finally{
    if(stockReportContext===context)button.disabled=false;
  }
});

async function viewStockReports(symbol,offset=0){
  const status=$('#stock-report-status');
  if(stockReportContext?.symbol!==symbol)openStockReportContext(symbol);
  const load={};
  stockReportLoad=load;
  activeStockReportSymbol=symbol;
  activeStockReportId=null;
  activeStockReportCount=0;
  $('#stock-report-previous').disabled=true;
  $('#stock-report-next').disabled=true;
  $('#detail-stock-reports').hidden=false;
  status.textContent='Loading saved stock analysis…';
  $('#stock-report-delete').disabled=true;$('#stock-report-delete-all').disabled=true;
  $('#stock-report-title').textContent=symbol+' · Stock analysis';
  $('#stock-report-summary').innerHTML='';
  $('#stock-report-details').innerHTML='';
  $('#stock-report-citations').innerHTML='';
  $('#stock-report-quote').textContent='';
  $('#stock-report-earnings').innerHTML='';
  try{
    let response=await fetch('/options/api/stock-analysis/reports/'+encodeURIComponent(symbol)+'?offset='+encodeURIComponent(offset),{credentials:'same-origin',cache:'no-store'});
    let data=await response.json();
    if(stockReportLoad!==load)return;
    if(response.status===404&&offset===0){
      status.textContent='No saved stock analysis for '+symbol+'. Creating one now…';
      const quoteResponse=await fetch('/options/api/quote/'+encodeURIComponent(symbol),{credentials:'same-origin'});
      const quote=await quoteResponse.json();
      if(stockReportLoad!==load)return;
      if(!quoteResponse.ok)throw Error(quote.detail||'Could not load a quote for '+symbol+'.');
      response=await fetch('/options/api/stock-analysis',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,quote})});
      const created=await response.json();
      if(!response.ok)throw Error(created.detail||'Could not create a stock analysis for '+symbol+'.');
      for(const row of state.watchlist||[])if(String(row.symbol||'').toUpperCase()===symbol){row.stock_report_count=Number(created.report_count)||1;row.stock_score=created.rating??null;row.stock_rating_label=created.rating_label??null}
      renderSymbolList();
      if(stockReportLoad!==load)return;
      status.textContent='Stock analysis created. Loading saved report…';
      response=await fetch('/options/api/stock-analysis/reports/'+encodeURIComponent(symbol)+'?offset=0',{credentials:'same-origin',cache:'no-store'});
      data=await response.json();
    }
    if(stockReportLoad!==load)return;
    if(!response.ok)throw Error(data.detail||'Saved stock analysis is unavailable.');
    const report=data.report||{};
    activeStockReportOffset=Number(data.offset)||0;
    activeStockReportCount=Number(data.report_count)||0;
    activeStockReportId=Number(report.report_id)||null;
    const rating=Number(report.rating),label=report.rating_label||'Unrated';
    $('#stock-report-rating').innerHTML='<div class="stock-rating stock-rating-'+(Number.isInteger(rating)?rating:0)+'"><span>RHTC rating</span><b>'+(Number.isInteger(rating)?rating+' · ':'')+safe(label)+'</b></div>';
    $('#stock-report-meta').textContent='Report '+(activeStockReportOffset+1)+' of '+activeStockReportCount+' · '+newsTimestamp(report.created_at);
    $('#stock-report-summary').innerHTML=renderAnalysis(report.summary||'Summary was not saved.');
    $('#stock-report-details').innerHTML=renderImpactAnalysis(report.details||'Detailed analysis was not saved.');
    $('#stock-report-citations').innerHTML=(report.citations||[]).map(citation=>'<li><a href="'+safeCitationHref(citation.url)+'" target="_blank" rel="noopener noreferrer">'+safe(citation.title||citation.url)+'</a></li>').join('');
    const quote={...(report.quote||{}),symbol};
    $('#stock-report-earnings').innerHTML=renderEarningsEvents(quote);
    const price=Number(quote.price);
    $('#stock-report-quote').textContent='Quote snapshot: '+(quote.price!==null&&quote.price!==undefined&&Number.isFinite(price)?'$'+price.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}):'price unavailable')+' · '+(quote.quote_time||'timestamp unavailable')+' · '+(quote.source||'source unavailable');
    $('#stock-report-previous').disabled=activeStockReportOffset>=activeStockReportCount-1;
    $('#stock-report-next').disabled=activeStockReportOffset<=0;
    $('#stock-report-delete').disabled=!activeStockReportId;
    $('#stock-report-delete-all').disabled=activeStockReportCount<1;
    status.textContent='';
  }catch(error){
    if(stockReportLoad!==load)return;
    status.textContent=error.message;
    $('#stock-report-previous').disabled=true;
    $('#stock-report-next').disabled=true;
    $('#stock-report-delete').disabled=true;
    $('#stock-report-delete-all').disabled=true;
  }
}
function navigateStockReport(direction){
  if(!activeStockReportSymbol)return;
  const nextOffset=activeStockReportOffset+direction;
  if(nextOffset<0||nextOffset>=activeStockReportCount)return;
  viewStockReports(activeStockReportSymbol,nextOffset);
}
async function deleteStockReport(){
  if(!activeStockReportSymbol||!activeStockReportId)return;
  const symbol=activeStockReportSymbol,reportId=activeStockReportId;
  if(!confirm('Delete this stock analysis report for '+symbol+'? This cannot be undone.'))return;
  const status=$('#stock-report-status'),button=$('#stock-report-delete');button.disabled=true;status.textContent='Deleting stock analysis report…';
  try{
    const response=await fetch('/options/api/stock-analysis/reports/'+encodeURIComponent(symbol)+'/'+encodeURIComponent(reportId),{method:'DELETE',credentials:'same-origin'});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not delete the stock analysis report.');
    for(const row of state.rows||[])if(row.symbol===symbol){row.stock_report_count=Number(data.report_count)||0;row.stock_score=data.rating??null;row.stock_rating_label=data.rating_label??null}
    for(const row of state.watchlist||[])if(row.symbol===symbol){row.stock_report_count=Number(data.report_count)||0;row.stock_score=data.rating??null;row.stock_rating_label=data.rating_label??null}
    updateStockReportsButton(symbol,Number(data.report_count)||0);
    renderRows();renderSymbolList();
    if(Number(data.report_count)>0)await viewStockReports(symbol,Math.min(activeStockReportOffset,Number(data.report_count)-1));
    else{closeStockReportViewer();toast('Deleted the stock analysis report. No saved reports remain for '+symbol+'.')}
  }catch(error){status.textContent=error.message;button.disabled=false}
}
async function deleteAllStockReports(){
  if(!activeStockReportSymbol||activeStockReportCount<1)return;
  const symbol=activeStockReportSymbol;
  if(!confirm('PURGE all '+activeStockReportCount+' stock analysis reports for '+symbol+'? This cannot be undone.'))return;
  const status=$('#stock-report-status'),button=$('#stock-report-delete-all');button.disabled=true;status.textContent='Purging stock analysis reports…';
  try{
    const response=await fetch('/options/api/stock-analysis/reports/'+encodeURIComponent(symbol),{method:'DELETE',credentials:'same-origin'});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not delete stock analysis reports.');
    for(const row of state.rows||[])if(row.symbol===symbol){row.stock_report_count=0;row.stock_score=null;row.stock_rating_label=null}
    for(const row of state.watchlist||[])if(row.symbol===symbol){row.stock_report_count=0;row.stock_score=null;row.stock_rating_label=null}
    updateStockReportsButton(symbol,0);
    renderRows();renderSymbolList();closeStockReportViewer();toast('Purged '+(Number(data.deleted_count)||0)+' stock analysis reports for '+symbol+'.');
  }catch(error){status.textContent=error.message;button.disabled=false}
}
function closeStockReportViewer(){
  stockReportContext=undefined;
  stockReportLoad=undefined;
  $('#detail-stock-reports').hidden=true;
}

const failedCallAnalyses = new Set();
async function analyzeDisplayedSymbols(retryOnly = false){
  const button=$('#analyze-displayed-btn'),stockButton=$('#analyze-displayed-stocks-btn'),progress=$('#batch-analysis-status');
  const symbols=[...new Set([...document.querySelectorAll('#rows .ticker-details-btn')].map(el=>el.textContent.trim()).filter(Boolean))];
  const retryButton=$('#retry-call-analysis-btn');
  if(button.disabled||stockButton.disabled)return;
  const rowsBySymbol=new Map(state.rows.map(row=>[row.symbol,row]));
  const sets=[];
  const skipped=[];
  for(const symbol of symbols){
    if(retryOnly&&!failedCallAnalyses.has(symbol))continue;
    const stockRow=rowsBySymbol.get(symbol);
    const row=stockRow&&screenerPinnedRow(stockRow);
    if(!hasAnalyzableCallData(row)){
      skipped.push(`${symbol}: option data unavailable`);
      continue;
    }
    sets.push({symbol,calls:[analysisScreenForRow(row)]});
  }
  if(!sets.length){
    progress.textContent=retryOnly?'No failed calls with a quoted pin in this view.':'There are no quoted pinned calls to analyze.';
    progress.title=skipped.join('\n');
    toast(progress.textContent);
    return;
  }
  failedCallAnalyses.clear();
  retryButton.hidden=true;
  const failures=[];
  let updated=0;
  progress.removeAttribute('title');
  button.disabled=true;stockButton.disabled=true;
  try{
    for(const [index,{symbol,calls}] of sets.entries()){
      progress.textContent=`Analyzing call set ${index+1}/${sets.length} · ${symbol}`;
      try{
        const data=await reportJson('/options/api/call-set-analysis',{
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,calls})
        });
        if(!Number.isFinite(data.call_score))throw Error('No set score returned.');
        state.rows=state.rows.map(row=>row.symbol===symbol?{...row,call_score:data.call_score}:row);
        state.watchlist=state.watchlist.map(row=>row.symbol===symbol?{...row,call_score:data.call_score}:row);
        updated++;
      }catch(error){
        const reason=error.name==='AbortError'?'Analysis request timed out.':
          error instanceof TypeError?'Connection interrupted while loading the analysis.':error.message;
        failedCallAnalyses.add(symbol);
        failures.push(`${symbol}: ${reason}`);
      }
    }
    const summary=[
      `Updated ${updated}/${sets.length} call-set scores`,
      failures.length ? `${failures.length} failed` : '',
      skipped.length ? `${skipped.length} skipped (no quoted pin)` : ''
    ].filter(Boolean).join(' · ');
    progress.textContent=failures.length ? `${summary}. ${failures[0]}` : summary;
    progress.title=[...failures,...skipped].join('\n');
    toast(summary);
  }finally{
    button.disabled=false;stockButton.disabled=false;
    retryButton.hidden=!failedCallAnalyses.size;
    if(updated)renderRows();
  }
}
async function analyzeDisplayedStocks(){
  const button=$('#analyze-displayed-stocks-btn'),callButton=$('#analyze-displayed-btn'),progress=$('#batch-analysis-status');
  const symbols=[...new Set([...document.querySelectorAll('#rows .ticker-details-btn')].map(el=>el.textContent.trim()).filter(Boolean))];
  if(!symbols.length){toast('There are no displayed stocks to analyze.');return}
  const labels={1:'Avoid',2:'Sell',3:'Watch',4:'Grow',5:'Bargain'};
  const skipped=[];
  let updated=0,completed=0,receivedReport=false;
  button.disabled=true;callButton.disabled=true;progress.title='';
  try{
    const batchSize=200,batchCount=Math.ceil(symbols.length/batchSize);
    for(let batchIndex=0;batchIndex<batchCount;batchIndex++){
      const batch=symbols.slice(batchIndex*batchSize,(batchIndex+1)*batchSize);
      for(const symbol of batch){
      progress.textContent=`Batch ${batchIndex+1}/${batchCount} · completed ${completed} of ${symbols.length} · analyzing ${symbol}`;
      try{
        const quoteResponse=await fetch('/options/api/quote/'+encodeURIComponent(symbol));
        const quote=await quoteResponse.json();
        if(!quoteResponse.ok)throw Error(quote.detail||'Stock quote request failed');
        const response=await fetch('/options/api/stock-analysis',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,quote})});
        const data=await response.json();
        if(!response.ok)throw Error(data.detail||'Stock analysis request failed');
        receivedReport=true;
        state.rows=state.rows.map(item=>item.symbol===symbol?{...item,stock_report_count:Number(data.report_count)||1}:item);
        state.watchlist=state.watchlist.map(item=>item.symbol===symbol?{...item,stock_report_count:Number(data.report_count)||1}:item);
        const rating=Number(data.rating),label=labels[rating]||data.rating_label;
        if(!Number.isInteger(rating)||rating<1||rating>5||!label){
            skipped.push(`${symbol}: no valid stock rating returned`);
          continue;
        }
        state.rows=state.rows.map(item=>item.symbol===symbol?{...item,stock_score:rating,stock_rating_label:label,stock_report_count:Number(data.report_count)||1}:item);
        state.watchlist=state.watchlist.map(item=>item.symbol===symbol?{...item,stock_score:rating,stock_rating_label:label}:item);
        updated++;
      }catch(error){skipped.push(`${symbol}: ${error.message}`)}finally{
        completed++;
        progress.textContent=`Completed ${completed} of ${symbols.length}`;
      }
      }
    }
    progress.textContent=skipped.length?`Updated ${updated}/${symbols.length} · ${skipped.length} skipped`:`Updated Stock / 5 for ${updated}/${symbols.length} displayed stocks`;
    progress.title=skipped.join('\n');
    toast(skipped.length?`Updated ${updated} stock scores; ${skipped.length} skipped. See status for details.`:`Updated Stock / 5 for ${updated} displayed stocks.`);
  }finally{
    button.disabled=false;callButton.disabled=false;
    if(receivedReport)renderRows();
  }
}

let activeCeoRiskSymbol='',activeCeoRiskOffset=0,activeCeoRiskCount=0,activeCeoRiskId=null;
function ceoRiskScreenMarkup(report,symbol){
  const rating=String(report.risk_rating||'Unrated');
  const scoreMarkup='<div class="buffett-overall-score score ceo-risk-rating-'+safe(rating.toLowerCase())+'"><b>'+safe(rating.toUpperCase())+' CEO RISK · '+Number(report.risk_score||0).toFixed(1)+'/100</b><span>Confidence '+safe(String(report.confidence??'—'))+'%</span></div>';
  const profileMarkup='<div class="buffett-metric"><span>Company</span><b>'+safe(report.company_name||symbol)+'</b></div><div class="buffett-metric"><span>CEO</span><b>'+safe(report.ceo_name||'Not identified')+'</b></div><div class="buffett-metric"><span>Assessment date</span><b>'+safe(report.as_of||'Not specified')+'</b></div><p class="ceo-risk-summary">'+safe(report.summary||'')+'</p>';
  const grades=['LOW','LIMITED','MODERATE','HIGH','SEVERE'];
  const factorsMarkup=(report.factors||[]).map(item=>{const score=Math.max(0,Math.min(4,Number(item.risk_score)||0));return '<li class="buffett-criterion '+(score>=3?'fail':'pass')+'"><div><b>'+safe(item.name||'Risk factor')+'</b><span>'+grades[score]+' · '+score+'/4</span></div><p>'+safe(item.evidence||'No supporting evidence was saved.')+'</p></li>'}).join('');
  const scenariosMarkup=(report.scenarios||[]).map(item=>'<li class="ceo-risk-scenario"><b>'+safe(item.event||'Scenario')+'</b><p><strong>Likely effect:</strong> '+safe(item.likely_effect||'')+'</p><p><strong>Recovery path:</strong> '+safe(item.recovery_path||'')+'</p></li>').join('');
  const signalsMarkup=(report.monitor_signals||[]).map(item=>'<li>'+safe(item)+'</li>').join('');
  const citationsMarkup=(report.citations||[]).map(cite=>'<li><a href="'+safeCitationHref(cite.url)+'" target="_blank" rel="noopener noreferrer">'+safe(cite.title||cite.url)+'</a></li>').join('');
  return {score:scoreMarkup,profile:profileMarkup,factors:factorsMarkup,
    scenarios:scenariosMarkup,signals:signalsMarkup,citations:citationsMarkup};
}
async function viewCeoRiskReports(symbol,offset=0){
  const modal=$('#ceo-risk-report-modal'),status=$('#ceo-risk-report-status');
  activeCeoRiskSymbol=symbol;activeCeoRiskId=null;modal.classList.add('open');status.textContent='Loading saved CEO Risk assessment…';
  $('#ceo-risk-report-delete').disabled=true;$('#ceo-risk-report-purge').disabled=true;
  $('#ceo-risk-report-title').textContent=symbol+' · CEO Risk';$('#ceo-risk-report-score').innerHTML='';$('#ceo-risk-report-profile').innerHTML='';$('#ceo-risk-report-factors').innerHTML='';$('#ceo-risk-report-scenarios').innerHTML='';$('#ceo-risk-report-signals').innerHTML='';$('#ceo-risk-report-citations').innerHTML='';
  try{
    let response=await fetch('/options/api/ceo-risk/reports/'+encodeURIComponent(symbol)+'?offset='+encodeURIComponent(offset),{credentials:'same-origin',cache:'no-store'});let data=await response.json();
    if(response.status===404&&offset===0){status.textContent='No saved CEO Risk report for '+symbol+'. Creating one now…';response=await fetch('/options/api/ceo-risk',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})});const created=await response.json();if(!response.ok)throw Error(created.detail||'Could not create a CEO Risk report for '+symbol+'.');for(const row of state.watchlist||[])if(String(row.symbol||'').toUpperCase()===symbol){row.ceo_risk_score=created.risk_score;row.ceo_risk_rating=created.risk_rating;row.ceo_risk_updated_at=created.created_at;row.ceo_risk_report_count=created.report_count}renderSymbolList();status.textContent='CEO Risk report created. Loading saved report…';response=await fetch('/options/api/ceo-risk/reports/'+encodeURIComponent(symbol)+'?offset=0',{credentials:'same-origin',cache:'no-store'});data=await response.json()}
    if(!response.ok)throw Error(data.detail||'Saved CEO Risk report is unavailable.');const report=data.report||{};activeCeoRiskOffset=Number(data.offset)||0;activeCeoRiskCount=Number(data.report_count)||0;activeCeoRiskId=Number(report.report_id)||null;
    $('#ceo-risk-report-delete').disabled=!activeCeoRiskId;$('#ceo-risk-report-purge').disabled=activeCeoRiskCount<1;$('#ceo-risk-report-meta').textContent='Report '+(activeCeoRiskOffset+1)+' of '+activeCeoRiskCount+' · '+newsTimestamp(report.created_at);
    for(const row of state.watchlist||[])if(String(row.symbol||'').toUpperCase()===symbol){row.ceo_risk_score=Number(report.risk_score);row.ceo_risk_rating=report.risk_rating;row.ceo_risk_updated_at=report.created_at;row.ceo_risk_report_count=activeCeoRiskCount}
    for(const [part,markup] of Object.entries(ceoRiskScreenMarkup(report,symbol))){
      $('#ceo-risk-report-'+part).innerHTML=markup;
    }
    $('#ceo-risk-report-previous').disabled=activeCeoRiskOffset>=activeCeoRiskCount-1;$('#ceo-risk-report-next').disabled=activeCeoRiskOffset<=0;status.textContent='';
  }catch(error){status.textContent=error.message;$('#ceo-risk-report-previous').disabled=true;$('#ceo-risk-report-next').disabled=true;$('#ceo-risk-report-delete').disabled=true;$('#ceo-risk-report-purge').disabled=true}
}
function navigateCeoRiskReport(direction){if(!activeCeoRiskSymbol)return;const offset=activeCeoRiskOffset+direction;if(offset<0||offset>=activeCeoRiskCount)return;viewCeoRiskReports(activeCeoRiskSymbol,offset)}
async function deleteCeoRiskReport(){if(!activeCeoRiskSymbol||!activeCeoRiskId)return;const symbol=activeCeoRiskSymbol,reportId=activeCeoRiskId;if(!confirm('Delete this CEO Risk report for '+symbol+'? This cannot be undone.'))return;const status=$('#ceo-risk-report-status'),button=$('#ceo-risk-report-delete');button.disabled=true;status.textContent='Deleting CEO Risk report…';try{const response=await fetch('/options/api/ceo-risk/reports/'+encodeURIComponent(symbol)+'/'+encodeURIComponent(reportId),{method:'DELETE',credentials:'same-origin'});const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not delete the CEO Risk report.');for(const row of state.watchlist||[])if(row.symbol===symbol){row.ceo_risk_report_count=Number(data.report_count)||0;if(!row.ceo_risk_report_count){row.ceo_risk_score=null;row.ceo_risk_rating=null;row.ceo_risk_updated_at=null}}if(Number(data.report_count)>0)await viewCeoRiskReports(symbol,Math.min(activeCeoRiskOffset,Number(data.report_count)-1));else{closeCeoRiskReportViewer();renderSymbolList();toast('Deleted the CEO Risk report. No saved reports remain for '+symbol+'.')}}catch(error){status.textContent=error.message;button.disabled=false}}
async function deleteAllCeoRiskReports(){if(!activeCeoRiskSymbol||activeCeoRiskCount<1)return;const symbol=activeCeoRiskSymbol;if(!confirm('Purge all '+activeCeoRiskCount+' CEO Risk reports for '+symbol+'? This cannot be undone.'))return;const status=$('#ceo-risk-report-status'),button=$('#ceo-risk-report-purge');button.disabled=true;status.textContent='Deleting all CEO Risk reports…';try{const response=await fetch('/options/api/ceo-risk/reports/'+encodeURIComponent(symbol),{method:'DELETE',credentials:'same-origin'});const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not purge CEO Risk reports.');for(const row of state.watchlist||[])if(row.symbol===symbol){row.ceo_risk_score=null;row.ceo_risk_rating=null;row.ceo_risk_updated_at=null;row.ceo_risk_report_count=0}closeCeoRiskReportViewer();renderSymbolList();toast('Purged '+(Number(data.deleted_count)||0)+' CEO Risk reports for '+symbol+'.')}catch(error){status.textContent=error.message;button.disabled=false}}
function closeCeoRiskReportViewer(){$('#ceo-risk-report-modal').classList.remove('open')}
async function purgeAllCeoRiskReports(){if(!state.editingEnabled){$('#ceo-risk-screen-status').textContent='Shared watchlist storage is unavailable; reports cannot be purged.';return}if(!confirm('PURGE ALL CEO RISK REPORTS? This permanently deletes every saved CEO Risk report for all tickers. Buffett reports, stock analyses, and the watchlist will not change.'))return;if(!confirm('Final confirmation: permanently delete all CEO Risk reports?'))return;const button=$('#ceo-risk-purge-btn'),screen=$('#ceo-risk-screen-btn'),status=$('#ceo-risk-screen-status');button.disabled=true;screen.disabled=true;button.textContent='Purging…';status.textContent='Deleting all CEO Risk reports…';try{const response=await fetch('/options/api/ceo-risk/reports',{method:'DELETE',credentials:'same-origin'});const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not purge CEO Risk reports.');for(const row of state.watchlist||[]){row.ceo_risk_score=null;row.ceo_risk_rating=null;row.ceo_risk_updated_at=null;row.ceo_risk_report_count=0}renderSymbolList();status.textContent='Purged '+(Number(data.deleted_count)||0)+' CEO Risk reports.';toast(status.textContent)}catch(error){status.textContent=error.message}finally{button.disabled=false;screen.disabled=false;button.textContent='Purge CEO Risk'}}
async function runCeoRiskScreen(){const symbols=[...new Set(getFilteredSymbolRows().map(row=>String(row.symbol||'').trim().toUpperCase()).filter(Boolean))];if(!symbols.length){$('#ceo-risk-screen-status').textContent='No tickers match the current watchlist filters.';return}if(!state.editingEnabled){$('#ceo-risk-screen-status').textContent='Shared watchlist storage is unavailable; results cannot be saved.';return}if(!confirm('Run CEO Risk research for '+symbols.length+' distinct tickers currently shown? This makes one web research request per ticker and may incur API charges. Higher scores indicate greater CEO dependency and succession risk.'))return;const button=$('#ceo-risk-screen-btn'),status=$('#ceo-risk-screen-status');button.disabled=true;button.textContent='Assessing…';let scores=[],errors=[];try{for(let i=0;i<symbols.length;i++){const symbol=symbols[i];status.textContent='CEO Risk assessment '+(i+1)+'/'+symbols.length+' · '+symbol;try{const response=await fetch('/options/api/ceo-risk',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})});const data=await response.json();if(!response.ok)throw Error(data.detail||('HTTP '+response.status));const score=Number(data.risk_score);state.watchlist.forEach(row=>{if(String(row.symbol||'').toUpperCase()===symbol){row.ceo_risk_score=score;row.ceo_risk_rating=data.risk_rating;row.ceo_risk_updated_at=data.created_at;row.ceo_risk_report_count=data.report_count}});if(Number.isFinite(score))scores.push(score);else errors.push(symbol+': report returned no score')}catch(error){errors.push(symbol+': '+String(error.message||error))}if((i+1)%5===0||i===symbols.length-1)renderSymbolList()}renderSymbolList();const average=scores.length?scores.reduce((sum,value)=>sum+value,0)/scores.length:0;status.textContent='Complete: '+scores.length+' tickers assessed · average risk '+average.toFixed(1)+'/100 · '+errors.length+' research errors.'+(errors.length?' First errors: '+errors.slice(0,3).join(' | '):'');status.title=errors.join('\n')}finally{button.disabled=false;button.textContent='CEO Risk'}}

async function unpinUnrecordedCalls(){
  if(!state.editingEnabled){
    toast('Shared watchlist storage is unavailable.');
    return;
  }
  if(!window.confirm('Unpin calls for every ticker with no recorded calls across all accounts?'))return;
  const button=$('#watchlist-unpin-all');
  button.disabled=true;
  try{
    const response=await fetch('/options/api/pinned-calls/unrecorded',{method:'DELETE'});
    const data=await response.json();
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Could not unpin calls.');
    for(const symbol of data.removed){
      updatedPins.add(symbol);
      pinnedCalls.delete(symbol);
      pinnedQuotes.delete(symbol);
    }
    if(data.removed.length){
      renderRows();
      renderSymbolList();
      void refreshPinnedQuotes();
    }
    toast(data.removed.length?'Unpinned calls for '+data.removed.length+' ticker(s).':'No pins qualify for removal.');
  }catch(error){
    toast(error.message);
  }finally{
    button.disabled=false;
  }
}

async function purgeAllBuffettReports(){
  if(!state.editingEnabled){$('#buffett-screen-status').textContent='Shared watchlist storage is unavailable; reports cannot be purged.';return}
  if(!window.confirm('PURGE ALL BUFFETT DATA? This will permanently delete every saved Buffett report and clear every Buffett score for all tickers. The watchlist and stock-analysis reports will not be changed.'))return;
  if(!window.confirm('Final confirmation: permanently delete all Buffett reports and scores?'))return;
  const button=$('#buffett-purge-btn'),screenButton=$('#buffett-screen-btn'),status=$('#buffett-screen-status');
  button.disabled=true;screenButton.disabled=true;button.textContent='Purging…';status.textContent='Deleting all Buffett reports and scores…';
  try{
    const response=await fetch('/options/api/buffett-screen/reports',{method:'DELETE',credentials:'same-origin'});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not purge Buffett reports.');
    for(const row of state.watchlist||[]){
      row.buffett_pass=null;row.buffett_score=null;row.buffett_updated_at=null;row.buffett_criteria_json=null;row.buffett_report_count=0;
    }
    renderSymbolList();
    status.textContent='Purged '+(Number(data.deleted_count)||0)+' Buffett reports and cleared all Buffett scores.';
    toast(status.textContent);
  }catch(error){status.textContent=error.message}
  finally{button.disabled=false;screenButton.disabled=false;button.textContent='Purge'}
}

async function runBuffettScreen(){
  const symbols=[...new Set(getFilteredSymbolRows().map(row=>String(row.symbol||'').trim().toUpperCase()).filter(Boolean))];
  if(!symbols.length){$('#buffett-screen-status').textContent='No tickers match the current watchlist filters.';return}
  if(!state.editingEnabled){$('#buffett-screen-status').textContent='Shared watchlist storage is unavailable; results cannot be saved.';return}
  if(!window.confirm('Run the Buffett screen for '+symbols.length+' distinct tickers currently shown by the watchlist filters? This makes one OpenAI web research request per ticker and may incur API charges. Each ticker receives a percentage score based on its 13 criteria; missing evidence scores 0.'))return;
  const button=$('#buffett-screen-btn'),status=$('#buffett-screen-status');button.disabled=true;button.textContent='Screening…';
  let scores=[],errors=[];
  try{
    for(let i=0;i<symbols.length;i++){
      const symbol=symbols[i];status.textContent='Buffett screen '+(i+1)+'/'+symbols.length+' · '+symbol;
      try{
        const response=await fetch('/options/api/buffett-screen',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol})});
        const data=await response.json();if(!response.ok)throw new Error(data.detail||('HTTP '+response.status));
        const returnedScore=Number(data.buffett_score??data.score_percent),criteriaTotal=(data.criteria||[]).length||13,criteriaPassed=(data.criteria||[]).filter(item=>item.pass).length,score=Number.isFinite(returnedScore)?returnedScore:criteriaPassed/criteriaTotal*100;
        state.watchlist.forEach(row=>{if(String(row.symbol||'').toUpperCase()===symbol){row.buffett_pass=data.buffett_pass;row.buffett_score=score;row.buffett_updated_at=data.buffett_updated_at;row.buffett_criteria_json=JSON.stringify({buffett_pass:data.buffett_pass,buffett_score:score,score_percent:score,criteria_passed:criteriaPassed,criteria_total:criteriaTotal,buffett_updated_at:data.buffett_updated_at,criteria:data.criteria,metrics:data.metrics,adjusted_pe:data.adjusted_pe,citations:data.citations});row.buffett_report_count=data.report_count}});
        if(Number.isFinite(score))scores.push(score);else errors.push(symbol+': screen returned no score');
      }catch(error){errors.push(symbol+': '+String(error.message||error))}
      if((i+1)%5===0||i===symbols.length-1)renderSymbolList();
    }
    renderSymbolList();const averageScore=scores.length?scores.reduce((sum,value)=>sum+value,0)/scores.length:0;status.textContent='Complete: '+scores.length+' tickers scored · average '+averageScore.toFixed(1)+'% · '+errors.length+' research errors.'+(errors.length?' First errors: '+errors.slice(0,3).join(' | '):'');status.title=errors.join('\n');
  }finally{button.disabled=false;button.textContent='Buffett'}
}
function newsDate(value){if(!value)return 'Date unavailable';const raw=String(value),dateOnly=/^\d{4}-\d{2}-\d{2}$/.test(raw),d=dateOnly?new Date(Number(raw.slice(0,4)),Number(raw.slice(5,7))-1,Number(raw.slice(8,10))):new Date(raw);return Number.isNaN(d.getTime())?raw:new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:dateOnly?undefined:'America/Los_Angeles'}).format(d)}
function newsTimestamp(value){if(!value)return 'Time unavailable';const d=new Date(value);return Number.isNaN(d.getTime())?String(value):new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit',timeZone:'America/Los_Angeles',timeZoneName:'short'}).format(d)}
function newsPeakChip(peak){const cls=peak==='AI/I'?'ai':peak==='EFM/I'?'efm':peak==='DS/I'?'defense':peak==='Cross-Peak'?'other':'other';return `<span class="peak-chip ${cls}"><i class="mini-dot"></i>${safe(peak||'Other')}</span>`}
let activeNewsSpeech=null,activeAnalysisSpeech=null;
let analysisPodcastAudioUrl=null,analysisPodcastTextUrl=null,analysisPodcastAudioBlob=null,analysisPodcastValidatedLinks=[];
let activeNewsStory=null,activeAnalysisCitations=[],youtubeReady=false,newsTopicChoices=[];

function resetAnalysisPodcast(){analysisPodcastValidatedLinks=[];if(analysisPodcastAudioUrl)URL.revokeObjectURL(analysisPodcastAudioUrl);if(analysisPodcastTextUrl)URL.revokeObjectURL(analysisPodcastTextUrl);analysisPodcastAudioUrl=null;analysisPodcastTextUrl=null;analysisPodcastAudioBlob=null;$('#analysis-podcast-result').hidden=true;$('#analysis-podcast-transcript').value='';$('#analysis-podcast-audio').removeAttribute('src');$('#analysis-podcast-audio').load();$('#analysis-download-mp3').hidden=true;$('#analysis-download-transcript').removeAttribute('href');$('#analysis-download-mp3').removeAttribute('href');$('#youtube-publish-section').hidden=true;$('#youtube-review-confirm').checked=false;$('#youtube-publish-btn').disabled=true;$('#youtube-publish-status').textContent='';$('#analysis-podcast-status').textContent='Uses OpenAI API credits to make a YouTube-ready transcript and narrated MP3.'}
function podcastFileSlug(value){return String(value||'analysis').normalize('NFKD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,72)||'analysis'}
async function readApiError(response,fallback){try{const data=await response.json();return data.detail||fallback}catch(error){return fallback}}
async function fetchPodcastAsset(path,payload){
  let response;
  try{
    response=await fetch('/options/api/analysis-podcast/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  }catch(error){
    const step=path==='audio'?'MP3 generation':'Transcript generation';
    throw Error(step+' lost its connection. Try again.');
  }
  if(response.status===401)throw Error('Your dashboard session expired. Sign in again to continue.');
  return response;
}
async function createPodcastMp3(title,transcript,segments,status){
  const parts=Array.isArray(segments)&&segments.length?segments:[transcript];
  const audio=[];
  for(const [index,part] of parts.entries()){
    status.textContent='Creating MP3 · part '+(index+1)+' of '+parts.length+'…';
    const response=await fetchPodcastAsset('audio',{title,transcript:part});
    if(!response.ok)throw Error(await readApiError(response,'MP3 generation failed.'));
    const blob=await response.blob();
    if(!blob.size)throw Error('MP3 part '+(index+1)+' was empty. Try again.');
    audio.push(blob);
  }
  return new Blob(audio,{type:'audio/mpeg'});
}
async function createAnalysisPodcast(){const button=$('#analysis-mp3-btn'),status=$('#analysis-podcast-status'),title=$('#symbol-analysis-title').textContent.trim(),subtitle=$('#symbol-analysis-subtitle').textContent.trim(),analysis=$('#symbol-analysis-body').innerText.trim();if(!analysis){status.textContent='Wait for the analysis to finish, then try again.';return}resetAnalysisPodcast();button.disabled=true;button.textContent='Creating YouTube transcript + MP3…';status.textContent='Checking source links, then writing the spoken transcript…';try{const links=[...(activeNewsStory?.url?[activeNewsStory.url]:[]),...activeAnalysisCitations.map(item=>item.url).filter(Boolean)];const scriptResponse=await fetchPodcastAsset('transcript',{title,subtitle,analysis,links});if(!scriptResponse.ok)throw Error(await readApiError(scriptResponse,'Transcript generation failed.'));const scriptData=await scriptResponse.json();analysisPodcastValidatedLinks=Array.isArray(scriptData.validated_links)?scriptData.validated_links:[];const transcript=String(scriptData.transcript||'').trim();if(!transcript)throw Error('OpenAI returned an empty transcript.');$('#analysis-podcast-transcript').value=transcript;analysisPodcastTextUrl=URL.createObjectURL(new Blob([transcript],{type:'text/plain;charset=utf-8'}));const slug=podcastFileSlug(title),transcriptLink=$('#analysis-download-transcript');transcriptLink.href=analysisPodcastTextUrl;transcriptLink.download='RHTC_'+slug+'_YouTube_Transcript.txt';$('#analysis-podcast-result').hidden=false;status.textContent='Transcript ready ('+transcript.length.toLocaleString()+' characters). Creating the MP3…';const mp3=await createPodcastMp3(title,transcript,scriptData.speech_segments,status);analysisPodcastAudioBlob=mp3;analysisPodcastAudioUrl=URL.createObjectURL(mp3);$('#analysis-podcast-audio').src=analysisPodcastAudioUrl;const mp3Link=$('#analysis-download-mp3');mp3Link.href=analysisPodcastAudioUrl;mp3Link.download='RHTC_'+slug+'_YouTube.mp3';mp3Link.hidden=false;setupYouTubePublish(title,subtitle,transcript);status.textContent='Ready to review or publish. Download the transcript and MP3 below.'}catch(error){status.textContent=error.message||'Could not create the YouTube assets. Try again.'}finally{button.disabled=false;button.textContent='🎙 Create YouTube Transcript + MP3'}}
async function copyAnalysisPodcastTranscript(){const text=$('#analysis-podcast-transcript').value;if(!text)return;try{await navigator.clipboard.writeText(text);toast('YouTube transcript copied.')}catch(error){const field=$('#analysis-podcast-transcript');field.focus();field.select();toast('Select and copy the transcript.')}}
const NEWS_ARTWORK_THEMES=[['ai_infrastructure','AI/I — AI & Infrastructure'],['energy_fuels_infrastructure','EFM/I — Energy, Fuels & Infrastructure'],['defense_space_infrastructure','DS/I — Defense, Space & Infrastructure'],['policy_power_news','Cross-Peak — Policy & Power'],['think_tank_watch','Think-Tank Watch'],['three_peaks_audio_brief','Three Peaks Audio Brief'],['pentagon_contract_watch','Pentagon Contract Watch']];
function preferredYouTubeSeries(story){const combined=(story.title+' '+story.snippet+' '+story.url).toLowerCase();if(/think[ -]?tank|hudson|fdd|heritage|csis|afpi/.test(combined))return'think_tank_watch';if(/pentagon|contract|award|procurement/.test(combined))return'pentagon_contract_watch';return({'AI/I':'ai_infrastructure','EFM/I':'energy_fuels_infrastructure','DS/I':'defense_space_infrastructure','Cross-Peak':'policy_power_news','Other':'policy_power_news'})[story.peak]||'policy_power_news'}
function youtubeDescription(transcript,story,citationList=activeAnalysisCitations,validatedLinks=analysisPodcastValidatedLinks){const valid=new Set(validatedLinks||[]);const citations=citationList.map(item=>item.url).filter(url=>url&&valid.has(url)).slice(0,10);const storyUrl=story.url&&valid.has(story.url)?story.url:'';const parts=[transcript.slice(0,2600).trim(),storyUrl?'Story: '+storyUrl:'',citations.length?'Additional sources:\n'+citations.join('\n'):'','RHTC Three Peaks analysis. Educational and informational content only; not investment advice.'];return parts.filter(Boolean).join('\n\n').slice(0,5000)}
function showYouTubeConnection(connected,unknown=false){
  document.querySelectorAll('[data-youtube-connection]').forEach(link=>{
    link.dataset.connected=String(connected);
    link.textContent=connected===true?'Connected to YouTube':connected===false?'Connect to YouTube':unknown?'YouTube status unavailable':'Checking YouTube connection…';
    link.setAttribute('aria-disabled',String(connected!==false));
    if(connected===false)link.setAttribute('href',link.dataset.youtubeConnection);
    else link.removeAttribute('href');
  });
}
document.addEventListener('visibilitychange',()=>{
  if(!document.hidden&&activeNewsStory&&$('#symbol-analysis-modal').classList.contains('open')){
    void refreshYouTubeStatus();
  }
});
let youtubeStatusRequest;
function refreshYouTubeStatus(){
  if(youtubeStatusRequest)return youtubeStatusRequest;
  const status=$('#youtube-publish-status');
  showYouTubeConnection(null);
  youtubeReady=false;
  updateYouTubePublishButton();
  status.textContent='Checking YouTube connection…';
  youtubeStatusRequest=(async()=>{
    try{
      const response=await fetch('/options/api/youtube/status?verify_token=true',{cache:'no-store'});
      if(!response.ok)throw Error('YouTube status unavailable.');
      const data=await response.json();
      const connected=data.authorization==='valid';
      const reconnect=data.authorization==='invalid'||Boolean(data.missing?.length);
      showYouTubeConnection(connected?true:reconnect?false:null,!connected&&!reconnect);
      youtubeReady=connected&&Boolean(data.configured);
      status.textContent=youtubeReady
        ?'YouTube connected. API uploads may be kept private until the project passes its audit.'
        :connected?'MP4 conversion is unavailable in this deployment.'
        :reconnect?'Connect or reconnect your YouTube channel to publish.'
        :'Could not verify the YouTube connection. Try again when Google is reachable.';
    }catch(error){
      showYouTubeConnection(null,true);
      status.textContent='Could not verify the YouTube connection.';
    }finally{
      youtubeStatusRequest=null;
      updateYouTubePublishButton();
    }
  })();
  return youtubeStatusRequest;
}
function updateYouTubePublishButton(){const button=$('#youtube-publish-btn');if(button)button.disabled=analysisPublishBusy||!youtubeReady||!analysisPodcastAudioBlob||!$('#youtube-review-confirm').checked}
function youtubeTitleForTheme(title,series){const theme=NEWS_ARTWORK_THEMES.find(([value])=>value===series);const label=(theme?.[1]||'Policy & Power').split(' — ')[0];return ('RHTC '+label+' | '+title).slice(0,100)}
function setupYouTubePublish(title,subtitle,transcript){const section=$('#youtube-publish-section');if(!activeNewsStory){section.hidden=true;return}section.hidden=false;const story=activeNewsStory,artworkCard=[...document.querySelectorAll('.news-item')].find(item=>item.dataset.newsUrl===story.url);$('#youtube-series').value=artworkCard?.dataset.newsArtworkTheme||preferredYouTubeSeries(story);$('#youtube-video-title').value=youtubeTitleForTheme(story.title,$('#youtube-series').value);$('#youtube-video-description').value=youtubeDescription(transcript,story);$('#youtube-review-confirm').checked=false;$('#youtube-publish-status').textContent='Review the complete MP3, title, description, and artwork before uploading.';refreshYouTubeStatus()}
const analysisYouTubeUploads=new Map();
let analysisPublishBusy=false,activeNewsPublishCard=null;
async function approvePublication(fields) {
  const digest = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)), b => b.toString(16).padStart(2,'0')).join('');
  const publish_digest = await digest(new TextEncoder().encode(JSON.stringify(fields.map(field => field.replace(/\r\n?/g,'\n')))));
  const post = async (step, payload) => {
    const response = await fetch('/options/auth/passkey/publish/'+step, {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...payload,publish_digest}),
    });
    if (!response.ok) throw Error(await readApiError(response,'Passkey approval failed.'));
    return response.json();
  };
  const decode = value => Uint8Array.from(atob(value.replaceAll('-','+').replaceAll('_','/')), c => c.charCodeAt(0));
  const encode = value => btoa(String.fromCharCode(...new Uint8Array(value))).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
  const {id,options} = await post('begin',{});
  options.challenge = decode(options.challenge);
  for (const entry of options.allowCredentials || []) entry.id = decode(entry.id);
  const credential = await navigator.credentials.get({publicKey:options});
  const assertion = credential.response;
  const response = {
    clientDataJSON:encode(assertion.clientDataJSON),
    authenticatorData:encode(assertion.authenticatorData),
    signature:encode(assertion.signature),
  };
  if (assertion.userHandle) response.userHandle = encode(assertion.userHandle);
  const result = await post('finish',{challenge_id:id,credential:{
    id:credential.id,rawId:encode(credential.rawId),type:credential.type,response,
  }});
  return result.approval;
}

async function approveYouTubeUpload(form) {
  const bytes = await form.get('audio').arrayBuffer();
  const audioHash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)), b => b.toString(16).padStart(2,'0')).join('');
  const fields = ['title','description','series','privacy_status','story_url'].map(key => form.get(key) ?? '');
  form.set('approval',await approvePublication(['youtube',...fields,audioHash]));
}

async function publishAnalysisToYouTube(){
  const button=$('#youtube-publish-btn'),status=$('#youtube-publish-status'),story=activeNewsStory;
  if(analysisPublishBusy)return;
  if(!analysisPodcastAudioBlob||!story){status.textContent='Create the analysis MP3 first.';return}
  if(!$('#youtube-review-confirm').checked){status.textContent='Confirm that you reviewed the MP3 and publishing details.';return}
  const sourceUrl=story.url||'';
  const card=[...document.querySelectorAll('.news-item')].find(item=>item.dataset.newsUrl===sourceUrl)||activeNewsPublishCard;
  if(!sourceUrl||!card||card.dataset.newsUrl!==sourceUrl){status.textContent='Reopen this story from the news feed before publishing.';return}
  const feedButton=card.querySelector('.news-publish-btn');
  if(feedButton.disabled&&card.dataset.newsYoutubePublished!=='true'){status.textContent='This story is already being published from the news feed.';return}
  analysisPublishBusy=true;button.disabled=true;feedButton.disabled=true;
  let uploaded=analysisYouTubeUploads.get(sourceUrl);
  try{
    if(!uploaded&&card.dataset.newsYoutubePublished==='true')uploaded={url:card.dataset.newsYoutubeUrl,privacy_status:card.dataset.newsYoutubePrivacy};
    if(!uploaded){
      const form=new FormData();
      form.append('audio',analysisPodcastAudioBlob,'RHTC_news_analysis.mp3');
      form.append('title',$('#youtube-video-title').value.trim());
      form.append('description',$('#youtube-video-description').value.trim());
      form.append('series',$('#youtube-series').value);
      form.append('privacy_status',$('#youtube-privacy').value);
      form.append('story_url',sourceUrl);
      button.textContent='Converting and uploading…';status.textContent='Creating the branded MP4 and uploading it to YouTube…';
      await approveYouTubeUpload(form);
      const response=await fetch('/options/api/youtube/publish',{method:'POST',body:form});
      if(!response.ok)throw Error(await readApiError(response,'YouTube upload failed.'));
      uploaded=await response.json();
      if(!uploaded.url||!uploaded.video_id)throw Error('YouTube did not return a confirmed video link.');
      analysisYouTubeUploads.set(sourceUrl,uploaded);
    }
    card.dataset.newsYoutubePublished='true';card.dataset.newsYoutubeUrl=uploaded.url;card.dataset.newsYoutubePrivacy=uploaded.privacy_status||'private';
    updateNewsPublishControl(card);
    if(!['public','unlisted'].includes(String(uploaded.privacy_status).toLowerCase())){
      status.innerHTML='Uploaded to YouTube as '+safe(uploaded.privacy_status||'private')+'. Make the video Public or Unlisted before posting to X. <a href="'+safe(uploaded.url)+'" target="_blank" rel="noopener noreferrer">Open YouTube</a>';
      return;
    }
    button.textContent='Posting to X…';status.textContent='YouTube uploaded. Posting its video link to X…';
    const complete=await publishNewsStoryToX(card,feedButton);
    if(complete){status.innerHTML='Published to YouTube and X. '+card.querySelector('.news-publish-status').innerHTML;toast('Published to YouTube and X.');}
    else status.textContent='YouTube uploaded. '+card.querySelector('.news-publish-status').textContent;
  }catch(error){
    status.textContent=error.message||'Publishing failed.';
    // The upload endpoint saves its confirmed video before responding. Recover
    // that record so retrying the report does not upload the same story again.
    await loadNews({quiet:true});
    activeNewsPublishCard=[...document.querySelectorAll('.news-item')].find(item=>item.dataset.newsUrl===sourceUrl)||card;
  }finally{
    updateNewsPublishControl(card);
    await loadNews({quiet:true});
    analysisPublishBusy=false;button.textContent='▶ Publish to YouTube + X';updateYouTubePublishButton();
  }
}


function updateAnalysisSpeechControls(){const read=$('#analysis-read-btn'),stop=$('#analysis-stop-btn'),supported='speechSynthesis'in window&&'SpeechSynthesisUtterance'in window;if(!read||!stop)return;read.hidden=!supported;read.disabled=!supported;read.textContent=activeAnalysisSpeech?(activeAnalysisSpeech.paused?'▶ Resume':'Ⅱ Pause'):'🔊 Read analysis';stop.hidden=!activeAnalysisSpeech}
let autoReloadTimer=null;
function setAutoReload(value,persist=true){const select=$('#auto-reload');const seconds=Number(value)||0;select.value=String(seconds);if(autoReloadTimer){clearInterval(autoReloadTimer);autoReloadTimer=null}if(seconds>0){autoReloadTimer=setInterval(()=>{if(document.hidden||state.mode!=='overview'||$('#ask-workspace').open||$('#refresh').disabled)return;loadRows()},seconds*1000)}if(persist){try{localStorage.setItem('rhtc-options-auto-reload',String(seconds))}catch(e){}}}
function stopAnalysisSpeech(refresh=true){const current=activeAnalysisSpeech;activeAnalysisSpeech=null;if(current&&'speechSynthesis'in window)window.speechSynthesis.cancel();if(refresh)updateAnalysisSpeechControls();return current}
function toggleAnalysisSpeech(){if(!('speechSynthesis'in window)||!('SpeechSynthesisUtterance'in window)){toast('Read aloud is not available in this browser.');return}if(activeAnalysisSpeech){if(activeAnalysisSpeech.paused){window.speechSynthesis.resume();activeAnalysisSpeech.paused=false}else{window.speechSynthesis.pause();activeAnalysisSpeech.paused=true}updateAnalysisSpeechControls();return}stopNewsSpeech(false);const text=[$('#symbol-analysis-title').textContent,$('#symbol-analysis-subtitle').textContent,$('#symbol-analysis-body').innerText].filter(Boolean).join('. ');if(!text.trim())return;const utterance=new SpeechSynthesisUtterance(text),speech={utterance,paused:false};activeAnalysisSpeech=speech;const finish=()=>{if(activeAnalysisSpeech===speech){activeAnalysisSpeech=null;updateAnalysisSpeechControls()}};utterance.onend=finish;utterance.onerror=finish;try{window.speechSynthesis.speak(utterance);updateAnalysisSpeechControls();updateNewsSpeechControls()}catch(error){finish();toast('Could not read this analysis aloud.')}}
function stopNewsSpeech(refresh=true){const current=activeNewsSpeech;activeNewsSpeech=null;if(activeAnalysisSpeech){activeAnalysisSpeech=null;updateAnalysisSpeechControls()}if('speechSynthesis'in window)window.speechSynthesis.cancel();if(refresh){updateNewsSpeechControls();updateAnalysisSpeechControls()}return current}
function updateNewsSpeechControls(){const supported='speechSynthesis'in window&&'SpeechSynthesisUtterance'in window;document.querySelectorAll('.news-item').forEach(card=>{const read=card.querySelector('[data-news-action="read"]'),stop=card.querySelector('[data-news-action="stop"]');if(!read||!stop)return;const current=activeNewsSpeech&&activeNewsSpeech.url===card.dataset.newsUrl;read.disabled=!supported;read.textContent=current?(activeNewsSpeech.paused?'▶ Resume':'Ⅱ Pause'):'🔊 Read excerpt';read.setAttribute('aria-label',current?`${activeNewsSpeech.paused?'Resume':'Pause'} reading ${card.querySelector('h3 a')?.textContent||'this story'}`:`Read title and excerpt aloud: ${card.querySelector('h3 a')?.textContent||'story'}`);stop.hidden=!current})}
function toggleNewsSpeech(card){if(!('speechSynthesis'in window)||!('SpeechSynthesisUtterance'in window)){toast('Read aloud is not available in this browser.');return}if(activeNewsSpeech&&activeNewsSpeech.url===card.dataset.newsUrl){if(activeNewsSpeech.paused){window.speechSynthesis.resume();activeNewsSpeech.paused=false}else{window.speechSynthesis.pause();activeNewsSpeech.paused=true}updateNewsSpeechControls();return}stopAnalysisSpeech(false);stopNewsSpeech(false);const title=card.querySelector('h3 a')?.textContent||'';const source=card.querySelector('.news-source')?.textContent||'';const excerpt=card.querySelector('.news-excerpt')?.textContent||'';const utterance=new SpeechSynthesisUtterance([title,source?`Source: ${source}`:'',excerpt].filter(Boolean).join('. '));const speech={url:card.dataset.newsUrl,utterance,paused:false};activeNewsSpeech=speech;const finish=()=>{if(activeNewsSpeech===speech){activeNewsSpeech=null;updateNewsSpeechControls()}};utterance.onend=finish;utterance.onerror=finish;try{window.speechSynthesis.speak(utterance);updateNewsSpeechControls();updateAnalysisSpeechControls()}catch(error){finish();toast('Could not read this excerpt aloud.')}}
function currentNewsBriefScope(grouping=newsMapGrouping,chosenGroups=new Set(topicMapMode==='all'?[]:selectedNewsGroups),allowedTickers=newsAccountTickerSet(grouping)){
  const peak=$('#news-peak').value;
  let topics=[...selectedTopicFilters];
  if(grouping==='topic'&&chosenGroups.size)topics=topics.length?topics.filter(topic=>chosenGroups.has(topic)):[...chosenGroups];
  const tickers=grouping==='ticker'?(chosenGroups.size?[...chosenGroups].filter(ticker=>allowedTickers===null||allowedTickers.has(ticker)):[...(allowedTickers||[])]):[];
  return {peak:peak==='All'||!peak?'All Peaks':peak,topics,tickers};
}
async function analyzeNewsStory(card,button){
  const modal=$('#symbol-analysis-modal'),body=$('#symbol-analysis-body'),sources=$('#symbol-analysis-sources'),status=$('#symbol-analysis-status');
  const title=card.dataset.newsTitle||card.querySelector('h3 a')?.textContent||'News story';
  activeNewsPublishCard=card;activeNewsStory={title,url:card.dataset.newsUrl||'',snippet:card.dataset.newsSnippet||'',peak:card.dataset.newsPeak||'Other'};activeAnalysisCitations=[];$('#symbol-analysis-title').textContent='RHTC Policy & Power';
  const briefScope=currentNewsBriefScope();
  stopNewsSpeech(false);resetAnalysisPodcast();$('#analysis-read-btn').hidden=true;$('#analysis-mp3-btn').disabled=true;$('#symbol-analysis-subtitle').textContent=`${title} · Two-minute briefing`;body.textContent='Checking current sources and mapping potential impacts…';sources.innerHTML='';status.textContent='Uses OpenAI web search. Impacts are analytical assessments, not price targets.';openFullscreenModal(modal,modal.querySelector('.analysis-modal'),$('#analysis-fullscreen-toggle'));button.disabled=true;
  void refreshYouTubeStatus();
  try{
    const response=await fetch('/options/api/news/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title,url:card.dataset.newsUrl||'',snippet:card.dataset.newsSnippet||'',published_at:card.dataset.newsPublishedAt||'',...briefScope})});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'News analysis request failed.');
    body.innerHTML=renderAnalysis(data.analysis||'No analysis was returned.',true);
    activeAnalysisCitations=data.citations||[];sources.innerHTML=activeAnalysisCitations.map(citation=>`<li><a href="${safeCitationHref(citation.url)}" target="_blank" rel="noopener noreferrer">${safe(citation.title||citation.url)}</a></li>`).join('');
    status.textContent=`Generated by ChatGPT${data.citations?.length?` · ${data.citations.length} cited sources`:''}`;
    updateAnalysisSpeechControls();
    $('#analysis-mp3-btn').disabled=false;
  }catch(error){body.textContent=error.message.includes('OPENAI_API_KEY')?'News analysis is not enabled on the server yet. Add OPENAI_API_KEY to Railway Variables, then redeploy.':error.message;status.textContent='Analysis unavailable'}
  finally{button.disabled=false}
}
const X_PENDING_STORAGE_KEY='rhtc_x_publish_pending_v1';
function readPendingXPosts(){try{return JSON.parse(localStorage.getItem(X_PENDING_STORAGE_KEY)||'{}')}catch{return {}}}
function writePendingXPost(url,pending){try{const entries=readPendingXPosts();entries[url]=pending;localStorage.setItem(X_PENDING_STORAGE_KEY,JSON.stringify(entries));return true}catch{return false}}
function clearPendingXPost(url){try{const entries=readPendingXPosts();delete entries[url];localStorage.setItem(X_PENDING_STORAGE_KEY,JSON.stringify(entries))}catch{}}
function updateNewsPublishControl(card){const youtubePublished=card.dataset.newsYoutubePublished==='true',xPublished=card.dataset.newsXPublished==='true',complete=youtubePublished&&xPublished,blocked=youtubePublished&&(!card.dataset.newsYoutubeUrl||String(card.dataset.newsYoutubePrivacy||'').toLowerCase()==='private'),button=card.querySelector('.news-publish-btn'),check=card.querySelector('.news-workflow-check');if(check){check.textContent=complete?'✓':'□';check.dataset.published=String(complete);check.title=complete?'Published to YouTube and X':'Check appears when YouTube and X publishing are both complete';check.setAttribute('aria-label',complete?'Published to YouTube and X':'Publishing workflow incomplete')}if(button){button.disabled=complete||blocked;button.textContent=complete?'✓ Published':'▶ Publish + X';if(blocked)button.title='Publish the RHTC video publicly or unlisted before posting to X';else button.removeAttribute('title')}}
function markXPostSaved(card,pending){card.dataset.newsXPublished='true';updateNewsPublishControl(card);const status=card.querySelector('.news-publish-status');if(status){const yt=card.dataset.newsYoutubeUrl||'';status.hidden=false;status.innerHTML='Published to YouTube and X: <a href="'+safe(yt)+'" target="_blank" rel="noopener noreferrer">Open YouTube</a> · <a href="'+safe(pending.post_url)+'" target="_blank" rel="noopener noreferrer">Open X post</a>'}}
async function savePendingXPost(card,pending){const status=card.querySelector('.news-publish-status'),button=card.querySelector('.news-publish-btn'),url=card.dataset.newsUrl||'';if(!pending?.post_id||!pending?.post_url)return false;if(button){button.disabled=true;button.textContent='Saving X status…'}if(status){status.hidden=false;status.textContent='The X post exists. Saving its publication record…'}try{const response=await fetch('/options/api/news/x-published',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,post_id:pending.post_id,post_url:pending.post_url})});if(!response.ok)throw Error(await readApiError(response,'The X post exists, but its status could not be saved.'));clearPendingXPost(url);markXPostSaved(card,pending);toast('X publication status saved.');return true}catch(error){if(button){button.disabled=false;button.textContent='↻ Retry save'}if(status){status.hidden=false;status.textContent=(error.message||'The X post exists, but its status could not be saved.')+' Tap Publish to retry saving its status; this will not create another post.'}return false}}
function restorePendingXPost(card){const url=card.dataset.newsUrl||'',published=card.dataset.newsXPublished==='true',pending=readPendingXPosts()[url];if(published){clearPendingXPost(url);updateNewsPublishControl(card);return}if(!pending)return;if(pending.stage==='saved'){void savePendingXPost(card,pending);return}const button=card.querySelector('.news-publish-btn'),status=card.querySelector('.news-publish-status');if(button){button.disabled=true;button.textContent='X result unknown'}if(status){status.hidden=false;status.textContent='A previous X request may or may not have posted. Check your X profile before retrying. ';const recovery=document.createElement('button');recovery.type='button';recovery.dataset.newsAction='retry-x';recovery.textContent='I checked X—allow retry';status.append(recovery)}}
function stripNewsBriefCitations(value){
  return String(value??'').replace(/\[S\d{4}(?:\s*[,;]\s*S\d{4})*\]/gi,'').replace(/[ \t]+([.,;:!?])/g,'$1').replace(/[ \t]{2,}/g,' ').trim();
}
function newsSummaryCostLabel(value){
  if(typeof value!=='number'||!Number.isFinite(value)||value<0)return 'Estimated OpenAI cost: unavailable';
  return 'Estimated OpenAI cost: '+(value>0&&value<0.0001?'<$0.0001':'$'+value.toFixed(4));
}
function printNewsSummary(data,scope,printWindow){
  const escapeHtml=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const renderInline=value=>escapeHtml(stripNewsBriefCitations(value)).replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>');
  const lines=String(data.analysis||'').split(/\r?\n/),parts=[];let paragraph=[],list=[],depth=0;
  const flushParagraph=()=>{if(paragraph.length){parts.push('<p class="level-'+depth+'">'+paragraph.map(renderInline).join(' ')+'</p>');paragraph=[]}};
  const flushList=()=>{if(list.length){parts.push('<ul class="level-'+depth+'">'+list.map(item=>newsBriefListItem(item.text,renderInline,'margin-left:'+(item.depth*1.1)+'em')).join('')+'</ul>');list=[]}};
  for(const line of lines){
    const trimmed=line.trim();
    if(!trimmed){flushParagraph();flushList();continue}
    const heading=trimmed.match(/^(#{1,4})\s+(.+)$/);
    if(heading){flushParagraph();flushList();const tag=heading[1].length<=2?'h2':heading[1].length===3?'h3':'h4';depth=tag==='h2'?0:tag==='h3'?1:2;parts.push('<'+tag+'>'+renderInline(heading[2])+'</'+tag+'>');continue}
    const bullet=trimmed.match(/^(?:[-*•]|\d+[.)])\s+(.+)$/);
    if(bullet){flushParagraph();list.push({text:bullet[1],depth:Math.min(3,Math.floor((line.replace(/\t/g,'    ').length-line.replace(/\t/g,'    ').trimStart().length)/2))});continue}
    flushList();paragraph.push(trimmed)
  }
  flushParagraph();flushList();
  const generated=data.generated_at?new Intl.DateTimeFormat('en-US',{timeZone:'America/Los_Angeles',dateStyle:'medium',timeStyle:'short'}).format(new Date(data.generated_at))+' PT':'';
  const title='RHTC News Briefing';const theme=document.documentElement.dataset.theme==='dark'?'dark':'light';
  const html='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>*{box-sizing:border-box}body{margin:0;background:#fff;color:#17202b;font:16px/1.55 Arial,Helvetica,sans-serif}body[data-theme="dark"]{background:#101820;color:#e4eaf1}body[data-theme="dark"] header{border-color:#aa8b4a}body[data-theme="dark"] header p,body[data-theme="dark"] .meta,body[data-theme="dark"] .sources span{color:#a6b2c0}body[data-theme="dark"] .citation{color:#efd690}body[data-theme="dark"] .sources{border-color:#394553}body[data-theme="dark"] .sources a{color:#e4eaf1}.page{max-width:900px;margin:0 auto;padding:38px 44px 56px}header{border-bottom:2px solid #b2934a;padding-bottom:18px;margin-bottom:24px}h1{font-size:30px;line-height:1.2;margin:0 0 8px}header p,.meta{color:#566273;margin:5px 0}.toolbar{display:flex;justify-content:flex-end;margin-bottom:8px}.print{border:0;border-radius:5px;background:#263447;color:#fff;padding:10px 16px;font-weight:700;cursor:pointer}.print:disabled{opacity:.7}.pdf-status{min-height:1.4em;text-align:right;color:#566273;font-size:13px;margin:0 0 14px}h2{font-size:21px;line-height:1.3;margin:30px 0 12px;padding-bottom:6px;color:#937125;border-bottom:1px solid #b2934a;break-after:avoid}body[data-theme="dark"] h2{color:#efd690}h3{font-size:16px;line-height:1.35;margin:20px 0 7px 12px;break-after:avoid}h4{font-size:15px;line-height:1.35;margin:14px 0 6px 24px;break-after:avoid}p{margin:8px 0 12px}ul{margin:8px 0 16px;padding-left:24px}article .level-1{margin-left:12px}article .level-2{margin-left:24px}li{padding:3px 0;break-inside:avoid}.brief-positive::marker{color:#16834d}.brief-negative::marker{color:#c52d38}.brief-neutral::marker{color:#17202b}body[data-theme="dark"] .brief-positive::marker{color:#63d994}body[data-theme="dark"] .brief-negative::marker{color:#ff6674}body[data-theme="dark"] .brief-neutral::marker{color:#fff}article h3,article h4{font-weight:700}.citation{color:#755d25;font-weight:700;text-decoration:none}.sources{border-top:1px solid #cbd2da;margin-top:30px;padding-top:12px}.sources h2{margin-top:8px}.sources ol{padding-left:24px}.sources li{margin:0 0 10px;break-inside:avoid}.sources a{color:#17202b;text-decoration:none}.sources span{display:block;color:#566273;font-size:13px}@media print{body[data-theme="dark"] .brief-positive::marker{color:#16834d}body[data-theme="dark"] .brief-negative::marker{color:#c52d38}body[data-theme="dark"] .brief-neutral::marker{color:#17202b}.page{max-width:none;padding:0}.toolbar{display:none}body{background:#fff;color:#17202b;font-size:11pt}body[data-theme="dark"]{background:#fff;color:#17202b}body[data-theme="dark"] header p,body[data-theme="dark"] .meta,body[data-theme="dark"] .sources span{color:#566273}body[data-theme="dark"] .sources{border-color:#cbd2da}body[data-theme="dark"] .sources a{color:#17202b}h1{font-size:22pt}h2{font-size:14pt;break-after:avoid}h3{font-size:12pt;break-after:avoid}h4{font-size:11pt;break-after:avoid}body[data-theme="dark"] h2{color:#937125}a{color:inherit}.sources li{break-inside:avoid}}@page{margin:18mm}</style></head><body data-theme="'+theme+'"><main class="page"><div class="toolbar"><button id="print-summary" class="print" type="button">Print / Save as PDF</button></div><p id="pdf-status" class="pdf-status" role="status" aria-live="polite"></p><header><h1>'+title+'</h1><p>'+escapeHtml(data.story_count)+' filtered stories · '+escapeHtml(data.reviewed_story_count??data.story_count)+' reviewed · 2-minute read · '+escapeHtml(generated)+' · '+escapeHtml(newsSummaryCostLabel(data.estimated_cost_usd))+'</p><p class="meta">Filters: '+escapeHtml(scope)+'</p><p class="meta">Prepared from stored stories. Ticker impacts are forward-looking assessments.</p></header><article>'+parts.join('')+'</article></main></body></html>';
  if(!printWindow||printWindow.closed)return false;printWindow.document.open();printWindow.document.write(html);printWindow.document.close();const printButton=printWindow.document.getElementById('print-summary'),pdfStatus=printWindow.document.getElementById('pdf-status');if(printButton)printButton.addEventListener('click',async()=>{printButton.disabled=true;printButton.textContent='Creating PDF…';pdfStatus.textContent='Creating your branded PDF…';try{const response=await fetch('/options/api/news/summarize/pdf',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({analysis:data.analysis,story_count:data.story_count,reviewed_story_count:data.reviewed_story_count,estimated_cost_usd:data.estimated_cost_usd,generated_at:data.generated_at||'',scope,references:data.references||[]})});if(!response.ok){let message=await response.text();try{message=JSON.parse(message).detail||message}catch(error){}throw Error(message||'Could not create the PDF.')}const pdfBlob=await response.blob();if(!pdfBlob.type.includes('pdf'))throw Error('The server did not return a PDF file.');const pdfUrl=URL.createObjectURL(pdfBlob);printWindow.location.href=pdfUrl}catch(error){pdfStatus.textContent=error.message||'Could not create the PDF. Try again.';printButton.disabled=false;printButton.textContent='Print / Save as PDF'}});return true;
}
function newsSummaryStatusPage(theme,heading,message,detail='',progress=null,phase=''){
  const esc=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const showProgress=Number.isFinite(Number(progress));
  const percent=showProgress?Math.max(0,Math.min(100,Number(progress))):0;
  const visual=showProgress?'<section class="progress-panel" aria-label="Summary progress"><div class="progress-label"><strong id="summary-phase">'+esc(phase||'Starting')+'</strong><span id="summary-percent">'+percent+'%</span></div><div class="progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="'+percent+'"><div id="summary-progress-bar" class="progress-bar" style="width:'+percent+'%"></div></div><p id="summary-count" class="progress-count"></p></section>':'';
  return '<!doctype html><html lang="en"><meta name="viewport" content="width=device-width"><title>'+esc(heading)+'</title><style>body{margin:0;background:#fff;color:#17202b;font:16px/1.55 Arial,sans-serif}.state{max-width:720px;margin:14vh auto;padding:24px}h1{font-size:30px;line-height:1.2}p{margin:12px 0}.progress-panel{margin-top:30px;padding:18px;border:1px solid #d7dce2;border-radius:14px}.progress-label{display:flex;justify-content:space-between;gap:12px;margin-bottom:12px}.progress-track{height:14px;background:#e6e9ed;border-radius:99px;overflow:hidden}.progress-bar{height:100%;background:#b2934a;border-radius:99px;transition:width .45s ease}.progress-count{color:#566273;font-size:14px}body[data-theme="dark"]{background:#101820;color:#e4eaf1}body[data-theme="dark"] h1{color:#e4eaf1}body[data-theme="dark"] p{color:#a6b2c0}body[data-theme="dark"] .progress-panel{border-color:#35414f}body[data-theme="dark"] .progress-track{background:#273442}body[data-theme="dark"] .progress-count{color:#a6b2c0}@media(max-width:760px){.state{margin:10vh auto;padding:24px}}</style><body data-theme="'+theme+'"><main class="state"><h1>'+esc(heading)+'</h1><p>'+esc(message)+'</p>'+(detail?'<p>'+esc(detail)+'</p>':'')+visual+'</main></body></html>';
}
function updateNewsSummaryProgress(printWindow,job){
  if(!printWindow||printWindow.closed)return;
  const phase=printWindow.document.getElementById('summary-phase');
  const percent=printWindow.document.getElementById('summary-percent');
  const bar=printWindow.document.getElementById('summary-progress-bar');
  const track=printWindow.document.querySelector('.progress-track');
  const count=printWindow.document.getElementById('summary-count');
  if(!phase||!percent||!bar||!track)return;
  const value=Math.max(0,Math.min(100,Number(job.progress)||0));
  phase.textContent=job.phase||'Working';
  percent.textContent=value+'%';
  bar.style.width=value+'%';
  track.setAttribute('aria-valuenow',String(value));
  count.textContent=(Number(job.completed_stories)||0)+' of '+(Number(job.total_stories)||0)+' stories processed';
}
async function summarizeFilteredNews(){
  const button = $('#summarize-news');
  if(button.disabled)return;
  const theme=document.documentElement.dataset.theme==='dark'?'dark':'light';
  const printWindow=window.open('','_blank');
  if(!printWindow){toast('Allow pop-ups for this site to open the printable summary.');return}
  const original=button.textContent;button.disabled=true;button.textContent='Summarizing…';
  const filters=[
    ['Peak','peak',$('#news-peak')],
    ['Relevance','relevance',$('#news-relevance')],
    ['Story range','story_range',$('#news-story-range')],
    ['Search','q',$('#news-search')]
  ];
  const params=new URLSearchParams();
  for(const [,key,control] of filters)params.set(key,control.value.trim());
  appendNewsTopics(params);
  appendNewsSources(params);
  const chosenGroups=new Set(topicMapMode==='all'?[]:selectedNewsGroups);
  const grouping=newsMapGrouping;
  const allowedTickers=newsAccountTickerSet(grouping);
  const accountScope=allowedTickers===null?'All tickers':[...selectedNewsTickerAccounts].map(newsAccountLabel).join(', ');
  const scope=[...filters,
    ['Topic','topics',{value:[...selectedTopicFilters].join(', ')||'All topics'}],
    ...(selectedNewsAwards.size?[['Contract award types','award_types',{value:[...selectedNewsAwards].join(', ')}]]:[]),
    ['News source','sources',{value:[...selectedNewsSources].join(', ')||'All sources'}],
    ...(grouping==='ticker'?[['Ticker accounts','accounts',{value:accountScope}]]:[]),
    ['Heat-map selection ('+grouping+')','selection',{value:[...chosenGroups].join(', ')||'All matching stories'}]
  ].map(([label,,control])=>label+': '+(control.selectedOptions?.[0]?.dataset.rangeLabel||control.selectedOptions?.[0]?.textContent||control.value.trim()||'None')).join(' · ');
  const briefScope=currentNewsBriefScope(grouping,chosenGroups,allowedTickers);
  try{
    printWindow.document.write(newsSummaryStatusPage(theme,'Preparing your RHTC news summary…','Counting matching stories. Keep this tab open.','',0,'Counting stories'));printWindow.document.close();
    const preview=await fetch('/options/api/news?'+params,{credentials:'same-origin',cache:'no-store'});
    if(!preview.ok)throw Error('Could not count matching stories.');
    const data=await preview.json();
    const urls=[...new Set((data.items||[]).filter(item=>{const names=newsGroupNames(item,grouping,allowedTickers);return names.length&&(!chosenGroups.size||names.some(name=>chosenGroups.has(name)))}).map(item=>item.url).filter(url=>/^https?:\/\//i.test(url)))];
    if(!urls.length)throw Error('No matching stories. Adjust the News Feed filters and try again.');
    if(printWindow.closed)throw Error('The summary tab was closed.');
    printWindow.document.open();printWindow.document.write(newsSummaryStatusPage(theme,'Preparing your RHTC news summary…','Summarizing '+urls.length+' matching stories. Keep this tab open.','This uses OpenAI API credits.',0,'Starting summary'));printWindow.document.close();
    const response=await fetch('/options/api/news/summarize',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls,...briefScope})});
    const initial=await response.json();
    if(!response.ok)throw Error(initial.detail||'Could not start the summary job.');
    if(!initial.job_id)throw Error('The summary service did not return a job ID.');
    let job=initial,connectionErrors=0;
    updateNewsSummaryProgress(printWindow,job);
    const deadline=Date.now()+20*60*1000;
    while(job.status!=='completed'&&job.status!=='failed'){
      if(Date.now()>deadline)throw Error('The summary is taking longer than expected. Return to the feed and try again.');
      await new Promise(resolve=>setTimeout(resolve,1200));
      let poll;
      try{
        poll=await fetch('/options/api/news/summarize/'+encodeURIComponent(initial.job_id),{credentials:'same-origin',cache:'no-store'});
        if(!poll.ok){const payload=await poll.json().catch(()=>({}));throw Error(payload.detail||'Could not retrieve summary progress.');}
        job=await poll.json();connectionErrors=0;updateNewsSummaryProgress(printWindow,job);
      }catch(error){
        connectionErrors+=1;
        if(connectionErrors>=6)throw Error('Lost the connection to the summary job. Return to the feed and try again.');
        if(!printWindow.closed){const phase=printWindow.document.getElementById('summary-phase');if(phase)phase.textContent='Reconnecting…'}
      }
    }
    if(job.status==='failed')throw Error(job.error||'The filtered stories could not be summarized.');
    if(!printNewsSummary(job.result,scope,printWindow))throw Error('The printable summary tab was closed. Enable pop-ups and try again.');
    toast('Printable summary created for '+(job.result?.story_count||urls.length)+' filtered stories.');
  }catch(error){
    const message=error.message||'Summary unavailable.';
    if(!printWindow.closed){printWindow.document.open();printWindow.document.write(newsSummaryStatusPage(theme,'Summary unavailable',message,'Return to the news feed and try again.'));printWindow.document.close()}
    toast(message);
  }finally{button.disabled=false;button.textContent=original}
}
function newsFactCheckDetails(result){
  if(!result)return '';
  const sources=result.citations.map(source=>{
    const href=safeCitationHref(source.url);
    return href!=='#'?`<li><a href="${href}" target="_blank" rel="noopener noreferrer">${safe(source.title)}</a></li>`:'';
  }).join('');
  return `<details class="news-fact-check">
    <summary><strong>Credibility ${safe(result.rating)}</strong> · ${safe(newsTimestamp(result.checked_at))}</summary>
    <p class="news-fact-check-findings">${safe(result.findings)}</p>
    ${sources?`<ul aria-label="Fact check sources">${sources}</ul>`:''}
  </details>`;
}

let newsFactCheckRunning=false;
const deferredChecks=new Map();
const retryChecks=$('#retry-news-checks');
retryChecks.onclick=()=>{
  const pending=[...deferredChecks.values()].filter(story=>!story.fact_check);
  if(pending.length)return checkNewsStories(pending);
};
let stopNewsFactCheck=false;

function uncheckedSelectedNewsStories(){
  return storiesInSelectedNewsGroups().filter(story=>!story.fact_check);
}

function updateNewsFactCheckControls(){
  for(const [url,story] of deferredChecks){
    if(story.fact_check||topicMapStories.some(item=>item.url===url&&item.fact_check))deferredChecks.delete(url);
  }
  retryChecks.hidden=!deferredChecks.size;
  retryChecks.disabled=newsFactCheckRunning;
  retryChecks.textContent='Retry deferred ('+deferredChecks.size+')';
  const pending=uncheckedSelectedNewsStories().length;
  const button=$('#fact-check-news');
  button.disabled=newsFactCheckRunning||pending===0;
  button.textContent=selectedNewsGroups.size?`Fact Check (${pending})`:'Fact Check';
  button.title=pending?'Fact-check unchecked stories in the selected groups':
    selectedNewsGroups.size?'All selected stories have saved fact checks':'Select a group to fact-check its stories';
  $('#stop-fact-check-news').hidden=!newsFactCheckRunning;
  $('#stop-fact-check-news').disabled=stopNewsFactCheck;
  for(const button of document.querySelectorAll('[data-news-action="fact-check"]')){
    button.disabled=newsFactCheckRunning;
  }
}

async function checkNewsStories(stories){
  if(newsFactCheckRunning||!stories.length)return;
  if(stories.length>1&&!window.confirm(`Fact-check and save findings for ${stories.length} stories?`))return;
  newsFactCheckRunning=true;
  stopNewsFactCheck=false;
  updateNewsFactCheckControls();
  const status=$('#news-fact-check-status');
  let saved=0, skipped=0, failed=0, deferred=0, blocked='';
  const issues=$('#news-check-errors'), list=issues.querySelector('ul');
  issues.hidden=true;
  list.replaceChildren();
  function issue(story,message){
    const line=document.createElement('li');
    line.textContent=story.title+' — '+message;
    list.append(line);
    issues.hidden=false;
  }
  try{
    for(const [index,story] of stories.entries()){
      if(stopNewsFactCheck)break;
      status.textContent=`Checking ${index+1} of ${stories.length} · ${story.title}`;
      const card=()=>[...document.querySelectorAll('#news-items .news-item')]
        .find(item=>item.dataset.newsUrl===story.url);
      try{
        const response=await fetch('/options/api/news/fact-check',{
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:story.url})
        });
        const payload=await response.json().catch(()=>{throw Error('Invalid server response (HTTP '+response.status+').')});
        const reason=response.headers.get('X-Fact-Check-Deferred');
        if(!response.ok&&reason){
          const pause=reason==='budget';
          const queued=pause?stories.slice(index):[story];
          for(const pending of queued)deferredChecks.set(pending.url,pending);
          deferred+=queued.length;
          issue(story,payload.detail);
          const details=card()?.querySelector('.news-fact-check-result');
          if(details)details.textContent=payload.detail;
          if(pause){blocked=payload.detail;break}
          continue;
        }
        deferredChecks.delete(story.url);
        if(!response.ok)throw Error(typeof payload.detail==='string'?payload.detail:'Could not check this story.');
        const {already_checked,...data}=payload;
        story.fact_check=data;
        const currentStory=topicMapStories.find(item=>item.url===story.url);
        if(currentStory)currentStory.fact_check=data;
        const currentCard=card();
        if(currentCard){
          const details=currentCard.querySelector('.news-fact-check-result');
          details.innerHTML=newsFactCheckDetails(data);
          details.querySelector('details').open=stories.length===1;
          currentCard.querySelector('[data-news-action="fact-check"]').hidden=true;
        }
        if(already_checked)skipped++;
        else saved++;
        updateNewsFactCheckControls();
      }catch(error){
        issue(story,error.message||'Could not check this story.');
        failed++;
        const details=card()?.querySelector('.news-fact-check-result');
        if(details)details.textContent=error.message||'Could not check this story.';
        if(stories.length===1){
          status.textContent=error.message||'Could not check this story.';
          toast(status.textContent);
          return;
        }
      }
    }
    const counts=[saved+' fact check'+(saved===1?'':'s')+' saved'];
    if(skipped)counts.push(skipped+' already checked');
    if(failed)counts.push(failed+' failed');
    if(deferred)counts.push(deferred+' deferred');
    if(stopNewsFactCheck)counts.push('stopped');
    status.textContent=counts.join(' · ')+'.'+(blocked?' Batch paused. '+blocked:'');
    toast(status.textContent);
  }finally{
    newsFactCheckRunning=false;
    stopNewsFactCheck=false;
    updateNewsFactCheckControls();
  }
}

function renderNews(items){if(activeNewsSpeech)stopNewsSpeech(false);const container=$('#news-items');$('#news-count').textContent=items.length?`${items.length} ${items.length===1?'story':'stories'} · ${selectedNewsRangeLabel()}`:'No matching stories.';$('#count-news').textContent=items.length?String(items.length):'0';if(!items.length){container.innerHTML='<p class="news-empty">No stories match these filters yet. The daily scan runs at 6:00 a.m. Pacific; use SCAN to search now.</p>';return}container.innerHTML=items.map(item=>{const storedUrl=String(item.url||'');const manualStory=/^https:\/\/manual\.rhtc\.invalid\//i.test(storedUrl);const url=!manualStory&&/^https?:\/\//i.test(storedUrl)?storedUrl:'#';const language=String(item.language||'en').toLowerCase().split('-')[0];const youtubePublished=Boolean(Number(item.youtube_published));const savedYoutubeUrl=String(item.youtube_url||'').trim();const youtubeId=String(item.youtube_video_id||'').trim();const youtubeUrl=/^https?:\/\//i.test(savedYoutubeUrl)?savedYoutubeUrl:(youtubeId?'https://www.youtube.com/watch?v='+encodeURIComponent(youtubeId):'');const youtubePrivacy=String(item.youtube_privacy_status||'').toLowerCase();const xPublished=Boolean(Number(item.x_published));const workflowPublished=youtubePublished&&xPublished;const publishBlocked=youtubePublished&&!xPublished&&(!youtubeUrl||youtubePrivacy==='private');const publishCheck='<span class="news-workflow-check" data-published="'+workflowPublished+'" role="img" aria-label="'+(workflowPublished?'Published to YouTube and X':'Publishing workflow incomplete')+'" title="'+(workflowPublished?'Published to YouTube and X':'Check appears when YouTube and X publishing are both complete')+'">'+(workflowPublished?'✓':'□')+'</span>';const publishButton='<button class="news-publish-btn" type="button" data-news-action="publish"'+(workflowPublished||publishBlocked?' disabled':'')+(publishBlocked?' title="Publish the RHTC video publicly or unlisted before posting to X"':'')+'>▶ Publish + X</button>'+publishCheck;const republishButton=workflowPublished?'<button class="news-publish-btn news-republish-btn" type="button" data-news-action="republish">↻ Republish + X</button>':'';const peakOptions=['AI/I','EFM/I','DS/I','Cross-Peak','Other'].map(peak=>'<option value="'+safe(peak)+'"'+(peak===(item.peak||'Other')?' selected':'')+'>'+safe(peak)+'</option>').join('');const artworkTheme=String(item.youtube_series||'').trim()||preferredYouTubeSeries({title:item.title||'',snippet:item.snippet||'',url:storedUrl,peak:item.peak||'Other'});const artworkOptions=NEWS_ARTWORK_THEMES.map(([value,label])=>'<option value="'+safe(value)+'"'+(value===artworkTheme?' selected':'')+'>'+safe(label)+'</option>').join('');const published= youtubePublished||xPublished;const storyTools='<span class="news-inline-change-control"><button class="news-peak-change-btn" type="button" data-news-action="change-peak">◇ Change Peak</button><select class="news-peak-select" data-news-action="save-peak" aria-label="Assign peak" hidden>'+peakOptions+'</select></span><span class="news-inline-change-control"><button class="news-topic-change-btn" type="button" data-news-action="change-topic">◇ Change topic</button><select class="news-topic-select" aria-label="Assign story topic" hidden></select><input class="news-custom-topic" type="text" aria-label="New topic name" placeholder="New topic name" maxlength="120" hidden><button class="news-topic-change-btn" type="button" data-news-action="save-topic" hidden>Save topic</button></span><span class="news-inline-change-control"><button class="news-relevance-change-btn" type="button" data-news-action="change-relevance">◇ Change rank</button><select class="news-relevance-select" aria-label="Change story relevance rank" hidden><option value="" disabled selected>Choose rank</option><option>High</option><option>Medium</option><option>Low</option><option>Automatic</option></select></span><label class="news-artwork-control">Artwork theme<select class="news-artwork-select" data-news-action="save-artwork-theme" aria-label="Assign artwork theme">'+artworkOptions+'</select></label><button class="news-delete-btn" type="button" data-news-action="delete-story"'+(published?' disabled title="Published stories cannot be deleted"':' title="Delete this unpublished story"')+'>Delete</button>';const translateButton=language!=='en'?'<button class="news-read-btn news-translate-btn" type="button" data-news-action="translate" title="Translate the title and excerpt to English">Translate to English</button>':'';return `<article class="news-item" data-news-url="${safe(storedUrl)}" data-news-youtube-url="${safe(youtubeUrl)}" data-news-youtube-published="${youtubePublished}" data-news-youtube-privacy="${safe(youtubePrivacy)}" data-news-x-published="${xPublished}" data-news-title="${safe(item.title||'')}" data-news-peak="${safe(item.peak||'Other')}" data-news-topic="${safe(item.topic||'Other topics')}" data-news-artwork-theme="${safe(artworkTheme)}" data-news-snippet="${safe(item.snippet||'')}" data-news-published-at="${safe(item.published_at||item.first_seen_at||'')}"><div class="news-item-meta">${newsPeakChip(item.peak)}${item.topic?'<span class="news-topic-chip">'+safe(item.topic)+'</span>':''}${item.relevance_score===null||item.relevance_score===undefined?'':'<span class="news-relevance-chip" data-score="'+safe(String(item.relevance_score))+'">Relevance: '+(Number(item.relevance_score)>=4?'High':Number(item.relevance_score)>=2?'Medium':'Low')+'</span>'}<span class="news-source">${safe(item.source||'Source')}</span><span>Published ${safe(newsDate(item.published_at))}</span><time class="news-retrieved">Retrieved ${safe(newsTimestamp(item.last_seen_at||item.first_seen_at))}</time></div><h3>${manualStory?safe(item.title):`<a href="${safe(url)}" target="_blank" rel="noopener noreferrer">${safe(item.title)}</a>`}</h3><p class="news-excerpt">${safe(item.snippet||'No source excerpt was returned.')}</p>${storyAttachmentLinks(item.attachments)}<div class="news-item-actions"><button class="news-read-btn" type="button" data-news-action="read">🔊 Read excerpt</button><button class="news-stop-btn" type="button" data-news-action="stop" aria-label="Stop reading this excerpt" hidden>Stop</button><button class="news-analyze-btn" type="button" data-news-action="analyze">✦ Analyze RHTC impact</button><button class="news-analyze-btn" type="button" data-news-action="fact-check"${item.fact_check?' hidden':''}>Fact Check</button>${publishButton}${republishButton}${storyTools}${translateButton}</div><div class="news-fact-check-result" aria-live="polite">${newsFactCheckDetails(item.fact_check)}</div><p class="news-publish-status" role="status" aria-live="polite" hidden></p><p class="news-translation" aria-live="polite" hidden></p></article>`}).join('');container.querySelectorAll('.news-item').forEach(restorePendingXPost);updateNewsSpeechControls();updateNewsFactCheckControls()}

async function changeNewsArtworkTheme(card,select){
  const status=card.querySelector('.news-publish-status');
  const artworkTheme=select.value;
  select.disabled=true;
  try{
    const response=await fetch('/options/api/news/artwork',{method:'PATCH',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:card.dataset.newsUrl,artwork_theme:artworkTheme})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not save the artwork theme.');
    card.dataset.newsArtworkTheme=data.artwork_theme;
    const choice=NEWS_ARTWORK_THEMES.find(([value])=>value===data.artwork_theme);
    toast('Artwork theme saved: '+(choice?.[1]||data.artwork_theme)+'.');
  }catch(error){
    select.value=card.dataset.newsArtworkTheme||preferredYouTubeSeries({title:card.dataset.newsTitle||'',snippet:card.dataset.newsSnippet||'',url:card.dataset.newsUrl||'',peak:card.dataset.newsPeak||'Other'});
    status.hidden=false;
    status.textContent=error.message||'Could not save the artwork theme.';
    toast(status.textContent);
  }finally{select.disabled=false}
}

async function changeNewsRelevance(card, select) {
  const relevance = select.value;
  select.disabled = true;
  try {
    const response = await fetch('/options/api/news/relevance', {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: card.dataset.newsUrl, relevance})
    });
    const data = await response.json();
    if (!response.ok) throw Error(data.detail || 'Could not change this story’s rank.');
    const meta = card.querySelector('.news-item-meta');
    let chip = meta.querySelector('.news-relevance-chip');
    if (!chip) {
      chip = document.createElement('span');
      chip.className = 'news-relevance-chip';
      meta.insertBefore(chip, meta.querySelector('.news-source'));
    }
    const score = data.relevance_score;
    chip.dataset.score = score;
    chip.textContent = 'Relevance: ' + (score >= 4 ? 'High' : score >= 2 ? 'Medium' : 'Low');
    select.hidden = true;
    toast(relevance === 'Automatic' ? 'Automatic relevance restored.' : 'Rank changed to ' + relevance + '.');
    await loadNews({quiet: true});
  } catch (error) {
    toast(error.message || 'Could not change this story’s rank.');
  } finally {
    select.value = '';
    select.disabled = false;
  }
}

async function openNewsTopicSuggestions(card,button){
  const select=card.querySelector('.news-topic-select');
  const save=card.querySelector('[data-news-action="save-topic"]');
  const custom=card.querySelector('.news-custom-topic');
  custom.hidden=true;
  custom.value='';
  if(!select.hidden){select.hidden=true;save.hidden=true;return;}
  button.disabled=true;
  const label=button.textContent;
  button.textContent='Analyzing topics…';
  const available=[...new Set(newsTopicChoices.map(({topic})=>topic))].sort((a,b)=>a.localeCompare(b));
  let suggestions=[];
  const current=card.dataset.newsTopic||'Other topics';
  try{
    const response=await fetch('/options/api/news/topic/suggestions',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:card.dataset.newsUrl})
    });
    if(!response.ok)throw Error(await readApiError(response,'Could not suggest topics.'));
    suggestions=(await response.json()).suggestions;
  }catch(error){
    toast(error.message||'Could not suggest topics.');
  }finally{
    button.disabled=false;
    button.textContent=label;
  }
  if(!card.isConnected)return;
  select.replaceChildren(new Option(`Current topic · ${current}`,'',true,true));
  select.options[0].disabled=true;
  const addTopic=new Option('Enter a topic…','');
  addTopic.dataset.customTopic='true';
  select.append(addTopic);
  const groups=[
    ['Suggested alternatives',suggestions],
    ['All other topics',available.filter(topic=>topic!==current&&!suggestions.includes(topic))]
  ];
  for(const [name,topics] of groups){
    if(!topics.length)continue;
    const group=document.createElement('optgroup');
    group.label=name;
    for(const topic of topics)group.append(new Option(topic,topic));
    select.append(group);
  }
  select.hidden=false;
  save.hidden=false;
  select.focus();
}

async function changeNewsTopic(card,save){
  const status=card.querySelector('.news-publish-status');
  const select=card.querySelector('.news-topic-select');
  const custom=card.querySelector('.news-custom-topic');
  const topic=custom.hidden?select.value:custom.value.trim();
  if(!topic){(custom.hidden?select:custom).focus();return;}
  const change=card.querySelector('[data-news-action="change-topic"]');
  select.disabled=custom.disabled=save.disabled=change.disabled=true;
  try{
    const response=await fetch('/options/api/news/topic',{method:'PATCH',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:card.dataset.newsUrl,topic})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not change this story’s topic.');
    const savedStories=topicMapStories.map(story=>story.url===card.dataset.newsUrl?{...story,topic:data.topic}:story);
    renderNewsTopicMap(savedStories.filter(story=>!selectedTopicFilters.size||selectedTopicFilters.has(newsTopicName(story))));
    toast('Topic saved as '+data.topic+'.');
    await loadNews({quiet:true});
  }catch(error){
    status.hidden=false;
    status.textContent=error.message||'Could not change this story’s topic.';
    toast(status.textContent);
  }finally{
    select.disabled=custom.disabled=save.disabled=change.disabled=false;
  }
}

async function changeNewsPeak(card,select){
  const status=card.querySelector('.news-publish-status');
  const peak=select.value;
  select.disabled=true;
  try{
    const response=await fetch('/options/api/news/peak',{method:'PATCH',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:card.dataset.newsUrl,peak})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not change this story’s peak.');
    card.dataset.newsPeak=data.peak;
    const chip=card.querySelector('.news-item-meta .peak-chip');
    if(chip)chip.outerHTML=newsPeakChip(data.peak);
    toast('Peak changed to '+data.peak+'.');
  }catch(error){
    select.value=card.dataset.newsPeak||'Other';
    status.hidden=false;
    status.textContent=error.message||'Could not change this story’s peak.';
    toast(status.textContent);
  }finally{
    select.disabled=false;
    select.hidden=true;
  }
}

async function deleteNewsStory(card,button){
  if(button.disabled)return;
  if(!window.confirm('Delete this unpublished story from the stored news feed? This cannot be undone.'))return;
  const status=card.querySelector('.news-publish-status');
  const original=button.textContent;
  button.disabled=true;
  button.textContent='Deleting…';
  try{
    const response=await fetch('/options/api/news/delete',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:card.dataset.newsUrl})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not delete this story.');
    clearPendingXPost(card.dataset.newsUrl);
    card.remove();
    await loadNews({quiet:true});
    toast('Unpublished story deleted.');
  }catch(error){
    status.hidden=false;
    status.textContent=error.message||'Could not delete this story.';
    button.disabled=false;
    button.textContent=original;
    toast(status.textContent);
  }
}

function unlockXRetry(card){const sourceUrl=card.dataset.newsUrl||'';if(!sourceUrl||!window.confirm('Check your X profile first. If this story is not there, clear the duplicate block and allow a retry with the RHTC YouTube link.'))return;clearPendingXPost(sourceUrl);updateNewsPublishControl(card);const status=card.querySelector('.news-publish-status');if(status){status.hidden=false;status.textContent=card.dataset.newsYoutubeUrl?'Retry is unlocked. Publish will post the RHTC YouTube link.':'No saved YouTube link is available yet; publish the video before retrying.'}}

async function publishNewsStoryToX(card,button){
  const status=card.querySelector('.news-publish-status');
  const sourceUrl=card.dataset.newsUrl||'',youtubeUrl=card.dataset.newsYoutubeUrl||'';
  const story={title:card.dataset.newsTitle||card.querySelector('h3 a')?.textContent||'News story',url:youtubeUrl,peak:card.dataset.newsPeak||'Other',story_url:sourceUrl,artwork_theme:card.dataset.newsArtworkTheme||'policy_power_news'};
  if(!sourceUrl||sourceUrl==='#'){toast('This story has no valid source link.');return false}
  if(card.dataset.newsXPublished==='true'){updateNewsPublishControl(card);return true}
  if(!/^https?:\/\//i.test(youtubeUrl)||String(card.dataset.newsYoutubePrivacy||'').toLowerCase()==='private'){status.hidden=false;status.textContent='Publish this story publicly or unlisted to YouTube first so X can link to the RHTC video.';return false}
  const pending=readPendingXPosts()[sourceUrl];if(pending?.stage==='saved'){return await savePendingXPost(card,pending)}if(pending){restorePendingXPost(card);return false}
  button.disabled=true;
  status.hidden=false;
  status.textContent='Approve the X post with your passkey…';
  try {
    story.approval=await approvePublication(['x',story.title,story.url,story.peak,story.story_url,story.artwork_theme]);
  } catch (error) {
    button.disabled=false;
    status.textContent=error.message||'X post approval was canceled. YouTube remains published.';
    return false;
  }
  if(!writePendingXPost(sourceUrl,{stage:'posting',started_at:new Date().toISOString()})){status.hidden=false;status.textContent='Browser storage is unavailable, so this post cannot be started safely.';button.disabled=false;return false}
  button.disabled=true;button.textContent='Posting to X…';status.hidden=false;status.textContent='YouTube is published. Posting its RHTC video link to X…';
  try{
    const response=await fetch('/options/api/x/publish',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(story)});
    if(!response.ok){const message=await readApiError(response,'X publishing failed.');if(response.status<500){clearPendingXPost(sourceUrl);button.disabled=false;button.textContent='▶ Publish + X';status.hidden=false;status.textContent=message+' No X post was created. Tap Publish + X to retry after correcting the issue.';return false}throw Error(message)}
    const data=await response.json();
    const confirmed={stage:'saved',post_id:data.post_id,post_url:data.url};if(!writePendingXPost(sourceUrl,confirmed)){button.disabled=true;button.textContent='X result unknown';status.textContent='X returned a Post ID, but this browser could not save it. Check your X profile before retrying.';return false}
    return await savePendingXPost(card,confirmed);
  }catch(error){
    // The server now persists X's confirmed Post ID before replying. Refresh
    // the feed after a browser/network error so that saved result is recovered.
    try{
      await loadNews({quiet:true});
      const refreshed=[...document.querySelectorAll('.news-item')].find(item=>item.dataset.newsUrl===sourceUrl);
      if(refreshed?.dataset.newsXPublished==='true'){
        clearPendingXPost(sourceUrl);
        updateNewsPublishControl(refreshed);
        toast('X post confirmed and saved.');
        return true;
      }
    }catch{}
    button.disabled=true;button.textContent='X result unknown';status.textContent=(error.message||'X publishing did not return a confirmed result.')+' Check your X profile before retrying; this story is blocked to prevent a duplicate.';return false
  }
}
async function republishNewsStory(card,button){
  if(button.disabled)return;
  const confirmed=window.confirm('Have you manually deleted both the previous YouTube episode and its X post? This clears their saved IDs and starts a new YouTube upload and X post.');
  if(!confirmed)return;
  const status=card.querySelector('.news-publish-status');
  button.disabled=true;
  button.textContent='Resetting publication…';
  try{
    const response=await fetch('/options/api/news/republish-reset',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:card.dataset.newsUrl})});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not prepare this story for republishing.');
    card.dataset.newsYoutubePublished='false';
    card.dataset.newsYoutubeUrl='';
    card.dataset.newsYoutubePrivacy='';
    card.dataset.newsXPublished='false';
    clearPendingXPost(card.dataset.newsUrl);
    const republish=card.querySelector('[data-news-action="republish"]');
    if(republish)republish.hidden=true;
    const deleteButton=card.querySelector('.news-delete-btn');
    if(deleteButton){deleteButton.disabled=false;deleteButton.title='Delete this unpublished story'}
    updateNewsPublishControl(card);
    const publishButton=card.querySelector('[data-news-action="publish"]');
    await publishNewsStory(card,publishButton);
  }catch(error){
    button.disabled=false;
    button.textContent='↻ Republish + X';
    status.hidden=false;
    status.textContent=error.message||'Could not prepare this story for republishing.';
  }
}

async function publishNewsStory(card,button){
  const status=card.querySelector('.news-publish-status');
  const story={
    title:card.dataset.newsTitle||card.querySelector('h3 a')?.textContent||'News story',
    url:card.dataset.newsUrl||'',
    snippet:card.dataset.newsSnippet||'',
    peak:card.dataset.newsPeak||'Other',
    artwork_theme:card.dataset.newsArtworkTheme||preferredYouTubeSeries({title:card.dataset.newsTitle||'',snippet:card.dataset.newsSnippet||'',url:card.dataset.newsUrl||'',peak:card.dataset.newsPeak||'Other'}),
    published_at:card.dataset.newsPublishedAt||'',
    source:card.querySelector('.news-source')?.textContent||'',
  };
  if(!story.url||story.url==='#'){toast('This story has no valid source link.');return}
  if(card.dataset.newsYoutubePublished==='true'){await publishNewsStoryToX(card,button);return}
  let stage='News analysis';
  let uploadSucceeded=false;
  button.disabled=true;
  status.hidden=false;
  status.textContent='Analyzing RHTC impact…';
  try{
    const analysisResponse=await fetch('/options/api/news/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(story)});
    if(!analysisResponse.ok)throw Error(await readApiError(analysisResponse,'News analysis failed.'));
    const analysisData=await analysisResponse.json();
    const analysis=String(analysisData.analysis||'').trim();
    if(!analysis)throw Error('No analysis was returned.');

    const videoTitle=youtubeTitleForTheme(story.title,story.artwork_theme);
    const subtitle=story.peak+' · '+(story.published_at?'Published '+story.published_at:'Current news')+' · '+story.source;
    stage='Transcript creation';
    status.textContent='Checking story and citation links, then creating the spoken transcript…';
    const citationLinks=(analysisData.citations||[]).map(item=>item.url).filter(Boolean);
    const scriptResponse=await fetchPodcastAsset('transcript',{title:videoTitle,subtitle,analysis,links:[story.url,...citationLinks]});
    if(!scriptResponse.ok)throw Error(await readApiError(scriptResponse,'Transcript generation failed.'));
    const scriptData=await scriptResponse.json();
    const transcript=String(scriptData.transcript||'').trim();
    if(!transcript)throw Error('The transcript was empty.');

    stage='MP3 creation';
    status.textContent='Transcript ready. Creating the narrated MP3…';
    const mp3=await createPodcastMp3(videoTitle,transcript,scriptData.speech_segments,status);

    stage='MP4 creation and YouTube upload';
    status.textContent='MP3 ready. Creating the themed MP4 and uploading to YouTube as Public…';
    const form=new FormData();
    form.append('audio',mp3,'RHTC_'+podcastFileSlug(story.title)+'_YouTube.mp3');
    form.append('title',videoTitle);
    form.append('description',youtubeDescription(transcript,story,analysisData.citations||[],scriptData.validated_links||[]));
    form.append('series',story.artwork_theme);
    form.append('privacy_status','public');
    form.append('story_url',story.url);
    await approveYouTubeUpload(form);
    const uploadResponse=await fetch('/options/api/youtube/publish',{method:'POST',body:form});
    if(!uploadResponse.ok)throw Error(await readApiError(uploadResponse,'YouTube upload failed.'));
    const uploadData=await uploadResponse.json();
    if(!uploadData.url||!uploadData.video_id)throw Error('YouTube did not return a confirmed video link.');
    uploadSucceeded=true;
    stage='Save YouTube publication status';
    const publishedResponse=await fetch('/options/api/news/published',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:story.url,video_id:uploadData.video_id,video_url:uploadData.url,privacy_status:uploadData.privacy_status||'private'})});
    if(!publishedResponse.ok)throw Error(await readApiError(publishedResponse,'The upload succeeded, but its status could not be saved to the feed.'));
    const actualPrivacy=String(uploadData.privacy_status||'private').toLowerCase();
    const check=card.querySelector('.news-workflow-check');
    card.dataset.newsYoutubePublished='true';card.dataset.newsYoutubeUrl=uploadData.url;card.dataset.newsYoutubePrivacy=actualPrivacy;updateNewsPublishControl(card);
    if(actualPrivacy==='public'||actualPrivacy==='unlisted'){
      status.hidden=false;status.textContent='YouTube upload complete. Posting the RHTC video link to X…';
      await publishNewsStoryToX(card,button);
      if(card.dataset.newsXPublished==='true')toast('Published to YouTube and X.');
    }else{
      status.innerHTML='YouTube upload completed as '+safe(actualPrivacy)+'. Change the video to Public or Unlisted before X can link to it. <a href="'+safe(uploadData.url)+'" target="_blank" rel="noopener noreferrer">Open on YouTube</a>';
      status.hidden=false;updateNewsPublishControl(card);
    }
  }catch(error){
    if(stage==='MP4 creation and YouTube upload'||stage==='Save YouTube publication status'){
      // The upload route records its video ID server-side before responding.
      // Re-read that record before offering another upload; if it exists,
      // resume the X step using the refreshed card instead of uploading twice.
      try{
        await loadNews({quiet:true});
        const refreshed=[...document.querySelectorAll('.news-item')].find(item=>item.dataset.newsUrl===story.url);
        if(refreshed?.dataset.newsYoutubePublished==='true'){
          const refreshedButton=refreshed.querySelector('.news-publish-btn');
          if(refreshed.dataset.newsXPublished!=='true'&&refreshedButton&&!refreshedButton.disabled){
            await publishNewsStoryToX(refreshed,refreshedButton);
          }else if(refreshed.dataset.newsXPublished==='true'){
            toast('YouTube and X publication records confirmed.');
          }
          return;
        }
      }catch{}
    }
    status.textContent=stage+' failed: '+(error.message||'Try again.');
    if(stage==='MP4 creation and YouTube upload')status.textContent+=' Check YouTube Studio before retrying if the upload result is unclear.';
    status.hidden=false;
    button.disabled=uploadSucceeded;
    button.textContent=uploadSucceeded?'▶ Publish':'↻ Retry Publish';
    if(uploadSucceeded)status.textContent='YouTube upload succeeded, but the feed could not save its published checkmark. Check YouTube Studio before retrying.';
  }
}

async function translateNewsStory(card,button){
  const panel=card.querySelector(".news-translation");
  if(!panel)return;
  if(!panel.hidden){panel.hidden=true;button.textContent="Translate to English";return}
  if(panel.textContent){panel.hidden=false;button.textContent="Hide translation";return}
  const original=button.textContent;
  button.disabled=true;button.textContent="Translating…";
  try{
    const response=await fetch("/options/api/news/translate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({title:card.dataset.newsTitle||"",snippet:card.dataset.newsSnippet||""})});
    const data=await response.json();if(!response.ok)throw Error(data.detail||"Translation failed.");
    panel.textContent=data.translation||"No translation was returned.";panel.hidden=false;button.textContent="Hide translation";
  }catch(error){toast(error.message);button.textContent=original}
  finally{button.disabled=false}
}
const selectedTopicFilters=new Set();
const newsTopicFilter=$('#news-topic-filter');

function appendNewsTopics(params){
  for(const topic of selectedTopicFilters)params.append('topics',topic);
}

function syncNewsTopicLabel(){
  const names=[...selectedTopicFilters];
  const label=$('#news-topic-filter-label');
  label.textContent=names.length>1?names.length+' selected':names[0]||'All topics';
  label.setAttribute('aria-label','Topic filter: '+(names.join(', ')||'All topics'));
}

function resetNewsTopics(){
  selectedTopicFilters.clear();
  for(const option of newsTopicFilter.querySelectorAll('input'))option.checked=false;
  syncNewsTopicLabel();
}

function updateNewsTopicOptions(topics,assignmentTopics=topics){
  newsTopicChoices=assignmentTopics;
  const available=new Set(topics.map(item=>item.topic));
  const priorCount=selectedTopicFilters.size;
  for(const topic of selectedTopicFilters)if(!available.has(topic))selectedTopicFilters.delete(topic);
  const items=$('#news-topic-filter-items');
  const scroll=items.scrollTop;
  const focused=items.contains(document.activeElement)?document.activeElement.value:null;
  items.replaceChildren();
  for(const {topic,count} of topics){
    const label=document.createElement('label');
    const checkbox=document.createElement('input');
    checkbox.type='checkbox';
    checkbox.value=topic;
    checkbox.checked=selectedTopicFilters.has(topic);
    label.append(checkbox,topic+' · '+count.toLocaleString());
    items.append(label);
    if(focused===topic)checkbox.focus({preventScroll:true});
  }
  items.scrollTop=scroll;
  syncNewsTopicLabel();
  return priorCount!==selectedTopicFilters.size;
}

newsTopicFilter.addEventListener('change',event=>{
  const option=event.target;
  if(option.checked)selectedTopicFilters.add(option.value);else selectedTopicFilters.delete(option.value);
  syncNewsTopicLabel();
  loadNews();
});
$('#clear-news-topics').addEventListener('click',()=>{resetNewsTopics();loadNews()});
document.addEventListener('click',event=>{if(!newsTopicFilter.contains(event.target))newsTopicFilter.open=false});
newsTopicFilter.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&newsTopicFilter.open){
    event.stopPropagation();
    newsTopicFilter.open=false;
    $('#news-topic-filter-label').focus();
  }
});
const selectedNewsAwards=new Set();
const selectedNewsSources=new Set();
const newsSourceFilter=$('#news-source-filter');

function appendNewsSources(params){
  for(const award of selectedNewsAwards)params.append('award_types',award);
  for(const source of selectedNewsSources)params.append('sources',source);
}

function syncNewsSourceLabel(){
  const count=selectedNewsSources.size;
  $('#news-source-filter-label').textContent=count>1?count+' selected':count===1?([...selectedNewsSources][0]||'Unknown source'):'All sources';
}

function resetNewsSources(){
  selectedNewsSources.clear();
  for(const option of newsSourceFilter.querySelectorAll('input'))option.checked=false;
  syncNewsSourceLabel();
}

function updateNewsSourceOptions(sources){
  renderNewsChoices($('#news-source-filter-items'),selectedNewsSources,
    new Map(sources.map(({source,count})=>[source??'',count])));
}

function renderNewsChoices(items,selected,options){
  for(const value of selected)if(!options.has(value))options.set(value,0);
  const scroll=items.scrollTop;
  const focused=items.contains(document.activeElement)?document.activeElement.value:null;
  items.replaceChildren();
  for(const [value,count] of options){
    const label=document.createElement('label');
    const checkbox=document.createElement('input');
    checkbox.type='checkbox';
    checkbox.value=value;
    checkbox.checked=selected.has(value);
    label.append(checkbox,(value||'Unknown source')+' · '+count.toLocaleString());
    items.append(label);
    if(focused===value)checkbox.focus({preventScroll:true});
  }
  items.scrollTop=scroll;
}

newsSourceFilter.addEventListener('change',event=>{
  const option=event.target;
  if(option.checked)selectedNewsSources.add(option.value);else selectedNewsSources.delete(option.value);
  syncNewsSourceLabel();
  loadNews();
});
$('#clear-news-sources').addEventListener('click',()=>{resetNewsSources();loadNews()});
document.addEventListener('click',event=>{if(!newsSourceFilter.contains(event.target))newsSourceFilter.open=false});
newsSourceFilter.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&newsSourceFilter.open){
    event.stopPropagation();
    newsSourceFilter.open=false;
    $('#news-source-filter-label').focus();
  }
});

const awardMenu=$('#news-award-filter');
const awardLabel=$('#news-award-filter-label');
function syncAwardLabel(){
  const count=selectedNewsAwards.size;
  awardLabel.textContent=count===0?'All award types':count===1?'1 award type':count+' award types';
  awardLabel.title=[...selectedNewsAwards].join(', ')||'Government Contracts only';
}
function updateAwardOptions(rows){
  $('#news-award-control').hidden=!rows.length&&!selectedNewsAwards.size;
  renderNewsChoices($('#news-award-filter-items'),selectedNewsAwards,
    new Map(rows.map(row=>[row.award_type,row.count])));
}
awardMenu.addEventListener('change',event=>{
  const option=event.target;
  if(option.checked)selectedNewsAwards.add(option.value);else selectedNewsAwards.delete(option.value);
  syncAwardLabel();
  loadNews();
});
$('#clear-news-awards').addEventListener('click',()=>{
  selectedNewsAwards.clear();
  for(const option of awardMenu.querySelectorAll('input'))option.checked=false;
  syncAwardLabel();
  loadNews();
});
document.addEventListener('click',event=>{if(!awardMenu.contains(event.target))awardMenu.open=false});
awardMenu.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&awardMenu.open){
    event.stopPropagation();
    awardMenu.open=false;
    awardLabel.focus();
  }
});

const newsRelevanceMenu=$('#news-relevance-menu');
const newsRelevanceChecks=[...newsRelevanceMenu.querySelectorAll('input[type="checkbox"]')];

function syncNewsRelevance(){
  const selected=newsRelevanceChecks.filter(option=>option.checked).map(option=>option.value);
  $('#news-relevance').value=selected.join(',')||'All relevance';
  const summary=$('#news-relevance-label');
  summary.textContent=selected.length>1?selected.length+' selected':selected[0]||'All relevance';
  summary.setAttribute('aria-label','Relevance filter: '+(selected.join(', ')||'All relevance'));
}

function resetNewsRelevance(){
  for(const option of newsRelevanceChecks)option.checked=false;
  syncNewsRelevance();
}

function updateNewsRelevanceOptions(counts={}){
  for(const option of newsRelevanceChecks){
    const count=Number(counts[option.dataset.relevanceCount])||0;
    option.nextElementSibling.textContent=option.value+' · '+count.toLocaleString()+' '+(count===1?'story':'stories');
  }
}

newsRelevanceMenu.addEventListener('change',()=>{syncNewsRelevance();loadNews()});
$('#clear-news-relevance').addEventListener('click',()=>{resetNewsRelevance();loadNews()});
document.addEventListener('click',event=>{if(!newsRelevanceMenu.contains(event.target))newsRelevanceMenu.open=false});
newsRelevanceMenu.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&newsRelevanceMenu.open){
    event.stopPropagation();
    newsRelevanceMenu.open=false;
    $('#news-relevance-label').focus();
  }
});

let displayedNewsScan=null,displayedNewsScanCompletion=null,newsActivityStatusKnown=false;
function updateNewsActivityIndicator(data){
 const indicator=$('#news-scan-state');
 // The saved-news response omits activity; do not erase a known interruption.
 const hasActivity=Object.prototype.hasOwnProperty.call(data,'activity');
 if(!hasActivity&&!data.running)return;
 if(hasActivity)newsActivityStatusKnown=true;
 const status=data.running?'scanning':data.activity?.status||'idle';
 const labels={scanning:data.activity?.cancel_requested?'Cancelling scan':'Scan running',completed:'Scan completed',failed:'Scan failed',interrupted:'Scan interrupted',cancelled:'Scan cancelled',idle:'No active scan'};
 const state=Object.prototype.hasOwnProperty.call(labels,status)?status:'unknown';
 indicator.dataset.state=state;
 indicator.textContent=labels[state]||'Scan status unknown';
}
function updateNewsScanBanner(data){
 const stamp=data.last_scan_at?new Intl.DateTimeFormat('en-US',{timeZone:'America/Los_Angeles',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}).format(new Date(data.last_scan_at))+' PT':'Not scanned yet';
 const type={scheduled:'Scheduled',scheduler:'Manual (Scheduler)',feed:'Manual (News Feed)',manual:'Manual'}[data.last_scan_origin]||'';
 const result=data.last_scan_result||{};
 const counts=Number.isFinite(result.added)?' · '+result.added+' new / '+result.retrieved+' retrieved':'';
 $('#news-last-scanned').textContent=data.last_scan_at?'LAST SCAN · '+stamp+(type?' · '+type:'')+counts :data.configured?'LAST SCAN · '+stamp:'PERPLEXITY KEY NOT CONFIGURED';
 updateNewsActivityIndicator(data);
 displayedNewsScan=data.last_scan_at||null;
 if(result.last_scan_at)displayedNewsScanCompletion=result.last_scan_at;
}
let newsScanStatusBusy=false;
async function refreshNewsScanStatus(){
 if(newsScanStatusBusy||state.mode!=='news'||document.hidden)return;
 newsScanStatusBusy=true;
 try{
 const response=await fetch('/options/api/news/scan/status',{cache:'no-store'});
 if(!response.ok)return;
 const data=await response.json();
 const completed=data.last_scan_result?.last_scan_at;
 const changed=(data.last_scan_at&&data.last_scan_at!==displayedNewsScan)
   ||(completed&&completed!==displayedNewsScanCompletion);
 if(changed)await loadNews({quiet:true});
 updateNewsScanBanner(data);
 }catch(e){}finally{newsScanStatusBusy=false;}
}
setInterval(refreshNewsScanStatus,15000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshNewsScanStatus();});
let topicMapStories=[];
let topicMapMode='map';
const selectedNewsGroups=new Set();
const selectedNewsIndustries=new Set();
let newsMapGrouping='topic';
let newsTickerOrder='ticker';
const selectedNewsTickerAccounts=new Set();
function newsAccountTickerSet(grouping=newsMapGrouping,accounts=selectedNewsTickerAccounts,rows=null,customAccounts=null){
  if(grouping!=='ticker'||!accounts.size)return null;
  const custom=new Set(customAccounts||state.customAccounts||[]);
  return new Set((rows||state.watchlist).filter(row=>accounts.has(row.account)&&row.symbol&&row.symbol!=='CASH'&&(custom.has(row.account)||(typeof row.quantity!=='boolean'&&Number.isFinite(Number(row.quantity))&&Number(row.quantity)>0))).map(row=>row.symbol));
}
function newsAccountLabel(account){return account==='Schwab PRCA'?'Schwab PCRA':account;}
function syncNewsTickerAccountLabel(){
  const names=[...selectedNewsTickerAccounts].map(newsAccountLabel);
  $('#news-ticker-account-label').textContent=names.length===1?names[0]:names.length?names.length+' accounts':'All tickers';
  $('#news-ticker-account-label').setAttribute('aria-label','Ticker accounts: '+(names.join(', ')||'All tickers'));
}
function updateNewsTickerAccountOptions(){
  const names=new Set(['Fidelity Brokerage','Fidelity IRA','Schwab PRCA','Vanguard 401k','Vanguard IRA-M',
    ...state.customAccounts,...state.watchlist.map(row=>row.account).filter(Boolean),...selectedNewsTickerAccounts]);
  const options=$('#news-ticker-account-items');
  options.replaceChildren();
  for(const name of [...names].sort((a,b)=>a.localeCompare(b))){
    const label=document.createElement('label'),input=document.createElement('input');
    input.type='checkbox';input.value=name;input.checked=selectedNewsTickerAccounts.has(name);
    label.append(input,newsAccountLabel(name));
    options.append(label);
  }
  syncNewsTickerAccountLabel();
}
function applyNewsTickerAccountFilter(){
  syncNewsTickerAccountLabel();
  selectedNewsIndustries.clear();
  selectedNewsGroups.clear();
  topicMapMode='map';
  renderNewsTopicMap(topicMapStories);
}
const newsTopicName=story=>story.topic||'Other topics';
function newsGroupNames(story,grouping=newsMapGrouping,allowed=null){
  if(grouping==='topic')return [newsTopicName(story)];
  const tickers=[...new Set(Array.isArray(story.tickers)?story.tickers.filter(Boolean):[])];
  if(allowed!==null)return tickers.filter(ticker=>allowed.has(ticker));
  return tickers.length?tickers:['No ticker matched'];
}

function setNewsMapGrouping(grouping){
  if(grouping===newsMapGrouping)return;
  newsMapGrouping=grouping;
  selectedNewsIndustries.clear();
  selectedNewsGroups.clear();
  topicMapMode='map';
  $('#group-news-topic').setAttribute('aria-pressed',String(grouping==='topic'));
  $('#group-news-ticker').setAttribute('aria-pressed',String(grouping==='ticker'));
  $('#news-topic-map-panel').setAttribute('aria-label',grouping==='topic'?'Topic heat map':'Ticker heat map');
  $('#news-ticker-map-note').hidden=grouping!=='ticker';
  $('#news-ticker-grid-controls').hidden=grouping!=='ticker';
  renderNewsTopicMap(topicMapStories);
}

function storiesInSelectedNewsGroups(){
  const allowed=newsAccountTickerSet();
  return topicMapStories.filter(story=>newsGroupNames(story,newsMapGrouping,allowed).some(name=>selectedNewsGroups.has(name)));
}
function newsStoriesInAccountScope(items=topicMapStories){
  const allowed=newsAccountTickerSet();
  return allowed===null?items:items.filter(story=>newsGroupNames(story,'ticker',allowed).length);
}

function toggleNewsMapGroup(name){
  if(selectedNewsGroups.has(name))selectedNewsGroups.delete(name);else selectedNewsGroups.add(name);
  if(topicMapMode!=='map'){
    topicMapMode=selectedNewsGroups.size?'selected':'map';
    showNewsTopicList();
  }
  updateTopicMapSelection();
}

let classRenderVersion=0;
function classifyNewsTickers(names,context,limit){
  const cap=Math.floor(limit);
  if(!(cap>0))return [];
  const industries=new Map();
  for(const name of [...new Set(names)].sort()){
    const raw=String(context[name]?.industry||'').trim().replace(/\s+/g,' ');
    const label=/^(?:n\/a|unknown|none|unavailable|-)?$/i.test(raw)?'Industry unavailable':raw;
    const key=label.toLowerCase();
    if(!industries.has(key))industries.set(key,{label,members:[]});
    industries.get(key).members.push(name);
  }
  const groups=[...industries.values()].sort((a,b)=>
    Number(a.label==='Industry unavailable')-Number(b.label==='Industry unavailable')||
    b.members.length-a.members.length||a.label.localeCompare(b.label));
  if(groups.length<=cap)return groups;
  // Keep whole industries together, even when the display limit is small.
  const overflow=groups.splice(cap-1);
  groups.push({
    label:cap===1?'All industries':'Other industries',
    members:overflow.flatMap(group=>group.members).sort(),
    breakdown:overflow.map(group=>group.label+' ('+group.members.length+')').join(', ')
  });
  return groups;
}

function toggleNewsIndustry(label){
  if(selectedNewsIndustries.has(label))selectedNewsIndustries.delete(label);
  else selectedNewsIndustries.add(label);
  selectedNewsGroups.clear();
}

function narrowNewsIndustries(groups){
  if(!selectedNewsGroups.size)return;
  const related=new Set();
  for(const story of storiesInSelectedNewsGroups()){
    for(const ticker of newsGroupNames(story,'ticker'))related.add(ticker);
  }
  for(const group of groups){
    if(!group.members.some(name=>related.has(name)))selectedNewsIndustries.delete(group.label);
  }
}

async function renderNewsClasses(counts,map){
  $('#industry-account-actions').hidden=true;
  const version=++classRenderVersion;
  const panel=$('#news-classes'),grid=$('#news-class-map'),status=$('#news-class-status');
  const limit=Number($('#news-class-count').value);
  panel.hidden=newsMapGrouping!=='ticker'||!limit;
  if(panel.hidden)return;
  const names=[...counts.keys()].filter(name=>name!=='No ticker matched').sort();
  grid.replaceChildren();
  map.replaceChildren();
  status.textContent=names.length?'Grouping tickers…':'No matching tickers to group.';
  if(!names.length)return;
  const context=Object.create(null);
  let failed=false;
  for(let i=0;i<names.length;i+=400){
    try{
      const response=await fetch('/options/api/news/ticker-context',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(names.slice(i,i+400))});
      if(!response.ok)throw Error();
      Object.assign(context,await response.json());
    }catch{failed=true;}
    if(version!==classRenderVersion)return;
  }
  const groups=classifyNewsTickers(names,context,limit);
  const breakdown=groups.find(group=>group.breakdown)?.breakdown;
  status.textContent=groups.length+' industry '+(groups.length===1?'group':'groups')+' · '+names.length+' tickers. Shading shows ticker count. Select a group to see its tickers.'+(failed?' Some industry data was unavailable.':'');
  if(breakdown){
    const details=document.createElement('details'),summary=document.createElement('summary');
    summary.textContent=groups[groups.length-1].label+' breakdown';
    details.append(summary,breakdown);
    status.append(details);
  }
  const labels=new Set(groups.map(group=>group.label));
  for(const label of selectedNewsIndustries)if(!labels.has(label))selectedNewsIndustries.delete(label);
  narrowNewsIndustries(groups);
  for(const {label,members} of groups){
    const button=document.createElement('button');
    button.type='button';
    button.className='news-ticker-map-tile';
    button.style.setProperty('--topic-light',(18+13*Math.sqrt(members.length/groups[0].members.length))+'%');
    button.title=members.join(', ');
    const title=document.createElement('strong'),count=document.createElement('span');
    title.textContent=label;
    count.textContent=members.length+(members.length===1?' ticker':' tickers');
    button.append(title,count);
    button.addEventListener('click',()=>{
      toggleNewsIndustry(label);
      topicMapMode='map';
      drawMembers();
      updateTopicMapSelection();
      showNewsTopicList();
    });
    grid.append(button);
  }
  function drawMembers(){
    for(const [i,button] of [...grid.children].entries()){
      button.setAttribute('aria-pressed',String(selectedNewsIndustries.has(groups[i].label)));
    }
    const visible=new Set(groups.filter(g=>selectedNewsIndustries.has(g.label)).flatMap(g=>g.members));
    $('#industry-account-actions').hidden=!visible.size;
    $('#industry-account').onclick=()=>openIndustryAccount([...visible].sort());
    renderTickerMap(new Map([...counts].filter(([name])=>visible.has(name)||name==='No ticker matched')),map);
  }
  drawMembers();
  map.onclick=event=>{
    const before=selectedNewsIndustries.size;
    narrowNewsIndustries(groups);
    if(before===selectedNewsIndustries.size)return;
    const focused=event.target.closest('button')?.querySelector('strong')?.textContent;
    drawMembers();
    [...map.children].find(tile=>tile.querySelector('strong')?.textContent===focused)?.focus({preventScroll:true});
  };
}

function renderTickerMap(counts,map){
  const watchlist=new Set(state.watchlist.map(row=>row.symbol));
  const holdings=new Set(state.watchlist.filter(row=>
    row.symbol!=='CASH' && typeof row.quantity!=='boolean' && Number.isFinite(Number(row.quantity)) && Number(row.quantity)>0 &&
    (!selectedNewsTickerAccounts.size || selectedNewsTickerAccounts.has(row.account))
  ).map(row=>row.symbol));
  // A large unmatched group must not crowd out individual companies.
  const unmatched=counts.get('No ticker matched')||0;
  const unmatchedButton=$('#news-unmatched-tickers');
  unmatchedButton.hidden=!unmatched;
  unmatchedButton.textContent='No ticker matched · '+unmatched.toLocaleString();
  unmatchedButton.setAttribute('aria-pressed',String(selectedNewsGroups.has('No ticker matched')));
  const entries=[...counts].filter(([name])=>name!=='No ticker matched')
    .sort(([a,countA],[b,countB])=>(newsTickerOrder==='count'?countB-countA:0)||a.localeCompare(b));
  const largest=Math.max(1,...entries.map(([,count])=>count));
  map.replaceChildren(...entries.map(([name,count])=>{
    const tile=document.createElement('button');
    tile.type='button';
    tile.className='news-ticker-map-tile';
    tile.title=name+', '+count+' '+(count===1?'story':'stories');
    if(holdings.has(name)){
      tile.setAttribute('data-holding','true');
      tile.title+=', holding';
    }else if(!watchlist.has(name)){
      tile.setAttribute('data-outside-watchlist','true');
      tile.title+=', outside universal watchlist';
    }
    tile.setAttribute('aria-label',tile.title);
    tile.style.setProperty('--topic-light',(18+13*Math.sqrt(count/largest))+'%');
    const sync=()=>tile.setAttribute('aria-pressed',String(selectedNewsGroups.has(name)));
    sync();
    tile.addEventListener('click',()=>{toggleNewsMapGroup(name);sync()});
    const ticker=document.createElement('strong'),number=document.createElement('span');
    ticker.textContent=name;
    number.textContent=count.toLocaleString();
    tile.append(ticker,number);
    return tile;
  }));
}

function renderTopicTile({name,count,weight,light}){
  const tile=document.createElement('div');
  tile.className='news-topic-map-tile';
  tile.style.flexGrow=weight;
  tile.title=name+', '+count+' stories';
  tile.style.setProperty('--topic-light',light+'%');
  const controls=document.createElement('div');
  controls.className='news-topic-tile-controls';
  const select=document.createElement('button');
  select.type='button';
  select.title='Select '+name+' for the story list';
  select.setAttribute('aria-label',select.title);
  const syncSelection=()=>{
    const selected=selectedNewsGroups.has(name);
    select.textContent=selected?'●':'○';
    select.setAttribute('aria-pressed',String(selected));
    tile.classList.toggle('is-selected',selected);
  };
  syncSelection();
  select.addEventListener('click',()=>{
    toggleNewsMapGroup(name);
    syncSelection();
  });
  controls.append(select);
  tile.append(controls);
  for(const value of [name,count.toLocaleString()]){
    const label=document.createElement('span');
    label.textContent=value;
    tile.append(label);
  }
  return tile;
}

// Balance row lengths so a lone small topic never takes an entire final row.
function layoutTopicRows(map,tiles){
  const columns=Math.max(1,Math.floor((map.clientWidth+5)/185));
  const rows=Math.ceil(tiles.length/columns);
  const fragment=document.createDocumentFragment();
  let start=0;
  for(let i=0;i<rows;i++){
    const end=Math.ceil(tiles.length*(i+1)/rows);
    const row=document.createElement('div');
    row.className='news-topic-row';
    row.style.flexGrow=tiles[start].style.flexGrow;
    row.style.minHeight=(110+18*(Number(row.style.flexGrow)-1))+"px";
    row.append(...tiles.slice(start,end));
    fragment.append(row);
    start=end;
  }
  map.replaceChildren(fragment);
}

let topicMapWidth=0;
const topicMapObserver=new ResizeObserver(([entry])=>{
  const map=entry.target;
  if(map.classList.contains('ticker-grid')||!map.clientWidth||map.clientWidth===topicMapWidth)return;
  topicMapWidth=map.clientWidth;
  layoutTopicRows(map,[...map.querySelectorAll('.news-topic-map-tile')]);
});
topicMapObserver.observe($('#news-topic-map'));

let reclassifyingOther=false;
function selectedOtherStories(){
  if(newsMapGrouping!=='topic'||!selectedNewsGroups.size || [...selectedNewsGroups].some(name=>!/^other(?: topics)?$/i.test(name.trim())))return [];
  return storiesInSelectedNewsGroups();
}

$('#reclassify-other').addEventListener('click',async event=>{
  const button=event.currentTarget;
  const stories=selectedOtherStories();
  if(!stories.length||reclassifyingOther||newsCleanupRunning)return;
  if(!confirm(`Classify ${stories.length} selected stories? Local matching runs first; only unresolved stories need a bounded AI batch. Stories without a match stay in Other.`))return;
  reclassifyingOther=true;
  button.disabled=true;
  let updated=0,unchanged=0,skipped=0;
  try{
    let deferred=0;
    for(let index=0;index<stories.length;index+=20){
      const batch=stories.slice(index,index+20);
      button.textContent=`Classifying ${Math.min(index+batch.length,stories.length)} of ${stories.length}…`;
      const response=await fetch('/options/api/news/topic/reclassify-other-batch',{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls:batch.map(story=>story.url)})
      });
      if(!response.ok)throw Error(await readApiError(response,'Topic analysis failed.'));
      const result=await response.json();
      updated+=result.updated;unchanged+=result.unchanged;skipped+=result.skipped;deferred+=result.deferred;
      if(result.deferred)break; // Respect budget deferrals; do not queue paid retries.
    }
    toast(`${updated} reclassified · ${unchanged} stayed in Other · ${skipped} skipped${deferred?' · remaining analysis deferred by budget or provider':''}`);
  }catch(error){
    toast(`${updated} reclassified before stopping. ${error.message}`);
  }finally{
    await loadNews();
    reclassifyingOther=false;
    button.textContent='Reclassify Other';
    updateTopicMapSelection();
  }
});

function updateTopicMapSelection(){
  $('#reclassify-other').disabled=reclassifyingOther||newsCleanupRunning||!selectedOtherStories().length;
  const count=selectedNewsGroups.size;
  $('#list-selected-news').disabled=!count;
  $('#list-selected-news').setAttribute('aria-pressed',String(topicMapMode==='selected'));
  $('#list-all-news').hidden=Boolean(count);
  $('#clear-selected-news').hidden=!count&&!selectedNewsIndustries.size;
  $('#clear-selected-news').textContent=count?'Clear '+newsMapGrouping+' selection':'Clear industry selection';
  $('#delete-selected-news').disabled=!count||newsCleanupRunning;
  updateNewsFactCheckControls();
  $('#news-topic-selection').textContent=count?`${count} ${newsMapGrouping}${count===1?'':'s'} selected`:'';
}

function showNewsTopicList(){
  const list=$('#news-items');
  const scope=$('#news-list-scope');
  const scopedStories=newsStoriesInAccountScope();
  list.hidden=topicMapMode==='map'&&scopedStories.length>0;
  scope.hidden=list.hidden||topicMapMode==='map';
  if(list.hidden){
    const count=scopedStories.length;
    $('#news-count').textContent=count.toLocaleString()+' '+(count===1?'story':'stories')+' · '+(selectedNewsRangeLabel());
    $('#count-news').textContent=String(count);
    return;
  }
  const stories=selectedNewsGroups.size?storiesInSelectedNewsGroups():scopedStories;
  const topics=[...selectedNewsGroups].join(', ');
  scope.textContent=`${stories.length.toLocaleString()} ${stories.length===1?'story':'stories'} · ${topics||'All matching '+newsMapGrouping+'s'}`;
  const timestamp=story=>{
    for(const value of [story.published_at,story.first_seen_at]){
      const parsed=Date.parse(String(value??'').trim().replace(/^(\d{4}-\d{2}-\d{2}) /,'$1T'));
      if(Number.isFinite(parsed))return parsed;
    }
    return -Infinity;
  };
  renderNews(stories.map(story=>({story,time:timestamp(story)}))
    .sort((a,b)=>b.time-a.time).map(entry=>entry.story));
}

function renderNewsTopicMap(items){
  topicMapStories=items;
  const counts=new Map();
  const allowed=newsAccountTickerSet();
  for(const item of items)for(const name of newsGroupNames(item,newsMapGrouping,allowed)){counts.set(name,(counts.get(name)||0)+1)}
  for(const name of selectedNewsGroups)if(!counts.has(name))selectedNewsGroups.delete(name);
  if(topicMapMode==='selected'&&!selectedNewsGroups.size)topicMapMode='map';
  const panel=$('#news-topic-map-panel'),map=$('#news-topic-map');
  panel.hidden=!counts.size&&newsMapGrouping!=='ticker';
  map.classList.toggle('ticker-grid',newsMapGrouping==='ticker');
  $('#news-assign-peaks').hidden=$('#news-discover').hidden=newsMapGrouping!=='ticker'||!counts.has('No ticker matched');
  $('#news-unmatched-tickers').hidden=true;
  $('#news-class-control').hidden=newsMapGrouping!=='ticker';
  map.onclick=null;
  renderNewsClasses(counts,map);
  if(newsMapGrouping==='ticker'){
    if(!Number($('#news-class-count').value))renderTickerMap(counts,map);
  }else{
    const largest=Math.max(1,...counts.values());
    const tiles=[...counts].sort(([a,n],[b,m])=>m-n||a.localeCompare(b))
      .map(([name,count])=>renderTopicTile({
        name,count,weight:1+Math.min(2,Math.log2(count)/3),
        light:18+13*Math.sqrt(count/largest)
      }));
    topicMapWidth=map.clientWidth;
    layoutTopicRows(map,tiles);
  }
  updateTopicMapSelection();
  showNewsTopicList();
}

const newsTickerAccountMenu=$('#news-ticker-accounts');
newsTickerAccountMenu.addEventListener('toggle',()=>{if(newsTickerAccountMenu.open)updateNewsTickerAccountOptions()});
$('#news-ticker-account-items').addEventListener('change',event=>{
  const input=event.target;
  if(input.type!=='checkbox')return;
  if(input.checked)selectedNewsTickerAccounts.add(input.value);else selectedNewsTickerAccounts.delete(input.value);
  applyNewsTickerAccountFilter();
});
$('#clear-news-ticker-accounts').addEventListener('click',()=>{
  selectedNewsTickerAccounts.clear();
  updateNewsTickerAccountOptions();
  applyNewsTickerAccountFilter();
});
document.addEventListener('click',event=>{if(!newsTickerAccountMenu.contains(event.target))newsTickerAccountMenu.open=false});
newsTickerAccountMenu.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&newsTickerAccountMenu.open){
    event.stopPropagation();newsTickerAccountMenu.open=false;$('#news-ticker-account-label').focus();
  }
});
document.addEventListener('rhtc:watchlist-changed',()=>{
  if(newsMapGrouping==='ticker')renderNewsTopicMap(topicMapStories);
});
$('#news-class-count').addEventListener('change',()=>{
  selectedNewsIndustries.clear();
  selectedNewsGroups.clear();
  topicMapMode='map';
  renderNewsTopicMap(topicMapStories);
});
$('#news-ticker-order').addEventListener('change',event=>{
  newsTickerOrder=event.target.value==='count'?'count':'ticker';
  renderNewsTopicMap(topicMapStories);
});
$('#news-unmatched-tickers').addEventListener('click',()=>{
  toggleNewsMapGroup('No ticker matched');
  $('#news-unmatched-tickers').setAttribute('aria-pressed',String(selectedNewsGroups.has('No ticker matched')));
});
$('#group-news-topic').addEventListener('click',()=>setNewsMapGrouping('topic'));
$('#group-news-ticker').addEventListener('click',()=>setNewsMapGrouping('ticker'));

$('#list-selected-news').addEventListener('click',()=>{
  if(!selectedNewsGroups.size)return;
  topicMapMode='selected';
  updateTopicMapSelection();
  showNewsTopicList();
  $('#news-list-scope').scrollIntoView({block:'start'});
});
$('#list-all-news').addEventListener('click',()=>{
  if(selectedNewsGroups.size)return;
  topicMapMode='all';
  updateTopicMapSelection();
  showNewsTopicList();
  $('#news-list-scope').scrollIntoView({block:'start'});
});

$('#clear-selected-news').addEventListener('click',()=>{
  selectedNewsIndustries.clear();
  selectedNewsGroups.clear();
  topicMapMode='map';
  renderNewsTopicMap(topicMapStories);
});

$('#fact-check-news').addEventListener('click',()=>{
  void checkNewsStories(uncheckedSelectedNewsStories());
});
$('#stop-fact-check-news').addEventListener('click',()=>{
  stopNewsFactCheck=true;
  updateNewsFactCheckControls();
});

let newsLoadSequence=0;
let newsLoadedAt=0;
let newsRequest=null;
const NEWS_REUSE_MS=60_000;

function selectedNewsRangeLabel(){
  const option=$('#news-story-range').selectedOptions[0];
  return option?.dataset.rangeLabel||option?.textContent||'24 hours';
}

function updateNewsStoryRangeCounts(counts){
  for(const option of $('#news-story-range').options){
    option.dataset.rangeLabel ||= option.textContent;
    const count=counts?.[option.value];
    option.textContent=Number.isInteger(count)
      ? `${option.dataset.rangeLabel} · ${count.toLocaleString()}`
      : option.dataset.rangeLabel;
  }
}

async function loadNews({quiet=false,reuse=false}={}){
  if(reuse&&(newsRequest||Date.now()-newsLoadedAt<NEWS_REUSE_MS))return;
  const sequence=++newsLoadSequence;
  newsRequest?.abort();
  const controller=new AbortController();
  newsRequest=controller;
  try{
    const params=new URLSearchParams({peak:$('#news-peak').value,relevance:$('#news-relevance').value,
      story_range:$('#news-story-range').value,q:$('#news-search').value.trim()});
    appendNewsSources(params);
    appendNewsTopics(params);
    const response=await fetch(`/options/api/news?${params}`,{signal:controller.signal,cache:'no-store'});
    if(!response.ok)throw Error('News feed is unavailable.');
    const data=await response.json();
    if(sequence!==newsLoadSequence)return;
    updateNewsSourceOptions(data.source_counts||[]);
    updateAwardOptions(data.award_type_counts||[]);
    if(updateNewsTopicOptions(data.available_topics||data.topics||[],data.topics||[]))return loadNews({quiet});
    updateNewsRelevanceOptions(data.relevance_counts||{});
    updateNewsStoryRangeCounts(data.story_range_counts);
    renderNewsTopicMap(data.items||[]);
    updateNewsScanBanner(data);
    newsLoadedAt=Date.now();
    if(!newsActivityStatusKnown)refreshNewsScanStatus();
    $('#refresh-news').title='Last loaded '+new Date(newsLoadedAt).toLocaleTimeString();
    if(!data.configured)$('#news-count').textContent='Add PERPLEXITY_API_KEY in Railway Variables to enable scanning.';
  }catch(error){
    if(sequence!==newsLoadSequence)return;
    newsLoadedAt=0;
    if(!quiet){
      $('#news-items').innerHTML=`<p class="news-empty">${safe(error.message)}</p>`;
      toast('Could not load the RHTC news feed.');
    }
  }finally{
    if(sequence===newsLoadSequence)newsRequest=null;
  }
}
let newsReprocessRunning=false;
async function reprocessSavedNews(kind){
  if(newsReprocessRunning)return;
  const selected=selectedNewsGroups.size>0;
  const urls=selected?[...new Set(storiesInSelectedNewsGroups().map(story=>story.url).filter(Boolean))]:null;
  if(selected&&!urls.length){toast('No saved stories match the selected groups.');return;}
  if(urls&&urls.length>9999){toast('Select fewer than 10,000 stories at a time.');return;}
  const topics=kind==='topics';
  const action=topics?'Re-build topics':'Re-rank relevance';
  const scope=selected?urls.length+' selected '+(urls.length===1?'story':'stories'):'all saved stories across all dates and filters';
  if(!confirm(action+' for '+scope+'? Existing automatic assignments will be recalculated; manual overrides are preserved. No paid AI is used.'))return;
  const button=$(topics?'#build-topic-filters':'#rank-news-relevance');
  const controls=[$('#build-topic-filters'),$('#rank-news-relevance')];
  newsReprocessRunning=true;
  controls.forEach(control=>control.disabled=true);
  button.textContent=topics?'Re-building topics…':'Re-ranking relevance…';
  try{
    const response=await fetch('/options/api/news/'+kind+'/scan',{
      method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls})
    });
    if(!response.ok)throw Error(await readApiError(response,'Could not '+action.toLowerCase()+'.'));
    const data=await response.json();
    const preserved=Number(data.manual_preserved||0);
    const missing=Number(data.missing||0);
    if(topics)resetNewsTopics();else resetNewsRelevance();
    await loadNews({quiet:true});
    const counts=data.counts||{};
    const result=topics?`${data.rebuilt||0} topics re-built · ${data.changed||0} changed`:
      `${data.ranked||0} stories re-ranked · ${counts.high||0} high · ${counts.medium||0} medium · ${counts.low||0} low`;
    toast(result+` · ${preserved} manual preserved`+(missing?` · ${missing} no longer saved`:''));
  }catch(error){toast(error.message||'Could not '+action.toLowerCase()+'.');}
  finally{
    newsReprocessRunning=false;
    controls.forEach(control=>control.disabled=false);
    button.textContent=action;
  }
}
async function rankNewsRelevance(){return reprocessSavedNews('relevance');}
async function buildNewsTopicFilters(){return reprocessSavedNews('topics');}
let newsActivityTimer=null,newsActivityBusy=false,newsActivityRun=null;
function showNewsScanActivity(reset=false){
 const dialog=$('#news-scan-activity');
 if(reset){newsActivityRun=null;$('#news-scan-log').replaceChildren();$('#news-scan-results').textContent='';$('#news-scan-progress').textContent='Starting scan…';}
 if(!$('#news-scan-cancel')){
  const controls=document.createElement('div');controls.style.cssText='display:flex;gap:8px;flex-wrap:wrap;margin:10px 0';
  for(const [id,label] of [['news-scan-cancel','Cancel Scan'],['news-scan-resume','Resume Scan']]){
   const b=document.createElement('button');b.id=id;b.type='button';b.textContent=label;b.className='btn';b.hidden=true;controls.append(b);
  }
  $('#news-scan-progress').after(controls);
  $('#news-scan-cancel').onclick=async()=>{try{const r=await fetch('/options/api/news/scan/cancel',{method:'POST'});if(!r.ok)throw Error((await r.json()).detail||'Cancel failed');await pollNewsScanActivity();}catch(e){toast(e.message);}};
  $('#news-scan-resume').onclick=async()=>{const b=$('#news-scan-resume');b.disabled=true;try{const r=await fetch('/options/api/news/scan/resume?run_id='+encodeURIComponent(newsActivityRun)+'&background=true',{method:'POST'});const data=await r.json();if(!r.ok)throw Error(data.detail||'Resume failed');await waitForNewsScan(data.run_id);await loadNews({quiet:true});}catch(e){toast(e.message);}finally{b.disabled=false;await pollNewsScanActivity();}};
 }
 if(!dialog.open)dialog.showModal();
 if(newsActivityTimer===null)newsActivityTimer=setInterval(pollNewsScanActivity,1800);
}
function renderNewsScanActivity(activity){
 if(!activity||!activity.run_id){
  newsActivityRun=null;
  $('#news-scan-progress').textContent='No active scan';
  $('#news-scan-log').replaceChildren();
  $('#news-scan-results').textContent='Use SCAN to start a scan.';
  for(const id of ['news-scan-cancel','news-scan-resume']){const button=$('#'+id);if(button)button.hidden=true;}
  return;
 }
 updateNewsActivityIndicator({activity,running:activity.status==='scanning'});
 const log=$('#news-scan-log'),progress=$('#news-scan-progress'),results=$('#news-scan-results');
 const follow=log.scrollHeight-log.scrollTop-log.clientHeight<45||newsActivityRun!==activity.run_id;
 newsActivityRun=activity.run_id;
 const lines=(activity.events||[]).map(event=>{const row=document.createElement('div');row.className='scan-event '+event.level;const stamp=event.time?new Date(event.time).toLocaleTimeString():'';row.textContent=stamp+'  '+event.message;return row;});
 log.replaceChildren(...lines);if(follow)log.scrollTop=log.scrollHeight;
 const parts=[activity.status==='scanning'?(activity.cancel_requested?'Cancelling':'Scanning'):activity.status==='completed'?'Completed':activity.status==='failed'?'Failed':activity.status==='cancelled'?'Cancelled':'Interrupted'];
 const cancel=$('#news-scan-cancel'),resume=$('#news-scan-resume');
 if(cancel){cancel.hidden=activity.status!=='scanning';cancel.disabled=!!activity.cancel_requested;}
 if(resume)resume.hidden=!activity.resumable;
 if(activity.started){const elapsed=Math.max(0,Math.floor((Date.parse(activity.finished||new Date().toISOString())-Date.parse(activity.started))/1000));if(Number.isFinite(elapsed))parts.push(Math.floor(elapsed/60)+'m '+elapsed%60+'s');}
 if(activity.status==='scanning'&&activity.heartbeat){const age=Math.max(0,Math.round((Date.now()-Date.parse(activity.heartbeat))/1000));parts.push('Heartbeat '+age+'s ago');}
 if(Number.isFinite(activity.corporate_total))parts.push('Corporate sources '+(activity.corporate_done||0)+'/'+activity.corporate_total);
 if(activity.corporate_outcomes){const c=activity.corporate_outcomes;parts.push((c.successful||0)+' successful / '+(c.no_recent||0)+' no recent / '+(c.extraction_failed||0)+' extraction failures / '+(c.failed||0)+' failed'+(c.deferred?' / '+c.deferred+' deferred by cooldown':''));}
 if(Number.isFinite(activity.search_total))parts.push('Search batches '+(activity.search_done||0)+'/'+activity.search_total);
 if(activity.status==='scanning'&&activity.phase==='deduplicate')parts.push('Removing duplicates');
 if(Number.isFinite(activity.fact_check_total))parts.push('Fact checks '+(activity.fact_check_done||0)+'/'+activity.fact_check_total);
 progress.textContent=parts.join(' · ');
 const r=activity.result||{};
 if(activity.status==='completed')results.textContent=[(r.added||0)+' new',(r.retrieved||0)+' retrieved',(r.corporate_retrieved||0)+' corporate',(r.duplicates||0)+' already stored',(r.repeated_candidates||0)+' repeated candidates',r.postprocessing_deferred?'Duplicate cleanup and fact checks deferred':(r.duplicates_removed||0)+' duplicates removed',(r.fact_checks_saved||0)+' fact checks saved',...(r.fact_checks_pending?[`${r.fact_checks_pending} fact checks pending`]:[]),(r.high_relevance||0)+' high relevance',(r.total||0)+' stored',(r.paid_requests||0)+' paid requests',r.estimated_api_cost==null?'Cost unavailable':'Estimated cost $'+Number(r.estimated_api_cost).toFixed(4)].join(' · ');
 else if(['failed','interrupted','cancelled'].includes(activity.status))results.textContent=r.error||(activity.resumable?'Scan interrupted. Resume from saved corporate checkpoints.':'Scan interrupted. Start a new scan.');
}
async function pollNewsScanActivity(){
 if(newsActivityBusy)return;
 newsActivityBusy=true;
 try{const response=await fetch('/options/api/news/scan/status',{cache:'no-store'});if(!response.ok)throw Error('Status unavailable');const data=await response.json();renderNewsScanActivity(data.activity);updateNewsScanBanner(data);}
 catch(e){$('#news-scan-progress').textContent='Connection interrupted — reconnecting to scan status…';}
 finally{newsActivityBusy=false;}
}
function hideNewsScanActivity(){const dialog=$('#news-scan-activity');if(dialog.open)dialog.close();if(newsActivityTimer!==null){clearInterval(newsActivityTimer);newsActivityTimer=null;}}
$('#news-scan-activity-close').addEventListener('click',hideNewsScanActivity);
$('#news-scan-activity').addEventListener('close',()=>{if(newsActivityTimer!==null){clearInterval(newsActivityTimer);newsActivityTimer=null;}});
$('#news-scan-activity-reopen').addEventListener('click',()=>{showNewsScanActivity();pollNewsScanActivity();});
async function waitForNewsScan(runId){
 for(;;){
  const response=await fetch('/options/api/news/scan/status',{cache:'no-store'}).catch(()=>null);
  if(response?.status===401||response?.status===403)throw Error('Sign in to see the scan results.');
  if(response?.ok){
   const {activity}=await response.json();
   if(activity?.run_id!==runId)throw Error('Scan activity has switched to a different run.');
   renderNewsScanActivity(activity);
   if(activity.status==='completed')return activity.result;
   if(activity.status!=='scanning')throw Error(activity.result?.error||'News scan stopped.');
  }
  await new Promise(resolve=>setTimeout(resolve,2000));
 }
}

async function scanNews(query='',origin='feed',failedOnly=false){
 const button=$('#scan-news'),submit=$('#news-search-submit');
 button.disabled=true;if(submit)submit.disabled=true;button.setAttribute('aria-busy','true');
 showNewsScanActivity(true);
 try{
  const params=new URLSearchParams({background:'true'});
  if(query)params.set('q',query);
  if(origin==='scheduler')params.set('origin','scheduler');
  if(failedOnly)params.set('failed_only','true');
  const response=await fetch('/options/api/news/scan?'+params,{method:'POST'});
  const data=await response.json();
  if(response.status===409){await pollNewsScanActivity();return;}
  if(!response.ok)throw Error(data.detail||'News scan failed.');
  const result=await waitForNewsScan(data.run_id);
  await loadNews({quiet:true});
  toast(`${result.added||0} new · ${result.duplicates_removed||0} duplicates removed · ${result.fact_checks_saved||0} fact checks saved.`);
 }catch(error){
  await pollNewsScanActivity();
  $('#news-scan-results').textContent=error.message;
  toast(error.message);
 }finally{
  button.disabled=false;if(submit)submit.disabled=false;button.removeAttribute('aria-busy');
 }
}
window.rhtcScanNews=scanNews;
const storyFiles=[];
function renderStoryFiles(){
  const list=$('#story-files');
  list.replaceChildren();
  storyFiles.forEach(({file,preview},index)=>{
    const row=document.createElement('div');
    row.style.cssText='display:flex;align-items:center;gap:10px;margin:8px 0;overflow-wrap:anywhere';
    if(preview){
      const image=document.createElement('img');
      image.src=preview;image.alt='';image.width=68;image.height=54;image.style.objectFit='contain';
      row.append(image);
    }
    const name=document.createElement('span');
    name.textContent=file.name+' · '+Math.ceil(file.size/1024)+' KB';
    const remove=document.createElement('button');
    remove.type='button';remove.textContent='Remove';remove.className='news-search-submit';
    remove.setAttribute('aria-label','Remove '+file.name);
    remove.onclick=()=>{
      if(preview)URL.revokeObjectURL(preview);
      storyFiles.splice(index,1);
      renderStoryFiles();
    };
    row.append(name,remove);list.append(row);
  });
}
function clearStoryFiles(){
  for(const {preview} of storyFiles)if(preview)URL.revokeObjectURL(preview);
  storyFiles.length=0;
  renderStoryFiles();
}
function attachStoryFiles(files){
  const message=$('#story-upload-message');
  const total=storyFiles.reduce((n,item)=>n+item.file.size,0)+files.reduce((n,file)=>n+file.size,0);
  if(storyFiles.length+files.length>6||total>10*1024*1024||files.some(file=>!file.size)){
    message.textContent='Choose up to 6 nonempty files, 10 MB total.';return;
  }
  message.textContent='';
  for(const file of files){
    const preview=['image/png','image/jpeg','image/gif','image/webp'].includes(file.type)?URL.createObjectURL(file):null;
    storyFiles.push({file,preview});
  }
  renderStoryFiles();
}
for(const id of ['#story-images','#story-documents']){
  $('#choose-'+id.slice(1)).onclick=()=>$(id).click();
  $(id).addEventListener('change',event=>{
    attachStoryFiles(Array.from(event.target.files));event.target.value='';
  });
}
$('#paste-news-form').addEventListener('paste',event=>{
  const clipboard=event.clipboardData;
  if(!clipboard)return;
  let files=Array.from(clipboard.files||[]);
  if(!files.length)files=Array.from(clipboard.items||[]).filter(item=>item.kind==='file').map(item=>item.getAsFile()).filter(Boolean);
  if(!files.length)return;
  if(!clipboard.getData('text/plain'))event.preventDefault();
  attachStoryFiles(files);
});
function storyAttachmentLinks(files){
  return (files||[]).map(file=>{
    const url='/options/api/news/attachments/'+Number(file.id);
    const preview=file.image?'<a href="'+url+'" target="_blank" rel="noopener"><img loading="lazy" style="max-height:140px;max-width:100%;display:block" src="'+url+'" alt="'+safe(file.name)+'"></a>':'';
    return '<div style="margin:8px 0;overflow-wrap:anywhere">'+preview+'<a href="'+url+'?download=true" download>Download '+safe(file.name)+'</a></div>';
  }).join('');
}
function openPasteNewsModal(){
  const form=$('#paste-news-form');
  form.reset();
  const topics=new Set(newsTopicChoices.map(({topic})=>topic));
  $('#pasted-news-topic').replaceChildren(new Option('Automatic',''),
    ...[...topics].sort((a,b)=>a.localeCompare(b)).map(topic=>new Option(topic,topic)));
  $('#paste-news-status').textContent='';
  const backdrop=$('#paste-news-modal');
  openFullscreenModal(backdrop,backdrop.querySelector('.paste-news-modal'));
  setTimeout(()=>$('#pasted-news-content').focus(),0);
}
function closePasteNewsModal(){
  clearStoryFiles();
  $('#story-upload-message').textContent='';
  const backdrop=$('#paste-news-modal');
  resetFullscreenModal(backdrop,backdrop.querySelector('.paste-news-modal'));
}
window.closePasteNewsModal=closePasteNewsModal;
async function submitPastedNews(event){
  event.preventDefault();
  const content=$('#pasted-news-content').value.trim();
  if(!storyFiles.length&&content.length<20){$('#paste-news-status').textContent='Paste at least 20 characters of story content.';return}
  const button=$('#submit-pasted-news');
  const status=$('#paste-news-status');
  button.disabled=true;
  button.textContent='Adding…';
  status.textContent=storyFiles.length?'Extracting story text and categorizing…':'Reading and categorizing the story…';
  try{
    const fields={
      content,
      peak:$('#pasted-news-peak').value,
      topic:$('#pasted-news-topic').value,
      relevance:$('#pasted-news-rank').value,
      title:$('#pasted-news-title').value.trim(),
      source:$('#pasted-news-source').value.trim(),
      published_at:$('#pasted-news-date').value,
      url:$('#pasted-news-url').value.trim()
    };
    const options={method:'POST',credentials:'same-origin'};
    const uploading=storyFiles.length>0;
    if(uploading){
      options.body=new FormData();
      for(const [key,value] of Object.entries(fields))options.body.append(key,value);
      for(const {file} of storyFiles)options.body.append('files',file);
    }else{
      options.headers={'Content-Type':'application/json'};
      options.body=JSON.stringify(fields);
    }
    const response=await fetch('/options/api/news/'+(uploading?'add-attachments':'add-content'),options);
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not add the pasted story.');
    $('#news-peak').value='All';
    resetNewsSources();
    $('#news-search').value='';
    closePasteNewsModal();
    await loadNews({quiet:true});
    if(data.extraction_warnings?.length){
      window.alert('Story saved with attachments. Check the text before analysis.\n\n'+data.extraction_warnings.join('\n'));
    }else toast(data.added?'Story added to the feed.':'Existing story refreshed.');
  }catch(error){status.textContent=error.message||'Could not add the pasted story.'}
  finally{button.disabled=false;button.textContent='Add story to feed'}
}
async function addNewsUrl(){
  const value=window.prompt('Paste the full news story URL:','');
  if(value===null)return;
  const url=value.trim();
  if(!/^https?:\/\//i.test(url)){toast('Paste a complete http:// or https:// news URL.');return}
  const button=$('#add-news-url');
  const label=button.textContent;
  button.disabled=true;
  button.textContent='Adding…';
  try{
    const response=await fetch('/options/api/news/add-url',{
      method:'POST',
      credentials:'same-origin',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({url})
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not add the news story.');
    $('#news-peak').value='All';
    resetNewsSources();
    $('#news-search').value='';
    await loadNews({quiet:true});
    toast(data.added?'News story added to the feed.':'Story already existed and was refreshed.');
  }catch(error){toast(error.message||'Could not add the news story.')}
  finally{button.disabled=false;button.textContent=label}
}
let newsCleanupRunning=false;

async function cleanupNewsStories(selection,label,urls){
  if(newsCleanupRunning)return;
  newsCleanupRunning=true;
  $("#reclassify-other").disabled=true;
  const buttons=[$('#remove-irrelevant-stories'),$('#delete-selected-news')];
  for(const button of buttons)button.disabled=true;
  const request=async payload=>{
    const response=await fetch('/options/api/news/cleanup',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Could not clean up the News Feed.');
    return data;
  };
  try{
    const {eligible,published,preview_token}=await request({selection,urls});
    if(!eligible){toast(`No unpublished ${label} stories to remove.`);return;}
    const protectedMessage=published?` ${published} matching published ${published===1?'story is':'stories are'} protected.`:'';
    const scope=urls?' in the current filters':' across all dates and topics';
    const rediscovery=urls?' Deleted story URLs will be blocked from future imports.':'';
    const criteria=selection==='irrelevant'?' Criteria: Low credibility OR Low / Medium relevance.':'';
    if(!window.confirm(`Permanently remove ${eligible} ${label} ${eligible===1?'story':'stories'} from the saved News Feed${scope}?${criteria}${protectedMessage}${rediscovery}`))return;
    const result=await request({selection,urls,preview_token});
    await loadNews({quiet:true});
    const message=`Removed ${result.deleted} ${label} ${result.deleted===1?'story':'stories'}.`;
    toast(message);
    return message;
  }catch(error){
    toast(error.message||'Could not clean up the News Feed.');
  }finally{
    newsCleanupRunning=false;
    for(const button of buttons)button.disabled=false;
    updateTopicMapSelection();
  }
}

$('#delete-selected-news').addEventListener('click',()=>{
  const urls=storiesInSelectedNewsGroups().map(story=>story.url);
  if(urls.length)void cleanupNewsStories('selected','selected',urls);
});
$('#remove-irrelevant-stories').addEventListener('click',()=>cleanupNewsStories('irrelevant','irrelevant'));

async function deduplicateNews(){
  const button=$('#dedupe-news');
  if(!window.confirm('Compare story titles and content across all saved news. Remove reports about the same event even when outlets rewrite the headline or publish several days apart; common sector terms alone are not enough. The most complete copy is kept, along with its publication records.'))return;
  button.disabled=true;
  let label=button.textContent;
  button.textContent='Checking duplicates…';
  try{
    const response=await fetch('/options/api/news/deduplicate?progress=true',{method:'POST',credentials:'same-origin'});
    if(!response.ok)throw Error(await readApiError(response,'Could not remove duplicate stories.'));
    const reader=response.body.getReader();
    const decoder=new TextDecoder();
    let buffer='',data;
    while(true){
      const {value,done}=await reader.read();
      if(done)break;
      buffer+=decoder.decode(value,{stream:true});
      const lines=buffer.split('\n');
      buffer=lines.pop();
      for(const line of lines){
        if(!line)continue;
        const event=JSON.parse(line);
        if(event.status==='checking'&&event.total)button.textContent='Checking '+event.count.toLocaleString()+' / '+event.total.toLocaleString()+'…';
        else if(event.status==='removing')button.textContent='Removing… '+event.count.toLocaleString();
        else if(event.status==='error')throw Error(event.detail);
        else if(event.status==='complete')data=event;
      }
    }
    if(!data)throw Error('Duplicate cleanup ended before returning a final count.');
    label='Removed '+data.removed.toLocaleString()+' '+(data.removed===1?'duplicate':'duplicates');
    button.textContent=label;
    await loadNews({quiet:true});
    toast(data.removed?'Removed '+data.removed+' duplicate '+(data.removed===1?'story':'stories')+'; '+data.remaining+' stories remain.':'No duplicate stories found.');
  }catch(error){toast(error.message||'Could not remove duplicate stories.')}
  finally{button.disabled=false;button.textContent=label}
}
function setMode(mode){state.mode=mode;const isNews=mode==='news';document.body.classList.toggle('news-mode',isNews);if(!isNews)stopNewsSpeech();$('#options-view').hidden=isNews;$('#news-view').hidden=!isNews;$('#options-toolbar-filters').hidden=isNews;$('#main-pager').hidden=mode==='history';document.querySelectorAll('.nav-item').forEach(n=>n.classList.toggle('active',n.dataset.filter===mode||(!n.dataset.filter&&mode==='overview')));if(isNews){loadNews({reuse:true,quiet:Boolean(newsLoadedAt)})}else if(mode==='history'){renderRows();toast('Snapshots are saved in this browser.')}else if(mode==='holdings'){state.selectedOnly=true;state.peaks=[];document.querySelectorAll('.peak-item').forEach(n=>n.classList.toggle('selected',n.dataset.peak==='All Peaks'));loadRows({reuse:true})}else{state.selectedOnly=false;if(!screenRequested)ensureScreenerLoaded();else if(!activeScreenRequest&&state.source!=='unavailable')renderRows()}}
async function saveServerWatchlist(rows){if(!state.editingEnabled)throw Error('Shared editing is not enabled yet. Configure the Railway Volume shown above.');const response=await fetch('/options/api/watchlist',{method:'PUT',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({rows})});if(!response.ok){let detail='Could not save the shared symbol list.';try{detail=(await response.json()).detail||detail}catch(e){}throw Error(detail)}return (await response.json()).rows}
async function saveSymbolList(rows){setSymbolError('Saving to the shared RHTC list…');try{state.watchlist=await saveServerWatchlist(rows);document.dispatchEvent(new Event('rhtc:watchlist-changed'));state.migrationOpen=false;state.legacyWatchlist=null;localStorage.removeItem(WATCHLIST_KEY);updateWatchlistCounts();updateStorageNote();renderSymbolList();renderRows();setSymbolError('Saved for every browser.');recentScreens.clear();loadRows();return true}catch(e){setSymbolError(e.message);return false}}
async function deleteWatchlistEntry(symbol,account){
  const label=account ? `${symbol} from ${account}` : `${symbol} (No account)`;
  setSymbolError(`Removing ${label}…`);
  try{
    const response=await fetch('/options/api/watchlist/'+encodeURIComponent(symbol)+'/entry?'+new URLSearchParams({account}),{method:'DELETE',credentials:'same-origin'});
    let data={};
    try{data=await response.json()}catch(e){}
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:`Could not remove ${label}.`);
    const key=symbolAccountKey(symbol,account);
    state.watchlist=state.watchlist.filter(item=>symbolAccountKey(item.symbol,item.account)!==key);
    document.dispatchEvent(new Event('rhtc:watchlist-changed'));
    if(!state.watchlist.some(item=>item.symbol===symbol)){
      state.rows=state.rows.filter(item=>item.symbol!==symbol);
    }
    if(state.editingSymbol===key)state.editingSymbol=null;
    state.migrationOpen=false;
    state.legacyWatchlist=null;
    localStorage.removeItem(WATCHLIST_KEY);
    updateWatchlistCounts();
    updateStorageNote();
    renderSymbolList();
    renderRows();
    setSymbolError(`Removed ${label} from the watchlist.`);
    toast(`Removed ${label} from the watchlist.`);
    recentScreens.clear();
    loadRows();
    return true;
  }catch(error){
    setSymbolError(error.message);
    return false;
  }
}
function validTicker(symbol){return /^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol)}
function clearNewSymbolForm(){['#new-symbol','#new-share-price','#new-quantity','#new-lt-call','#new-lt-expy','#new-lt-qty','#new-lt-premium','#new-pg'].forEach(selector=>$(selector).value='');$('#new-peak').value='';$('#new-account').value='';setSymbolError();$('#new-symbol').focus()}
async function addSymbol(){
  const symbol=$('#new-symbol').value.trim().toUpperCase();
  const account=$('#new-account').value||null;
  if(!validTicker(symbol)){setSymbolError('Enter a valid ticker (letters, numbers, dots, or dashes).');return}
  const call=readCallInputs(document,'#new-lt-');
  if(Number.isNaN(call.lt_qty)){setSymbolError('LT-Qty must be a non-negative whole number.');return}
  const holding={symbol,account,peak:$('#new-peak').value,share_price:optionalNumber($('#new-share-price')),quantity:optionalNumber($('#new-quantity')),pg:$('#new-pg').value.trim()};
  if([holding.share_price,holding.quantity].some(value=>value!==null&&(!Number.isFinite(value)||value<0))){
    setSymbolError('Enter a non-negative share price and quantity, or leave them blank.');
    return;
  }
  const existing=state.watchlist.find(row=>symbolAccountKey(row.symbol,row.account)===symbolAccountKey(symbol,account));
  if(existing){
    const addingCall=hasCallDetails(call);
    if(addingCall&&(!call.lt_call||!call.lt_expy)){setSymbolError('Enter both strike and expiration, or leave the call fields blank.');return}
    const action=addingCall?'calls':'entry';
    setSymbolError(addingCall?'Saving covered call…':'Saving holding…');
    try{
      const response=await fetch(`/options/api/watchlist/${encodeURIComponent(symbol)}/${action}?${new URLSearchParams({account:account||''})}`,{
        method:addingCall?'POST':'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(addingCall?call:holding)
      });
      const data=await response.json();
      if(!response.ok)throw Error(data.detail||'Could not save the '+(addingCall?'covered call.':'holding.'));
      state.watchlist=data.rows;
      document.dispatchEvent(new Event('rhtc:watchlist-changed'));
      updateWatchlistCounts();
      renderSymbolList();
      renderRows();
      recentScreens.clear();
      loadRows();
      clearNewSymbolForm();
      setSymbolError(addingCall?'Covered call saved.':'Holding saved.');
    }catch(error){setSymbolError(error.message)}
    return;
  }
  const added={...holding,...call};
  if(await saveSymbolList([added,...state.watchlist])){
    clearNewSymbolForm();
    setSymbolError('Saved for every browser.');
  }
}
async function saveEditedSymbol(row){
  const oldKey=symbolAccountKey(row.dataset.symbol,row.dataset.account);
  const symbol=row.querySelector('.symbol-edit-ticker').value.trim().toUpperCase();
  const account=row.querySelector('.symbol-edit-account').value||null;
  if(!validTicker(symbol)){setSymbolError('Enter a valid ticker (letters, numbers, dots, or dashes).');return}
  const newKey=symbolAccountKey(symbol,account);
  if(newKey!==oldKey&&state.watchlist.some(item=>symbolAccountKey(item.symbol,item.account)===newKey)){
    setSymbolError(`${symbol} is already on the list for this account.`);
    return;
  }
  const calls=[...row.querySelectorAll('.symbol-extra-call')].map(fieldset=>readCallInputs(fieldset,'.extra-')).filter(hasCallDetails);
  if(calls.some(call=>Number.isNaN(call.lt_qty)||Number.isNaN(call.lt_premium)||call.lt_premium<0)){
    setSymbolError('Enter a non-negative whole number for contracts and a non-negative premium, or leave them blank.');
    return;
  }
  const [firstCall,...additional_calls]=calls;
  const edited={
    symbol,account,peak:row.querySelector('.symbol-edit-peak').value,
    share_price:optionalNumber(row.querySelector('.symbol-edit-price')),
    quantity:optionalNumber(row.querySelector('.symbol-edit-quantity')),
    pg:row.querySelector('.symbol-edit-pg').value.trim(),...firstCall,additional_calls
  };
  const updated=state.watchlist.map(item=>symbolAccountKey(item.symbol,item.account)===oldKey?edited:item);
  if(await saveSymbolList(updated)){state.editingSymbol=null;renderSymbolList()}
}
window.showSettings=()=>{const backdrop=$('#settings-modal');openFullscreenModal(backdrop,backdrop.querySelector('.modal'))};window.hideSettings=()=>{const backdrop=$('#settings-modal');resetFullscreenModal(backdrop,backdrop.querySelector('.modal'))};window.hideDetail=()=>{const backdrop=$('#detail-modal'),modal=backdrop.querySelector('.detail-modal'),button=$('#detail-fullscreen-toggle');resetFullscreenModal(backdrop,modal,button)};window.hideSymbols=()=>{cancelWatchlistLastPrices();const backdrop=$('#symbols-modal');resetFullscreenModal(backdrop,backdrop.querySelector('.modal'))};window.hideSymbolAnalysis=()=>{const backdrop=$('#symbol-analysis-modal'),modal=backdrop.querySelector('.analysis-modal'),button=$('#analysis-fullscreen-toggle');stopAnalysisSpeech();resetFullscreenModal(backdrop,modal,button)};window.viewChain=viewChain;window.analyzeSymbol=analyzeSymbol;
$('#analysis-fullscreen-toggle').addEventListener('click',()=>{const backdrop=$('#symbol-analysis-modal'),modal=backdrop.querySelector('.analysis-modal'),button=$('#analysis-fullscreen-toggle'),active=!modal.classList.contains('is-fullscreen');modal.classList.toggle('is-fullscreen',active);backdrop.classList.toggle('is-fullscreen',active);button.setAttribute('aria-label',active?'Exit full screen':'Enter full screen');button.title=active?'Exit full screen':'Enter full screen';button.setAttribute('aria-pressed',String(active))});$('#detail-fullscreen-toggle').addEventListener('click',()=>{const backdrop=$('#detail-modal'),modal=backdrop.querySelector('.detail-modal'),button=$('#detail-fullscreen-toggle'),active=!modal.classList.contains('is-fullscreen');modal.classList.toggle('is-fullscreen',active);backdrop.classList.toggle('is-fullscreen',active);button.setAttribute('aria-label',active?'Exit full screen':'Enter full screen');button.title=active?'Exit full screen':'Enter full screen';button.setAttribute('aria-pressed',String(active))});$('#manage-symbols').addEventListener('click',()=>openSymbols());$('#buffett-screen-btn').addEventListener('click',runBuffettScreen);$('#buffett-purge-btn').addEventListener('click',purgeAllBuffettReports);$('#watchlist-unpin-all').addEventListener('click',unpinUnrecordedCalls);$('#ceo-risk-screen-btn').addEventListener('click',runCeoRiskScreen);$('#ceo-risk-purge-btn').addEventListener('click',purgeAllCeoRiskReports);$('#clear-symbol-form').addEventListener('click',clearNewSymbolForm);$('#add-symbol').addEventListener('click',addSymbol);$('#new-symbol').addEventListener('keydown',e=>{if(e.key==='Enter')addSymbol()});$('#symbol-filter').addEventListener('input',renderSymbolList);$('#symbol-peak-filter').addEventListener('change',event=>{if(event.target.value!==':add-account')renderSymbolList();});$('#symbol-order-by').addEventListener('change',renderSymbolList);$('#import-browser-list').addEventListener('click',()=>{if(state.legacyWatchlist)saveSymbolList(state.legacyWatchlist)});
$('#symbol-list').addEventListener('click',async e=>{const button=e.target.closest('button[data-action]');if(!button)return;if(button.dataset.action==='refresh-residual'){void renderResidualAssignments();return}if(button.dataset.action==='remove-residual'){await removeResidualAssignment(button);return}const row=button.closest('.symbol-entry');if(!row)return;const action=button.dataset.action;setSymbolError();if(action==='stock-details'){window.hideSymbols();viewChain(row.dataset.symbol,row.dataset.account?[row.dataset.account]:[]);return}else if(action==='buffett-report'){viewBuffettReports(row.dataset.symbol);return}else if(action==='ceo-risk-report'){viewCeoRiskReports(row.dataset.symbol);return}else if(action==='edit'){state.editingSymbol=symbolAccountKey(row.dataset.symbol,row.dataset.account);renderSymbolList()}else if(action==='cancel'){state.editingSymbol=null;renderSymbolList()}else if(action==='add-call'){
  const calls=row.querySelector('.symbol-edit-calls');
  calls.insertAdjacentHTML('beforeend',editWatchlistCall({},calls.children.length));
  calls.lastElementChild.querySelector('input').focus();
}else if(action==='remove-call'){
  button.closest('.symbol-extra-call').remove();
  renumberWatchlistCalls(row);
}else if(action==='save'){saveEditedSymbol(row)}else if(action==='delete'){
  const {symbol,account}=row.dataset;
  const entry=account ? `${symbol} from the ${account} watchlist` : `the ${symbol} watchlist entry labeled No account`;
  if(!window.confirm(`Remove ${entry}? Other accounts and saved reports will be kept.`))return;
  await deleteWatchlistEntry(symbol,account);
}});


const infrastructureProducts=[
  {group:'Hosting & delivery',name:'Railway',sub:'Application hosting, deployment, variables, persistent volume',api:'Railway platform / GitHub-connected deploy',version:'Production service · app runtime checked live',credentials:[],optional:true,owner:'Railway operates the platform; the Railway project owner manages billing and service settings.',cost:'Free trial: $5 credit for 30 days; Free: $1/month credit; Hobby: $5 minimum with $5 usage included. Usage above included credits is billed.',risk:'Usage can exceed included credits. Verify volume backups and service plan in Railway billing.',links:[['Pricing & trial','https://railway.com/pricing'],['Trial details','https://docs.railway.com/pricing/free-trial']]},
  {group:'Hosting & delivery',name:'GitHub',sub:'Source repository and deployment trigger',api:'GitHub repository + Railway integration',version:'henremurr/rhtc-research · main branch',credentials:[],owner:'GitHub repository owner controls source access; Railway deploys connected commits.',cost:'No separate app charge identified. Repository and account plan are not visible to the app.',risk:'Deployment depends on the GitHub connection and main-branch build. No GitHub Actions workflow was found in the reviewed app.',links:[['Repository','https://github.com/henremurr/rhtc-research'],['Plans','https://github.com/pricing']]},
  {group:'Hosting & delivery',name:'Python application stack',sub:'Web framework and runtime dependencies',api:'FastAPI · Uvicorn · HTTPX · Pydantic · ReportLab · OpenAI SDK · langdetect · python-multipart',version:'Python 3.11+ expected; exact production runtime and installed package versions are checked live above.',credentials:[],owner:'RHTC maintains application code and dependency pins; Railway supplies the production runtime.',cost:'Open-source packages; no package subscription identified.',risk:'Requirements pin several packages, but Python minor version is not pinned. Review dependency updates and test before upgrading.',links:[['Requirements file','https://github.com/henremurr/rhtc-research/blob/main/requirements.txt']]},
  {group:'Hosting & delivery',name:'SQLite',sub:'Watchlist and application data storage',api:'Python standard-library sqlite3',version:'Database file under configured RHTC data directory / Railway volume',credentials:[],owner:'RHTC app writes the database; Railway hosts the persistent volume.',cost:'No separate database subscription. Storage and backup are part of hosting operations.',risk:'Recovery depends on the Railway volume and backups. This is a single-file database, not a managed database cluster.',links:[]},
  {group:'Market data',name:'Tradier',sub:'Quotes, option expirations, option chains',api:'Brokerage API v1',version:'Sandbox default; current base URL is checked live above',credentials:['TRADIER_API_TOKEN'],owner:'Tradier issues production and sandbox tokens; the brokerage account owner manages them.',cost:'Sandbox is for development/paper trading and delayed quotes. Account-linked data access; check Tradier account terms for exact costs.',risk:'Current default points to sandbox, with delayed data and lower request limits. Production requires the live token and production base URL; this dashboard does not place orders.',links:[['API guide','https://docs.tradier.com/docs/getting-started'],['Environments','https://docs.tradier.com/docs/endpoints'],['Rate limits','https://docs.tradier.com/docs/rate-limiting']]},
  {group:'Market data',name:'Finnhub',sub:'Company profile, fundamentals, earnings, estimates, insider sentiment, and stock splits',api:'REST endpoints: profile2, metric, profile, insider-sentiment, earnings calendar/history, EPS estimates, splits',version:'REST API; optional integration',credentials:['FINNHUB_API_KEY'],owner:'Finnhub account owner manages API key and plan.',cost:'Free and paid plans are offered; exact plan, quota, and billing are account-specific and not visible to the app.',risk:'Optional fields and price scenarios are unavailable when the key is absent, required inputs are missing, or a plan/rate limit blocks an endpoint. The app does not infer a target from incomplete inputs.',links:[['Plans','https://finnhub.io/pricing'],['API docs','https://finnhub.io/docs/api']]},
  {group:'AI & research',name:'OpenAI API',sub:'Research notes, ticker analysis, podcast scripts, speech',api:'OpenAI API · Python SDK',version:'SDK version checked live; defaults: gpt-5-mini and gpt-4o-mini-tts',credentials:['OPENAI_API_KEY'],owner:'OpenAI Platform project owner manages API key, limits, and billing.',cost:'Usage-based API billing, separate from ChatGPT. At the Oct. 4, 2026 check: GPT-5 Mini $0.25/M input and $2/M output tokens; GPT-4o Mini TTS $0.60/M text input and $12/M audio output tokens.',risk:'High: OpenAI currently marks GPT-5 Mini and GPT-4o Mini TTS deprecated. The dated GPT-5 Mini snapshot is scheduled for removal Dec. 11, 2026, and dated GPT-4o Mini TTS snapshots Jan. 6, 2027. Confirm active aliases and migrate/test before removal.',links:[['API pricing','https://developers.openai.com/api/docs/pricing'],['Model deprecations','https://developers.openai.com/api/docs/deprecations']]},
  {group:'AI & research',name:'Perplexity API',sub:'Current-news search and cited analysis',api:'Search API POST /search · Sonar POST /v1/sonar',version:'Fast Search · sonar / sonar-pro model names',credentials:['PERPLEXITY_API_KEY'],owner:'Perplexity API project owner manages API credits, key, and usage tier.',cost:'API billed separately from consumer plans. Fast Search: $1 per 1,000 successful requests; regular Search: $5 per 1,000. Sonar analysis is usage/model-priced.',risk:'Search request billing is per request (up to five queries per request); model and endpoint lifecycle can change. No official retirement notice for /v1/sonar was found in the current changelog check.',links:[['API pricing','https://docs.perplexity.ai/docs/getting-started/pricing'],['API changelog','https://docs.perplexity.ai/docs/resources/changelog']]},
  {group:'Publishing',name:'Google Cloud OAuth + YouTube',sub:'Uploads generated episodes to the RHTC YouTube channel',api:'YouTube Data API v3 · OAuth 2.0 web application · resumable video upload',version:'YouTube quota and upload API; Google OAuth refresh flow',credentials:['YOUTUBE_CLIENT_ID','YOUTUBE_CLIENT_SECRET','YOUTUBE_REFRESH_TOKEN'],owner:'Google Cloud project owner controls OAuth consent/API quota; channel owner controls publishing.',cost:'Default quota includes 100 video uploads/day and 10,000 units/day for other API calls. No separate app fee identified; quota may be extended after review.',risk:'High: OAuth external app left in Testing can issue refresh tokens that expire after 7 days. Tokens can also be revoked or invalidated. Unverified projects may be restricted to private uploads.',links:[['YouTube API quota','https://developers.google.com/youtube/v3/getting-started'],['OAuth token expiration','https://developers.google.com/identity/protocols/oauth2']]},
  {group:'Publishing',name:'X Developer Platform',sub:'Publishes selected RHTC news articles as Posts on X',api:'X API v2 · POST /2/tweets · OAuth 1.0a user context',version:'Pay-per-use X Developer Platform',credentials:['X_API_KEY','X_API_SECRET','X_ACCESS_TOKEN','X_ACCESS_TOKEN_SECRET'],owner:'The RHTC X account owner controls the X Developer app, API credits, and write authorization.',cost:'Pay per use. Charges draw from credits funded in the X Developer Console.',risk:'Medium: write access or funded credits can be removed; changing app permissions requires regenerating the access token and secret.',links:[['X Developer Console','https://developer.x.com/'],['Create a Post','https://docs.x.com/x-api/posts/manage-tweets/quickstart']]},
  {group:'Browser assets',name:'Google Fonts',sub:'DM Mono, DM Sans, and Manrope typography',api:'Google Fonts CSS and font delivery',version:'Browser-loaded web fonts',credentials:[],owner:'Google serves fonts; RHTC controls the font references in the page.',cost:'No separate app subscription identified.',risk:'If the external font service is unavailable, the browser falls back to local font families.',links:[['Google Fonts','https://fonts.google.com/']]}
];
function infraCredentialLabel(names,data){
  if(!names.length)return 'No secret required';
  if(!data)return 'Not checked · '+names.join(', ');
  const status=data?.credential_status||{};
  const present=names.filter(name=>status[name]).length;
  const missing=names.filter(name=>!status[name]);
  if(present===names.length)return 'Configured · '+names.join(', ');
  if(present===0)return 'Not detected · '+names.join(', ');
  return 'Partially configured · present: '+names.filter(name=>status[name]).join(', ')+' · missing: '+missing.join(', ');
}
function infraPackageVersion(data,name){
  return data?.packages?.[name]||'not reported';
}
function infraProductState(item,data){
  if(item.optional&&!item.credentials.length)return {label:'Available',cls:''};
  if(!item.credentials.length)return {label:'Inventory',cls:''};
  if(!data)return {label:'Unverified',cls:'partial'};
  const status=data?.credential_status||{};
  const configured=item.credentials.filter(name=>status[name]).length;
  if(configured===item.credentials.length)return {label:'Configured',cls:'ready'};
  if(configured>0)return {label:'Partial',cls:'partial'};
  return {label:'Not detected',cls:''};
}
function renderInfraSnippet(source){
  const clean=String(source||'')
    .replace(/\r/g,'')
    .replace(/\\n/g,'\n')
    .replace(/<\/?[a-z][^>]*>/gi,' ')
    .replace(/[ \t]+/g,' ')
    .trim();
  if(!clean)return '';
  const lines=clean.split('\n').map(line=>line.trim()).filter(Boolean);
  const inline=value=>analysisInline(value)
    .replace(/(^|\s)_([^_]+)_(?=$|\s)/g,'$1<em>$2</em>');
  const out=[];
  for(let i=0;i<lines.length;){
    const line=lines[i];
    if(line.includes('|')&&i+1<lines.length&&/^\s*\|?\s*:?-{3,}/.test(lines[i+1])){
      const cells=value=>value.replace(/^\s*\|/,'').replace(/\|\s*$/,'').split('|').map(cell=>cell.trim());
      const headers=cells(line);
      i+=2;
      const rows=[];
      while(i<lines.length&&lines[i].includes('|')){rows.push(cells(lines[i]));i++}
      out.push('<div class="infra-table-wrap"><table class="infra-source-table"><thead><tr>'+headers.map(cell=>'<th>'+inline(cell)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+headers.map((_,index)=>'<td>'+inline(row[index]||'')+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>');
      continue;
    }
    const heading=line.match(/^#{1,4}\s+(.+)$/);
    if(heading){out.push('<h4>'+inline(heading[1].replace(/#+$/,'').trim())+'</h4>');i++;continue}
    if(/^[-*]\s+/.test(line)){
      const items=[];
      while(i<lines.length&&/^[-*]\s+/.test(lines[i]))items.push('<li>'+inline(lines[i++].replace(/^[-*]\s+/,''))+'</li>');
      out.push('<ul>'+items.join('')+'</ul>');continue;
    }
    const paragraph=[line];i++;
    while(i<lines.length&&!/^#{1,4}\s+/.test(lines[i])&&!/^[-*]\s+/.test(lines[i])&&!(lines[i].includes('|')&&i+1<lines.length&&/^\s*\|?\s*:?-{3,}/.test(lines[i+1])))paragraph.push(lines[i++]);
    out.push('<p>'+paragraph.map(inline).join(' ')+'</p>');
  }
  return out.join('');
}
function predictionLiveMarkup(health){
  const fmt=v=>v==null?'Not available':Number(v).toLocaleString();
  const progress=Object.entries(health.ingestion||{}).map(([name,p])=>'<article class="infra-product"><b>'+safe(name)+' — '+safe(p.running?'Running':p.state||'Unknown')+'</b><p>Pages processed: '+safe(fmt(p.pages))+' · Last complete count: '+safe(fmt(p.completed_count))+'</p><p>Checkpoint started: '+safe(p.scan_started?new Date(p.scan_started).toLocaleString():'None')+' · Updated: '+safe(p.updated_at?new Date(p.updated_at).toLocaleString():'Unavailable')+'</p><p>'+safe(p.error||'Total pages unknown until discovery completes.')+'</p></article>').join('');
  const e=health.efficiency||{},storage=health.storage||{};
  return '<div id="infra-prediction-live"><div class="infra-product-grid">'+progress+'</div><p><b>Storage:</b> '+safe(Object.entries(storage.database_mib||{}).map(([k,v])=>k+' '+Number(v).toFixed(1)+' MiB').join(' · ')||'Unavailable')+' · Free MiB: '+safe(fmt(storage.free_mib))+'</p><p><b>Research efficiency ('+safe(e.day||'UTC day')+'):</b> '+safe(fmt(e.saved))+' saved reviews · '+safe(fmt(e.requests))+' successful measured requests · '+safe(fmt(e.reviews_per_successful_request))+' reviews/successful request · '+safe(fmt(e.tokens_per_metered_review))+' recorded tokens/metered review · '+safe(fmt(e.completion_pct))+'% batch completion. Historical uninstrumented requests excluded.</p><p><b>Catalog benchmark:</b> '+safe(health.benchmark?JSON.stringify(health.benchmark):'Awaiting measured sample')+'</p><p><b>Post-ingestion audit:</b> '+safe(health.kalshi_audit_after_completion===true?'Audit timestamp follows completed Kalshi scan':health.kalshi_audit_after_completion===false?'Awaiting refreshed audit':'Awaiting completed scan')+'</p></div>';
}
function predictionHealthMarkup(data){
  const health=data?.prediction_health||{state:'pending',checks:[]};
  const checked=health.checked_at?new Date(health.checked_at).toLocaleString():'Not checked';
  const rows=(health.checks||[]).map(c=>'<article class="infra-product"><div class="infra-product-head"><div class="infra-product-name">'+safe(c.name)+'</div><strong>'+safe(String(c.state).toUpperCase())+'</strong></div><p>'+safe(c.detail)+'</p></article>').join('');
  return '<section class="infra-group"><h3 class="infra-group-title">Prediction Market Intelligence — health check</h3><p><b>'+safe(String(health.state).toUpperCase())+'</b> · Last automated check: '+safe(checked)+(health.stale?' · Results stale or pending':'')+'</p><p>'+safe(health.scope||'Awaiting automated validation')+'</p>'+predictionLiveMarkup(health)+'<div class="infra-product-grid">'+rows+'</div><p>Checks run at startup and approximately hourly. No paid inference is initiated by this audit; live model execution is distinct from source wiring validation.</p></section>';
}
function infrastructureInventoryMarkup(data){
  const credentials=data?.credential_status||{};
  const credentialNames=Object.keys(credentials);
  const present=credentialNames.filter(name=>credentials[name]).length;
  const runtime=data?.python_version||'Not reported';
  const release=data?.release||{};
  const releaseVersion=release.version||'Not reported';
  const releaseStatus=release.status||'unverified';
  const deployedCommit=data?.deployment?.commit || release.commit;
  const releaseCommit=deployedCommit?String(deployedCommit).slice(0,7):'commit not reported';
  const generated=data?.generated_at?new Intl.DateTimeFormat('en-US',{timeZone:'America/Los_Angeles',dateStyle:'medium',timeStyle:'short'}).format(new Date(data.generated_at))+' PT':'Not checked';
  const source=data?.data_source==='tradier_sandbox'?'Tradier sandbox':data?.data_source==='tradier'?'Tradier production':'Demo / no Tradier token';
  const packageRows=[
    ['FastAPI','FastAPI'],['Uvicorn','Uvicorn'],['HTTPX','HTTPX'],['Pydantic','Pydantic'],['ReportLab','ReportLab'],['OpenAI SDK','OpenAI Python SDK'],['langdetect','langdetect'],['python-multipart','python-multipart']
  ].map(([label,key])=>'<span>'+safe(label)+' <b>'+safe(infraPackageVersion(data,key))+'</b></span>').join('');
  const groups=[...new Set(infrastructureProducts.map(item=>item.group))];
  const products=groups.map(group=>{
    const cards=infrastructureProducts.filter(item=>item.group===group).map(item=>{
      const status=infraProductState(item,data);
      let version=item.version;
      if(item.name==='Python application stack')version='Python '+runtime+' · installed packages below';
      if(item.name==='Tradier')version='Base URL: '+(data?.tradier_base_url||'https://sandbox.tradier.com/v1');
      if(item.name==='OpenAI API'){
        const models=data?.models||{};
        version='SDK '+infraPackageVersion(data,'OpenAI Python SDK')+' · '+(models.OPENAI_MODEL||'gpt-5-mini')+' · '+(models.OPENAI_TTS_MODEL||'gpt-4o-mini-tts');
      }
      const links=item.links.map(([label,url])=>'<a href="'+safe(url)+'" target="_blank" rel="noopener noreferrer">'+safe(label)+' ↗</a>').join('');
      const extras=item.name==='Python application stack'?'<div class="infra-package-list">'+packageRows+'</div>':'';
      return '<article class="infra-product"><div class="infra-product-head"><div><div class="infra-product-name">'+safe(item.name)+'</div><div class="infra-product-sub">'+safe(item.sub)+'</div></div><span class="infra-state '+status.cls+'">'+safe(status.label)+'</span></div><div class="infra-details"><div class="infra-detail"><b>API / version</b> · '+safe(item.api)+'<br><code>'+safe(version)+'</code></div><div class="infra-detail"><b>Credentials</b> · '+safe(infraCredentialLabel(item.credentials,data))+'</div><div class="infra-detail"><b>Managed by</b> · '+safe(item.owner)+'</div><div class="infra-detail"><b>Plan / cost</b> · '+safe(item.cost)+'</div><div class="infra-detail"><b>Lifecycle risk</b> · '+safe(item.risk)+'</div></div>'+extras+(links?'<div class="infra-links">'+links+'</div>':'')+'</article>';
    }).join('');
    return '<section class="infra-group"><h3 class="infra-group-title">'+safe(group)+'</h3><div class="infra-product-grid">'+cards+'</div></section>';
  }).join('');
  const analysis=data?.analysis_health;
  const analysisSection=analysis ? '<section class="infra-fresh-checks"><h3>OpenAI API · Ask Three Peaks</h3><p>Primary model '+safe(analysis.primary)+' · Last request on this worker: '+safe(analysis.status||'No requests recorded')+' '+safe(analysis.model||'')+' '+safe(analysis.checked||'')+'</p></section>' : '';
  const newsHealth=data?.news_source_health;
  const newsRows=(newsHealth?.sources||[]).map(item=>{
    const m=item.periods?.['7']||{};
    return '<article class="infra-source"><b>'+safe(item.name)+'</b> · '+(item.enabled?'Enabled':'Disabled')+' · Last successful retrieval: '+safe(item.last_success?new Date(item.last_success*1000).toLocaleString():'Not observed')+' · 7d retrieved '+safe(String(m.retrieved??0))+' · Requests '+safe(String(m.attempts??0))+' · Failures '+safe(String(m.failures??0))+' · Average '+safe(m.avg_ms==null?'N/A':m.avg_ms+' ms')+'</article>';
  }).join('');
  const corporateCoverage=Object.entries(newsHealth?.corporate_coverage||{}).map(([key,value])=>safe(key.replaceAll('_',' '))+': '+safe(String(value))).join(' · ');
  const recovery=newsHealth?.corporate_recovery_history;
  const recoveryLine=recovery?'<p>30-day corporate attempts: '+safe(String(recovery.attempts))+' · Failures: '+safe(String(recovery.failures))+' · Recoveries: '+safe(String(recovery.recoveries))+' · Article candidates: '+safe(String(recovery.article_candidates))+'</p>':'';
  const unresolved=(newsHealth?.sources||[]).filter(x=>x.enabled).flatMap(x=>(x.company_newsrooms||[]).filter(c=>['failed','extraction_failed'].includes(c.retrieval_health?.status)).map(c=>'<article class="infra-source"><b>'+safe(c.symbol)+'</b> · '+safe(c.retrieval_health.status.replaceAll('_',' '))+' · '+safe(c.retrieval_health.reason||'No detail')+' · '+safe((c.failure_class||'unresolved').replaceAll('_',' '))+' · '+safe(String((c.endpoint_maintenance||[]).filter(e=>e.state==='retired').length))+' retired endpoints (periodically retested)</article>')).join('');
  const coverageHistory=(newsHealth?.corporate_coverage_history||[]).slice(-12).map(p=>'<p>'+safe(new Date(p.stamp*1000).toLocaleString())+' · '+safe(String(p.successful))+' successful · '+safe(String(p.no_recent))+' no recent · '+safe(String(p.extraction_failed+p.failed))+' unresolved · '+safe(String(p.restricted))+' restricted (subset)</p>').join('');
  const newsSection='<section class="infra-fresh-checks"><h3>News Source Health</h3><p>'+safe(newsHealth?.note||'Telemetry unavailable')+'</p><p>'+corporateCoverage+'</p>'+recoveryLine+'<p>Coverage integrity: '+safe(newsHealth?.coverage_integrity?.status||'No data')+' · Research efficiency: '+safe(String(newsHealth?.acquisition_efficiency?.score??'Unavailable'))+'/100</p><details><summary>Recent full-scan coverage</summary>'+coverageHistory+'</details><details><summary>Unresolved corporate sources</summary>'+unresolved+'</details>'+newsRows+'</section>';
  const location=data?.data_dir||data?.railway_volume_mount_path||'Not reported';
  const checks=data?.source_checks||{status:'not_requested',results:[]};
  const freshSources=(checks.results||[]).map(item=>'<article class="infra-source"><a href="'+safe(item.url)+'" target="_blank" rel="noopener noreferrer">'+safe(item.title)+' ↗</a>'+(item.date?'<time>'+safe(item.date)+'</time>':'')+(item.snippet?'<div class="infra-source-snippet">'+renderInfraSnippet(item.snippet)+'</div>':'')+'</article>').join('');
  const sourceSection='<section class="infra-fresh-checks"><div class="infra-results-head"><h3>Fresh provider documentation check</h3><span>'+(checks.status==='complete'?(checks.results||[]).length+' sources returned':checks.status==='not_configured'?'Perplexity key not detected':checks.status==='unavailable'?'Search temporarily unavailable':'Not run')+'</span></div><p>Each audit sends five current pricing, API, quota, and deprecation queries in one Perplexity Fast Search request. Current listed rate: about $0.001 per successful audit request; no token fee.</p>'+(freshSources||'<div class="infra-source-empty">No current source results are available. Use the official documentation links in each product card.</div>')+'</section>';
  return '<div class="infra-stats"><article class="infra-stat"><div class="infra-stat-label">Stable release</div><div class="infra-stat-value">'+safe(releaseVersion)+'</div><div class="infra-stat-note">'+safe(releaseStatus)+' · '+safe(release.released_on||'date not reported')+'</div></article><article class="infra-stat"><div class="infra-stat-label">Products inventoried</div><div class="infra-stat-value">'+infrastructureProducts.length+'</div><div class="infra-stat-note">Application and external services</div></article><article class="infra-stat"><div class="infra-stat-label">Core credentials</div><div class="infra-stat-value">'+present+' / '+credentialNames.length+'</div><div class="infra-stat-note">Presence only · secret values never returned</div></article><article class="infra-stat"><div class="infra-stat-label">Production runtime</div><div class="infra-stat-value">Python '+safe(runtime)+'</div><div class="infra-stat-note">'+safe(source)+' · Deployed commit '+safe(releaseCommit)+'</div></article><article class="infra-stat"><div class="infra-stat-label">Last inventory check</div><div class="infra-stat-value">'+safe(generated)+'</div><div class="infra-stat-note">Storage: '+safe(location)+'</div></article></div>'+predictionHealthMarkup(data)+analysisSection+newsSection+products+sourceSection+'<div class="infra-note"><b>Stable baseline:</b> '+safe(releaseVersion)+' is the approved production baseline. Production runtime shows the deployed Railway commit. Backup and restore evidence is verified separately in Railway. <b>Account and billing visibility:</b> the app can confirm runtime versions and whether named secrets exist, but it cannot read provider account owners, billing plans, trial status, balances, or invoices. Pricing and lifecycle notes above were reviewed October 4, 2026; use the linked official product pages to confirm later changes. <b>API tokens are never displayed.</b></div>';
}
async function runInfrastructureInventory(){
  const button=$('#infra-refresh');
  const status=$('#infra-status');
  const results=$('#infra-inventory-results');
  button.disabled=true;button.textContent='↻ Checking…';
  status.dataset.kind='';status.textContent='Inspecting the deployed runtime and configured variable names. Secret values are not read or returned.';
  try{
    const response=await fetch('/options/api/infrastructure-inventory?include_sources=true',{credentials:'same-origin',cache:'no-store'});
    const payload=await response.json();
    if(!response.ok)throw new Error(payload.detail||'Inventory check failed ('+response.status+').');
    results.innerHTML=infrastructureInventoryMarkup(payload);
    status.dataset.kind='ok';
    status.textContent='Deployment and documentation check completed '+new Intl.DateTimeFormat('en-US',{timeZone:'America/Los_Angeles',dateStyle:'medium',timeStyle:'short'}).format(new Date(payload.generated_at))+' PT. '+(payload.source_checks?.status==='complete'?'Fresh official-source search completed; estimated search charge ≈ $0.001.':'Live source search was not completed; see report status.');
  }catch(error){
    results.innerHTML=infrastructureInventoryMarkup(null);
    status.dataset.kind='warn';
    status.textContent='Live deployment check unavailable: '+(error?.message||'request failed')+' The product reference inventory is still shown below.';
  }finally{
    button.disabled=false;button.textContent='↻ Recheck deployment';
  }
}
let predictionAuditPolling=false;
async function refreshPredictionAuditLive(){
  if(predictionAuditPolling||!$('#infra-modal').classList.contains('open')||!$('#infra-prediction-live'))return;
  predictionAuditPolling=true;
  try{
    const response=await fetch('/options/api/prediction-markets/health',{credentials:'same-origin',cache:'no-store'});
    if(!response.ok)return;
    const health=await response.json();
    if($('#infra-modal').classList.contains('open')&&$('#infra-prediction-live')){
      const section=$('#infra-prediction-live').closest('section');
      if(section) section.outerHTML=predictionHealthMarkup({prediction_health:health});
    }
  }catch(error){console.warn('Prediction audit live refresh unavailable');}
  finally{predictionAuditPolling=false;}
}
setInterval(refreshPredictionAuditLive,15000);
function showInfrastructureInventory(){
  $('#infra-title').textContent=$('#infra-audit-btn').textContent.trim();
  $('#infra-modal').classList.add('open');
  runInfrastructureInventory();
}
function hideInfrastructureInventory(){
  $('#infra-modal').classList.remove('open');
}

$('#infra-audit-btn').addEventListener('click',showInfrastructureInventory);$('#infra-refresh').addEventListener('click',runInfrastructureInventory);
$('#theme-toggle').addEventListener('click',()=>setTheme(document.documentElement.dataset.theme==='dark'?'light':'dark'));
$('#level-displayed-calls-btn').addEventListener('click',levelDisplayedCalls);
$('#analyze-displayed-btn').addEventListener('click',()=>analyzeDisplayedSymbols());$('#retry-call-analysis-btn').addEventListener('click',()=>analyzeDisplayedSymbols(true));$('#analyze-displayed-stocks-btn').addEventListener('click',analyzeDisplayedStocks);
const tickerSearch=$('#search');
const quotedTickerDialog=$('#quoted-ticker-dialog');
const quotedTickerForm=$('#quoted-ticker-form');
const quotedTickerTier=$('#quoted-ticker-tier');
const quotedTickerCancel=$('#quoted-ticker-cancel');
let searchTimer,quoteLookupTimer,quoteLookupController,quotedTicker;

async function checkUnlistedTicker(showStatus=false){
  const symbol=tickerSearch.value.trim().toUpperCase();
  if(!state.editingEnabled||state.mode!=='overview'||!validTicker(symbol)||
      state.watchlist.some(row=>row.symbol===symbol)||quotedTickerDialog.open)return;
  quoteLookupController?.abort();
  const controller=new AbortController();
  const status=$('#screener-ticker-lookup-status');
  const currentSearch=()=>!controller.signal.aborted&&tickerSearch.value.trim().toUpperCase()===symbol;
  if(showStatus)status.textContent='Checking the last price for '+symbol+'…';
  quoteLookupController=controller;
  try{
    const response=await fetch('/options/api/quote/'+encodeURIComponent(symbol)+'?last_only=true',{
      signal:controller.signal
    });
    if(!response.ok){
      if(showStatus&&currentSearch())status.textContent=response.status===404
        ?'No last price was available for '+symbol+'.'
        :'Could not retrieve the last price for '+symbol+'. Try again.';
      return;
    }
    const quote=await response.json();
    if(!currentSearch()||
        state.mode!=='overview'||state.watchlist.some(row=>row.symbol===symbol)||
        quotedTickerDialog.open)return;
    if(quote.symbol!==symbol||quote.source==='demo'||!Number.isFinite(quote.price)||quote.price<=0){
      if(showStatus)status.textContent='No last price was available for '+symbol+'.';
      return;
    }
    status.textContent='';
    quotedTicker={symbol,price:quote.price};
    $('#quoted-ticker-price').textContent=symbol+' · Last price $'+
      quote.price.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:8});
    quotedTickerTier.innerHTML=peakOptions('').replace('Select Peak','Select tier');
    $('#quoted-ticker-status').textContent='';
    quotedTickerDialog.showModal();
  }catch{
    if(showStatus&&currentSearch())status.textContent='Could not retrieve the last price for '+symbol+'. Try again.';
  }finally{
    if(quoteLookupController===controller)quoteLookupController=null;
  }
}
$('#rows').addEventListener('click',event=>{
  if(event.target.closest('[data-add-searched-ticker]'))void checkUnlistedTicker(true);
});
tickerSearch.addEventListener('input',()=>{
  $('#screener-ticker-lookup-status').textContent='';
  clearTimeout(searchTimer);
  clearTimeout(quoteLookupTimer);
  quoteLookupController?.abort();
  searchTimer=setTimeout(()=>{
    state.query=tickerSearch.value.trim();
    loadRows({reuse:true});
  },220);
  quoteLookupTimer=setTimeout(checkUnlistedTicker,750);
});
tickerSearch.addEventListener('keydown',event=>{
  if(event.key!=='Enter'||event.isComposing)return;
  clearTimeout(quoteLookupTimer);
  void checkUnlistedTicker();
});
quotedTickerCancel.addEventListener('click',()=>quotedTickerDialog.close());
quotedTickerDialog.addEventListener('cancel',event=>{if(quotedTickerCancel.disabled)event.preventDefault();});
quotedTickerDialog.addEventListener('close',()=>{quotedTicker=null;});
quotedTickerForm.addEventListener('submit',async event=>{
  event.preventDefault();
  const submit=event.submitter||quotedTickerForm.querySelector('[type="submit"]');
  if(!quotedTicker||submit.disabled||!quotedTickerForm.reportValidity())return;
  const {symbol,price}=quotedTicker;
  const status=$('#quoted-ticker-status');
  submit.disabled=true;
  quotedTickerCancel.disabled=true;
  status.textContent='Adding ticker…';
  try{
    const response=await fetch('/options/api/watchlist/quoted-ticker',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({symbol,price,peak:quotedTickerTier.value})
    });
    const data=await response.json();
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Could not add ticker.');
    state.watchlist=data.rows;
    state.migrationOpen=false;
    state.legacyWatchlist=null;
    try{localStorage.removeItem(WATCHLIST_KEY);}catch{}
    document.dispatchEvent(new Event('rhtc:watchlist-changed'));
    updateWatchlistCounts();
    updateStorageNote();
    recentScreens.clear();
    quotedTickerDialog.close();
    toast(symbol+' added to the watchlist.');
    loadRows();
  }catch(error){
    status.textContent=error.message;
  }finally{
    submit.disabled=false;
    quotedTickerCancel.disabled=false;
  }
});
const screenerFilter=$('#peak-filter');
const screenerFilterChoices=()=>[...screenerFilter.querySelectorAll('.peak-filter-choices input')];
function updateCustomAccounts(accounts){
  state.customAccounts=accounts;
  for(const picker of [$('#new-account'),$('#symbol-peak-filter')]){
    const previous=picker.value;
    const addOption=picker.querySelector('[value=":add-account"]');
    for(const option of picker.querySelectorAll('[data-custom-account]'))option.remove();
    for(const name of accounts){
      const option=new Option(name,picker.id==='new-account'?name:'account:'+name);
      option.dataset.customAccount='';
      picker.insertBefore(option,addOption);
    }
    picker.value=previous;
  }
  const firstPeak=$('#screener-first-peak');
  const checked=new Set(screenerFilterChoices().filter(input=>input.checked).map(input=>input.value));
  for(const label of screenerFilter.querySelectorAll('[data-custom-account]'))label.remove();
  for(const name of accounts){
    const input=document.createElement('input');
    input.type='checkbox';
    input.value='account:'+name;
    input.checked=checked.has(input.value)||(!screenerFilter.open&&appliedTickerFilters.includes(input.value));
    const label=document.createElement('label');
    label.dataset.customAccount='';
    label.append(input,' '+name);
    firstPeak.before(label);
  }
}
function updateSavedScreenerFilters(filters){
  state.savedFilters=filters;
  const checked=new Set(screenerFilterChoices().filter(input=>input.checked).map(input=>input.value));
  for(const label of screenerFilter.querySelectorAll('[data-saved-filter]'))label.remove();
  for(const filter of filters){
    const input=document.createElement('input');
    input.type='checkbox';
    input.value='preset:'+filter.name;
    input.checked=checked.has(input.value)||appliedTickerFilters.includes(input.value);
    const label=document.createElement('label');
    label.dataset.savedFilter='';
    label.append(input,' '+filter.name);
    $('#screener-first-peak').before(label);
  }
}
const accountDialog=$('#watchlist-account-dialog');
const accountForm=$('#watchlist-account-form');
let accountOrigin=null;
const filterBuilder=$('#screener-filter-builder');
const filterCreateAccount=$('#screener-filter-create-account');
const filterCriteria=$('#screener-filter-criteria');
const saveAccount=accountForm.querySelector('[type="submit"]');
let onTickerFilterCreated;
function openAddWatchlistAccount(origin, onCreated){
  onTickerFilterCreated=onCreated;
  accountOrigin=origin;
  accountForm.reset();
  filterBuilder.hidden=Boolean(origin);
  filterCriteria.hidden=false;
  filterCriteria.disabled=Boolean(origin);
  $('#watchlist-account-title').textContent=origin?'Add account':'Add filter';
  accountForm.querySelector('label[for="watchlist-account-name"]').textContent=origin?'Account name':'Filter name';
  saveAccount.textContent=origin?'Save account':'Save filter';
  $('#screener-filter-tier').innerHTML=peakOptions('').replace('Select Peak','Any tier');
  $('#screener-filter-account').innerHTML=accountOptions('')
    .replace('>No account<','>Any account<')+'<option value="No account">No account</option>';
  $('#watchlist-account-status').textContent='';
  accountDialog.showModal();
}
$('#screener-add-filter').addEventListener('click',()=>openAddWatchlistAccount(null));
filterCreateAccount.addEventListener('change',()=>{
  filterCriteria.hidden=filterCreateAccount.checked;
  filterCriteria.disabled=filterCreateAccount.checked;
});
const cancelAccount=$('#watchlist-account-cancel');
cancelAccount.addEventListener('click',()=>accountDialog.close());
accountDialog.addEventListener('cancel',event=>{if(cancelAccount.disabled)event.preventDefault();});
for(const picker of [$('#new-account'),$('#symbol-peak-filter')]){
  picker.addEventListener('focus',()=>{picker.dataset.previousAccountValue=picker.value;});
  picker.addEventListener('change',()=>{
    if(picker.value!==':add-account'){
      picker.dataset.previousAccountValue=picker.value;
      return;
    }
    picker.value=picker.dataset.previousAccountValue??(picker.id==='new-account'?'':'Holdings');
    openAddWatchlistAccount(picker);
  });
}
accountForm.addEventListener('submit',async event=>{
  event.preventDefault();
  const submit=event.submitter||accountForm.querySelector('[type="submit"]');
  if(submit.disabled)return;
  const origin=accountOrigin;
  const status=$('#watchlist-account-status');
  submit.disabled=true;
  cancelAccount.disabled=true;
  const addAccount=Boolean(origin)||filterCreateAccount.checked;
  const name=$('#watchlist-account-name').value;
  status.textContent=addAccount?'Saving account…':'Saving filter…';
  try{
    const criteria=addAccount?{name}:{
      name,ticker:$('#screener-filter-ticker').value.trim(),peak:$('#screener-filter-tier').value,
      account:$('#screener-filter-account').value,holdings_only:$('#screener-filter-holdings').checked
    };
    const response=await fetch('/options/api/watchlist/'+(addAccount?'accounts':'filters'),{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(criteria)
    });
    const data=await response.json();
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Could not save changes.');
    if(addAccount)updateCustomAccounts(data.custom_accounts);
    else updateSavedScreenerFilters(data.saved_filters);
    if(origin){
      origin.value=origin.id==='new-account'?data.account:'account:'+data.account;
      origin.dispatchEvent(new Event('change'));
    }else if(onTickerFilterCreated){
      onTickerFilterCreated(addAccount?"account:"+data.account:"preset:"+data.name);
    }else if(screenerFilter.open){
      const value=addAccount?'account:'+data.account:'preset:'+data.name;
      const choice=screenerFilterChoices().find(input=>input.value===value);
      choice.checked=true;
      choice.dispatchEvent(new Event('change',{bubbles:true}));
    }
    accountDialog.close();
  }catch(error){
    status.textContent=error.message;
  }finally{
    submit.disabled=false;
    cancelAccount.disabled=false;
  }
});
let appliedTickerFilters=[defaultTickerFilter];
function applyTickerFilters(values){
  appliedTickerFilters=values.length?values:['Holdings'];
  const selected=screenerFilterChoices().filter(input=>appliedTickerFilters.includes(input.value));
  const filterLabels=selected.map(input=>input.parentElement.textContent.trim());
  const filterLabel=filterLabels.length===1?filterLabels[0]:filterLabels.length+' ticker filters selected';
  screenerFilter.querySelector('summary').textContent=filterLabel;
  const headerFilter=$('#screener-holding-filter');
  headerFilter.textContent=filterLabel;
  headerFilter.title=filterLabels.join(', ');
  const preset=state.savedFilters.find(filter=>appliedTickerFilters.includes('preset:'+filter.name));
  state.activeSavedFilter=preset||null;
  state.costOnly=preset?preset.holdings_only:appliedTickerFilters.includes('Holdings');
  state.accounts=preset?(preset.account?[preset.account]:[]):
    appliedTickerFilters.filter(value=>value.startsWith('account:')).map(value=>value.slice(8));
  state.peaks=preset?(preset.peak?[preset.peak]:[]):
    appliedTickerFilters.filter(value=>Object.hasOwn(peakMeta,value));
  setMode('overview');
  loadRows({reuse:true});
}
screenerFilter.addEventListener('toggle',()=>{
  if(screenerFilter.open){
    for(const input of screenerFilterChoices())input.checked=appliedTickerFilters.includes(input.value);
  }
});
function enforceTickerSelection({target,currentTarget}){
  if(!target.checked)return;
  const broad=value=>value==='All Peaks'||value==='Holdings'||value.startsWith('preset:');
  for(const input of currentTarget.querySelectorAll("input")){
    if(input!==target&&(broad(target.value)||broad(input.value)))input.checked=false;
  }
}
screenerFilter.addEventListener('change',enforceTickerSelection);
$('#peak-filter-apply').addEventListener('click',()=>{
  applyTickerFilters(screenerFilterChoices().filter(input=>input.checked).map(input=>input.value));
  screenerFilter.open=false;
  screenerFilter.querySelector('summary').focus();
});
document.querySelectorAll('.peak-item').forEach(el=>el.addEventListener('click',()=>{
  document.querySelectorAll('.peak-item').forEach(item=>item.classList.toggle('selected',item===el));
  applyTickerFilters([el.dataset.peak]);
}));
function updateScoreMissingFilters(){state.stockScoreFilter=$('#stock-score-filter').value;state.callScoreFilter=$('#call-score-filter').value;state.mode='overview';state.selectedOnly=false;setMode('overview')}
$('#stock-score-filter').addEventListener('change',updateScoreMissingFilters);$('#call-score-filter').addEventListener('change',updateScoreMissingFilters);
const viewScroll = new Map();
function navigateDashboard(mode, {record = true} = {}) {
  if (mode === state.mode) return;
  viewScroll.set(state.mode, window.scrollY);
  if (record) {
    const url = new URL(location.href);
    if (mode === 'news') url.searchParams.set('view', 'news');
    else url.searchParams.delete('view');
    url.hash = '';
    history.pushState(null, '', url);
  }
  setMode(mode);
  requestAnimationFrame(() => window.scrollTo(0, viewScroll.get(mode) || 0));
}
document.querySelectorAll('.nav-item').forEach(el=>el.addEventListener('click',()=>navigateDashboard(el.dataset.filter||'overview')));
window.addEventListener('popstate', () => navigateDashboard(
  new URLSearchParams(location.search).get('view') === 'news' ? 'news' : 'overview', {record:false}
));
$('#refresh-news').addEventListener('click',()=>loadNews());
$('#summarize-news').addEventListener('click',()=>{void summarizeFilteredNews()});
$('#scan-news').addEventListener('click',()=>scanNews());$('#add-news-url').addEventListener('click',addNewsUrl);$('#paste-news-content').addEventListener('click',openPasteNewsModal);$('#paste-news-form').addEventListener('submit',submitPastedNews);$('#dedupe-news').addEventListener('click',deduplicateNews);$('#build-topic-filters').addEventListener('click',buildNewsTopicFilters);$('#rank-news-relevance').addEventListener('click',rankNewsRelevance);$('#news-search-form').addEventListener('submit',event=>{event.preventDefault();const query=$('#news-search').value.trim();if(query)scanNews(query)});$('#news-peak').addEventListener('change',()=>loadNews());$('#news-story-range').addEventListener('change',()=>loadNews());let newsSearchTimer;$('#news-search').addEventListener('input',()=>{clearTimeout(newsSearchTimer);newsSearchTimer=setTimeout(()=>loadNews({quiet:true}),220)});
$('#analysis-read-btn').addEventListener('click',toggleAnalysisSpeech);$('#analysis-stop-btn').addEventListener('click',()=>stopAnalysisSpeech());
$('#analysis-mp3-btn').addEventListener('click',createAnalysisPodcast);$('#analysis-copy-transcript').addEventListener('click',copyAnalysisPodcastTranscript);$('#youtube-publish-btn').addEventListener('click',publishAnalysisToYouTube);$('#youtube-series').addEventListener('change',()=>{if(!activeNewsStory)return;const field=$('#youtube-video-title'),current=field.value,separator=current.indexOf(' | '),headline=separator>=0?current.slice(separator+3).trim():activeNewsStory.title;field.value=youtubeTitleForTheme(headline,$('#youtube-series').value)});$('#youtube-review-confirm').addEventListener('change',updateYouTubePublishButton);
$('#news-items').addEventListener('click',event=>{const button=event.target.closest('[data-news-action]');if(!button)return;const card=button.closest('.news-item');if(!card)return;if(button.dataset.newsAction==='fact-check'){
  const story=topicMapStories.find(item=>item.url===card.dataset.newsUrl);
  if(story&&!story.fact_check)void checkNewsStories([story]);
  return;
}if(button.dataset.newsAction==='read')toggleNewsSpeech(card);else if(button.dataset.newsAction==='stop')stopNewsSpeech();else if(button.dataset.newsAction==='analyze')analyzeNewsStory(card,button);else if(button.dataset.newsAction==='publish')publishNewsStory(card,button);else if(button.dataset.newsAction==='republish')republishNewsStory(card,button);else if(button.dataset.newsAction==='retry-x')unlockXRetry(card);else if(button.dataset.newsAction==='translate')translateNewsStory(card,button);else if(button.dataset.newsAction==='change-peak'){const select=card.querySelector('.news-peak-select');select.hidden=!select.hidden;if(!select.hidden)select.focus()}else if(button.dataset.newsAction==='change-topic')openNewsTopicSuggestions(card,button);else if(button.dataset.newsAction==='save-topic')changeNewsTopic(card,button);else if(button.dataset.newsAction==='change-relevance'){const select=card.querySelector('.news-relevance-select');select.hidden=!select.hidden;if(!select.hidden)select.focus()}else if(button.dataset.newsAction==='delete-story')deleteNewsStory(card,button)});
$('#news-items').addEventListener('change',event=>{
  const select=event.target.closest('.news-topic-select');
  if(!select)return;
  const custom=select.closest('.news-item').querySelector('.news-custom-topic');
  custom.hidden=select.selectedOptions[0]?.dataset.customTopic!=='true';
  if(!custom.hidden)custom.focus();
});
$('#news-items').addEventListener('change',event=>{const artwork=event.target.closest('.news-artwork-select');if(artwork){changeNewsArtworkTheme(artwork.closest('.news-item'),artwork);return}const select=event.target.closest('.news-peak-select');if(select){changeNewsPeak(select.closest('.news-item'),select);return}const relevanceSelect=event.target.closest('.news-relevance-select');if(relevanceSelect){changeNewsRelevance(relevanceSelect.closest('.news-item'),relevanceSelect);return}});$('#auto-reload').addEventListener('change',e=>setAutoReload(e.target.value));try{setAutoReload(localStorage.getItem('rhtc-options-auto-reload')||'0',false)}catch(e){setAutoReload('0',false)};$('#refresh').addEventListener('click',()=>{recentScreens.clear();loadRows({snapshot:true})});$('#review-limit').addEventListener('change',e=>{state.displayLimit=Number(e.target.value)||300;renderRows()});$('#max-spend').addEventListener('change',e=>{const spend=parseMaxSpend(e.target.value);if(Number.isFinite(spend))e.target.value=formatMaxSpend(spend);loadRows()});$('#sort').addEventListener('change',e=>{state.sort=e.target.value;loadRows({reuse:true})});
function recoverTickerReportLayout(){
  const report=$('#ticker-print-report'),detailModal=$('#detail-modal .detail-modal');
  if(!report||!detailModal)return;
  if(report.parentElement!==detailModal)detailModal.appendChild(report);
  report.classList.remove('ticker-report-detached');
  document.documentElement.classList.remove('ticker-report-detached');
  detailModal.classList.toggle('report-preview-mode',!report.hidden);
}
window.addEventListener('pageshow',recoverTickerReportLayout);recoverTickerReportLayout();
const marketTime = new Intl.DateTimeFormat('en-US',{
  timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hour12:false,
});
const marketQuoteTime = new Intl.DateTimeFormat('en-US',{
  timeZone:'America/New_York',month:'short',day:'numeric',hour:'numeric',minute:'2-digit',
});

const marketChangeFormat = new Intl.NumberFormat('en-US',{
  minimumFractionDigits:2,maximumFractionDigits:2,signDisplay:'exceptZero',
});

async function refreshMarketSnapshot(){
  $('#market-clock').textContent = marketTime.format(new Date())+' ET';
  const session = $('#market-session');
  let data = {};
  try{
    const response = await fetch('/options/api/market-snapshot',{cache:'no-store'});
    if(response.ok)data = await response.json();
  }catch{
    // Leave unavailable values visible while the next refresh retries.
  }
  const sessions = new Map([
    ['overnight', ['overnight', 'Nasdaq / NYSE Arca overnight equity session; index quotes may be stale']],
    ['premarket', ['extended', 'Premarket']],
    ['open', ['open', 'Regular session open']],
    ['postmarket', ['extended', 'After hours']],
    ['closed', ['closed', 'Market closed']],
  ]);
  const [label, description] = sessions.get(data.session) ?? ['unavailable', 'Session status unavailable'];
  session.textContent = label;
  session.title = description;
  session.closest('.market-snapshot').dataset.session = sessions.has(data.session) ? data.session : 'unavailable';
  for(const [symbol,name] of [['COMP','Nasdaq Composite'],['SPX','S&P 500'],['NYA','NYSE Composite']]){
    const value = $('#market-'+symbol.toLowerCase());
    const quote = data.indices?.[symbol];
    value.textContent = quote ? quote.price.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}) : '—';
    const change = quote?.change;
    const direction = Number.isFinite(change) ? Math.sign(Math.round(change * 100)) : 0;
    const directionLabel = direction > 0 ? 'up' : direction < 0 ? 'down' : '';
    value.dataset.direction = directionLabel;
    const points = $('#market-'+symbol.toLowerCase()+'-points');
    const percent = $('#market-'+symbol.toLowerCase()+'-percent');
    const previousClose = quote?.price - change;
    points.textContent = Number.isFinite(change) ? marketChangeFormat.format(change)+' pts' : '—';
    const changePercent = Number.isFinite(change) && previousClose > 0 ? change / previousClose * 100 : null;
    percent.textContent = Number.isFinite(changePercent) ? marketChangeFormat.format(changePercent)+'%' : '—';
    points.dataset.direction = directionLabel;
    percent.dataset.direction = Number.isFinite(changePercent) ? directionLabel : '';
    const movement = direction > 0 ? ' · Up from previous close' : direction < 0 ? ' · Down from previous close' : '';
    const stamp = quote?.trade_time_ms > 0 ? ' · '+marketQuoteTime.format(new Date(quote.trade_time_ms))+' ET' : '';
    value.title = quote ? name+' · '+quote.source+' · May be delayed'+stamp+movement : name+' · Quote unavailable';
  }
}
void refreshMarketSnapshot();
setInterval(()=>{
  if(!document.hidden)void refreshMarketSnapshot();
},60000);
initializeWatchlist();
void loadPinnedCalls();
$('#orphaned-tickers-btn').addEventListener('click',showOrphanedTickers);
$('#dashboard-logout').addEventListener('click',async()=>{try{await fetch('/options/auth/logout',{method:'POST',credentials:'same-origin'})}finally{location.replace('/options/login')}});


// Keep the guide menu fully inside the current viewport, including on narrow phones.
(()=>{
 const toggle=document.getElementById('guide-menu-toggle'),menu=document.getElementById('guide-menu');
 const guideHead=document.getElementById('guide-submenu-toggle'),guideBody=document.getElementById('guide-submenu');
 const reportHead=document.getElementById('reporting-submenu-toggle'),reportBody=document.getElementById('reporting-submenu');
 const federalHead=document.getElementById('federal-tax-submenu-toggle'),federalBody=document.getElementById('federal-tax-submenu');
 const otherHead=document.getElementById('other-reports-submenu-toggle'),otherBody=document.getElementById('other-reports-submenu');
 if(!toggle||!menu||!guideHead||!guideBody||!reportHead||!reportBody||!otherHead||!otherBody)return;
 const storageKey='rhtc-dashboard-menu-v1',original=[...menu.children],root=document.createElement('div');root.id='guide-menu-items';
 const bar=document.createElement('div');bar.className='guide-menu-editbar';bar.hidden=true;bar.innerHTML='<div class="guide-menu-editbar-copy"><strong>Customize menu</strong><span id="guide-menu-edit-hint">Select items to group, drag to reorder, or tap Rename to change a name.</span></div><div class="guide-menu-editbar-actions"><button id="guide-menu-group-selected" type="button">Group selected</button><button id="guide-menu-edit-done" type="button">Done</button></div>';
 const edit=document.createElement('button');edit.id='guide-menu-customize';edit.type='button';edit.className='guide-menu-customize';edit.textContent='Customize menu';edit.setAttribute('role','menuitem');
 const map=new Map(),native=[{key:'group:reporting',head:reportHead,body:reportBody},{key:'group:federal-tax',head:federalHead,body:federalBody},{key:'group:other-reports',head:otherHead,body:otherBody},{key:'group:documentation',head:guideHead,body:guideBody}],groupHeads=new Set(native.map(g=>g.head)),groupBodies=new Set(native.map(g=>g.body));
 const itemDefaults=new Map();
 const itemLabels=new Map();
 const keyOf=el=>el.dataset.menuKey||el.id||('link:'+el.getAttribute('href'));
 const entry=(el,key)=>{const n=document.createElement('div');n.className='guide-menu-entry';n.dataset.menuKey=key||keyOf(el);n.append(el);map.set(n.dataset.menuKey,n);itemDefaults.set(n.dataset.menuKey,el.textContent);return n};
 const nameGroup=(head,label)=>{
  head.querySelector('.guide-menu-group-title').textContent=label;
  head.setAttribute('aria-label',label);
  document.getElementById(head.dataset.menuTarget)?.setAttribute('aria-label',label);
 };
 const group=(head,body,key,label,isCustom=false)=>{
  const n=document.createElement('div');n.className='guide-menu-entry guide-menu-group'+(isCustom?' guide-menu-custom-group':'');n.dataset.menuKey=key;n.dataset.menuGroup='true';
  for(const child of [...body.children])body.append(entry(child));
  body.id=body.id||'guide-menu-submenu-'+key.replace(/[^a-z0-9]+/gi,'-');body.classList.add('guide-submenu');body.setAttribute('role','group');head.dataset.menuTarget=body.id;
  if(isCustom){head.type='button';head.className='guide-menu-parent';head.setAttribute('aria-haspopup','true');head.setAttribute('aria-expanded','false');head.innerHTML='<span></span><span class="guide-menu-chevron" aria-hidden="true">⌄</span>'}
  head.firstElementChild.classList.add('guide-menu-group-title');
  if(isCustom)nameGroup(head,label);
  n.append(head,body);map.set(key,n);return n;
 };
 menu.replaceChildren(bar,root,edit);
 for(const g of native)root.append(group(g.head,g.body,g.key,g.key));
 for(const el of original)if(!groupHeads.has(el)&&!groupBodies.has(el))root.append(entry(el));
 for(const g of native)for(const child of g.body.children)map.set(child.dataset.menuKey,child);
 const customGroup=(key,label)=>group(document.createElement('button'),document.createElement('div'),key,label,true);
 const entries=()=>[...menu.querySelectorAll('.guide-menu-entry')];
 const toolsFor=n=>{
  if(n.querySelector(':scope > .guide-menu-entry-tools'))return;
  const host=n;
  const tools=document.createElement('span');tools.className='guide-menu-entry-tools';
  const drag=document.createElement('button');drag.type='button';drag.className='guide-menu-drag';drag.textContent='⠿';drag.title='Drag to reorder or move';drag.setAttribute('aria-label','Drag to reorder or move');drag.draggable=true;tools.append(drag);
  for(const [dir,glyph] of [['up','↑'],['down','↓']]){const b=document.createElement('button');b.type='button';b.className='guide-menu-move';b.textContent=glyph;b.title='Move '+dir;b.setAttribute('aria-label','Move item '+dir);b.dataset.move=dir;tools.append(b)}
  const rename=document.createElement('button');
  rename.type='button';rename.className='guide-menu-rename';rename.textContent='Rename';
  tools.append(rename);
  if(n.dataset.menuGroup==='true'){
   const ungroup=document.createElement('button');
   ungroup.type='button';ungroup.className='guide-menu-ungroup';ungroup.textContent='Ungroup';
   tools.append(ungroup);
  }
  else{const c=document.createElement('input');c.type='checkbox';c.className='guide-menu-select';c.setAttribute('aria-label','Select menu item to group');tools.append(c)}
  host.append(tools);
 };
 const groupList=()=>[...root.children].filter(n=>n.dataset.menuGroup==='true').map(n=>({key:n.dataset.menuKey,label:n.querySelector('.guide-menu-group-title')?.textContent||n.querySelector('.guide-menu-parent span')?.textContent||'Group',native:!n.classList.contains('guide-menu-custom-group'),children:[...n.querySelector('.guide-submenu').children].map(c=>c.dataset.menuKey)}));
 const currentMenu=()=>({root:[...root.children].map(n=>n.dataset.menuKey),groups:groupList(),item_labels:Object.fromEntries(itemLabels)});
 const readLocalMenu=()=>{try{const data=JSON.parse(localStorage.getItem(storageKey)||'null');return data&&Array.isArray(data.root)&&Array.isArray(data.groups)?data:null}catch(_){return null}};
 let menuSaveQueue=Promise.resolve();
 const writeSharedMenu=data=>{
  menuSaveQueue=menuSaveQueue.catch(()=>{}).then(async()=>{
   const response=await fetch('/options/api/dashboard-menu',{method:'PUT',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
   if(!response.ok)throw new Error('Shared menu save failed');
  });
  return menuSaveQueue;
 };
 const save=()=>{const data=currentMenu();try{localStorage.setItem(storageKey,JSON.stringify(data))}catch(_){}void writeSharedMenu(data).catch(()=>{})};
 const nameItem=(key,label)=>{
  const item=map.get(key)?.firstElementChild;
  if(!item||!itemDefaults.has(key))return;
  const original=itemDefaults.get(key);
  item.textContent=label||original;
  if(item.getAttribute('href')?.split('?')[0]==='/options/trading-import'){
   item.href='/options/trading-import?'+new URLSearchParams({title:item.textContent});
  }
  if(label&&label!==original)itemLabels.set(key,label);
  else itemLabels.delete(key);
 };
 function addDefaultMenuItem(data,item,key,label){
  if(data.root.includes(item)||data.groups.some(group=>group.children?.includes(item)))return data;
  const existing=data.groups.find(group=>group.key===key||String(group.label||'').trim().toLowerCase()===label.toLowerCase());
  if(existing)return {...data,groups:data.groups.map(group=>group===existing?{...group,children:[...(group.children||[]),item]}:group)};
  return {...data,root:[...data.root,key],groups:[...data.groups,{key,label,native:true,children:[item]}]};
 }
 const restore=data=>{if(!data||!Array.isArray(data.root)||!Array.isArray(data.groups))return false;
  for(const item of ['open-ask-three-peaks','open-long-game-report','open-uncertainty-report','open-prediction-markets']){
   data=addDefaultMenuItem(data,item,'group:other-reports','Other Reports');
  }
  data=addDefaultMenuItem(data,'open-federal-tax-guideline','group:federal-tax','Federal Tax Reporting');
  const oldGuideLinks=new Set([
   'link:https://github.com/henremurr/rhtc-research/blob/main/USER_GUIDE.md',
   'link:https://github.com/henremurr/rhtc-research/edit/main/USER_GUIDE.md',
   'link:/options/api/user-guide/pdf',
   'link:/options/api/user-guide/pdf?download=true'
  ]);
  const removeOldGuideLinks=keys=>keys.filter(key=>!oldGuideLinks.has(key));
  data={...data,root:removeOldGuideLinks(data.root),groups:data.groups.map(group=>({...group,children:removeOldGuideLinks(group.children||[])}))};
  data=addDefaultMenuItem(data,'open-application-user-guide','group:documentation','Documentation');
  data=addDefaultMenuItem(data,'open-application-data-model','group:documentation','Documentation');
  data=addDefaultMenuItem(data,'open-application-use-calendar','group:documentation','Documentation');
  for(const key of itemDefaults.keys()){
   const label=data.item_labels?.[key];
   if(itemLabels.has(key)||(typeof label==='string'&&label.trim()))nameItem(key,typeof label==='string'?label.trim():'');
  }
  const keys=new Set(data.groups.map(g=>g.key));
  for(const g of [...root.children].filter(n=>n.dataset.menuGroup==='true'))if(!keys.has(g.dataset.menuKey)){for(const c of [...g.querySelector('.guide-submenu').children])root.append(c);g.remove();map.delete(g.dataset.menuKey)}
  for(const g of data.groups){
   if(map.has(g.key))continue;
   if(g.native===false)root.append(customGroup(g.key,g.label||'New group'));
   else {
    const definition=native.find(item=>item.key===g.key);
    if(definition)root.append(group(definition.head,definition.body,g.key,g.label));
   }
  }
  for(const g of data.groups){
   const head=map.get(g.key)?.querySelector('.guide-menu-parent');
   if(head&&typeof g.label==='string'&&g.label.trim())nameGroup(head,g.label);
  }
  for(const g of data.groups){const target=map.get(g.key)?.querySelector('.guide-submenu');if(target)for(const key of g.children||[]){const child=map.get(key);if(child)target.append(child)}}
  for(const key of data.root){const n=map.get(key);if(n)root.append(n)}
  for(const n of map.values())if(n.parentElement?.classList.contains('guide-submenu')&&!data.groups.some(g=>g.children?.includes(n.dataset.menuKey)))root.append(n);
  return true;
 };
 restore(readLocalMenu());
 const syncSharedMenu=async()=>{
  const localMenu=readLocalMenu();
  try{
   const response=await fetch('/options/api/dashboard-menu',{credentials:'same-origin',cache:'no-store'});
   if(!response.ok)return;
   const result=await response.json();
   if(result.menu&&restore(result.menu)){try{localStorage.setItem(storageKey,JSON.stringify(currentMenu()))}catch(_){}}
   else if(localMenu)await writeSharedMenu(localMenu);
  }catch(_){}
 };
 void syncSharedMenu();
 const editing=()=>menu.classList.contains('is-editing');
 const place=()=>{
  const rect=toggle.getBoundingClientRect(),width=menu.getBoundingClientRect().width,gap=12;
  menu.style.left=Math.max(gap,Math.min(rect.right-width,innerWidth-width-gap))+'px';
  const top=editing()?gap:Math.max(gap,Math.min(rect.bottom+8,innerHeight-menu.offsetHeight-gap));
  menu.style.top=top+'px';
  menu.style.right='auto';
 };
 const setEditing=on=>{menu.classList.toggle('is-editing',on);bar.hidden=!on;edit.hidden=on;if(on)entries().forEach(toolsFor);requestAnimationFrame(place)};
 const collapse=()=>menu.querySelectorAll('.guide-menu-parent').forEach(h=>{const b=document.getElementById(h.dataset.menuTarget);if(b)b.hidden=true;h.setAttribute('aria-expanded','false')});
 const close=()=>{menu.hidden=true;toggle.setAttribute('aria-expanded','false');collapse();if(editing())setEditing(false)};
 const renameDialog=document.createElement('dialog');
 renameDialog.className='guide-menu-rename-dialog';
 renameDialog.setAttribute('aria-labelledby','guide-menu-rename-title');
 renameDialog.innerHTML='<form method="dialog"><label id="guide-menu-rename-title" for="guide-menu-rename-input">Rename group</label><input id="guide-menu-rename-input" maxlength="300" required autofocus><div class="guide-menu-editbar-actions"><button type="button">Cancel</button><button type="submit">Rename</button></div></form>';
 menu.append(renameDialog);
 const renameInput=renameDialog.querySelector('input');
 let renameEntry=null;
 const openRename=entry=>{
  if(renameDialog.open)return;
  renameEntry=entry;
  const isGroup=entry.dataset.menuGroup==='true';
  renameDialog.querySelector('label').textContent=isGroup?'Rename group':'Rename menu item';
  renameInput.value=isGroup?entry.firstElementChild.querySelector('.guide-menu-group-title').textContent:entry.firstElementChild.textContent;
  renameDialog.showModal();
  renameInput.select();
 };
 renameDialog.querySelector('[type="button"]').addEventListener('click',()=>renameDialog.close());
 renameDialog.addEventListener('keydown',e=>{if(e.key==='Escape')e.stopPropagation()});
 renameDialog.addEventListener('submit',e=>{
  e.preventDefault();
  const label=renameInput.value.trim();
  if(!label){renameInput.value='';renameInput.reportValidity();return}
  if(renameEntry.dataset.menuGroup==='true')nameGroup(renameEntry.firstElementChild,label);
  else nameItem(renameEntry.dataset.menuKey,label);
  save();
  renameDialog.close();
 });
 edit.addEventListener('click',e=>{e.stopPropagation();setEditing(true)});
 document.getElementById('guide-menu-edit-done').addEventListener('click',e=>{e.stopPropagation();setEditing(false);save()});
 document.getElementById('guide-menu-group-selected').addEventListener('click',e=>{
  e.stopPropagation();const picked=entries().filter(n=>n.dataset.menuGroup!=='true'&&n.querySelector(':scope > .guide-menu-entry-tools .guide-menu-select')?.checked);
  if(picked.length<2){document.getElementById('guide-menu-edit-hint').textContent='Select at least two items to create a group.';return}
  const name=prompt('Name this menu group:');if(!name?.trim())return;const key='group:custom:'+Date.now().toString(36),g=customGroup(key,name.trim()),body=g.querySelector('.guide-submenu');
  picked.forEach(n=>{n.querySelector('.guide-menu-select').checked=false;body.append(n)});root.append(g);entries().forEach(toolsFor);save();requestAnimationFrame(place);
 });
 toggle.addEventListener('click',e=>{e.stopPropagation();const open=menu.hidden;menu.hidden=!open;toggle.setAttribute('aria-expanded',String(open));if(open){collapse();requestAnimationFrame(place)}});
 menu.addEventListener('click',e=>{
  const rename=e.target.closest('.guide-menu-rename');
  if(editing()&&rename){
   openRename(rename.closest('.guide-menu-entry'));
   return;
  }
  const ungroup=e.target.closest('.guide-menu-ungroup');if(ungroup){e.stopPropagation();const g=ungroup.closest('.guide-menu-group'),parent=g.parentElement;for(const child of [...g.querySelector('.guide-submenu').children])parent.insertBefore(child,g);g.remove();map.delete(g.dataset.menuKey);save();requestAnimationFrame(place);return}
  const move=e.target.closest('.guide-menu-move');if(move){e.stopPropagation();const n=move.closest('.guide-menu-entry'),siblings=[...n.parentElement.children].filter(child=>child.classList.contains('guide-menu-entry')),i=siblings.indexOf(n),target=move.dataset.move==='up'?siblings[i-1]:siblings[i+1];if(target)n.parentElement.insertBefore(n,move.dataset.move==='up'?target:target.nextElementSibling);save();requestAnimationFrame(place);return}
  const head=e.target.closest('.guide-menu-parent');if(head){e.stopPropagation();if(editing()&&e.target.closest('.guide-menu-entry-tools'))return;const body=document.getElementById(head.dataset.menuTarget);if(!body)return;const open=body.hidden;body.hidden=!open;head.setAttribute('aria-expanded',String(open));requestAnimationFrame(place);return}
  if(e.target.closest('#open-earnings-report')){close();void showEarningsReport();return}
  if(e.target.closest('a')||e.target.closest('#infra-audit-btn')||e.target.closest('#orphaned-tickers-btn')||e.target.closest('#open-trade-report')||e.target.closest('#open-tax-lot-report')||e.target.closest('#open-weekly-income-report')||e.target.closest('#open-ticker-tax-lot-report'))close();
 });
 let dragged=null;
 menu.addEventListener('dragstart',e=>{const h=e.target.closest('.guide-menu-drag');if(!editing()||!h){e.preventDefault();return}dragged=h.closest('.guide-menu-entry');e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',dragged.dataset.menuKey);dragged.classList.add('is-dragging')});
 menu.addEventListener('dragend',()=>{dragged?.classList.remove('is-dragging');dragged=null;menu.querySelectorAll('.drop-before,.drop-after,.drop-into').forEach(n=>n.classList.remove('drop-before','drop-after','drop-into'))});
 menu.addEventListener('dragover',e=>{if(!editing()||!dragged)return;const t=e.target.closest('.guide-menu-entry,.guide-submenu,#guide-menu-items');if(!t||t===dragged||dragged.contains(t))return;e.preventDefault();menu.querySelectorAll('.drop-before,.drop-after,.drop-into').forEach(n=>n.classList.remove('drop-before','drop-after','drop-into'));if(t.classList.contains('guide-menu-group')&&e.target.closest('.guide-menu-parent'))t.classList.add('drop-into');else if(t.classList.contains('guide-menu-entry'))t.classList.add(e.clientY<t.getBoundingClientRect().top+t.offsetHeight/2?'drop-before':'drop-after')});
 menu.addEventListener('drop',e=>{if(!editing()||!dragged)return;const t=e.target.closest('.guide-menu-entry,.guide-submenu,#guide-menu-items');if(!t||t===dragged||dragged.contains(t))return;e.preventDefault();if(t.classList.contains('guide-menu-group')&&dragged.dataset.menuGroup!=='true')t.querySelector('.guide-submenu').append(dragged);else if(t.classList.contains('guide-submenu')||t.id==='guide-menu-items')t.append(dragged);else{const before=e.clientY<t.getBoundingClientRect().top+t.offsetHeight/2?t:(t.nextElementSibling===dragged?dragged.nextElementSibling:t.nextElementSibling);t.parentElement.insertBefore(dragged,before)}save();requestAnimationFrame(place)});
 menu.addEventListener('change',e=>{if(e.target.matches('.guide-menu-select')){const count=menu.querySelectorAll('.guide-menu-select:checked').length;document.getElementById('guide-menu-edit-hint').textContent=count?count+' selected. Choose “Group selected” to combine them.':'Select items to group, drag to reorder, or tap Rename to change a name.'}});
 document.addEventListener('click',e=>{if(!e.target.closest('.guide-menu-wrap'))close()});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'){close();toggle.focus()}});
 window.addEventListener('resize',()=>{if(!menu.hidden)place()});
})();

if(new URLSearchParams(location.search).get("youtube")==="connected"){const notice=document.createElement("div");notice.setAttribute("role","status");notice.style.cssText="padding:16px;background:#174b35;color:white;text-align:center";notice.textContent="YouTube connected. You can now publish a reviewed video from the dashboard.";document.body.prepend(notice);const u=new URL(location.href);u.searchParams.delete("youtube");history.replaceState(null,"",u.pathname+u.search+u.hash);}

if(new URLSearchParams(location.search).get("view")==="news")setMode("news");

// The dashboard document is loaded anew after sign-in.
void refreshYouTubeStatus();
window.addEventListener('pageshow',event=>{if(event.persisted)void refreshYouTubeStatus()});


(() => {
  const dialog=$('#ask-workspace');
  const frames=$('#ask-workspace-frames');
  const expand=$('#ask-expand');
  function setExpanded(active){
    dialog.classList.toggle('is-fullscreen',active);
    expand.setAttribute('aria-pressed',String(active));
    expand.textContent=active?'Exit full screen':'Full screen';
  }
  expand.addEventListener('click',()=>setExpanded(!dialog.classList.contains('is-fullscreen')));
  dialog.addEventListener('close',()=>setExpanded(false));
  const askPath='/options/ask-three-peaks';
  let activeFrame=null;
  let opener=null;

  document.addEventListener('click',event=>{
    const anchor=event.target.closest('a[href]');
    if(!anchor||event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||
       event.shiftKey||event.altKey||anchor.download||anchor.target==='_blank')return;
    const url=new URL(anchor.href);
    if(url.origin!==location.origin||url.pathname!==askPath)return;
    event.preventDefault();
    opener=anchor;
    const key=url.searchParams.has('context')?'context':'general';
    const request=url.pathname+url.search;
    let frame=frames.querySelector(`iframe[data-slot="${key}"]`);
    if(frame&&frame.dataset.request!==request){
      frame.remove();
      frame=null;
    }
    if(!frame){
      frame=document.createElement('iframe');
      frame.title='Ask Three Peaks';
      frame.dataset.slot=key;
      frame.dataset.request=request;
      url.searchParams.set('embedded','1');
      frame.src=url.href;
      frames.append(frame);
    }
    for(const child of frames.children)child.hidden=child!==frame;
    activeFrame=frame;
    if(!dialog.open)dialog.showModal();
  });

  dialog.addEventListener('close',()=>{
    if(opener?.isConnected&&opener.getClientRects().length)opener.focus({preventScroll:true});
  });
  window.addEventListener('message',event=>{
    if(event.origin!==location.origin)return;
    if(event.data?.type==='rhtc:analysis' && Array.from(frames.children).some(frame=>frame.contentWindow===event.source)){
      document.getElementById('analysis-warning').hidden=!event.data.credits;
      return;
    }
    if(event.source!==activeFrame?.contentWindow||!dialog.open)return;
    if(event.data?.type==='rhtc:ask-close')dialog.close();
    if(event.data?.type==='rhtc:ask-suggestions'){
      dialog.close();
      navigateDashboard('overview');
      document.dispatchEvent(new Event('rhtc:show-suggestions'));
    }
  });
})();


function openIndustryAccount(symbols, onAdded){
  const dialog=$('#industry-dialog'), form=$('#industry-form');
  const destination=$('#industry-destination'), name=$('#industry-name'), result=$('#industry-result');
  const submit=form.querySelector('[type="submit"]'), cancel=form.querySelector('[type="button"]');
  form.reset();
  destination.innerHTML=accountOptions('');
  destination.options[0].text='Choose account';
  destination.add(new Option('Create new account…', ':add-account'),1);
  destination.onchange=()=>{
    const create=destination.value===':add-account';
    $('#industry-create').hidden=!create;
    name.required=create;
    if(create)name.focus();
  };
  destination.onchange();
  $('#industry-symbols').textContent=symbols.length+' displayed · '+symbols.join(', ');
  result.textContent='';
  cancel.textContent='Cancel';
  cancel.onclick=()=>dialog.close();
  dialog.oncancel=event=>{if(cancel.disabled)event.preventDefault()};
  submit.disabled=destination.disabled=name.disabled=false;
  form.onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled)return;
    const create=destination.value===':add-account';
    const account=create?name.value.trim():destination.value;
    if(!account){result.textContent='Enter an account name.';return}
    submit.disabled=cancel.disabled=destination.disabled=name.disabled=true;
    result.textContent='Checking last trade prices…';
    try{
      const response=await fetch('/options/api/watchlist/industry-holdings',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({name:account,create,symbols})
      });
      const data=await response.json();
      if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Unable to add holdings.');
      const added=Object.entries(data.added);
      result.textContent=[
        added.length?'Added '+added.length+' to '+data.account+' · 100 shares each':'No entries added.',
        ...added.map(([symbol,price])=>symbol+' · $'+price),
        data.existing.length?'Already in account · '+data.existing.join(', '):'',
        data.unavailable.length?'No usable last trade · '+data.unavailable.join(', '):''
      ].filter(Boolean).join('\n');
      cancel.textContent='Done';
      if(added.length){
        await initializeWatchlist();
        if(onAdded) await onAdded();
        else renderNewsTopicMap(topicMapStories);
        loadRows({reuse:false});
      }
    }catch(error){
      result.textContent=error.message;
      submit.disabled=destination.disabled=name.disabled=false;
    }finally{cancel.disabled=false}
  };
  dialog.showModal();
}

function unmatchedStories(){
  return new Map(topicMapStories.filter(s=>s.url&&!s.tickers?.length).map(s=>[s.url,s]));
}

async function assignStoryPeaks(urls,peak,save){
  const response=await fetch('/options/api/news/unmatched-peaks',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls,peak,save})
  });
  if(!response.ok)throw Error('Unable to assign Peaks. Refresh the feed and try again.');
  return (await response.json()).assignments;
}

async function reviewUnmatched(assign){
  const dialog=$('#unmatched-dialog'),filter=$('#unmatched-filter'),target=$('#unmatched-target');
  const rows=$('#unmatched-rows'),count=$('#unmatched-count'),close=$('#unmatched-close');
  const save=$('#unmatched-save'),analyze=$('#unmatched-analyze'),remove=$('#unmatched-delete');
  const all=$('#unmatched-all'),none=$('#unmatched-none');
  const rank=$('#unmatched-relevance'),change=$('#unmatched-change');
  rank.value='';
  rank.hidden=change.hidden=assign;
  rank.onchange=sync;
  let stories=unmatchedStories();
  const selected=new Set();
  const labels=new Map([['AI/I','AI/I'],['EFM/I','EFM/I'],['DS/I','DS/I'],['Other','Outside the Peaks']]);
  labels.set('Cross-Peak','Cross-Peak');
  target.replaceChildren(assign?new Option('Automatic','auto'):new Option('Choose peak',''),
    ...[...labels].map(([key,label])=>new Option(label,key)));
  const current=s=>s.peak||'Other';
  const rankFilter=$('#unmatched-rank-filter');
  const relevanceOf=({relevance_score:score})=>score==null?'Unranked':score>=4?'High':score>=2?'Medium':'Low';
  function updateRanks(){
    const withinPeak=entries.filter(s=>!filter.value||current(s)===filter.value);
    const prior=rankFilter.value;
    rankFilter.replaceChildren(new Option('All relevance · '+withinPeak.length,''),
      ...['High','Medium','Low','Unranked'].map(level=>
        new Option(level+' · '+withinPeak.filter(s=>relevanceOf(s)===level).length,level)));
    rankFilter.value=prior;
  }
  let entries=[...stories.values()];
  function updatePeaks(){
    const prior=filter.value;
  filter.replaceChildren(new Option('All Peaks · '+entries.length,''),
    ...[...labels].map(([key,label])=>new Option(label+' · '+entries.filter(s=>current(s)===key).length,key)));
    filter.value=prior;
  }
  filter.value='';
  updatePeaks();
  $('#unmatched-title').textContent=assign?'Assign Peaks':'Analyze or delete unmatched stories';
  $('#unmatched-help').textContent=assign?
    'Automatic checks stories marked Other or blank for Peak keywords. Arrows show proposed changes. Choose a specific Peak to override the selected stories.':
    'Select stories to find ticker matches, change peak or relevance, or permanently delete them. Automatic restores calculated rankings. Published stories cannot be deleted.';
  save.textContent=assign?'Save assignments':'Change peak';
  analyze.hidden=remove.hidden=assign;
  let visible=[],suggestions={},busy=assign;
  function sync(){
    count.textContent=selected.size+' of '+visible.length+' selected';
    all.disabled=busy||selected.size===visible.length;
    save.disabled=busy||!selected.size||!target.value;
    none.disabled=analyze.disabled=remove.disabled=busy||!selected.size;
    filter.disabled=rankFilter.disabled=target.disabled=rank.disabled=busy;
    change.disabled=busy||!selected.size||!rank.value;
  }
  function draw(){
    visible=entries.filter(s=>(!filter.value||current(s)===filter.value)&&
      (!rankFilter.value||relevanceOf(s)===rankFilter.value));
    rows.replaceChildren(...visible.map(story=>{
      const label=document.createElement('label'),box=document.createElement('input');
      label.style.cssText='display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid #445364';
      box.type='checkbox';
      box.style.cssText='flex:0 0 18px;width:18px;height:18px';
      box.checked=selected.has(story.url);
      box.onchange=()=>{
        if(box.checked)selected.add(story.url);else selected.delete(story.url);
        sync();
      };
      const next=target.value==='auto'?suggestions[story.url]:target.value;
      const change=assign&&next&&next!==current(story)?' → '+labels.get(next):'';
      const relevance=relevanceOf(story);
      label.append(box,(labels.get(current(story))||current(story))+change+' · '+relevance+' · '+story.title);
      return label;
    }));
    rows.scrollTop=0;
    sync();
  }
  rankFilter.value='';
  updateRanks();
  filter.onchange=()=>{selected.clear();updateRanks();draw()};
  rankFilter.onchange=()=>{selected.clear();draw()};
  target.onchange=assign?draw:sync;
  all.onclick=()=>{visible.forEach(s=>selected.add(s.url));draw()};
  none.onclick=()=>{selected.clear();draw()};
  const closeHandler=()=>dialog.close();
  close.onclick=closeHandler;
  dialog.oncancel=event=>event.preventDefault();
  const active=()=>dialog.open&&close.onclick===closeHandler;
  function lock(value){
    busy=rows.inert=value;
    sync();
  }
  function refresh(message){
    if(!active())return;
    const top=rows.scrollTop,outer=dialog.scrollTop;
    stories=unmatchedStories();
    entries=[...stories.values()];
    selected.clear();
    rank.value='';
    if(!assign)target.value='';
    updatePeaks();
    updateRanks();
    lock(false);
    draw();
    rows.scrollTop=top;
    dialog.scrollTop=outer;
    count.textContent+=' · '+message;
  }
  const valid=()=>{
    const latest=unmatchedStories();
    if([...selected].every(url=>latest.get(url)===stories.get(url)))return true;
    refresh('News changed. Review the updated list.');
    return false;
  };
  analyze.onclick=()=>{
    if(!valid())return;
    discoverStories(new Map([...selected].map(url=>[url,stories.get(url)])),
      ()=>refresh('Ticker matches applied.'));
  };
  change.onclick=async()=>{
    if(busy||!selected.size||!rank.value||!valid())return;
    const urls=[...selected],relevance=rank.value;
    busy=true;
    rows.inert=true;
    sync();
    count.textContent='Updating '+urls.length+'…';
    try{
      const response=await fetch('/options/api/news/relevance/bulk',{
        method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({urls,relevance})
      });
      const data=await response.json();
      if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'Could not update relevance.');
      await loadNews({quiet:true});
      refresh('Relevance set to '+relevance+' for '+data.updated+' '+(data.updated===1?'story':'stories')+'.');
    }catch(error){
      if(close.onclick!==closeHandler||!dialog.open){toast(error.message);return}
      busy=false;
      rows.inert=false;
      sync();
      count.textContent=error.message;
    }
  };
  remove.onclick=async()=>{
    if(!valid())return;
    lock(true);
    const message=await cleanupNewsStories('selected','selected unmatched',[...selected]);
    if(message)refresh(message);
    else if(active())lock(false);
  };
  save.onclick=async()=>{
    if(busy||!selected.size||!target.value||!valid())return;
    const urls=[...selected],peak=target.value;
    lock(true);
    try{
      const changes=await assignStoryPeaks(urls,peak,true);
      for(const [url,value] of Object.entries(changes))stories.get(url).peak=value;
      if($('#news-peak').value==='All')renderNewsTopicMap(topicMapStories);
      else await loadNews({quiet:true});
      for(const url of urls)delete suggestions[url];
      refresh('Peak assignments changed: '+Object.keys(changes).length);
    }catch(error){
      if(active()){lock(false);count.textContent=error.message}
    }
  };
  rows.inert=false;
  rows.replaceChildren();
  sync();
  dialog.showModal();
  if(assign&&entries.length){
    count.textContent='Checking Peaks…';
    try{suggestions=await assignStoryPeaks([...stories.keys()],'auto',false)}
    catch(error){
      if(active())count.textContent=error.message;
      return;
    }
    if(!dialog.open||close.onclick!==closeHandler)return;
  }
  busy=false;
  draw();
}

$('#news-assign-peaks').onclick=()=>reviewUnmatched(true);
$('#news-discover').onclick=()=>reviewUnmatched(false);

async function discoverStories(stories,onApplied){
  const dialog=$('#discovery-dialog'),status=$('#discovery-status'),results=$('#discovery-results');
  const apply=$('#discovery-apply'),controller=new AbortController();
  const urls=[...stories.keys()],matches=[];
  results.replaceChildren();
  const selectAll=$('#discovery-select-all'),deselectAll=$('#discovery-deselect-all');
  apply.disabled=selectAll.disabled=deselectAll.disabled=true;
  $('#discovery-close').onclick=()=>dialog.close();
  dialog.onclose=()=>controller.abort();
  dialog.showModal();
  try{
    for(let i=0;i<urls.length;i+=400){
      status.textContent='Checking company names · '+i+' of '+urls.length+' stories';
      const response=await fetch('/options/api/news/discover',{method:'POST',signal:controller.signal,
        headers:{'Content-Type':'application/json'},body:JSON.stringify(urls.slice(i,i+400))});
      if(!response.ok)throw Error(response.status===429?'SEC daily request limit reached.':'Company lookup unavailable. Try again later.');
      matches.push(...await response.json());
    }
    if(controller.signal.aborted)return;
    matches.sort((a,b)=>a.ticker.localeCompare(b.ticker));
    const selected=new Set(),checks=[];
    function syncSelection(){
      status.textContent=matches.length+' possible matches across '+urls.length+' unmatched stories. '+selected.size+' selected.';
      apply.disabled=deselectAll.disabled=!selected.size;
      selectAll.disabled=selected.size===matches.length;
    }
    function setAll(checked){
      selected.clear();
      checks.forEach((check,index)=>{
        check.checked=checked;
        if(checked)selected.add(matches[index]);
      });
      syncSelection();
    }
    selectAll.onclick=()=>setAll(true);
    deselectAll.onclick=()=>setAll(false);
    for(const match of matches){
      const label=document.createElement('label'),check=document.createElement('input');
      label.style.cssText='display:block;padding:10px 0;border-bottom:1px solid #445364';
      check.type='checkbox';
      check.onchange=()=>{
        if(check.checked)selected.add(match);else selected.delete(match);
        syncSelection();
      };
      checks.push(check);
      label.append(check,' '+match.ticker+' · '+match.company+' · matched “'+match.reason+'”',
        document.createElement('br'),stories.get(match.url).title);
      results.append(label);
    }
    syncSelection();
    apply.onclick=()=>{
      for(const match of selected){
        const story=stories.get(match.url);
        (story.tickers??=[]).push(match.ticker);
      }
      dialog.close();
      selectedNewsIndustries.clear();
      selectedNewsGroups.clear();
      topicMapMode='map';
      renderNewsTopicMap(topicMapStories);
      onApplied();
    };
  }catch(error){
    if(!controller.signal.aborted)status.textContent=error.message;
  }
};

// Rank the same midpoint income shown in the screener, using free lots per account.
function bestDailyPin(rows,holdings){
  const calls=rows.flatMap(row=>[row,...(row.alternative_calls||[])]).filter(call=>
    !call.error && call.expiry && [call.price,call.bid,call.ask,call.strike,call.dte].every(Number.isFinite));
  if(!calls.length)return null;
  let best=null;
  for(const holding of holdings){
    const quantity=coveredCallAvailability(holding).available;
    const recorded=recordedCallRows({symbol:holding.symbol},[holding]);
    for(const {call} of eligibleHoldingCalls(calls,holding,calls[0],0,0)){
      if(recorded.some(r=>r.expiry===call.expiry&&r.strike===call.strike))continue;
      const daily=incomePerDte(call,incomeForRow(call,quantity));
      if(daily>0&&(!best||daily>best.daily)){
        best={daily,pin:{account:holding.account,expiry:call.expiry,strike:call.strike}};
      }
    }
  }
  return best?.pin??null;
}

function bulkPinRows(data){
  if(data.source==='demo')throw Error('Demo quotes');
  if(!Array.isArray(data.rows))throw Error('Invalid option chain');
  return data.rows.filter(row=>{
    if(!row.error)return true;
    if(/^No (listed expiration|standard call found) in .* DTE window$/.test(row.error))return false;
    throw Error('Option data unavailable');
  });
}

$('#pin-best-btn').onclick=async function(){
  if(this.disabled||state.mode==='history')return;
  const status=$('#pin-best-status');
  const targets=new Map();
  for(const row of displayedScreenerRows){
    if(targets.has(row.symbol)||row.symbol==='CASH')continue;
    const holdings=state.watchlist.filter(h=>h.symbol===row.symbol&&h.account&&h.share_price>0&&
      matchesScreenerAccounts(h,row.screenerAccounts??state.accounts)&&coveredCallAvailability(h).available>0);
    targets.set(row.symbol,holdings);
  }
  let saved=0,skipped=0,existing=0,uncovered=0;
  const failed=[];
  this.disabled=true;
  try{
    for(const [symbol,holdings] of targets){
      status.textContent='Checking '+symbol+' · '+(saved+skipped+failed.length+1)+' of '+targets.size;
      if(holdings.some(h=>pinnedCalls.has(symbol+':'+h.account))){existing++;skipped++;continue;}
      if(!holdings.length){uncovered++;skipped++;continue;}
      try{
        const key=encodeURIComponent(symbol);
        const chain=await fetch('/options/api/chain/'+key+'?all_calls=true',{cache:'no-store'});
        if(!chain.ok)throw Error('Option chain HTTP '+chain.status);
        const rows=bulkPinRows(await chain.json());
        const pin=bestDailyPin(rows,holdings);
        if(!pin){skipped++;continue;}
        const pinKey=symbol+':'+pin.account;
        if(pinnedCalls.has(pinKey)){existing++;skipped++;continue;}
        const response=await fetch('/options/api/pinned-calls/'+key+'?only_if_absent=true',{
          method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(pin)
        });
        if(response.status===409){existing++;skipped++;continue;}
        if(!response.ok)throw Error('Save HTTP '+response.status);
        pinnedCalls.set(pinKey,await response.json());
        updatedPins.add(pinKey);
        saved++;
      }catch(error){failed.push(symbol+' ('+error.message+')');}
    }
    if(saved)await refreshPinnedQuotes();
    status.textContent='New pins '+saved+' · Already pinned '+existing+' · No available shares or cost '+uncovered+' · No eligible call '+(skipped-existing-uncovered)+
      (failed.length?' · Failed '+failed.join(', '):'');
  }finally{this.disabled=false;}
};
