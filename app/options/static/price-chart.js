function setupPriceChart(panel) {
  const svg = panel.querySelector('svg');
  const ranges = panel.querySelector('[data-price-ranges]');
  const summary = panel.querySelector('[data-price-summary]');
  const readout = panel.querySelector('[data-price-readout]');
  const usd = n => '$' + n.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:n < 1 ? 4 : 2});
  let ticker, controller, series;
  panel.style.paddingBlock = '10px';

  function shape(tag, attrs, text = '') {
    const el = document.createElementNS(svg.namespaceURI, tag);
    for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
    el.textContent = text;
    svg.append(el);
    return el;
  }

  function draw() {
    const width = svg.clientWidth;
    if (!series || !width) return;
    svg.replaceChildren();
    const {points, interval} = series;
    const prices = points.map(p => p[1]);
    const end = points.length - 1;
    const low = Math.min(...prices), high = Math.max(...prices);
    const color = prices[end] > prices[0] ? '#30bd83' : prices[end] < prices[0] ? '#f46470' : '#d9b755';
    const left = usd(high).length * 8 + 10, right = width - 9;
    const x = i => end ? left + (right-left)*i/end : (left+right)/2;
    const y = p => high === low ? 91 : 169 - 156*(p-low)/(high-low);
    const label = (x,y,text,anchor) => shape('text', {x,y,fill:'currentColor','font-size':12,'text-anchor':anchor}, text);
    for (const p of new Set([low,(low+high)/2,high])) {
      shape('line',{x1:left,x2:right,y1:y(p),y2:y(p),stroke:'currentColor',opacity:0.18});
      label(left-7,y(p)+4,usd(p),'end');
    }
    const ticks = Math.min(end, Math.max(1,Math.floor((right-left)/105)));
    for (let i=0;i<=ticks;i++) {
      const stamp = points[Math.round(end*i/(ticks||1))][0];
      label(x(end*i/(ticks||1)),192,interval === '5min' ? stamp.slice(11) : stamp,
        !ticks ? 'middle' : !i ? 'start' : i===ticks ? 'end' : 'middle');
    }
    shape('polyline',{points:prices.map((p,i)=>x(i)+','+y(p)).join(' '),fill:'none',stroke:color,
      'stroke-width':2.5,'stroke-linejoin':'round'});
    const cursor = shape('line',{y1:10,y2:174,stroke:'currentColor','stroke-dasharray':'3 4',opacity:0.45});
    const dot = shape('circle',{r:4,fill:color});
    function inspect(i) {
      for (const key of ['x1','x2']) cursor.setAttribute(key,x(i));
      dot.setAttribute('cx',x(i));
      dot.setAttribute('cy',y(prices[i]));
      readout.textContent = points[i][0] + (interval==='5min' ? ' ET' : '') + ' · ' + usd(prices[i]) +
        ' · ' + interval + ' · Tradier · Prices may be delayed';
    }
    svg.onpointerdown = svg.onpointermove = e => {
      const ratio = (e.clientX-svg.getBoundingClientRect().left-left)/(right-left);
      inspect(Math.round(Math.min(1,Math.max(0,ratio))*end));
    };
    inspect(end);
  }

  async function load(period) {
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
      series = data;
      const first = data.points[0], last = data.points.at(-1);
      const change = (last[1]/first[1]-1)*100;
      summary.textContent = ticker + ' · ' + usd(last[1]) + (data.points.length > 1 ?
        ' · ' + (change>0?'+':'') + change.toFixed(2) + '% since ' + first[0] + (period==='1D'?' ET':'') : ' · One price available');
      svg.setAttribute('aria-label',summary.textContent);
      svg.setAttribute('height',205);
      draw();
    } catch {
      if (!signal.aborted) summary.textContent = 'Price history unavailable. Select a range to retry.';
    }
  }

  for (const period of ['1D','1W','1M','3M','6M','YTD','1Y','5Y','ALL']) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = period === 'ALL' ? 'All time' : period;
    b.dataset.period = period;
    b.style.cssText = 'padding:6px 10px;min-height:36px;border-radius:6px;cursor:pointer';
    b.onclick = () => load(period);
    ranges.append(b);
  }
  new ResizeObserver(draw).observe(svg);
  return symbol => {
    ticker = symbol;
    load('ALL');
  };
}

(() => {
  const modal = document.getElementById('price-chart');
  const inline = modal.cloneNode(true);
  inline.id = 'briefing-price-chart';
  const showModal = setupPriceChart(modal);
  const showInline = setupPriceChart(inline);
  document.addEventListener('rhtc:holding-opened', ({detail}) => showModal(detail.symbol));
  window.showBriefingPriceChart = (symbol, before) => {
    before.before(inline);
    showInline(symbol);
  };
})();
