
'use strict';
let signingIn = false;
async function marketFetch(url, options) {
  const response = await fetch(url, options);
  if (response.status !== 401 || options?.signal?.aborted) return response;
  if (!signingIn) {
    signingIn = true;
    const view = heatMode ? '#heat-map' : location.hash === '#research-briefing' ? '#research-briefing' : '';
    location.replace('/options/login?next=' + encodeURIComponent('/options/prediction-markets' + view));
  }
  throw Error('Please sign in again to view prediction markets.');
}

const footer=document.querySelector('.float');
function resizeFooter(){document.documentElement.style.setProperty('--footer-height',footer.getBoundingClientRect().height+'px');}
if(window.ResizeObserver)new ResizeObserver(resizeFooter).observe(footer);
window.addEventListener('resize',resizeFooter);resizeFooter();
const el=id=>document.getElementById(id),pageSize=50;let offset=0,total=0,serial=0,deduplicate=false,activeRequest,lastResultsKey='',refreshPosting=false;
function line(parent,label,value){if(value===null||value===undefined||value===''||Array.isArray(value)&&!value.length)return;const p=document.createElement('p'),b=document.createElement('strong');b.textContent=label+': ';p.append(b,document.createTextNode(String(value)));parent.append(p)}
const pct=n=>Number.isFinite(n)?(n*100).toFixed(1)+'%':'Unavailable';
const expanded=new Set(),confirmedExclusions=[];
const stopWords=new Set('a an the will would could should is are was were be been being of to in on at by for and or with from as this that it'.split(' '));
function titleWords(title){return new Set((String(title||'').normalize('NFKC').toLowerCase().match(/[\p{L}\p{N}]+/gu)||[]).filter(w=>!stopWords.has(w)));}
function locallyExcluded(title){const candidate=titleWords(title);return confirmedExclusions.some(seed=>seed.size&&5*[...seed].filter(w=>candidate.has(w)).length>=4*seed.size);}
async function excludeMarket(m,button){
  if(!window.confirm('Permanently delete this contract and contracts matching at least 80% of its meaningful title words from both providers? Future matches will also be excluded.\n\n'+m.title))return;
  button.disabled=true;
  try{
    const response=await marketFetch('/options/api/prediction-markets/exclude',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:m.title,confirm:true})});
    if(!response.ok)throw Error('Exclusion request failed ('+response.status+')');
    await response.json();
    confirmedExclusions.push(titleWords(m.title));
    const heatTileKey = button.closest('article')?.dataset.heatTileKey;
    if (heatTileKey) {
      excludedHeatTiles.add(heatTileKey);
      selectedTiles.delete(heatTileKey);
    }
    const cards=document.querySelectorAll('#rows article, #heat-selected-rows article');
    for (const card of cards) {
      if (!locallyExcluded(card.dataset.marketTitle)) continue;
      if (card.dataset.heatTileKey) {
        excludedHeatTiles.add(card.dataset.heatTileKey);
        selectedTiles.delete(card.dataset.heatTileKey);
      }
      card.remove();
    }
    if (heatMode) {
      updateSelectedListStatus();
      loadHeatMap();
      return;
    }
    if(activeRequest){++serial;activeRequest.abort();activeRequest=null;}
    el('status').textContent='Excluded from results. Database cleanup is queued.';
    // The next regular reload obtains the authoritative count and fills the page.
    // Do not start a separate status-polling loop for every deletion.
  }catch(e){
    el(button.closest('#heat-selected') ? 'heat-list-status' : 'status').textContent=e.message;
    button.disabled=false;
  }
}
const heatGrid = el('heat-map'), heatProgress = el('heat-progress');
let heatMode = false, heatTiles = [], selectedListRequest;
let heatFilters = '';
const selectedTiles = new Set(), excludedHeatTiles = new Set(), selectedMarkets = new Map();
const generateSelected = el('generate-selected'), selectedSection = el('heat-selected');
const tileKey = tile => JSON.stringify(tile.slice(0, 2));

function updateSelectionControls() {
  el('heat-selection-status').textContent = selectedTiles.size.toLocaleString() + ' contracts selected';
  generateSelected.disabled = heatGrid.hidden || !selectedTiles.size;
  generateSelected.textContent = 'List selected contracts (' + selectedTiles.size.toLocaleString() + ')';
}

function clearSelectedList() {
  selectedListRequest?.abort();
  selectedListRequest = null;
  selectedSection.hidden = true;
  selectedMarkets.clear();
  el('heat-briefing').hidden = true;
  el('heat-briefing-content').replaceChildren();
  el('heat-selected-rows').replaceChildren();
}

function drawHeatMap() {
  const cards = heatTiles.map((tile,index) => {
    const [provider,id,yes,volume,variants] = tile;
    const label = tile[5];
    const button = document.createElement('button');
    button.type = 'button';
    const valid = Number.isFinite(yes) && yes >= 0 && yes <= 1;
    const rgb = valid ? [28,33,39].map((v,i) => Math.round(v+([120,96,44][i]-v)*yes)) : [43,46,53];
    button.style.backgroundColor = 'rgb('+rgb.join(',')+')';
    function add(tag,text) {
      const part = document.createElement(tag);
      part.textContent = text;
      button.append(part);
      return part;
    }
    const venue = provider === 'kalshi' ? 'Kalshi' : 'Polymarket';
    const heading = add('small','');
    if (label.holdings?.length) add('b','Holding · '+label.holdings.join(', '));
    if (label.watchlist?.length) add('b','Watchlist · '+label.watchlist.join(', '));
    add('span',label.title || id);
    const odds = Object.entries(label.outcomes || {}).filter(([,p])=>Number.isFinite(p))
      .map(([name,p])=>name+' '+pct(p)).join(' · ');
    add('strong',odds || (valid ? 'Yes '+pct(yes) : 'Odds unavailable'));
    add('small','24h volume '+(Number.isFinite(volume) ? volume.toLocaleString()+' '+(label.unit || '') : 'unavailable'));
    if (variants?.length) add('small','+ '+variants.length+' related thresholds');
    const key = tileKey(tile);
    function sync() {
      const selected = selectedTiles.has(key);
      heading.textContent = (selected?'✓ Selected · ':'')+venue+(label.end?' · Ends '+label.end.slice(0,10):'');
      button.setAttribute('aria-pressed',String(selected));
    }
    sync();
    button.onclick = () => {
      if (!selectedTiles.delete(key)) selectedTiles.add(key);
      sync();
      updateSelectionControls();
    };
    button.onkeydown = event => {
      const step = {ArrowUp:-1,ArrowLeft:-1,ArrowDown:1,ArrowRight:1}[event.key];
      if (!step) return;
      event.preventDefault();
      cards[(index+step+cards.length)%cards.length].focus();
    };
    return button;
  });
  heatGrid.replaceChildren(...cards);
  heatGrid.scrollTop = 0;
}

const briefingScenarios = [
  {
    pattern: /strait of hormuz.*traffic/i, theme: 'Hormuz transit recovery',
    yes: 'Normal transit counts would support an easing of physical supply risk. Check whether tanker volumes, freight rates and war-risk premiums move with the count.',
    no: 'Traffic missed the contract’s recovery threshold by the deadline. Partial recovery could still ease pricing. Compare tanker throughput and crude time spreads before inferring a supply shortage.',
    check: 'Use the transit measure and averaging window named in the rules. Compare it with tanker flows and war-risk insurance.'
  },
  {
    pattern: /(?:end|lift|suspend).*iranian blockade/i, theme: 'U.S. blockade announcement',
    yes: 'A qualifying statement would settle the policy question. Lower freight and insurance costs depend on carriers and insurers acting on the change.',
    no: 'No qualifying announcement by the deadline leaves policy risk open. The deadline alone tells us little about actual oil flows or whether shipping conditions have improved.',
    check: 'Verify the qualifying U.S. statement, then check for changes in vessel transits, tanker bookings and insurance terms.'
  },
  {
    pattern: /(?:average|retail).*gas(?:oline)? prices/i, theme: 'U.S. retail gasoline',
    yes: 'A reading above the stated threshold would point to more pressure on household fuel budgets if it persists. Separate crude costs from refinery margins, seasonal supply and regional price differences.',
    no: 'A reading at or below the threshold limits the evidence for broad retail fuel pressure at this date. Check several weekly readings before changing a spending or inflation assumption.',
    check: 'Use the benchmark named in the settlement rules. Compare subsequent pump prices with wholesale gasoline and crude to see where the move originated.'
  },
  {
    pattern: /crude oil.*all.time high/i, theme: 'Crude-oil price tail risk',
    yes: 'A record print would flag a potential input-cost shock. Sustained higher realized prices can help unhedged producers, while fuel-intensive businesses can face margin pressure.',
    no: 'Crude can remain expensive enough to hurt margins without making a record. Track the price level, how long it persists and whether companies can pass through the cost.',
    check: 'Check the futures contract specified in the rules, then look at forward prices and company disclosures on hedges and fuel costs.'
  },
  {
    pattern: /federal reserve|\bfed\b.*(?:rates?|fomc)|fomc/i, theme: 'Federal Reserve policy',
    yes: 'Compare the result with the rate path priced before the decision. A surprise can change financing costs and valuations for capital-intensive projects.',
    no: 'Check the realized decision and guidance. Missing the contract threshold can still leave the expected rate path and financing costs largely unchanged.',
    check: 'Read the Fed statement and compare Treasury yields and implied policy rates before and after the decision.'
  },
  {
    pattern: /best ai|ai model|ai benchmark/i, theme: 'AI model performance',
    yes: 'A benchmark win can support adoption if the result holds at the cost, latency and reliability enterprise buyers need.',
    no: 'A miss weakens the ranking claim. Check whether buyers change adoption plans or infrastructure spending before changing the AI/I thesis.',
    check: 'Check the named leaderboard, independent results and company disclosures on deployments or compute commitments.'
  }
];

function describeContractImpact(market) {
  const title = market.title.replace(/\*\*/g, '');
  const scenario = briefingScenarios.find(item => item.pattern.test(title));
  const peaks = (market.topics || []).filter(topic => ['AI/I', 'EFM/I', 'DS/I'].includes(topic));
  const holdings = (market.holdings || []).map(holding => holding.symbol).filter(Boolean);
  const watchlist = (market.watchlist_matches || []).filter(Boolean);
  const priority = holdings.length ? 3 : watchlist.length ? 2 : peaks.length ? 1 : 0;
  return {market, title, scenario, peaks, holdings, watchlist, priority};
}

function renderSelectedBriefing(cards, unavailable) {
  const section = el('heat-briefing'), content = el('heat-briefing-content');
  const impacts = [...cards].map(card => selectedMarkets.get(card.dataset.heatTileKey))
    .filter(Boolean).map(describeContractImpact).sort((a, b) => b.priority - a.priority);
  section.hidden = !impacts.length;
  content.replaceChildren();
  if (!impacts.length) return;

  const groups = new Map();
  for (const impact of impacts) {
    const key = impact.scenario?.theme || impact.title;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(impact);
  }

  const summary = document.createElement('article');
  const holdings = [...new Set(impacts.flatMap(impact => impact.holdings))];
  const watchlist = [...new Set(impacts.flatMap(impact => impact.watchlist))];
  line(summary, 'Coverage', impacts.length + ' contracts across ' + groups.size + ' research themes' +
    (unavailable ? ' · ' + unavailable.toLocaleString() + ' unavailable' : ''));
  line(summary, 'Portfolio read-through', holdings.length || watchlist.length ?
    [holdings.length && 'Holdings ' + holdings.join(', '), watchlist.length && 'Watchlist ' + watchlist.join(', ')]
      .filter(Boolean).join(' · ') :
    'No direct portfolio exposure was identified in the selected contracts. Use these signals to monitor thesis assumptions.');
  if (groups.has('U.S. blockade announcement') && groups.has('Hormuz transit recovery')) {
    line(summary, 'How to read the signals together',
      'The announcement measures a policy decision. Transit measures whether traffic actually recovers. If the two diverge, give more weight to tanker volumes and insurance costs when judging physical supply risk. Multiple deadlines for the same event are related signals.');
  }
  if (groups.has('Crude-oil price tail risk') && groups.has('U.S. retail gasoline')) {
    line(summary, 'What changes the EFM/I view',
      'Look for a sustained crude move that carries into wholesale fuel and pump prices. A short-lived futures spike or a refinery-driven rise in gasoline changes the assessment of supply and inflation differently.');
  }
  content.append(summary);

  for (const [theme, group] of groups) {
    const card = document.createElement('article');
    const heading = document.createElement('h3');
    heading.textContent = theme;
    card.append(heading);
    const scenario = group[0].scenario;
    const research = group[0].market.research || {};
    line(card, 'Three Peaks', [...new Set(group.flatMap(impact => impact.peaks))].join(' · '));
    line(card, 'If Yes', scenario?.yes);
    line(card, 'If No', scenario?.no);
    if (!scenario) {
      line(card, 'Potential upside', research.opportunity);
      line(card, 'Risk to monitor', research.risk);
      if (!research.opportunity && !research.risk) {
        line(card, 'Assessment', 'Stored evidence does not support a directional impact on the thesis or a company.');
      }
    }
    line(card, 'What to verify', scenario?.check || research.confirmation || group[0].market.resolution_source);
    const details = document.createElement('details');
    const label = document.createElement('summary');
    label.textContent = group.length === 1 ? 'Contract evidence' : group.length + ' contracts and deadlines';
    details.append(label);
    const byDeadline = [...group].sort((a, b) => (a.market.end_date || '').localeCompare(b.market.end_date || ''));
    if (scenario?.theme === 'U.S. blockade announcement' || scenario?.theme === 'Hormuz transit recovery') {
      const datedQuotes = byDeadline.filter(({market}) => market.end_date && Number.isFinite(market.probabilities?.Yes));
      if (datedQuotes.length > 1) {
        const first = datedQuotes[0].market, last = datedQuotes.at(-1).market;
        if (first.provider === last.provider && first.end_date !== last.end_date) {
          const formatDate = value => new Date(value).toLocaleDateString();
          line(card, 'Market pricing by deadline',
            pct(first.probabilities.Yes) + ' by ' + formatDate(first.end_date) + ' and ' +
            pct(last.probabilities.Yes) + ' by ' + formatDate(last.end_date) +
            '. These are quoted odds for different deadlines, observed at the times shown below.');
        }
      }
    }
    for (const {market, title} of byDeadline) {
      const odds = Object.entries(market.probabilities || {}).filter(([, value]) => Number.isFinite(value))
        .map(([outcome, value]) => outcome + ' ' + pct(value)).join(' · ');
      line(details, title, [market.end_date && 'Ends ' + new Date(market.end_date).toLocaleString(),
        odds, market.observed_at && 'Observed ' + new Date(market.observed_at).toLocaleString()].filter(Boolean).join(' · '));
      line(details, 'Resolution evidence', market.research?.confirmation || market.resolution_source);
    }
    card.append(details);
    content.append(card);
  }
}

function updateSelectedListStatus() {
  if (selectedSection.hidden || selectedListRequest) return;
  const rows = el('heat-selected-rows');
  const cards = rows.querySelectorAll('article');
  const available = cards.length;
  const unavailable = rows.childElementCount - available;
  el('heat-list-status').textContent = available.toLocaleString() + ' listed · 24h volume, highest first' +
    (unavailable ? ' · ' + unavailable.toLocaleString() + ' unavailable' : '');
  renderSelectedBriefing(cards, unavailable);
}

generateSelected.onclick = async () => {
  if (generateSelected.disabled) return;
  clearSelectedList();
  const controller = new AbortController();
  selectedListRequest = controller;
  const selected = heatTiles.filter(tile => selectedTiles.has(tileKey(tile)))
    .sort((a, b) => (b[3] ?? -Infinity) - (a[3] ?? -Infinity));
  const rows = el('heat-selected-rows'), status = el('heat-list-status');
  const filters = heatFilters;
  const entries = selected.map(tile => {
    const entry = document.createElement('div');
    entry.textContent = 'Loading contract…';
    rows.append(entry);
    return {tile, entry};
  });
  selectedSection.hidden = false;
  selectedSection.scrollIntoView({block: 'start'});
  status.textContent = 'Loading ' + selected.length.toLocaleString() + ' selected contracts…';
  let next = 0;
  async function loadEntries() {
    while (!controller.signal.aborted && next < entries.length) {
      const {tile, entry} = entries[next++];
      const params = new URLSearchParams(filters);
      params.set('provider', tile[0]);
      params.set('id', tile[1]);
      try {
        const response = await marketFetch('/options/api/prediction-markets/heat-map/contract?' + params,
          {signal: AbortSignal.any([controller.signal, AbortSignal.timeout(25000)])});
        if (!response.ok) throw Error('Contract details unavailable');
        const market = await response.json();
        if (controller.signal.aborted) return;
        const key = tileKey(tile);
        if (locallyExcluded(market.title)) {
          excludedHeatTiles.add(key);
          selectedTiles.delete(key);
          updateSelectionControls();
          entry.remove();
          continue;
        }
        const card = render(market);
        card.dataset.heatTileKey = key;
        selectedMarkets.set(key, market);
        if (tile[4]?.length) {
          const variants = document.createElement('details');
          const summary = document.createElement('summary');
          summary.textContent = (tile[4].length + 1).toLocaleString() + ' related thresholds';
          variants.append(summary);
          for (const [title, yes, volume, provider, deadline] of tile[4]) {
            const facts = [provider === 'kalshi' ? 'Kalshi' : 'Polymarket', 'Yes ' + pct(yes)];
            if (deadline) facts.push('Scheduled end ' + deadline);
            if (Number.isFinite(volume)) facts.push('24h volume ' + volume.toLocaleString());
            line(variants, title, facts.join(' · '));
          }
          card.append(variants);
        }
        line(card, '24h volume',
          Number.isFinite(tile[3]) ? tile[3].toLocaleString() + (market.volume_unit ? ' ' + market.volume_unit : '') : 'Unavailable');
        entry.replaceWith(card);
      } catch {
        if (controller.signal.aborted) return;
        entry.textContent = tile[0] + ' · ' + tile[1] + ' · Contract details unavailable';
      }
    }
  }
  await Promise.all(Array.from({length: Math.min(4, entries.length)}, loadEntries));
  if (controller.signal.aborted) return;
  selectedListRequest = null;
  updateSelectedListStatus();
};

async function loadHeatMap(consecutiveFailures = 0) {
  const request = ++serial;
  activeRequest?.abort();
  const controller = new AbortController();
  activeRequest = controller;
  const timeout = setTimeout(() => controller.abort(), 25000);
  const params = new URLSearchParams({provider:el('provider').value, topic:el('topic').value, exposure:el('exposure').value});
  heatGrid.hidden = true;
  updateSelectionControls();
  heatProgress.hidden = false;
  el('status').textContent = 'Loading heat map…';
  try {
    const response = await marketFetch('/options/api/prediction-markets/heat-map?' + params, {cache:'no-store', signal:controller.signal});
    if (!response.ok) throw Error('Unable to load the heat map (' + response.status + ').');
    const data = await response.json();
    if (request !== serial) return;
    if (data.heat_error) throw Error('Heat map preparation failed. Tap Reload results to retry.');
    if (data.heat_pending || data.index_pending) {
      el('status').textContent = data.index_pending ? 'Waiting for catalog indexing…' : 'Preparing heat map in the background…';
      setTimeout(() => { if (request === serial && heatMode) loadHeatMap(); }, 3000);
      return;
    }
    heatProgress.hidden = true;
    const filters = params.toString();
    if (filters !== heatFilters) selectedTiles.clear();
    heatFilters = filters;
    heatTiles = data.tiles.map((tile,i)=>[...tile.slice(0,4),tile[4],data.labels[i]]).filter(tile => !excludedHeatTiles.has(tileKey(tile)));
    const visibleSelections = new Set(heatTiles.filter(tile => selectedTiles.has(tileKey(tile))).map(tileKey));
    for (const key of selectedTiles) if (!visibleSelections.has(key)) selectedTiles.delete(key);

    el('status').textContent = heatTiles.length ? heatTiles.length.toLocaleString() + ' tiles · ' + data.duplicates_removed.toLocaleString() + ' duplicates grouped' +
        (data.classification_pending ? ' · Classification is still rebuilding' : '') : 'No contracts match the current filters.';
    heatGrid.hidden = !heatTiles.length;
    updateSelectionControls();
    drawHeatMap();
  } catch (error) {
    if (request === serial) {
      if ((controller.signal.aborted || error instanceof TypeError) && consecutiveFailures < 2) {
        el('status').textContent = 'Heat map connection interrupted. Reconnecting…';
        setTimeout(() => {
          if (request === serial && heatMode) loadHeatMap(consecutiveFailures + 1);
        }, 3000);
        return;
      }
      heatProgress.hidden = true;
      el('status').textContent = controller.signal.aborted ? 'Heat map timed out. Tap Reload results to retry.' : error.message;
    }
  } finally {
    clearTimeout(timeout);
    if (activeRequest === controller) activeRequest = null;
  }
}

el('heat-map-toggle').onclick = () => {
  heatMode = !heatMode;
  el('heat-map-toggle').setAttribute('aria-pressed', String(heatMode));
  el('heat-map-toggle').textContent = heatMode ? 'List view' : 'Heat map';
  el('heat-map-legend').hidden = !heatMode;
  heatProgress.hidden = !heatMode;
  el('rows').hidden = heatMode;
  generateSelected.hidden = !heatMode;
  clearSelectedList();
  heatGrid.hidden = true;
  el('search').disabled = el('sort').disabled = el('deduplicate').disabled = heatMode;
  document.querySelector('.pagination').hidden = heatMode;
  load();
};

function render(m){const card=document.createElement('article'),head=document.createElement('div'),toggle=document.createElement('button'),trash=document.createElement('button'),a=document.createElement('div');const key=m.provider+':'+m.id;card.dataset.marketTitle=m.title;head.className='market-heading';toggle.type='button';toggle.className='market-title';toggle.textContent=m.title.replace(/\*\*/g,'');trash.type='button';trash.className='market-trash';trash.setAttribute('aria-label','Delete and exclude similar contracts');trash.innerHTML='<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V3h8v3m3 0-1 15H6L5 6m5 4v7m4-7v7"/></svg>';trash.onclick=()=>excludeMarket(m,trash);function sync(){const open=expanded.has(key);toggle.setAttribute('aria-expanded',String(open));a.hidden=!open;}toggle.onclick=()=>{if(expanded.has(key))expanded.delete(key);else expanded.add(key);sync();};a.className='market-detail';head.append(toggle,trash);card.append(head,a);sync();line(a,'Provider',m.provider==='kalshi'?'Kalshi':'Polymarket');line(a,'Classification',m.topics.join(' · ')||'Unclassified');line(a,'Market-implied probabilities',Object.entries(m.probabilities).map(([k,v])=>k+' '+pct(v)).join(' · ')||'Unavailable');line(a,'Relevance',m.relevance===null?'Semantic review pending':m.relevance+'/10');line(a,'Market quality',m.quality);line(a,'Liquidity / 24h volume',String(m.liquidity??'Unavailable')+' '+(m.liquidity_unit||'')+' / '+String(m.volume24h??'Unavailable')+' '+(m.volume_unit||''));line(a,'Open interest',m.open_interest==null?null:String(m.open_interest)+' '+(m.open_interest_unit||''));line(a,'Bid-ask spread',pct(m.spread));for(const d of ['1','7','30'])line(a,d+'-day change',Object.entries(m.changes_pp?.[d]||{}).map(([k,v])=>k+' '+(v>0?'+':'')+v+' pp').join(' · ')||'Insufficient history');line(a,'Provider updated',m.provider_updated_at?new Date(m.provider_updated_at).toLocaleString():null);line(a,'Observed at',m.observed_at?new Date(m.observed_at).toLocaleString():null);line(a,'Event end date',m.end_date);line(a,'Watchlist research candidates',m.watchlist_matches);line(a,'Outside-watchlist candidates (unverified)',m.outside_candidates);line(a,'Recorded holdings possibly affected',m.holdings.map(x=>x.symbol+' — '+(x.account||'Unassigned')+' — '+x.quantity+' shares'+(x.call_expiration?' — call expiry '+x.call_expiration:'')+(x.additional_calls?.length?' — '+x.additional_calls.length+' additional call records':'')));line(a,'Broad thematic exposure (not direct links)',m.thematic_exposure);if(m.research){line(a,'Company research candidates',m.research.companies);line(a,'Opportunity hypothesis',m.research.opportunity);line(a,'Risk hypothesis',m.research.risk);line(a,'Independent confirmation required',m.research.confirmation);line(a,'Resolution clarity (AI assessment)',m.research.resolution_clarity)}const d=document.createElement('details'),s=document.createElement('summary');s.textContent='Resolution rules and source';d.append(s);line(d,'Rules',m.description||'Unavailable');line(d,'Resolution source',m.resolution_source||'Unavailable');line(d,'Provider market ID',m.id);if(m.provider!=='kalshi'&&m.slug&&/^[a-zA-Z0-9_-]+$/.test(m.slug)){const link=document.createElement('a');link.href='https://polymarket.com/market/'+m.slug;link.textContent='Original market reference';link.target='_blank';link.rel='noopener noreferrer';d.append(link)}a.append(d);if(m.equivalent_contracts?.length){const group=document.createElement('details'),summary=document.createElement('summary');summary.textContent='Grouped contracts';group.append(summary);for(const contract of m.equivalent_contracts){const venue=contract.provider==='kalshi'?'Kalshi':'Polymarket';line(group,venue,(contract.title?.replace(/\*\*/g,'')||contract.id)+(contract.end_date?' · Scheduled end '+contract.end_date:'')+' · '+Object.entries(contract.probabilities||{}).map(([k,v])=>k+' '+pct(v)).join(' · '));if(contract.provider!=='kalshi'&&/^[a-zA-Z0-9_-]+$/.test(contract.slug||'')){const link=document.createElement('a');link.href='https://polymarket.com/market/'+contract.slug;link.textContent='Open Polymarket contract';link.target='_blank';link.rel='noopener noreferrer';group.append(link)}}a.append(group)}return card}
async function load(){
if (heatMode) {
  clearSelectedList();
  return loadHeatMap();
}
const request=++serial;
activeRequest?.abort();
const controller=new AbortController();
activeRequest=controller;
const timeout=setTimeout(()=>controller.abort(),25000);
el('status').textContent='Loading saved research…';
try{const params=new URLSearchParams({provider:el('provider').value,topic:el('topic').value,exposure:el('exposure').value,q:el('search').value,sort:el('sort').value,offset,limit:pageSize,deduplicate});
const resultsKey=params.toString();
if(resultsKey!==lastResultsKey){
  el('rows').replaceChildren();
  total=0;
  el('prev').disabled=true;
  el('next').disabled=true;
}
const r=await marketFetch('/options/api/prediction-markets?'+params,{cache:'no-store',signal:controller.signal});if(!r.ok)throw Error('Unable to retrieve market research ('+r.status+')');const data=await r.json();if(request!==serial)return;const selectedProviders=el('provider').value==='all'?['polymarket','kalshi']:[el('provider').value];el('refresh').disabled=refreshPosting||selectedProviders.every(provider=>data.scanning_providers?.includes(provider));if(data.dedup_pending||data.catalog_pending){el('status').textContent=data.dedup_pending?'Grouping equivalent contracts in background…':'Preparing research results in background…';setTimeout(()=>{if(request===serial&&!document.hidden)load()},3000);return;}if(data.index_pending&&resultsKey===lastResultsKey&&el('rows').childElementCount){el('status').textContent='Catalog indexing in progress; showing previously loaded results.';return;}lastResultsKey=resultsKey;total=data.count;el('rows').replaceChildren(...data.markets.filter(m=>!locallyExcluded(m.title)).map(render));if(data.index_pending){el('status').textContent='Catalog indexing in progress. '+total.toLocaleString()+' contracts retained; results will be available after indexing.';el('prev').disabled=true;el('next').disabled=true;setTimeout(()=>{if(request===serial&&!document.hidden)load()},10000);return;}
if(data.classification_pending){setTimeout(()=>{if(request===serial&&!document.hidden)load()},10000);}if(data.scan&&total===0&&!data.classification_pending){
  const empty=document.createElement('p');
  empty.textContent=data.direct_search?'No contracts directly match the search and current filters.':'No markets match the current filters.';
  el('rows').append(empty);
}
el('status').textContent=(data.scan?(data.scan.partial?'Partial scan started: ':'Last complete scan: ')+new Date(data.scan.stamp).toLocaleString()+' · '+data.scan.count+' markets discovered · '+data.reviewed+(data.direct_search?' matching contracts semantically reviewed · Showing ':' semantically reviewed · Showing ')+(total?offset+1:0)+'–'+Math.min(offset+pageSize,total)+' of '+total:'No completed scan yet')+(data.scanning?' · Scan running':'')+(data.reviewing?' · Semantic review running':'');if(data.classification_pending)el('status').textContent+=' · Research classification rebuilding; results are incomplete';if(data.cached_result)el('status').textContent+=' · Cached '+data.cache_age_seconds+'s ago'+(data.cache_refreshing?' · Refresh queued':'');if(deduplicate)el('status').textContent+=' · '+(data.duplicates_removed||0).toLocaleString()+' duplicate contracts hidden'+(data.open_interest_note?' · '+data.open_interest_note:'');const st=data.scan_status;if(st){el('status').textContent+=' · Scan status: '+(st.state==='running'&&!data.scanning_providers?.includes('polymarket')?'Interrupted or stale':st.state)+' · '+(st.pages??0)+' pages · '+(st.discovered??0)+' markets retrieved'+(st.error?' · '+st.error:'');}if(data.kalshi_status){const ks=data.kalshi_status;el('status').textContent+=' · Kalshi: '+ks.state+(ks.error?' · '+ks.error:'');const kscan=data.provider_scans?.kalshi;if(kscan)el('status').textContent+=' · '+kscan.count+' markets · '+new Date(kscan.stamp).toLocaleString();}const rs=data.research_status;if(rs){el('status').textContent+=' · Research: '+rs.state+(rs.reviewed!=null?' · '+rs.reviewed+' saved this cycle':'')+(rs.pending!=null?' · '+rs.pending+' pending':'')+(rs.last_saved?' · Last successful analysis: '+new Date(rs.last_saved).toLocaleString():' · Last successful analysis: not recorded')+(rs.reason?' · '+rs.reason:'');}const u=data.ai_usage;if(u){el('status').textContent+=' · AI today: '+u.requests+'/'+u.request_limit+' requests · '+(u.input_tokens+u.output_tokens).toLocaleString()+' tokens'+(u.estimated_usd==null?' · Cost unavailable':' · Estimated cost USD '+u.estimated_usd.toFixed(4))+(u.in_flight?' · '+u.in_flight+' in progress':'')+(u.unresolved_usage?' · '+u.unresolved_usage+' unresolved usage':'')+(u.rejected?' · '+u.rejected+' rejected':'');}el('prev').disabled=offset===0;el('next').disabled=offset+pageSize>=total}catch(e){
  if(request===serial)el('status').textContent=controller.signal.aborted?'The request timed out. Tap Reload results to retry.':e.message;
}finally{
  clearTimeout(timeout);
  if(activeRequest===controller)activeRequest=null;
}}
el('apply').onclick=el('provider').onchange=el('sort').onchange=()=>{offset=0;load()};
el('search').addEventListener('keydown',event=>{
  if(event.key==='Enter'){
    event.preventDefault();
    el('apply').click();
  }
});el('prev').onclick=()=>{offset=Math.max(0,offset-pageSize);load()};el('next').onclick=()=>{if(offset+pageSize<total){offset+=pageSize;load()}};el('reload').onclick=load;
el('deduplicate').onclick=()=>{
  deduplicate=!deduplicate;
  el('deduplicate').setAttribute('aria-pressed',String(deduplicate));
  el('deduplicate').textContent=deduplicate?'Show duplicates':'Remove duplicates';
  offset=0;
  load();
};
el('print').onclick=()=>window.print();
el('refresh').onclick=async()=>{
  if (refreshPosting) return;
  refreshPosting=true;
  el('refresh').disabled=true;
  try {
    const provider=el('provider').value;
    const response=await marketFetch('/options/api/prediction-markets/refresh?'+new URLSearchParams({provider}),{method:'POST'});
    const data=await response.json().catch(()=>({}));
    const alreadyRunning=data.status==='running'||(response.status===409&&data.detail==='Requested scans already running');
    if(!response.ok&&!alreadyRunning)throw Error(data.detail||'Refresh unavailable ('+response.status+')');
    el('status').textContent=alreadyRunning
      ? 'A market scan is already running. Showing saved results until it finishes.'
      : 'Scan queued. Showing saved results until it finishes.';
    setTimeout(()=>{if(!activeRequest)load();},2000);
  }catch(error){
    el('status').textContent=error.message;
  }finally{
    refreshPosting=false;
    el('refresh').disabled=false;
  }
};
if (location.hash === '#heat-map') el('heat-map-toggle').click();
else load();
setInterval(()=>{if(!document.hidden&&!activeRequest&&!heatMode)load()},60000);

// Scheduling settings are read separately from catalog data, avoiding stale hardcoded limits.
async function loadScheduleSummary(){
  try {
    const r=await marketFetch('/options/api/prediction-schedule',{cache:'no-store'});
    if(!r.ok)return;
    const d=await r.json();
    el('minimum-volume').textContent='Configured minimum 24h volume: '+d.policy.minimum_volume.toLocaleString()+' (applies to new scans)';
  }catch(_){}
}
loadScheduleSummary();

const briefing = el('research-briefing');
let savedBriefing;
function showBriefing() {
  if (!savedBriefing) return;
  const {events,sources} = savedBriefing;
  const view = el('brief-view').value;
  const visible = events.filter(m => {
    if (locallyExcluded(m.title)) return false;
    if (view === 'held') return m.direct.length || m.possible.length;
    if (view === 'catalyst') return Date.parse(m.end_date) >= Date.now();
    return view === 'all' || m.research[view]?.trim();
  });
  if (view === 'catalyst') visible.sort((a,b)=>Date.parse(a.end_date)-Date.parse(b.end_date));
  const scans = ['polymarket','kalshi'].map(key=>{
    const date = sources[key];
    const stale = Date.now()-Date.parse(date)>43200000;
    return (key==='kalshi'?'Kalshi':'Polymarket')+' '+(date?new Date(date).toLocaleString()+(stale?' (over 12h old)':''):'unavailable');
  });
  const held = new Set(visible.flatMap(m=>[...m.direct,...m.possible]));
  el('brief-status').textContent = (visible.length?visible.length+' ranked events · '+held.size+' potentially affected holdings':
    events.length?'No saved findings match this view.':'No saved reviews for these scans. Check AI research on the scheduler.')+
    ' · Latest completed scans · '+scans.join(' · ');
  const cards = visible.map((m,index)=>{
    const card=document.createElement('article'), r=m.research;
    function add(tag,text,cls=''){
      const item=document.createElement(tag);
      item.className=cls;
      item.textContent=text;
      card.append(item);
      return item;
    }
    add('small','#'+(index+1)+' · Relevance '+r.relevance+'/10 · '+(m.provider==='kalshi'?'Kalshi':'Polymarket')+
      (m.end_date?' · '+(Date.parse(m.end_date)<Date.now()?'Ended ':'Ends ')+m.end_date.slice(0,10):'')+
      (m.related?' · '+m.related+' equivalent contracts grouped':''));
    add('h3',m.title.replaceAll('*',''));
    if(m.direct.length)add('p','Holdings mentioned · '+m.direct.join(', '),'exposure');
    if(m.possible.length)add('p','Possible holding links (AI) · '+m.possible.join(', '),'exposure');
    const odds=Object.entries(m.probabilities||{}).map(([name,p])=>{
      const move=m.changes_pp?.['1']?.[name];
      return name+' '+pct(p)+(Number.isFinite(move)?' ('+(move>0?'+':'')+move+' pp in 24h)':'');
    });
    add('p',odds.join(' · ')||'Odds unavailable');
    line(card,'Potential companies',[...(r.companies||[]),...(r.tickers||[])].join(', '));
    const sections=[['opportunity','Opportunity','upside'],['risk','Risk','downside'],['confirmation','Watch for','']];
    const first=view==='catalyst'?'confirmation':view;
    sections.sort((a,b)=>Number(b[0]===first)-Number(a[0]===first));
    for(const [key,title,cls] of sections){
      if(!r[key])continue;
      const p=add('p','',cls),strong=document.createElement('strong');
      strong.textContent=title+' · ';
      p.append(strong,r[key]);
    }
    const details=add('details',''), summary=document.createElement('summary');
    summary.textContent='Contract details';
    details.append(summary);
    line(details,'Market ID',m.id);
    line(details,'Liquidity assessment',m.quality);
    line(details,'Resolution clarity',r.resolution_clarity);
    line(details,'Resolution source',m.resolution_source);
    line(details,'Watchlist matches',m.watchlist_matches);
    return card;
  });
  el('brief-events').replaceChildren(...cards);
}
async function loadBriefing(){
  const button=el('brief-refresh');
  if(button.disabled)return;
  button.disabled=true;
  el('brief-status').textContent='Loading saved reviews…';
  try{
    const response=await marketFetch('/options/api/prediction-markets/briefing',{cache:'no-store',signal:AbortSignal.timeout(25000)});
    if(!response.ok)throw Error();
    savedBriefing=await response.json();
    showBriefing();
  }catch{
    savedBriefing=null;
    el('brief-events').replaceChildren();
    el('brief-status').textContent='Saved reviews unavailable. Try Reload saved research.';
  }finally{button.disabled=false;}
}
briefing.ontoggle=()=>{if(briefing.open)loadBriefing();};
el('brief-refresh').onclick=loadBriefing;
el('brief-view').onchange=showBriefing;
if(location.hash==='#research-briefing')briefing.open=true;
