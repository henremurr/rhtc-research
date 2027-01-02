function investmentDecision(series, financial, signal) {
  const prices = series.points.map(p => p[1]);
  const last = prices.at(-1);
  const recent = prices.at(-1 - Math.ceil((prices.length - 1) / 4));
  const weak = last < prices[0] && last < recent;
  const strong = last > prices[0] && last > recent;
  const sample = [...(series.prior || []), ...prices].slice(-20);
  const mean = sample.length === 20 ? sample.reduce((s,p) => s + p, 0) / 20 : null;
  const periods = [...(financial?.periods || [])].sort((a,b) => b.end.localeCompare(a.end));
  const a = periods[0]?.values || {}, b = periods[1]?.values || {};
  const days = (Date.parse(periods[0]?.end) - Date.parse(periods[1]?.end)) / 86400000;
  const comparable = days >= 70 && days <= 110 &&
    [a.revenue,b.revenue,a.operating_margin,b.operating_margin].every(Number.isFinite);
  const improving = comparable && a.revenue > b.revenue && a.operating_margin > b.operating_margin;
  const declining = comparable && a.revenue < b.revenue && a.operating_margin < b.operating_margin;
  const missing = ['fcf','debt'].filter(k => !Number.isFinite(a[k]))
    .map(k => k === 'fcf' ? 'free cash flow' : 'debt');
  const gaps = [];
  if (prices.length < 3) gaps.push('Fewer than three prices are available.');
  if (!comparable) gaps.push('Two comparable quarters of revenue and operating margin are needed.');
  if (missing.length) gaps.push('The dashboard lacks ' + missing.join(' and ') + ' for the latest quarter.');
  const concerns = [];
  if (a.fcf < 0) concerns.push('The business used more cash than it generated after capital spending.');
  if (Number.isFinite(a.eps) && a.eps < 0) concerns.push('The latest quarter showed a loss per share.');
  else if (comparable && b.eps < 0 && a.eps > 0) concerns.push('One profitable quarter after a loss leaves the recovery unproven.');
  if (comparable && b.shares > 0 && a.shares > b.shares * 1.01)
    concerns.push('A higher share count spreads profits across more shares.');
  if (signal === 'Conflict' || signal === 'Risk') concerns.push('The briefing flags ' +
    (signal === 'Conflict' ? 'conflicting evidence.' : 'risk.'));
  const business = !comparable ? 'Too little comparable quarterly data to judge the business trend.' :
    (improving ? 'Revenue and operating margin both improved' : declining ?
      'Revenue and operating margin both declined' : 'Revenue and operating margin gave no clear direction') +
    ' in the quarter ending ' + periods[0].end + ' versus the prior quarter.';
  const trend = prices.length < 3 ? 'Too few prices to confirm momentum.' :
    weak ? 'Selling pressure continued into the last quarter of this range.' :
    strong ? 'Gains continued into the last quarter of this range.' :
    'The full range and recent prices show no consistent direction.';
  const insufficient = !comparable || prices.length < 3;
  const quality = insufficient ? 'Insufficient' : missing.length ? 'Partial' : 'Complete';
  const scan = series.scan;
  const bias = scan?.direction || 0;
  const conflict = scan?.mixed || (bias > 0 && (weak || declining)) || (bias < 0 && (strong || improving));
  if (conflict) concerns.push(scan.mixed ? 'Active patterns disagree.' :
    'The breakout conflicts with ' + ((bias > 0 ? weak : strong) ? 'price momentum.' : 'quarterly results.'));
  if (scan?.caution) concerns.push(scan.against >= 2 ?
    'At least two indicators oppose the breakout.' : 'Breakout volume was below its prior 20-bar average.');
  const bullish = improving && strong;
  const bearish = declining && weak;
  const outlook = insufficient || conflict ? 'Neutral' : bullish ? 'Bullish' : bearish ? 'Bearish' : 'Neutral';
  const opposed = (improving && weak) || (declining && strong);
  const aligned = bullish || bearish;
  const confidence = insufficient || opposed || conflict || (!aligned && (missing.length || (!improving && !declining && !strong && !weak)))
    ? 'Low' : aligned && !gaps.length && !concerns.length ? 'High' : 'Moderate';
  const explanation = insufficient ? 'There is too little information to establish a direction.' :
    conflict ? 'Conflicting pattern evidence weakens the case for acting.' :
    opposed ? 'Price and business trends point in opposite directions.' :
    !aligned ? (confidence === 'Low' ? 'The available evidence gives little support for a firm decision.' :
      'Only one trend gives a clear direction.') :
    gaps.length ? 'Both trends agree, but missing financial data limits the assessment.' :
    concerns.length ? 'Both trends agree, but the risks below warrant review.' :
    'Price and business trends agree across the inputs checked.';
  const cautious = gaps.length > 0 || concerns.length > 0;
  const add = bullish && !cautious && a.operating_margin > 0 && a.fcf > 0 && (mean === null || last >= mean);
  return {mean, recent: prices.length > 1 ? recent : null, high: Math.max(...prices), outlook, quality, confidence, explanation, gaps, cautious, last, weak, add, reduce: declining && weak && !conflict, business, trend, concerns,
    low: Math.min(...prices), trigger: mean > last ? mean : Math.max(...prices)};
}

function briefingRating(scan, {outlook, last, recent, mean, high}) {
  const {rsi, macd, signal, spread} = scan.indicators;
  const compare = (a,b) => Number.isFinite(a) && Number.isFinite(b) ? Math.sign(a-b) : null;
  const change = recent > 0 ? 100 * (last / recent - 1) : null;
  const drop = high > 0 ? 100 * (high - last) / high : null;
  const parts = {
    'Active breakout': scan.direction || 0,
    ['Outlook (' + outlook + ')']: outlook === 'Bullish' ? 1 : outlook === 'Bearish' ? -1 : 0,
    'RSI vs 50': compare(rsi, 50),
    'MACD vs signal': compare(macd, signal),
    '20 vs 50 SMA': compare(spread, 0),
    ['Last quarter of range' + (change == null ? '' : ' (' + change.toFixed(2) + '%)')]: compare(last, recent),
    'Price vs 20 SMA': compare(last, mean),
    ['Drawdown' + (drop == null ? '' : ' (' + drop.toFixed(2) + '%)')]:
      change == null || drop == null ? null : change < 0 && drop >= 30 ? -1 : 0
  };
  const values = Object.values(parts);
  if (!values[0] && !values[1] && !values.slice(2).some(Number.isFinite)) return null;
  const score = values.filter(Number.isFinite).reduce((sum, value) => sum + value, 0);
  return {parts, score, vote: score >= 2 ? 'like' : score <= -2 ? 'dislike' : 'neutral'};
}

function showDecision(box, ticker, series, context, rows, abortSignal) {
  const d = investmentDecision(series, context.financial, context.signal);
  const range = series.period === 'ALL' ? 'All time' : series.period;
  const money = n => n.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:Math.abs(n)<1?4:2});
  const stance = !context.ready ? 'Checking financials…' : series.points.length < 3 ? 'Insufficient price history' :
    d.add ? (rows.length ? 'Consider adding' : 'Consider an entry') :
    !rows.length ? 'Wait before buying' : d.reduce ? 'Review for a trim' :
    d.weak || d.cautious ? 'Cautious hold · wait to add' : 'Hold and monitor';
  function line(title, text) {
    const p = document.createElement('p');
    p.style.margin = '5px 0';
    const label = document.createElement('strong');
    label.textContent = title + ' · ';
    p.append(label, text);
    box.append(p);
  }
  box.replaceChildren();
  box.hidden = false;
  line('Investment decision summary · ' + ticker + ' · ' + range, stance);
  if (context.ready) {
    line('Investment outlook · ' + d.outlook, d.business + ' ' + d.trend);
    line('Technical patterns', series.patternSummary);
    line('Evidence quality · ' + d.quality, d.gaps.join(' ') ||
      'Price history, comparable quarterly revenue and operating margin, free cash flow and debt are available.');
    line('Recommendation confidence · ' + d.confidence, d.explanation);
    if (d.concerns.length) line('Risks to review', d.concerns.join(' '));
  }
  if (d.trigger > d.low) line('What would change the view',
    'A move above ' + money(d.trigger) + ' would strengthen the buying case. Below the range low of ' +
    money(d.low) + ', ' + (rows.length ? 'reassess how much to keep.' : 'reassess downside before entering.'));
  const eligible = [];
  for (const h of rows) {
    const qty = Number(h.quantity), basis = Number(h.share_price);
    const coverage = coveredCallAvailability(h);
    const canWrite = h.account && !coverage.unknown && coverage.available > 0;
    const downside = d.low < d.last ? d.low : d.last * .95;
    line(h.account || 'Position', qty + ' shares · ' + (basis > 0 ?
      money((d.last-basis)*qty) + ' unrealized before fees and premiums. ' : 'Cost unavailable. ') +
      'At ' + money(downside) + ' your shares would lose ' + money((d.last-downside)*qty) + ' from here. ' +
      (canWrite ? coverage.available + ' covered call(s) available.' : 'No confirmed capacity for another covered call.') +
      (coverage.reserved || coverage.unknown ? ' Check open calls before trimming.' : ''));
    if (canWrite && basis > 0) eligible.push(h);
  }
  if (!eligible.length || !context.ready) return;
  line('Covered calls', 'Only sell if you would accept assignment. Premium cushions a decline but caps your upside at the strike plus premium.');
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = 'Check call bids';
  box.append(button);
  button.onclick = async () => {
    button.disabled = true;
    button.textContent = 'Checking bids…';
    try {
      const response = await fetch('/options/api/chain/' + encodeURIComponent(ticker) + '?all_calls=true', {signal:abortSignal});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (data.source === 'demo') throw Error();
      const calls = data.rows.flatMap(r => [r,...(r.alternative_calls || [])])
        .filter(c => !c.error && c.dte > 0 && c.bid > 0 && c.ask >= c.bid && c.strike > d.last)
        .sort((a,b) => a.dte-b.dte || a.strike-b.strike);
      if (!button.isConnected) return;
      for (const h of eligible) {
        const basis = Number(h.share_price);
        const c = calls.find(c => c.strike >= basis);
        line(h.account + ' · nearest expiry above price and at or above cost', c ?
          c.expiry + ' · ' + money(c.strike) + ' strike · ' + money(c.bid*100) +
          ' bid premium for one contract. If assigned, gross gain including premium would be ' +
          money((c.strike + c.bid - basis)*100) + ' before costs. Verify delayed quotes and contract terms.' :
          'No qualifying bid found.');
      }
      button.remove();
    } catch {
      button.disabled = false;
      button.textContent = 'Quotes unavailable · Retry';
    }
  };
}

async function showBriefingCompany(box, symbol, signal) {
  const heading = document.createElement('summary');
  heading.textContent = 'About the company · ' + symbol;
  const body = document.createElement('div');
  body.style.cssText = 'margin-top:6px;overflow-wrap:anywhere';
  body.setAttribute('role', 'status');
  body.textContent = 'Loading company profile…';
  box.replaceChildren(heading, body);
  try {
    const response = await fetch('/options/api/company-profile/' + encodeURIComponent(symbol), {signal});
    if (!response.ok) throw Error();
    const info = await response.json();
    if (signal.aborted) return;
    if (info.name && info.name !== symbol) heading.textContent += ' · ' + info.name;
    const location = [info.city, info.state, info.country].filter(Boolean).join(', ');
    body.textContent = [info.industry, location].filter(Boolean).join(' · ');
    if (/^https?:\/\//i.test(info.website)) {
      const link = document.createElement('a');
      link.href = info.website;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.style.color = 'inherit';
      link.textContent = 'Official website ↗';
      body.append(body.textContent ? ' · ' : '', link);
    }
    const description = document.createElement('p');
    description.style.margin = '5px 0 0';
    description.textContent = info.description?.trim() || 'No business description is available for ' + symbol + '.';
    body.append(description);
  } catch {
    if (!signal.aborted) body.textContent = 'Company profile unavailable for ' + symbol + '.';
  }
}

function openBreakoutResearch(query) {
  const dialog = document.createElement('dialog');
  dialog.style.cssText = 'background:var(--panel,#18212c);color:inherit;border:1px solid var(--line);border-radius:10px;width:min(680px,85vw);max-height:80vh;overflow:auto;overflow-wrap:anywhere;line-height:1.5';
  const close = document.createElement('button');
  close.type = 'button';
  close.textContent = 'Close';
  close.style.float = 'right';
  close.onclick = () => dialog.close();
  const title = document.createElement('strong');
  title.textContent = query.symbol + ' · Failed ' + query.direction + ' breakout · ' + query.day + ' (' + query.interval + ')';
  const body = document.createElement('div');
  body.setAttribute('aria-live','polite');
  const refresh = document.createElement('button');
  refresh.type = 'button';
  refresh.textContent = 'Refresh research';
  dialog.append(close,title,body,refresh);
  document.body.append(dialog);
  dialog.onclose = () => dialog.remove();
  dialog.showModal();
  function line(text,url) {
    const p = document.createElement('p');
    p.style.whiteSpace = 'pre-line';
    if (/^https?:\/\//i.test(url)) {
      const a = document.createElement('a');
      a.href = url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.style.color = 'inherit';
      a.textContent = text;
      p.append(a);
    } else p.textContent = text;
    body.append(p);
  }
  async function load(force) {
    refresh.disabled = true;
    body.textContent = 'Checking saved research and searching the web…';
    try {
      const res = await fetch('/options/api/breakout-research', {method:'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({...query,refresh:force})});
      if (!res.ok) throw Error();
      const data = await res.json();
      body.replaceChildren();
      if (data.created_at) line('Saved ' + new Date(data.created_at).toLocaleString());
      for (const gap of data.gaps) line(gap);
      line(data.summary);
      if (data.citations.length) line('Web sources');
      for (const c of data.citations) line(c.title,c.url);
      line('Saved evidence · ' + data.saved.length);
      for (const r of data.saved) line([r.date.slice(0,10),r.kind,r.source,r.title,r.text].filter(Boolean).join(' · '),r.url);
    } catch {
      body.textContent = 'Research unavailable. Please try again.';
    } finally {
      refresh.disabled = false;
    }
  }
  refresh.onclick = () => load(true);
  load(false);
}

function setupPriceChart(panel) {
  const plotHeight = 250, plotBottom = 13 + plotHeight;
  const svg = panel.querySelector('svg');
  const toggle = panel.querySelector('[data-bands]');
  toggle.onchange = draw;
  const signals = panel.querySelector('[data-patterns]');
  const signalList = panel.querySelector('[data-signal-list]');
  signals.onchange = draw;
  const ranges = panel.querySelector('[data-price-ranges]');
  const summary = panel.querySelector('[data-price-summary]');
  const analysis = panel.querySelector('[data-analysis]');
  const readout = panel.querySelector('[data-price-readout]');
  const usd = n => '$' + n.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:n < 1 ? 4 : 2});
  function explainFailure(container, hit) {
    if (hit.status !== 'Failed') return;
    const [date, close] = series.points[hit.failureIndex];
    const breakout = series.points[hit.i][1];
    const change = price => {
      const percent = (price / breakout - 1) * 100;
      return (percent > 0 ? '+' : '') + percent.toFixed(2) + '%';
    };
    const side = close === hit.stop ? 'at' : close < hit.stop ? 'below' : 'above';
    const note = document.createElement('div');
    const label = document.createElement('strong');
    label.textContent = hit.direction > 0 ? '🔴 Failed bullish breakout' : '🔴 Failed bearish breakout';
    note.append(label, ' · On ' + date + ', the price closed at ' + usd(close) + ', ' + side +
      ' the stop reference of ' + usd(hit.stop) + '. This signal is no longer active.');
    const returns = document.createElement('small');
    returns.textContent = 'Change from breakout at ' + usd(breakout) + ' · At failure ' + change(close) +
      ' · Latest ' + change(series.points.at(-1)[1]);
    const research = document.createElement('button');
    research.type = 'button';
    research.textContent = 'Research';
    research.style.cssText = 'margin-left:10px;min-height:36px;padding:5px 12px;cursor:pointer';
    research.onclick = () => openBreakoutResearch({symbol:ticker, day:date.slice(0,10), interval:series.interval,
      direction:hit.direction > 0 ? 'bullish' : 'bearish', close, stop:hit.stop});
    label.after(research);
    container.append(note, returns);
  }

  const assessment = document.createElement('section');
  assessment.style.cssText = 'border-top:1px solid var(--line);margin-top:10px;padding-top:8px';
  analysis.querySelector('p').after(assessment);
  function renderPatterns() {
    const {rows, hits, lead, mixed, direction, strength} = series.scan;
    const {rsi,macd,signal,spread,cross} = series.scan.indicators;
    const readings = document.createElement('div');
    readings.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr));gap:10px 18px;margin:8px 0';
    function reading(name,value,meaning) {
      const item = document.createElement('span');
      const label = document.createElement('strong');
      label.textContent = name + ' · ';
      item.append(label,value);
      const note = document.createElement('small');
      note.style.display = 'block';
      note.textContent = meaning;
      item.append(note);
      readings.append(item);
    }
    reading('RSI (14)',rsi === null ? 'Needs 15 closes' : rsi.toFixed(1) +
      (rsi >= 70 ? ' overbought' : rsi <= 30 ? ' oversold' : rsi > 50 ? ' positive' : rsi < 50 ? ' negative' : ' neutral'),
      rsi === null ? 'Compares recent gains and losses.' :
      rsi >= 70 ? 'Strong gains may leave the price vulnerable to a pullback.' :
      rsi <= 30 ? 'Heavy losses may set up a rebound.' :
      rsi > 50 ? 'Recent gains outweigh losses.' : rsi < 50 ? 'Recent losses outweigh gains.' : 'Gains and losses are balanced.');
    reading('MACD (12, 26, 9)',signal === undefined ? 'Needs 34 closes' :
      macd.toFixed(3) + (macd > signal ? ' above' : macd < signal ? ' below' : ' at') + ' signal ' + signal.toFixed(3),
      signal === undefined ? 'Tracks shifts in price momentum.' :
      macd > signal ? 'Momentum favors buyers.' : macd < signal ? 'Momentum favors sellers.' : 'Momentum has no clear direction.');
    reading('20/50 SMA',spread === null ? 'Needs 50 closes' : cross === 1 ? 'Crossed above' :
      cross === -1 ? 'Crossed below' : spread > 0 ? '20 above 50' : spread < 0 ? '20 below 50' : 'Equal',
      spread === null ? 'Compares average prices over 20 and 50 periods.' :
      cross === 1 ? 'The shorter average just moved above the longer one, a bullish shift.' :
      cross === -1 ? 'The shorter average just fell below the longer one, a bearish shift.' :
      spread > 0 ? 'Recent prices are higher than the longer-term average.' :
      spread < 0 ? 'Recent prices are lower than the longer-term average.' : 'Both periods have the same average price.');
    const volume = h => h.volumeRatio == null ? 'Unavailable' : h.volumeRatio.toFixed(2) +
      '× average' + (h.volumeRatio >= 1.5 ? ' (confirmed)' : ' (unconfirmed)');
    if (lead && !mixed) reading('Breakout volume',volume(lead),
      lead.volumeRatio == null ? 'Too little data to check trading activity.' :
      lead.volumeRatio >= 1.5 ? 'Heavy trading supports the breakout.' : 'Trading volume falls short of confirmation.');
    const levels = h => {
      const target = h.trigger + h.direction * h.range;
      return 'Trigger ' + usd(h.trigger) + ' · Invalidation ' + usd(h.stop) +
        ' · Illustrative target ' + (target > 0 ? usd(target) : 'unavailable');
    };

    const title = document.createElement('strong');
    title.textContent = 'Technical pattern assessment · ' + series.patternSummary;
    const text = document.createElement('div');
    text.textContent = mixed ? 'Recent bullish and bearish breaks disagree. Wait for a clearer direction before changing exposure.' :
      direction > 0 ? 'A sustained breakout supports holding or adding. Selling shares or writing a covered call could limit gains if the rise continues.' :
      direction < 0 ? 'Check downside exposure before holding or adding. Trimming reduces risk. Covered call income only partly offsets a decline.' :
      'No active breakout supports a change to shares or covered calls.';
    const scanner = document.createElement('details');
    const heading = document.createElement('summary');
    heading.textContent = 'Pattern scanner · ' + rows.length + ' patterns · ' + hits.length + (hits.length === 1 ? ' breakout' : ' breakouts');
    scanner.append(heading);
    const help = document.createElement('small');
    help.textContent = 'Price confirms the crossing. Volume at least 1.5× the prior 20-bar average adds support. Breakouts expire after 10 bars including the breakout bar. Strength fades with age and halves if price retreats to or past the trigger. Targets project the formation height from the trigger.';
    scanner.append(help);
    for (const row of rows.sort((a,b) => b.history.length - a.history.length)) {
      const item = document.createElement('div');
      item.style.cssText = 'border-top:1px solid var(--line);padding:6px 0';
      const name = document.createElement('b');
      name.textContent = row.name + ' · ' + (row.direction > 0 ? 'Bullish' : 'Bearish') +
        (row.reversal ? ' reversal' : '');
      item.append(name);
      if (!row.history.length) item.append(series.points.length < row.required ?
        ' · Needs ' + row.required + ' prices to form' : ' · No match');
      for (const h of [...row.history].reverse()) {
        const entry = document.createElement('div');
        entry.textContent = (h.status === 'Failed' ? 'Breakout' : h.status) + ' · ' + series.points[h.i][0] + ' · ' + levels(h) +
          (h.status === 'Forming' ? '' : ' · Volume ' + volume(h));
        explainFailure(entry, h);
        item.append(entry);
      }
      scanner.append(item);
    }
    if (lead && !mixed) {
      const {supporting,against,caution} = series.scan;
      if (caution) text.textContent = 'Corroboration is weak. Review the breakout before changing your position.';
      text.textContent += ' Indicators supporting the break · ' + supporting + ' · Opposing · ' + against + '.';
    }
    assessment.replaceChildren(title, readings, text);
    if (lead && !mixed) {
      const current = document.createElement('div');
      current.textContent = 'Confirmed · ' + levels(lead);
      assessment.append(current);
    }
    assessment.append(scanner);
  }
  let ticker, controller, series, selectedIndex;
  panel.style.paddingBlock = '10px';

  function shape(tag, attrs, text = '') {
    const el = document.createElementNS(svg.namespaceURI, tag);
    for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
    el.textContent = text;
    svg.append(el);
    return el;
  }

  let positions, context;
  const decision = document.createElement('section');
  decision.hidden = true;
  decision.style.cssText = 'border-top:1px solid var(--line);padding-top:10px;margin-top:10px';
  analysis.before(decision);
  function investorNotes(prices, band) {
    const box = analysis.querySelector('[data-investor]');
    box.replaceChildren();
    function note(label, text) {
      const row = document.createElement('p');
      row.style.margin = '5px 0 0';
      const title = document.createElement('strong');
      title.textContent = label + ' · ';
      row.append(title, text);
      box.append(row);
    }
    const rows = positions();
    const last = prices.at(-1);
    const steps = Math.ceil((prices.length - 1) / 4);
    const recent = prices.slice(-steps - 1);
    const floor = Math.min(...recent), ceiling = Math.max(...recent);
    const falling = last < recent[0], rising = last > recent[0];
    const shares = rows.reduce((sum, h) => sum + Number(h.quantity), 0);
    const count = n => n.toLocaleString('en-US', {maximumFractionDigits:8});
    const cash = n => (n < 0 ? '−' : '') + usd(Math.abs(n));
    const coverage = rows.map(h => coveredCallAvailability(h));
    const committed = coverage.some(c => c.unknown || c.reserved > 0);
    for (const h of rows) {
      const qty = Number(h.quantity), basis = Number(h.share_price);
      const gain = (last - basis) * qty;
      const result = basis > 0
        ? '. Average cost ' + usd(basis) + ' per share. Unrealized stock ' + (gain < 0 ? 'loss ' : 'gain ') +
          cash(gain) + ' (' + ((last / basis - 1) * 100).toFixed(2) + '%) before fees and option premiums.'
        : '. Cost unavailable, so gain or loss is unknown.';
      note(h.account || 'No account', count(qty) + (qty === 1 ? ' share' : ' shares') +
        ' worth ' + usd(last * qty) + ' at the chart price' + result);
    }
    if (!shares) note('Position', 'No shares recorded in this selection.');
    if (steps && floor !== ceiling) {
      const context = 'Over the last quarter of this range, ';
      const trend = falling ? 'the price has fallen' :
        rising ? 'the price has risen' : 'the price returned to its starting level';
      const scenario = last > floor ? 'A return to the recent low of ' + usd(floor) +
        ' would reduce your stock value by ' + usd((last - floor) * shares) + '.' :
        'The price is at its recent low. Another 5% decline would reduce your stock value by ' + usd(last * shares * .05) + '.';
      note(shares ? 'Hold' : 'Outlook', context + trend + '. ' + (shares ? scenario :
        'Recent closes span ' + usd(floor) + ' to ' + usd(ceiling) + '.'));
      const trigger = band && last < band[1] ? 'a move back above the average at ' + usd(band[1]) :
        'a close above the recent high of ' + usd(ceiling);
      note(shares ? 'Add shares' : 'Buy', falling || last === floor ?
        'Buying now risks further declines. Watch for ' + trigger + ' as evidence of a recovery.' :
        'A pullback that holds above ' + usd(floor) + ' would offer a lower entry. A break below it would weaken the case for buying.');
      note(shares ? 'Sell or trim' : 'Exit plan', 'A close below ' + usd(floor) +
        ' would set a new low for that recent stretch. ' + (shares ?
          'Trimming reduces downside and gives up part of any rebound.' :
          'Consider how much downside you could tolerate before entering.') +
        (committed ? ' Check existing calls before selling shares that cover them.' : ''));
    } else {
      note('Hold, buy or sell', 'No directional signal from the latest observations. Avoid inferring a breakout from these prices alone.');
    }
    if (!shares) {
      note('Covered calls', 'One standard contract requires 100 shares in one account, about ' + usd(last * 100) + ' at this price. Assignment caps upside at the strike.');
      return;
    }
    rows.forEach((h, i) => {
      const {available, reserved, unknown} = coverage[i];
      const label = 'Covered calls · ' + (h.account || 'No account');
      if (unknown || !h.account) return note(label, 'Verify the account and recorded call quantities before writing calls.');
      const capacity = (reserved ? count(reserved) + ' shares already committed. ' : '') +
        available + ' additional standard ' + (available === 1 ? 'contract' : 'contracts') + ' covered by recorded shares.';
      if (!available) return note(label, capacity + ' Each new call requires 100 free shares in this account.');
      const basis = Number(h.share_price);
      const risk = basis > last ? ' At a strike near ' + usd(last) + ', assignment would leave about ' +
        usd((basis - last) * 100) + ' in stock losses per contract before premiums.' : '';
      note(label, capacity + ' ' + (rising ? 'Assignment could cut short the recent rally.' :
        'Premium offers limited downside protection and the strike caps rebound gains.') + risk +
        ' Compare the strike plus premium per share with your intended exit price.');
    });
  }

  function describe(prices, low, high, band) {
    const {period, interval} = series;
    const unit = {daily:'day', weekly:'week', monthly:'month', '5min':'5-minute interval'}[interval] || 'period';
    const range = period === 'ALL' ? 'All time' : period;
    analysis.hidden = false;
    analysis.querySelector('strong').textContent = 'Technical analysis · ' + ticker + ' · ' + range;
    investorNotes(prices, band);
    const body = analysis.querySelector('p');
    const first = prices[0], last = prices.at(-1);
    if (prices.length < 2) {
      body.textContent = 'Only one price is available for this range. A trend requires at least two.';
      return;
    }
    const move = from => last === from ? 'was unchanged' :
      (last > from ? 'rose ' : 'fell ') + Math.abs((last / from - 1) * 100).toFixed(2) + '%';
    const notes = ['The price ' + move(first) + ' over the selected range.'];
    if (high === low) notes[0] = 'Every recorded price was ' + usd(last) + '.';
    else {
      if (prices.length >= 3) {
        const steps = Math.ceil((prices.length - 1) / 4);
        const recent = prices.at(-1 - steps);
        const reversal = (last - recent) * (last - first) < 0;
        notes.push('It ' + move(recent) + ' over the last ' + steps + ' ' + unit +
          (steps === 1 ? '' : 's') + (reversal ? ', moving against the overall trend.' : '.'));
      }
      const position = last === high ? 'at the high' : last === low ? 'at the low' :
        (100 * (1 - last / high)).toFixed(2) + '% below the high';
      notes.push('Closing prices ranged from ' + usd(low) + ' to ' + usd(high) + ', with the latest ' + position + '.');
    }
    if (band) {
      const [lower, mean, upper] = band;
      const side = Math.abs(last - mean) < 1e-9 ? 'at' : last > mean ? 'above' : 'below';
      const zone = last < lower ? 'below the lower Bollinger Band' :
        last > upper ? 'above the upper Bollinger Band' : 'within the Bollinger Bands';
      notes.push('The latest price is ' + side + ' the 20-period average of ' + usd(mean) + ' and ' + zone + '.');
    }
    body.textContent = notes.join(' ');
  }

  function draw() {
    const width = svg.clientWidth;
    if (!series || !width) return;
    svg.replaceChildren();
    const {points, interval} = series;
    const prices = points.map(p => p[1]);
    const end = points.length - 1;
    let low = Math.min(...prices), high = Math.max(...prices);
    const priceLow = low, priceHigh = high;
    const bands = [];
    if (toggle.checked) {
      const history = [...(series.prior || []), ...prices];
      for (let i = 0; i <= end; i++) {
        const stop = history.length - end + i;
        if (stop < 20) continue;
        const sample = history.slice(stop - 20, stop);
        const mean = sample.reduce((sum, p) => sum + p, 0) / 20;
        const spread = 2 * Math.sqrt(sample.reduce((sum, p) => sum + (p - mean) ** 2, 0) / 20);
        bands[i] = [mean - spread, mean, mean + spread];
        low = Math.min(low, mean - spread);
        high = Math.max(high, mean + spread);
      }
    }
    describe(prices, priceLow, priceHigh, bands[end]);
    const holdings = positions();
    const shares = holdings.reduce((sum,h) => sum + Number(h.quantity), 0);
    const cost = shares > 0 && holdings.every(h => Number.isFinite(+h.share_price) && +h.share_price > 0)
      ? holdings.reduce((sum,h) => sum + h.quantity * h.share_price, 0) / shares : null;
    if (cost !== null) {
      low = Math.min(low, cost);
      high = Math.max(high, cost);
    }
    const movementColor = i => i > 0 && prices[i] < prices[i-1] ? '#f46470' : '#30bd83';
    const left = Math.max(usd(low).length, usd(high).length) * 8 + 10, right = width - 9;
    const x = i => end ? left + (right-left)*i/end : (left+right)/2;
    const y = p => high === low ? 13 + plotHeight/2 : plotBottom - plotHeight*(p-low)/(high-low);
    const label = (x,y,text,anchor) => shape('text', {x,y,fill:'currentColor','font-size':12,'text-anchor':anchor}, text);
    for (const p of new Set([low,(low+high)/2,high])) {
      shape('line',{x1:left,x2:right,y1:y(p),y2:y(p),stroke:'currentColor',opacity:0.18});
      label(left-7,y(p)+4,usd(p),'end');
    }
    const ticks = Math.min(end, Math.max(1,Math.floor((right-left)/105)));
    for (let i=0;i<=ticks;i++) {
      const stamp = points[Math.round(end*i/(ticks||1))][0];
      label(x(end*i/(ticks||1)),plotBottom + 23,interval === '5min' ? stamp.slice(11) : stamp,
        !ticks ? 'middle' : !i ? 'start' : i===ticks ? 'end' : 'middle');
    }
    if (bands.length) {
      for (const k of [0, 1, 2]) {
        const coords = [];
        bands.forEach((band, i) => coords.push(x(i) + ',' + y(band[k])));
        const stroke = k === 1 ? '#e1b755' : '#64b5f6';
        if (coords.length === 1) shape('circle', {cx:x(end), cy:y(bands[end][k]), r:2, fill:stroke});
        else shape('polyline', {points:coords.join(' '), fill:'none', stroke,
          'stroke-width':1.5, 'stroke-dasharray':k === 1 ? '5 4' : 'none'});
      }
    }
    const legend = document.createElement('span');
    if (cost !== null) {
      const color = prices[end] >= cost ? '#30bd83' : '#f46470';
      shape('line', {x1:left, x2:right, y1:y(cost), y2:y(cost), stroke:color,
        'stroke-width':2, 'stroke-dasharray':'9 5', 'data-cost':cost});
      legend.style.color = color;
      legend.textContent = ' · ' + (holdings.length > 1 ? 'Weighted average cost ' : 'Cost ') + usd(cost);
    }
    const paths = new Map();
    for (let i = 1; i <= end; i++) {
      const color = movementColor(i);
      const segment = `M${x(i-1)},${y(prices[i-1])}L${x(i)},${y(prices[i])}`;
      paths.set(color, (paths.get(color) || '') + segment);
    }
    for (const [stroke, d] of paths) {
      shape('path', {d, fill:'none', stroke, 'stroke-width':2.5, 'stroke-linecap':'round'});
    }
    signalList.replaceChildren();
    signalList.hidden = !signals.checked;
    if (signals.checked) {
      const hits = series.scan.hits;
      if (!hits.length) {
        signalList.textContent = prices.length < 8 ?
          'Technical signals need at least 8 prices. Try a wider range.' :
          'No matching breakouts in this range. Some patterns require up to 15 prices.';
      } else {
        const picker = document.createElement('select');
        picker.setAttribute('aria-label','Inspect technical signal');
        picker.style.cssText = 'max-width:100%;min-height:36px;font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:5px';
        const detail = document.createElement('div');
        detail.style.marginBlock = '6px';
        const active = series.activePattern ?? hits.at(-1);
        const color = m => m.direction > 0 ? '#30bd83' : '#f46470';
        const choose = m => {
          series.activePattern = m;
          selectedIndex = m.i;
          draw();
        };
        for (const m of [...hits].reverse()) {
          const caption = (m.direction > 0 ? '▲ ' : '▼ ') + m.name + ' · ' + points[m.i][0];
          picker.add(new Option(caption,String(m.i),false,m===active));
          const cx = x(m.i), cy = Math.max(7, Math.min(plotBottom + 4, y(prices[m.i]) + m.direction*9));
          const marker = shape('path',{d:'M0 -6 L6 5 L-6 5 Z',
            transform:'translate('+cx+' '+cy+') scale(1 '+m.direction+')',
            fill:color(m),stroke:'currentColor','stroke-width':m===active?1.5:.5,
            cursor:'pointer','data-signal':m.name});
          marker.onclick = () => choose(m);
          const title = document.createElementNS(svg.namespaceURI,'title');
          title.textContent = caption;
          marker.append(title);
        }
        picker.onchange = () => {
          choose(hits.find(m => m.i === Number(picker.value)));
          signalList.querySelector('select').focus({preventScroll:true});
        };
        const {start,i,trigger,stop,direction} = active;
        for (const level of [trigger,stop]) {
          shape('line',{x1:x(start),x2:x(i),y1:y(level),y2:y(level),
            stroke:color(active),'stroke-width':1.6,'stroke-dasharray':level===stop?'2 4':'8 4',
            'pointer-events':'none'});
        }
        detail.textContent = (direction>0?'Bullish':'Bearish') + ' · ' + points[start][0] + ' to ' +
          points[i][0] + ' · Breakout ' + usd(prices[i]) + ' · Trigger ' + usd(trigger) +
          ' (dashed) · Stop reference ' + usd(stop) + ' (dotted)' + (active.status === 'Failed' ? '' : ' · ' + active.status);
        explainFailure(detail, active);
        const help = document.createElement('small');
        help.textContent = 'Potential patterns from sampled prices. Historical signals can fail. Stop levels are illustrative.';
        signalList.append('Technical signals (' + hits.length + ')  ', picker, detail, help);
      }
    }
    const cursor = shape('line',{'pointer-events':'none',y1:10,y2:plotBottom + 5,stroke:'currentColor','stroke-dasharray':'3 4',opacity:0.45});
    const dot = shape('circle',{r:4,'pointer-events':'none'});
    function inspect(i) {
      const base = selectedIndex ?? 0;
      const change = (prices[end] / prices[base] - 1) * 100;
      summary.textContent = ticker + ' · ' + usd(prices[end]) + (end ?
        ' · ' + (change > 0 ? '+' : '') + change.toFixed(2) + '% since ' + points[base][0] +
        (interval === '5min' ? ' ET' : '') : ' · One price available');
      if (cost !== null) summary.append(legend);
      svg.setAttribute('aria-label', summary.textContent);
      dot.setAttribute('fill', movementColor(i));
      for (const key of ['x1','x2']) cursor.setAttribute(key,x(i));
      dot.setAttribute('cx',x(i));
      dot.setAttribute('cy',y(prices[i]));
      readout.textContent = points[i][0] + (interval==='5min' ? ' ET' : '') + ' · ' + usd(prices[i]) +
        ' · ' + interval + ' · Tradier · Prices may be delayed';
      if (toggle.checked) {
        readout.textContent += bands[i]
          ? ' · Lower ' + usd(bands[i][0]) + ' · SMA ' + usd(bands[i][1]) + ' · Upper ' + usd(bands[i][2])
          : ' · Bollinger Bands need 20 prices';
      }
    }
    svg.onpointerdown = svg.onpointermove = e => {
      const ratio = (e.clientX-svg.getBoundingClientRect().left-left)/(right-left);
      selectedIndex = Math.round(Math.min(1,Math.max(0,ratio))*end);
      inspect(selectedIndex);
    };
    inspect(selectedIndex ?? end);
  }

  async function load(period) {
    context?.onPeriod?.(period);
    controller?.abort();
    controller = new AbortController();
    const {signal} = controller;
    for (const b of ranges.children) {
      const active = b.dataset.period === period;
      b.setAttribute('aria-pressed',String(active));
      b.style.background = active ? '#214569' : '';
      b.style.color = active ? '#a9ddff' : '';
      b.style.border = active ? '1px solid #60bfff' : '1px solid var(--line)';
    }
    series = null;
    signalList.hidden = true;
    decision.hidden = true;
    analysis.hidden = true;
    analysis.querySelector("p").textContent = "";
    svg.onpointerdown = svg.onpointermove = null;
    svg.replaceChildren();
    svg.setAttribute('height',0);
    readout.textContent = '';
    summary.textContent = 'Loading price history…';
    try {
      const params = new URLSearchParams({symbol:ticker,period});
      const response = await fetch('/options/api/price-history?' + params,{signal});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (signal.aborted) return;
      if (!data.points.length) {
        summary.textContent = 'No prices available for this range. Try another range.';
        return;
      }
      const scan = assessPatterns(data.points.map(p => p[1]), data);
      const patternSummary = scan.mixed ? 'Mixed bullish and bearish breakouts' :
        scan.lead ? scan.strength + (scan.direction > 0 ? ' bullish' : ' bearish') +
          ' · ' + scan.lead.name + ' · ' + data.points[scan.lead.i][0] + (scan.caution ? ' · Weak confirmation' : '') :
        data.points.length < 8 ? 'Too few prices for a breakout' : 'No active breakout';
      series = {...data, period, scan, patternSummary};
      renderPatterns();
      if (context) showDecision(decision, ticker, series, context, positions(), signal);
      selectedIndex = null;
      svg.setAttribute('height',plotBottom + 36);
      draw();
    } catch {
      if (!signal.aborted) summary.textContent = 'Price history unavailable. Select a range to retry.';
    }
  }

  for (const period of ['1D','1W','1M','3M','6M','9M','1Y','2Y','3Y','5Y','7Y','ALL','YTD']) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = period === 'ALL' ? 'All time' : period;
    b.dataset.period = period;
    b.style.cssText = 'padding:6px 10px;min-height:36px;border-radius:6px;cursor:pointer';
    b.onclick = () => load(period);
    ranges.append(b);
  }
  new ResizeObserver(draw).observe(svg);
  return (symbol, getPositions, briefing) => {
    context = briefing;
    if (briefing) briefing.loadData().catch(() => null).then(data => {
      if (context !== briefing) return;
      briefing.ready = true;
      briefing.financial = data?.financial;
      if (series) showDecision(decision, ticker, series, context, positions(), controller.signal);
    });
    positions = getPositions;
    ticker = symbol;
    load('ALL');
  };
}

(() => {
  const modal = document.getElementById('price-chart');
  const inline = modal.cloneNode(true);
  inline.id = 'briefing-price-chart';
  const notes = inline.querySelector('[data-investor]');
  const details = document.createElement('details');
  const heading = document.createElement('summary');
  heading.textContent = 'Position details and trade scenarios';
  notes.before(details);
  details.append(heading, notes);
  const showModal = setupPriceChart(modal);
  const showInline = setupPriceChart(inline);
  document.addEventListener('rhtc:holding-opened', ({detail}) => showModal(detail.symbol, () => quoteHoldingRows(detail.symbol, detail.accounts || [])));
  const about = document.createElement('details');
  about.open = true;
  about.style.cssText = 'border-bottom:1px solid var(--line);padding-bottom:10px;margin-bottom:10px';
  inline.prepend(about);
  let profileRequest;
  window.showBriefingPriceChart = (symbol, before, positions, briefing) => {
    before.before(inline);
    profileRequest?.abort();
    profileRequest = new AbortController();
    void showBriefingCompany(about, symbol, profileRequest.signal);
    showInline(symbol, positions, briefing);
  };
})();
