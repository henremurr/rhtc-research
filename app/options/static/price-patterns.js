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
  ['Double bottom', null, [10,5,0,4,7,4,0,4,6], 4,6],
  ['Diamond bottom', null, [12,8,4,7,2,9,0,8,2,7,4,6], 9,10],
  [null, 'Rectangle top', [12,6,0,5,0,5,0,5,4], 7,6],
  [null, 'Head and shoulders top', [10,6,3,7,4,0,4,7,3,5,6], 7,8]
];

function detectPricePatterns(prices) {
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
        for (let i=width+1; i<prices.length; i++) {
          const start = i-width-1;
          const trigger = prices[start+offset(pivot)], stop = prices[start+offset(risk)];
          if (direction*(prices[i-1]-trigger)>0 || direction*(prices[i]-trigger)<=0 ||
              direction*(trigger-stop)<=0) continue;
          const window = prices.slice(start,i);
          const high = Math.max(...window), low = Math.min(...window);
          const range = high-low;
          if (range < low*.002 || direction*(prices[i]-trigger)<range*.02) continue;
          const origin = direction===1 ? low : high;
          let error = 0;
          for (let j=0; j<window.length; j++) {
            const delta = direction*(window[j]-origin)/range - model[j];
            error += delta*delta;
          }
          const score = Math.sqrt(error/window.length);
          if (score <= .13) matches.push({name,direction,start,i,trigger,stop,score});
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
if (typeof module !== 'undefined') module.exports = {detectPricePatterns,pricePatterns};
