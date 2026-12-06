'use strict';

(() => {
  const find = id => document.getElementById(id);
  const account = find('review-account');
  const mark = find('review-mark');
  const status = find('review-status');
  const ruleForm = find('review-rule');
  const ruleStatus = find('review-rule-status');
  const saveRuleButton = find('review-save-rule');
  const removeRuleButton = find('review-remove-rule');
  const toggleRuleDetails = find('review-toggle-rule-details');
  const ruleList = find('review-rules');
  const ruleDetailOverrides = new Map();
  let openRuleDetailsByDefault = false;
  const financePanel = find('review-finance-panel');
  const path = '/options/api/dashboard-review';
  const currency = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
  const dateTime = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Los_Angeles', dateStyle: 'medium', timeStyle: 'short'
  });
  let review;
  let sequence = 0;
  let editId;
  let savedTitle;
  let markPending = false;
  let quoteChecks = new Map();
  let automatedChecks = 0;

  function checkCall(item, replacement, fresh = false) {
    const query = new URLSearchParams({expiry: item.due, strike: item.call.strike});
    if (replacement) {
      query.set('roll_expiry', replacement.expiry);
      query.set('roll_strike', replacement.strike);
    }
    const url = path + '/call/' + encodeURIComponent(item.ticker) + '?' + query;
    if (replacement || fresh) return request(url);
    if (!quoteChecks.has(url)) quoteChecks.set(url, request(url));
    return quoteChecks.get(url);
  }

  function capturePercent(call, quote) {
    const premium = call.saved_premium;
    return premium > 0 && quote.ask != null ? (premium - quote.ask * call.contracts * 100) / premium * 100 : null;
  }

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function askUrl(title, {ticker, scope = account.value, period = true} = {}) {
    const params = new URLSearchParams({context: title.slice(0, 500), account: scope});
    if (ticker) params.set('ticker', ticker);
    if (period && review) {
      params.set('from', review.reviewed_date || review.initial_from);
      params.set('through', review.financing.through);
    }
    return '/options/ask-three-peaks?' + params;
  }

  function link(text, href) {
    const element = node('a', text);
    element.href = href;
    return element;
  }

  function button(text, onClick) {
    const element = node('button', text);
    element.type = 'button';
    element.addEventListener('click', onClick);
    return element;
  }

  async function request(url, options) {
    const response = await fetch(url, options);
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Check the entered values and try again.');
    return result;
  }

  function stamp(value) {
    return value && Number.isFinite(Date.parse(value)) ? dateTime.format(new Date(value)) + ' PT' : '';
  }

  function compactList(id, items, draw, empty) {
    const container = find(id);
    container.replaceChildren(...items.slice(0, 3).map(draw));
    if (items.length > 3) {
      const more = node('details');
      more.append(node('summary', 'Show ' + (items.length - 3) + ' more'), ...items.slice(3).map(draw));
      container.append(more);
    }
    if (!items.length) container.append(node('p', empty, 'review-status'));
  }

  function changeItem(item) {
    const row = node('article', '', 'review-item');
    const meta = [item.peak, item.tickers.join(', '),
      item.accounts.join(', ') || (item.tickers.length ? 'Watchlist' : ''), stamp(item.at)].filter(Boolean);
    row.append(node('strong', item.title), node('p', meta.join(' · '), 'review-status'),
      node('p', (item.why || '').slice(0, 340), 'review-details'));
    const actions = node('div', '', 'review-actions review-details');
    if (item.url) actions.append(link(item.source, item.url));
    else actions.append(node('span', item.source));
    actions.append(link('Ask about this', askUrl(item.title, {ticker: item.tickers.join(', ')})));
    row.append(actions);
    if (item.related?.length) {
      const related = node('details', '', 'review-details');
      related.append(node('summary', 'Related source coverage'), ...item.related.map(changeItem));
      row.append(related);
    }
    return row;
  }

  function callForm(item) {
    const form = node('form', '', 'review-call-form');
    const makeInput = (title, type) => {
      const label = node('label', title);
      const field = node('input');
      field.type = type;
      label.append(field);
      form.append(label);
      return field;
    };
    const expiry = makeInput('Replacement expiry', 'date');
    const strike = makeInput('Replacement strike', 'number');
    strike.min = '0.001';
    strike.step = '0.001';
    const check = node('button', 'Check quote');
    const result = node('p', item.call.target ? 'Capture target ' + item.call.target + '%' : '', 'review-status');
    result.setAttribute('role', 'status');
    form.append(check);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (Boolean(expiry.value) !== Boolean(strike.value)) {
        result.textContent = 'Enter both replacement fields to estimate a roll.';
        return;
      }
      check.disabled = true;
      try {
        const quote = await checkCall(item, expiry.value ? {expiry: expiry.value, strike: strike.value} : null, true);
        const contracts = item.call.contracts * 100;
        const capture = capturePercent(item.call, quote);
        const roll = quote.net_per_share == null ? null : quote.net_per_share * contracts;
        const parts = [
          quote.ask == null ? 'Close ask unavailable' : 'Estimated close cost ' + currency.format(quote.ask * contracts),
          capture == null ? 'Capture unavailable' : capture.toFixed(1) + '% captured',
          item.call.target && capture != null ? (capture >= item.call.target ? 'Target reached' : 'Below target') : '',
          quote.last == null ? 'Stock quote unavailable' :
            (quote.last > Number(item.call.strike) ? 'In the money' : quote.last === Number(item.call.strike) ? 'At the money' : 'Out of the money') +
            ' · ' + item.call.contracts * 100 + ' shares subject to assignment',
          expiry.value ? roll == null ? 'Replacement bid or close ask unavailable' :
            (roll >= 0 ? 'Estimated roll credit ' : 'Estimated roll debit ') + currency.format(Math.abs(roll)) : '',
          quote.source === 'tradier_sandbox' ? 'Tradier sandbox, delayed' : 'Tradier quote, execution may differ',
          quote.as_of ? stamp(quote.as_of) : ''
        ];
        result.textContent = parts.filter(Boolean).join(' · ');
      } catch (error) {
        result.textContent = error.message;
      } finally {
        check.disabled = false;
      }
    });
    const details = node('details', '', 'review-details');
    details.append(node('summary', 'Capture, assignment and roll'), form, result);
    return details;
  }

  function decisionItem(item) {
    const row = node('article', '', 'review-item');
    row.append(node('strong', [item.ticker, item.title].filter(Boolean).join(' · ')),
      node('p', [item.due, item.detail].filter(Boolean).join(' · '), 'review-status'),
      link('Ask about this', askUrl(item.title, {ticker: item.ticker, scope: item.call?.account || account.value})));
    if (item.call) row.append(callForm(item));
    if (item.call?.target && item.call.saved_premium > 0 && automatedChecks < 8) {
      ++automatedChecks;
      const capture = node('p', 'Checking premium capture…', 'review-status');
      row.insertBefore(capture, row.querySelector('a'));
      checkCall(item).then(quote => {
        const percent = capturePercent(item.call, quote);
        if (percent == null) {
          capture.textContent = 'Closing ask unavailable';
          return;
        }
        capture.textContent = percent.toFixed(1) + '% captured · ' + item.call.target + '% target' +
          (percent >= item.call.target ? ' reached' : '');
        if (percent >= item.call.target && item.title === 'Covered call') {
          row.querySelector('strong').textContent = item.ticker + ' · Premium capture target reached';
        }
      }).catch(() => { capture.textContent = 'Closing quote unavailable'; });
    }
    return row;
  }

  async function loadExposure() {
    const line = find('review-exposure');
    if (!line || !financePanel.open || line.dataset.requested) return;
    line.dataset.requested = 'true';
    line.textContent = 'Checking Fidelity Brokerage quotes…';
    try {
      const quote = await request(path + '/brokerage-exposure');
      line.textContent = quote.quoted_value == null ? 'Fidelity Brokerage quoted stock value unavailable' :
        ['Fidelity Brokerage quoted stock value ' + currency.format(quote.quoted_value),
          quote.priced + ' of ' + quote.positions + ' holdings priced',
          quote.source === 'tradier_sandbox' ? 'Tradier sandbox, delayed' : 'Tradier',
          quote.oldest_quote_ms ? 'Oldest quote ' + stamp(quote.oldest_quote_ms) : 'Quote time unavailable'].join(' · ');
    } catch {
      line.textContent = 'Fidelity Brokerage quotes unavailable.';
    }
  }

  function financeSection(finance) {
    const container = find('review-financing');
    container.replaceChildren(node('p', finance.since + ' to ' + finance.through + ' · Imported records', 'review-status'));
    const money = amount => amount == null ? 'Unavailable' : currency.format(amount);
    if (['All Accounts', 'Fidelity Brokerage'].includes(account.value)) {
      const exposure = node('p', '', 'review-status');
      exposure.id = 'review-exposure';
      container.append(exposure);
      loadExposure();
    }
    if (finance.brokerage_cost_basis != null) {
      container.append(node('p', 'Fidelity Brokerage recorded stock cost basis ' + money(finance.brokerage_cost_basis)));
    }
    for (const item of finance.accounts) {
      const row = node('article', '', 'review-item');
      row.append(node('strong', item.account), node('p', [
        'Realized option P/L ' + money(item.option_income),
        'Posted margin interest ' + money(item.margin_cost),
        'After posted margin interest ' + money(item.net),
        'Imported cash ' + money(item.cash) + (item.cash_date ? ' (' + item.cash_date + ')' : ''),
        'Buying power unavailable'
      ].join(' · '), 'review-details'));
      if (item.through) row.append(node('p', 'Transactions through ' + item.through, 'review-status'));
      container.append(row);
    }
    if (!finance.accounts.some(item => item.through)) {
      container.append(node('p', 'No imported transactions for this review account.'));
    }
    if (['All Accounts', 'Fidelity Brokerage'].includes(account.value)) {
      container.append(node('p', 'Saved plan estimates per $10,000 borrowed for six months · Margin $625 at 12.5% APR · External credit line $1,025 at 20.5% APR. Actual external interest is unavailable.', 'review-details'));
    }
    container.append(link('View transaction imports', '/options/trading-import'));
  }

  function editRule(rule) {
    ruleForm.reset();
    editId = rule?.id || 'new';
    savedTitle = rule?.title;
    removeRuleButton.hidden = !rule;
    ruleStatus.textContent = '';
    ruleForm.elements.account.value = account.value;
    if (rule) {
      for (const [key, value] of Object.entries(rule)) {
        const field = ruleForm.elements.namedItem(key);
        if (field) field.value = value ?? '';
      }
    }
    ruleForm.hidden = false;
    ruleForm.elements.title.focus();
  }

  function suggestionCard(item) {
    const draft = item.rule;
    const row = node('article', '', 'review-item');
    row.append(node('strong', draft.title),
      node('p', [draft.ticker || item.research?.tickers.join(', '), draft.peak, draft.account].filter(Boolean).join(' · '), 'review-status'),
      node('p', item.reason, 'review-details'));
    const fields = node('details', '', 'review-details');
    fields.append(node('summary', 'Prefilled tracker entry'),
      node('p', 'Status on confirmation · Watching'),
      node('p', 'Expected window · ' + draft.window),
      node('p', 'Proposed review date · ' + (draft.due || 'Flexible')),
      node('p', 'Confirming evidence · ' + draft.confirms),
      node('p', 'Weakening evidence · ' + draft.weakens));
    if (draft.capture) fields.append(node('p', 'Premium capture target · ' + draft.capture + '%'));
    if (draft.shares) fields.append(node('p', 'Share target · ' + draft.shares));
    if (item.research) {
      fields.append(node('p', item.research.text));
      for (const source of item.research.sources) {
        const evidence = node('p');
        evidence.append(link(source.title || 'Evidence source', source.url));
        fields.append(evidence);
      }
    } else if (draft.source) fields.append(link('Evidence source', draft.source));
    const actions = node('div', '', 'review-actions');
    const feedback = find('review-suggestion-status');
    for (const [decision, caption] of [['confirm', 'Confirm'], ['deny', 'Deny'], ['defer', 'Defer 7 days']]) {
      actions.append(button(caption, async () => {
        const current = sequence;
        const buttons = [...actions.querySelectorAll('button')];
        buttons.forEach(control => { control.disabled = true; });
        feedback.textContent = 'Saving decision…';
        try {
          const result = await request(path + '/suggestions/' + item.id, {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({decision})
          });
          if (current !== sequence) return;
          await refresh();
          feedback.textContent = decision === 'confirm' ? 'Added to the thesis tracker.' :
            decision === 'deny' ? 'Suggestion dismissed.' : 'Deferred until ' + result.until + '.';
        } catch (error) {
          if (current === sequence) feedback.textContent = error.message;
          buttons.forEach(control => { control.disabled = false; });
        }
      }));
    }
    row.append(fields, actions);
    return row;
  }

  function updateRuleDetailsControl() {
    toggleRuleDetails.hidden = !ruleList.querySelector('.review-rule-entry');
    toggleRuleDetails.textContent = ruleList.querySelector('.review-rule-entry[open]') ?
      'Hide all details' : 'Show all details';
  }

  toggleRuleDetails.addEventListener('click', () => {
    openRuleDetailsByDefault = !ruleList.querySelector('.review-rule-entry[open]');
    ruleDetailOverrides.clear();
    for (const entry of ruleList.querySelectorAll('.review-rule-entry')) {
      entry.open = openRuleDetailsByDefault;
    }
    updateRuleDetailsControl();
  });

  function catalystOutcome(event) {
    if (!event.outcome && !event.consensus) return null;
    const detail = node('details');
    detail.append(node('summary', event.outcome ? 'Reported outcome' : 'Pre-release consensus'));
    if (event.reference_period) detail.append(node('p', 'Reference period: ' + event.reference_period));
    const metrics = new Set([...Object.keys(event.outcome || {}), ...Object.keys(event.consensus || {})]);
    for (const key of metrics) {
      const actual = event.outcome?.[key];
      const estimate = event.consensus?.[key];
      const surprise = event.surprise?.[key];
      const format = value => {
        if (value == null) return 'Unavailable';
        if (typeof value === 'object') return [value.value ?? value.difference, value.unit].filter(part => part != null).join(' ');
        return String(value);
      };
      const metric = node('p', key.replaceAll('_', ' ') + ': ' + [
        actual != null ? 'actual ' + format(actual) : null,
        typeof actual === 'number' || estimate != null ? 'consensus ' + format(estimate) : null,
        surprise != null ? 'surprise ' + format(surprise) : null,
      ].filter(Boolean).join(' · '));
      if (estimate?.source && /^https:\/\//.test(estimate.source)) metric.append(' · ', link('Consensus source', estimate.source));
      if (estimate?.captured_at) metric.append(' · captured ' + stamp(estimate.captured_at));
      detail.append(metric);
    }
    if (event.outcome_source && /^https:\/\//.test(event.outcome_source)) {
      const source = node('p');
      source.append(link('Official release', event.outcome_source));
      if (event.outcome_verified_at) source.append(' · verified ' + stamp(event.outcome_verified_at));
      detail.append(source);
    }
    return detail;
  }

  function catalystPrediction(intelligence) {
    if (!intelligence?.markets?.length) return null;
    const detail = node('details');
    detail.append(node('summary', 'Prediction market leads (' + intelligence.markets.length + ')'));
    if (intelligence.warning) detail.append(node('p', intelligence.warning, 'review-status'));
    for (const market of intelligence.markets) {
      const provider = market.provider === 'kalshi' ? 'Kalshi' : 'Polymarket';
      const line = node('p', provider + ' · ' + market.title);
      if (market.url && /^https:\/\//.test(market.url)) line.append(' · ', link('Market', market.url));
      detail.append(line);
      const probabilities = Object.entries(market.probabilities || {})
        .filter(([, value]) => Number.isFinite(value))
        .map(([label, value]) => label + ' ' + (value * 100).toFixed(1) + '%');
      if (probabilities.length) detail.append(node('p', probabilities.join(' · ')));
      const timing = [
        market.observed_at ? 'Observed ' + stamp(market.observed_at) : null,
        market.end_date ? 'Market deadline ' + market.end_date : null,
        market.quality,
      ].filter(Boolean);
      if (timing.length) detail.append(node('p', timing.join(' · '), 'review-status'));
      if (market.rules) detail.append(node('p', market.rules));
    }
    for (const comparison of intelligence.cross_provider_comparisons || []) {
      const delta = comparison.kalshi_minus_polymarket_pp;
      if (!Number.isFinite(delta)) continue;
      detail.append(node('p', 'Kalshi minus Polymarket: ' + (delta > 0 ? '+' : '') + delta.toFixed(1)
        + ' percentage points · ' + comparison.classification + ' · ' + comparison.match_basis));
    }
    return detail;
  }

  function catalystSection(data) {
    const host = find('review-catalysts');
    if (!host || !data) return;
    const period = host.querySelector('select');
    const category = host.querySelectorAll('select')[1];
    const list = host.querySelector('[data-catalyst-list]');
    const direction = host.querySelector('[data-catalyst-direction]');
    const render = () => {
      const end = new Date(data.as_of + 'T00:00:00Z');
      const historical = direction && direction.value === 'past';
      end.setUTCDate(end.getUTCDate() + Number(period.value) * (historical ? -1 : 1));
      const until = end.toISOString().slice(0,10);
      const matching = data.events.filter(e => (historical
        ? e.date >= until && (e.date < data.as_of || (e.date === data.as_of && e.status === 'confirmed'))
        : e.date >= data.as_of && e.date <= until && e.status !== 'confirmed')
        && (category.value === 'All' || e.category === category.value));
      if (historical) matching.reverse();
      list.replaceChildren();
      for (const e of matching) {
        const item = node('article', '', 'review-item');
        item.append(node('p', e.date + ' · ' + e.title + ' · ' + e.status + ' · ' + e.priority));
        if (e.source && (/^https:\/\//.test(e.source) || e.source.startsWith('/options/'))) item.append(' · ', link('Source', e.source));
        item.append(' · ', link('Analyze', askUrl(e.title, {ticker:e.ticker,period:false})));
        const outcome = catalystOutcome(e);
        if (outcome) item.append(outcome);
        const prediction = catalystPrediction(e.prediction_intelligence);
        if (prediction) item.append(prediction);
        if (e.exposure) {
          const detail = node('details');
          const held = e.exposure.holdings || [];
          const watched = (e.exposure.watchlist || []).filter(symbol => !held.includes(symbol));
          detail.append(node('summary', 'Exposure: ' + held.length + ' held · ' + watched.length + ' watchlist-only'));
          if (held.length) detail.append(node('p', 'Holdings: ' + held.join(', ')));
          if (watched.length) detail.append(node('p', 'Watchlist only: ' + watched.join(', ')));
          item.append(detail);
        }
        if (e.schedule_history && e.schedule_history.length) {
          const revisions = node('details');
          revisions.append(node('summary', 'Schedule revisions: ' + e.schedule_history.length));
          for (const change of e.schedule_history) revisions.append(node('p', change.previous_date + ' → ' + change.new_date + ' · observed ' + change.observed_at));
          item.append(revisions);
        }
        const securityReactions = Object.entries(e.reactions_by_symbol || {}).filter(([, reaction]) => reaction && reaction.windows);
        if (securityReactions.length) {
          const detail = node('details');
          detail.append(node('summary', 'Security reactions (' + securityReactions.length + ')'));
          for (const [symbol, reaction] of securityReactions.sort(([a],[b]) => a.localeCompare(b))) {
            detail.append(node('p', [symbol, 'baseline ' + (reaction.baseline_date || 'unavailable'),
              reaction.adjustment_basis].filter(Boolean).join(' · ')));
            const values = ['1','5','20'].map(n => {
              const w = reaction.windows[n];
              if (!w || !Number.isFinite(w.return_pct)) return n + 'D: Pending';
              const raw = n + 'D: ' + (w.return_pct > 0 ? '+' : '') + w.return_pct.toFixed(2) + '% (' + w.date + ')';
              return Number.isFinite(w.excess_return_pp) ? raw + ', ' + (w.excess_return_pp > 0 ? '+' : '')
                + w.excess_return_pp.toFixed(2) + ' pp vs. ' + reaction.benchmark : raw;
            });
            detail.append(node('p', values.join(' · '), 'review-status'));
          }
          detail.append(node('p', 'Observed price changes are not proof that the catalyst caused them.', 'review-status'));
          item.append(detail);
        } else if (historical && e.status === 'confirmed') {
          item.append(node('p', 'Verified security reaction data not yet available.', 'review-status'));
        }
        if (e.reaction && e.reaction.windows) {
          const detail = node('details');
          detail.append(node('summary', 'Recorded market reaction'));
          for (const n of ['1','5','20']) {
            const w = e.reaction.windows[n];
            detail.append(node('p', n + ' trading sessions: ' + (w && Number.isFinite(w.return_pct) ? w.return_pct.toFixed(2) + '% · ' + w.date : 'Not available')));
          }
          item.append(detail);
        }
        list.append(item);
      }
      if (!matching.length) list.append(node('p','No recorded events for these filters.','review-status'));
    };
    const sourcePanel = host.querySelector('[data-catalyst-sources]');
    if (sourcePanel) {
      sourcePanel.replaceChildren();
      for (const s of data.sources || []) {
        const item = node('p', s.category + ' · ' + s.name + ' · ' + s.coverage);
        if (s.last_success) item.append(' · ' + stamp(s.last_success));
        if (s.url && s.url.startsWith('https://')) item.append(' · ', link('Official source', s.url));
        sourcePanel.append(item);
      }
    }
    const refreshButton = host.querySelector('[data-catalyst-refresh]');
    const feedback = host.querySelector('[data-catalyst-status]');
    refreshButton.onclick = async () => {
      refreshButton.disabled = true;
        feedback.textContent = 'Refreshing official calendars…';
      try {
        const result = await request(path + '/catalysts/refresh', {method:'POST'});
        feedback.textContent = Object.entries(result.feeds).map(([name, state]) => name + ': ' + state.status).join(' · ');
        await refresh();
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        refreshButton.disabled = false;
      }
    };
    period.onchange = category.onchange = render;
    if (direction) direction.onchange = render;
    render();
  }

  function trackerSection(rules) {
    ruleList.replaceChildren();
    for (const rule of rules) {
      const row = node('details', '', 'review-item review-rule-entry');
      row.open = ruleDetailOverrides.get(rule.id) ?? openRuleDetailsByDefault;
      row.addEventListener('toggle', () => {
        if (!row.isConnected) return;
        if (row.open === openRuleDetailsByDefault) ruleDetailOverrides.delete(rule.id);
        else ruleDetailOverrides.set(rule.id, row.open);
        updateRuleDetailsControl();
      });
      row.append(node('summary', [rule.ticker, rule.title].filter(Boolean).join(' · ')),
        node('p', [rule.peak, rule.account, rule.window, rule.due, rule.status,
          rule.shares ? rule.shares + ' shares' : '', rule.capture ? rule.capture + '% capture' : ''].filter(Boolean).join(' · '), 'review-status'));
      if (rule.research) {
        const details = node('details', '', 'review-details');
        details.append(node('summary', 'Original research item'), node('p', rule.research.text));
        for (const source of rule.research.sources) {
          const evidence = node('p');
          evidence.append(link(source.title || 'Evidence source', source.url));
          details.append(evidence);
        }
        row.append(details);
      }
      if (rule.confirms) row.append(node('p', 'Confirm with ' + rule.confirms));
      if (rule.weakens) row.append(node('p', 'Would weaken if ' + rule.weakens));
      const actions = node('div', '', 'review-actions');
      if (rule.source) actions.append(link('Evidence source', rule.source));
      actions.append(button('Edit', () => editRule(rule)), link('Ask about this', askUrl(rule.title, {ticker: rule.ticker, scope: rule.account})));
      row.append(actions);
      ruleList.append(row);
    }
    if (!rules.length) ruleList.append(node('p', 'No active tracker entries.', 'review-status'));
    updateRuleDetailsControl();
  }

  async function refresh() {
    const current = ++sequence;
    const scope = account.value;
    review = null;
    mark.disabled = true;
    status.textContent = 'Loading review…';
    for (const id of ['review-changes', 'review-decisions', 'review-financing', 'review-rules', 'review-suggestions']) {
      find(id).replaceChildren();
    }
    updateRuleDetailsControl();
    ruleForm.hidden = true;
    find('review-suggestion-status').textContent = '';
    find('review-add-rule').disabled = true;
    try {
      const data = await request(path + '?' + new URLSearchParams({account: scope}));
      if (current !== sequence) return;
      review = data;
      account.replaceChildren(...data.accounts.map(name => new Option(name, name)));
      account.value = scope;
      ruleForm.elements.account.replaceChildren(...data.accounts.map(name => new Option(name, name)));
      const period = data.reviewed_at ? 'Reviewed ' + stamp(data.reviewed_at) : 'First review · past 7 days';
      status.textContent = [period, data.earnings_as_of ? 'Earnings saved ' + stamp(data.earnings_as_of) : 'No saved earnings',
        data.prediction_as_of ? 'Prediction data ' + stamp(data.prediction_as_of) : 'No fresh prediction scan'].join(' · ');
      compactList('review-changes', data.changes, changeItem, 'No qualifying changes in the saved evidence.');
      quoteChecks = new Map();
      automatedChecks = 0;
      compactList('review-decisions', data.decisions, decisionItem, 'No tracked decisions or saved open calls for this account.');
      financeSection(data.financing);
      compactList('review-suggestions', data.suggestions, suggestionCard,
        'No new suggestions from saved research and open calls.');
      trackerSection(data.rules);
      catalystSection(data.catalysts);
      mark.disabled = markPending;
      find('review-add-rule').disabled = false;
    } catch (error) {
      if (current === sequence) status.textContent = error.message;
    }
  }

  mark.addEventListener('click', async () => {
    if (!review || markPending) return;
    const current = sequence;
    const query = new URLSearchParams({account: account.value, through: review.as_of, revision: review.revision});
    markPending = mark.disabled = true;
    try {
      await request(path + '/checkpoint?' + query, {method: 'POST'});
      if (current === sequence) await refresh();
    } catch (error) {
      if (current === sequence) status.textContent = error.message;
    } finally {
      markPending = false;
      mark.disabled = !review;
    }
  });

  ruleForm.addEventListener('submit', async event => {
    event.preventDefault();
    const submit = saveRuleButton;
    const data = Object.fromEntries(new FormData(ruleForm));
    data.ticker = data.ticker.trim().toUpperCase();
    data.due ||= null;
    for (const key of ['shares', 'capture']) data[key] = data[key] ? Number(data[key]) : null;
    submit.disabled = removeRuleButton.disabled = true;
    try {
      await request(path + '/rules/' + editId, {
        method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
      });
      await refresh();
    } catch (error) {
      ruleStatus.textContent = error.message;
    } finally {
      submit.disabled = removeRuleButton.disabled = false;
    }
  });
  removeRuleButton.addEventListener('click', async () => {
    if (editId === 'new' || !window.confirm(`Remove “${savedTitle}” from the Thesis Tracker?`)) return;
    const current = sequence;
    saveRuleButton.disabled = removeRuleButton.disabled = true;
    try {
      await request(path + '/rules/' + encodeURIComponent(editId), {method: 'DELETE'});
      if (current !== sequence) return;
      await refresh();
      find('review-suggestion-status').textContent = 'Tracker entry removed.';
    } catch (error) {
      if (current === sequence) ruleStatus.textContent = error.message;
    } finally {
      saveRuleButton.disabled = removeRuleButton.disabled = false;
    }
  });
  find('review-add-rule').addEventListener('click', () => editRule());
  find('review-cancel-rule').addEventListener('click', () => { ruleForm.hidden = true; });
  find('review-refresh').addEventListener('click', refresh);
  account.addEventListener('change', refresh);
  financePanel.addEventListener('toggle', loadExposure);
  document.addEventListener('rhtc:holding-opened', ({detail}) => {
    const scope = detail.account && detail.account !== 'all' ? detail.account : account.value;
    find('review-ask-holding').href = askUrl('Review this holding', {ticker: detail.symbol, scope});
  });
  function showSuggestions() {
    const suggestions = find('review-suggestions');
    suggestions.closest('details').open = true;
    refresh().then(() => suggestions.scrollIntoView({block: 'start'}));
  }

  document.addEventListener('rhtc:show-suggestions', showSuggestions);
  if (new URLSearchParams(location.search).get('view') !== 'news') {
    if (location.hash === '#review-suggestions') {
      showSuggestions();
    } else refresh();
  }
  else {
    const view = find('options-view');
    const observer = new MutationObserver(() => {
      if (view.hidden) return;
      observer.disconnect();
      if (!sequence) refresh();
    });
    observer.observe(view, {attributes: true, attributeFilter: ['hidden']});
  }
})();
