// Each alternative is independent. Unchanged positions cancel against the hold baseline.
function comparePortfolio(
  snapshot,
  targets,
  { turnover, cap, income, upside, shock, from, reduction, closeCalls },
) {
  const stocks = Object.entries(snapshot.stocks);
  const trims = [];
  const total = stocks.reduce((v, [, r]) => v + (r.spot || 0) * r.quantity, 0);
  const rotations = [],
    rolls = [],
    writes = [];
  for (const [symbol, r] of stocks) {
    if (!r.quantity || r.cash || (from && from !== symbol)) continue;
    for (const old of r.recorded || []) {
      const choices = (old.calls || [])
        .filter((c) => c.strike >= old.strike && c.strike >= r.spot * (1 + upside / 100))
        .map((c) => {
          const credit = (c.bid - old.ask) * old.qty * 100;
          const lift = (c.strike - old.strike) * old.qty * 100;
          return {
            c,
            credit,
            lift,
            rank: credit + (1 - income) * Math.min(lift, (r.spot * old.qty * 100 * shock) / 100),
          };
        })
        .sort((a, b) => b.rank - a.rank);
      rolls.push({ symbol, old, choices });
    }
    const contract = (stock) =>
      stock.calls.filter((c) => c.strike >= stock.spot * (1 + upside / 100)).sort((a, b) => b.bid - a.bid)[0];
    const current = contract(r);
    if (current && r.free >= 100) {
      const lots = Math.floor(r.free / 100);
      writes.push({ symbol, lots, c: current, premium: lots * 100 * current.bid, spot: r.spot });
    }
    if (r.blocked) continue;
    const closable = closeCalls ? (r.recorded || []).filter((o) => o.ask).sort((a, b) => a.ask - b.ask) : [];
    const maxSale = Math.floor(
      Math.min(
        (total * turnover) / 100 / r.spot,
        (r.quantity * reduction) / 100,
        r.free + closable.reduce((n, o) => n + 100 * o.qty, 0),
      ),
    );
    if (!maxSale) continue;
    function close(sale) {
      let need = Math.ceil(Math.max(0, sale - r.free) / 100);
      const legs = [];
      for (const old of closable) {
        if (!need) break;
        const qty = Math.min(need, old.qty);
        legs.push({ ...old, qty });
        need -= qty;
      }
      return legs;
    }
    const cost = (legs) => legs.reduce((v, o) => v + 100 * o.qty * o.ask, 0);
    const trimLegs = close(maxSale);
    if (maxSale * r.spot >= cost(trimLegs))
      trims.push({
        symbol,
        sale: maxSale,
        legs: trimLegs,
        debit: cost(trimLegs),
        cash: maxSale * r.spot - cost(trimLegs),
        left: r.quantity - maxSale,
      });
    if (!Number.isFinite(r.move)) continue;
    for (const target of targets) {
      const t = snapshot.stocks[target];
      if (
        !t?.spot ||
        t.cash ||
        symbol === target ||
        !Number.isFinite(t.move) ||
        t.end !== r.end ||
        t.start !== r.start
      )
        continue;
      const room = (total * cap) / 100 - t.quantity * t.spot;
      // Compare every feasible number of buybacks, including leaving all calls intact.
      const limit = Math.ceil(Math.max(0, maxSale - r.free) / 100);
      for (let count = 0; count <= limit; count++) {
        const available = Math.min(maxSale, r.free + count * 100);
        const legs = close(available),
          debit = cost(legs);
        const shares = Math.floor(Math.min(room, available * r.spot - debit) / t.spot);
        if (shares < 1) continue;
        const sale = Math.ceil((shares * t.spot + debit) / r.spot - 1e-10);
        if (sale > available || (count && sale <= r.free + (count - 1) * 100)) continue;
        const proceeds = sale * r.spot,
          invested = shares * t.spot;
        const next = contract(t);
        const lots = next && income > 0 ? Math.floor(shares / 100) : 0;
        const gross = lots ? next.bid * 100 * lots : 0;
        const premium = gross - debit;
        const holdPremium = current ? current.bid * 100 * Math.floor(Math.min(sale, r.free) / 100) : 0;
        const gap = t.move - r.move;
        const stress = shock / 100;
        const capLoss = lots ? Math.max(0, t.spot * (1 + stress) - next.strike) * 100 * lots : 0;
        // Bound the momentum term so a single speculative spike cannot dominate.
        const rank =
          ((1 - income) * Math.max(-1, Math.min(1, gap / 20)) * invested) / total +
          (income * (premium - holdPremium)) / (0.03 * total);
        const holdAt = (move) =>
          proceeds * move -
          legs.reduce((v, o) => v + 100 * o.qty * Math.max(0, r.spot * (1 + move) - o.strike), 0);
        rotations.push({
          symbol,
          legs,
          debit,
          gross,
          target,
          sale,
          shares,
          proceeds,
          invested,
          lots,
          premium,
          holdPremium,
          call: lots ? next : null,
          gap,
          rank,
          down: premium - invested * stress,
          up: premium + invested * stress - capLoss,
          hold: holdAt(stress),
          holdFlat: holdAt(0),
          holdDown: holdAt(-stress),
          weight: (100 * (t.quantity * t.spot + invested)) / total,
        });
      }
    }
  }
  rotations.sort((a, b) => b.rank - a.rank);
  writes.sort((a, b) => b.premium - a.premium);
  return { total, rotations, writes, rolls, trims };
}

// Changes in combined account value relative to leaving the gross amount in the IRA.
// Existing borrowing costs cancel in this comparison and are displayed separately.
function distributionModel({ gross, apr, days, debt, equity, stress, iraReturn, stock, call }) {
  const cents = (value) => Math.round(value * 100) / 100;
  const withheld = cents(gross * 0.33),
    deposit = cents(gross - withheld),
    rate = ((apr / 100) * days) / 365;
  const retained = (gross * iraReturn) / 100;
  const paydown = Math.min(debt, deposit);
  const cases = [];
  for (const leverage of [1, 100 / equity]) {
    if (!stock?.spot) break;
    const shares = Math.floor((deposit * leverage) / stock.spot + 1e-10);
    const invested = shares * stock.spot;
    const borrowed = Math.max(0, invested - deposit);
    const interest = borrowed * rate;
    const contracts = call ? Math.floor(shares / 100) : 0;
    const premium = contracts ? contracts * call.bid * 100 : 0;
    const pnl = (move) =>
      cents(
        invested * move +
          premium -
          interest -
          withheld -
          retained -
          (contracts ? contracts * 100 * Math.max(0, stock.spot * (1 + move) - call.strike) : 0),
      );
    // Solve for the underlying return that closes the IRA gap, including capped shares.
    const needed = withheld + interest + retained - premium;
    const strikeReturn = contracts ? call.strike / stock.spot - 1 : Infinity;
    const uncapped = shares - contracts * 100;
    let hurdle = invested ? needed / invested : null;
    if (hurdle > strikeReturn) {
      hurdle = uncapped ? strikeReturn + (needed - invested * strikeReturn) / (uncapped * stock.spot) : null;
    }
    cases.push({
      shares,
      invested,
      borrowed,
      interest,
      contracts,
      premium,
      hurdle,
      down: pnl(-stress / 100),
      flat: pnl(0),
      up: pnl(stress / 100),
    });
    if (equity === 100) break;
  }
  return {
    withheld,
    deposit,
    rate,
    retained,
    paydown,
    saved: paydown * rate,
    paydownDelta: paydown * rate - withheld - retained,
    cases,
  };
}
if (typeof module !== "undefined") module.exports = { comparePortfolio, distributionModel };
