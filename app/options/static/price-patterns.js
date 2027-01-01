// Reference shapes in relative price units, ending just before a breakout.
// Each threshold and risk index refers to a point within the shape.
const pricePatterns = [
  ['Bullish flag', 'Bearish flag', [0,3,7,10,7,9,6,8,5,7], 7,8],
  ['Bullish pennant', 'Bearish pennant', [0,4,8,12,6,11,7,10,8,9], 7,8],
  ['Cup with handle', 'Inverted cup with handle', [10,6,3,1,0,1,3,6,10,8,7,8], 8,10],
  ['Ascending triangle', 'Descending triangle', [0,5,10,2,10,4,10,6,9], 6,7],
  ['Bullish symmetrical triangle', 'Bearish symmetrical triangle', [0,5,12,2,10,4,9,6,8], 6,7],
  ['Measured move up', 'Measured move down', [0,2,5,8,10,7,10,7,10,7,9], 8,9],
  ['Ascending scallop', 'Descending scallop', [8,4,2,1,1,1.5,2.5,4,6,7], 0,3],
  ['Three rising valleys', 'Three descending peaks', [8,0,6,2,8,4,7], 4,5],
  ['Falling wedge', 'Rising wedge', [12,4,9,2,6,1,4,0,3,1,2], 8,7],
  ['Bullish channel breakout', 'Bearish channel breakdown', [0,6,2,8,4,10,6,12,8,11], 7,8],
  ['Triple bottom', 'Triple top', [12,6,0,4,8,4,0,4,8,4,0,4,7], 8,10],
  ['Rounding bottom', 'Rounding top', [12,9,6,4,2,1,0,0,1,2,4,6,9,11], 0,6],
  ['Double bottom', 'Double top', [10,5,0,4,7,4,0,4,6], 4,6],
  ['Diamond bottom', 'Diamond top', [12,8,4,7,2,9,0,8,2,7,4,6], 9,10],
  ['Rectangle bottom', 'Rectangle top', [12,6,0,5,0,5,0,5,4], 7,6],
  ['Inverse head and shoulders', 'Head and shoulders top', [10,6,3,7,4,0,4,7,3,5,6], 7,8]
];

function detectPricePatterns(prices, forming) {
  const matches = [];
  if (prices.some(p => !Number.isFinite(p) || p <= 0)) return matches;
  for (const [bull, bear, shape, pivot, risk] of pricePatterns) {
    const min = Math.min(...shape), span = Math.max(...shape) - min;
    for (const direction of [1,-1]) {
      const name = direction === 1 ? bull : bear;
      if (!name) continue;
      // Stretch the reference across several window lengths. Compare every
      // close so that sampling just the vertices cannot hide intervening moves.
      for (const scale of [1,1.5,2,3,4]) {
        const width = Math.round((shape.length-1)*scale);
        const offset = k => Math.round(k*width/(shape.length-1));
        const model = Array.from({length:width+1}, (_,j) => {
          const t = j*(shape.length-1)/width;
          const k = Math.min(Math.floor(t),shape.length-2);
          return (shape[k]+(shape[k+1]-shape[k])*(t-k)-min)/span;
        });
        for (let i=width+1; i<prices.length + (forming ? 1 : 0); i++) {
          const pending = i === prices.length;
          const start = i-width-1;
          const trigger = prices[start+offset(pivot)], stop = prices[start+offset(risk)];
          if (direction*(prices[i-1]-trigger)>0 || (pending ? direction*(prices[i-1]-stop)<=0 : direction*(prices[i]-trigger)<=0) ||
              direction*(trigger-stop)<=0) continue;
          const window = prices.slice(start,i);
          const high = Math.max(...window), low = Math.min(...window);
          const range = high-low;
          if (range < low*.002 || (!pending && direction*(prices[i]-trigger)<range*.02)) continue;
          const origin = direction===1 ? low : high;
          let error = 0;
          for (let j=0; j<window.length; j++) {
            const delta = direction*(window[j]-origin)/range - model[j];
            error += delta*delta;
          }
          const score = Math.sqrt(error/window.length);
          if (score <= .13) (pending ? forming : matches).push({name,direction,start,i,trigger,stop,score,range});
        }
      }
    }
  }
  // Keep the closest fit per breakout and suppress adjacent duplicate alerts.
  const result = [];
  for (const m of matches.sort((a,b) => a.i-b.i || a.score-b.score)) {
    if (result.at(-1)?.i === m.i) continue;
    if (result.some(r => r.name === m.name && m.i-r.i <= 3)) continue;
    result.push(m);
  }
  return result;
}

function priceIndicators(values) {
  const mean = a => a.reduce((s,v) => s+v,0)/a.length;
  function ema(a,n) {
    if (a.length < n) return [];
    const result = [mean(a.slice(0,n))];
    for (const v of a.slice(n)) result.push(result.at(-1)+(v-result.at(-1))*2/(n+1));
    return result;
  }
  let rsi = null;
  if (values.length >= 15) {
    const changes = values.slice(1).map((v,i) => v-values[i]);
    function smooth(sign) {
      const moves = changes.map(v => Math.max(0,sign*v));
      return moves.slice(14).reduce((avg,v) => (avg*13+v)/14,mean(moves.slice(0,14)));
    }
    const gain = smooth(1), loss = smooth(-1);
    rsi = gain+loss ? 100*gain/(gain+loss) : 50;
  }
  const fast = ema(values,12);
  const macd = ema(values,26).map((v,i) => fast[i+14]-v);
  const signal = ema(macd,9);
  const spread = end => mean(values.slice(end-20,end))-mean(values.slice(end-50,end));
  const n = values.length;
  const current = n >= 50 ? spread(n) : null;
  const previous = n >= 51 ? spread(n-1) : null;
  const cross = previous === null ? null : previous <= 0 && current > 0 ? 1 :
    previous >= 0 && current < 0 ? -1 : 0;
  return {rsi, macd:macd.at(-1), signal:signal.at(-1), spread:current, cross};
}

function breakoutVolume(volumes,index) {
  const sample = volumes.slice(Math.max(0,index-20),index);
  if (sample.length !== 20 || !sample.every(Number.isFinite) || !Number.isFinite(volumes[index])) return null;
  const total = sample.reduce((sum,v) => sum+v,0);
  return total > 0 ? volumes[index]*20/total : null;
}

// Count sampled bars so the assessment follows the selected chart interval.
function assessPatterns(prices, {prior=[], volumes=[], prior_volumes=[]}={}) {
  const indicators = priceIndicators([...prior,...prices]);
  const volumeHistory = [...prior_volumes,...volumes];
  const forming = [];
  const hits = detectPricePatterns(prices, forming);
  const last = prices.length - 1;
  for (const hit of hits) {
    const {i, direction, stop, trigger} = hit;
    const age = last - i;
    hit.volumeRatio = breakoutVolume(volumeHistory,prior_volumes.length+i);
    const offset = prices.slice(i, i + 10).findIndex(p => direction * (p - stop) <= 0);
    const failed = offset >= 0;
    if (failed) hit.failureIndex = i + offset;
    hit.status = failed ? 'Failed' : age >= 10 ? 'Expired' : 'Confirmed';
    hit.weight = hit.status === 'Confirmed' ?
      (10 - age) * (direction * (prices[last] - trigger) > 0 ? 1 : 0.5) : 0;
  }
  const rows = [];
  for (const [up, down, shape] of pricePatterns) {
    for (const name of [up, down].filter(Boolean)) {
      const history = hits.filter(h => h.name === name);
      const pending = forming.filter(h => h.name === name).sort((a,b) => a.score - b.score)[0];
      if (pending) history.push({...pending, i:last, status:'Forming', weight:0});
      rows.push({name, direction:name === up ? 1 : -1, reversal:/bottom|top|shoulders|wedge/i.test(name),
        required:shape.length, history});
    }
  }
  const active = hits.filter(h => h.weight);
  const mixed = new Set(active.map(h => h.direction)).size > 1;
  const lead = active.sort((a,b) => b.weight - a.weight || b.i - a.i)[0];
  const direction = mixed ? 0 : lead?.direction || 0;
  const strength = mixed ? 'Mixed' : !lead ? 'None' : lead.weight >= 7 ? 'Strong' :
    lead.weight >= 4 ? 'Moderate' : 'Weak';
  const {rsi,macd,signal,spread} = indicators;
  const votes = [rsi === null ? NaN : rsi-50, macd-signal, spread].filter(Number.isFinite);
  const against = votes.filter(v => direction*v < 0).length;
  const supporting = votes.filter(v => direction*v > 0).length;
  const caution = direction !== 0 && (against >= 2 || lead.volumeRatio !== null && lead.volumeRatio < 1);
  return {rows, hits, mixed, direction, strength, lead, indicators, against, supporting, caution};
}
if (typeof module !== 'undefined') module.exports = {detectPricePatterns,pricePatterns,assessPatterns,priceIndicators,breakoutVolume};
