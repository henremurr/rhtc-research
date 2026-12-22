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
  const removeSelected = find('review-remove-selected');
  const removeSelectedStatus = find('review-remove-selected-status');
  const selectedRules = new Set();
  let removingSelected = false;
  const ruleDetailOverrides = new Map();
  let openRuleDetailsByDefault = false;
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
  let positionsRequest = 0;
  let positionsCheckedAt = 0;
  const positionsStatus = find('review-positions-status');
  const decisionList = find('review-decisions');
  const decisionPanel = decisionList.closest('details');
  let decisionScreen = 0;
  let pendingDecisions;
  let visibleDecisions = [];
  const dismissedDecisions = new Set();

  function checkCall(item, replacement, fresh = false, alternatives = false) {
    const query = new URLSearchParams({expiry: item.due, strike: item.call.strike});
    if (alternatives) query.set('alternatives', 'true');
    if (replacement) {
      query.set('roll_expiry', replacement.expiry);
      query.set('roll_strike', replacement.strike);
    }
    const url = path + '/call/' + encodeURIComponent(item.ticker) + '?' + query;
    if (replacement) return request(url);
    if (fresh || !quoteChecks.has(url)) {
      const cache = quoteChecks;
      const pending = request(url);
      cache.set(url, pending);
      pending.catch(() => { if (cache.get(url) === pending) cache.delete(url); });
    }
    return quoteChecks.get(url);
  }

  function quoteTime(raw) {
    const numeric = typeof raw === 'number' || /^\d+$/.test(raw ?? '') ? Number(raw) : NaN;
    return Number.isFinite(numeric) ? numeric * (numeric < 1e12 ? 1000 : 1) : Date.parse(raw);
  }

  function recent(raw) {
    const age = Date.now() - quoteTime(raw);
    return age >= -300000 && age <= 4 * 86400000;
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

  function askUrl(title, {ticker, scope = account.value, period = true, day} = {}) {
    const params = new URLSearchParams({context: title.slice(0, 500), account: scope});
    if (ticker) params.set('ticker', ticker);
    if (day && day <= (review?.catalysts?.as_of || '')) {
      params.set('from', day);
      params.set('through', day);
    }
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

  function tradeComparison(item) {
    const panel = node('section', '', 'review-trade-comparison');
    const controls = node('div', '', 'review-actions');
    const goalLabel = node('label', 'Goal ');
    const goal = document.createElement('select');
    goal.add(new Option('Weekly income', 'income'));
    goal.add(new Option('Reduce downside', 'downside'));
    goalLabel.append(goal);
    const minimumLabel = node('label', 'Minimum weekly credit ($) ');
    const minimum = document.createElement('input');
    minimum.type = 'number';
    minimum.min = '0';
    minimum.step = '0.01';
    minimum.value = '0';
    minimumLabel.append(minimum);
    const feedback = node('p', '', 'review-status');
    feedback.setAttribute('role', 'status');
    const comparison = node('div', '', 'review-trade-results');
    let quote;
    const shares = item.call.contracts * 100;
    const covered = item.call.shares >= Math.max(shares, item.call.committed_shares ?? shares);
    const money = value => Number.isFinite(value) ? currency.format(value) : 'Unavailable';
    const dated = expiry => {
      const today = review?.catalysts?.as_of ?? new Date().toISOString().slice(0, 10);
      return Math.max(1, (Date.parse(expiry) - Date.parse(today)) / 86400000);
    };
    const load = async (fresh = false) => {
      reload.disabled = true;
      quote = undefined;
      comparison.replaceChildren();
      feedback.textContent = 'Checking the saved call and available replacements…';
      try {
        quote = await checkCall(item, null, fresh, true);
        render();
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        reload.disabled = false;
      }
    };
    const reload = button('Refresh trade quotes', () => load(true));
    controls.append(goalLabel, minimumLabel, reload);
    panel.append(controls, feedback, comparison);

    function render() {
      minimumLabel.hidden = goal.value !== 'income';
      if (!quote) return;
      const close = quote.ask == null ? null : quote.ask * shares;
      const exit = close == null || quote.stock_bid == null || !covered ? null : quote.stock_bid * shares - close;
      const premium = item.call.saved_premium;
      const basis = item.call.cost_per_share;
      const exitProfit = exit != null && premium != null && basis != null ? exit + premium - basis * shares : null;
      const stock = quote.stock_bid ?? quote.last;
      const assignmentCell = (strike, factor) => {
        const cell = node('td');
        if (!covered || !Number.isFinite(stock) || !Number.isFinite(strike)) return cell;
        const scenarioPrice = stock * factor;
        const hasBasis = Number.isFinite(basis);
        if (scenarioPrice <= strike) {
          cell.append(
            node('div', 'Modeled stock ' + money(scenarioPrice)),
            node('div', 'Strike ' + money(strike)),
            node('div', 'Holding cost/share ' + money(basis)),
            node('strong', 'Not assigned'),
          );
          return cell;
        }
        cell.append(
          node('div', 'Holding cost ' + money(hasBasis ? -basis : null)),
          node('div', 'Assignment +' + money(strike)),
          node('strong', 'Net ' + money(hasBasis ? strike - basis : null)),
        );
        return cell;
      };
      const rolled = (quote.alternatives ?? []).map(roll => ({...roll, credit: roll.net_per_share * shares,
        weeklyCredit: roll.net_per_share * shares * 7 / dated(roll.expiry)}));
      const best = rolled.find(roll => covered && roll.credit > 0 && recent(roll.bid_date)
        && roll.weeklyCredit >= (minimum.valueAsNumber || 0));
      const askCurrent = close != null && recent(quote.as_of);
      let recommendedRoll;
      let recommendExit = false;
      let recommendation;
      if (!askCurrent) recommendation = 'No recommendation. A recent closing ask is unavailable.';
      else if (!covered) recommendation = 'Verify share coverage in your brokerage account before comparing trades.';
      else if (goal.value === 'downside') {
        recommendExit = exit != null && recent(quote.stock_bid_date);
        if (!recommendExit) recommendation = 'No recommendation. A recent stock bid is needed to estimate the exit.';
      } else if (best) {
        recommendedRoll = best;
      } else if (quote.replacement_search_failed) {
        recommendation = 'Replacement quotes are unavailable.';
      }
      feedback.textContent = [quote.source === 'tradier_sandbox' ? 'Tradier sandbox · delayed' : 'Tradier quotes',
        quote.as_of ? 'Closing ask ' + stamp(quoteTime(quote.as_of)) : 'Quote time unavailable'].join(' · ');
      const contracts = item.call.contracts;
      const callLabel = (strike, expiry) =>
        item.ticker + ' ' + money(strike) + ' call · ' + expiry + ' · ' + contracts
        + (contracts === 1 ? ' contract' : ' contracts');
      const currentCall = callLabel(item.call.strike, item.due);
      const closingAsk = 'Closing ask ' + money(quote.ask) + ' per share';
      const stockQuote = item.ticker + ' last ' + money(quote.last) + ' · stock bid ' + money(quote.stock_bid);
      const table = node('table');
      table.setAttribute('aria-label', item.ticker + ' covered call trade outcomes');
      const header = table.createTHead().insertRow();
      for (const label of ['Trade', 'Cash and option P/L', 'Stock −20% · Per share', 'Stock +20% · Per share']) {
        const cell = node('th', label);
        cell.scope = 'col';
        header.append(cell);
      }
      const body = table.createTBody();
      const add = (name, details, cash, strike, {recommended = false, roll = null} = {}) => {
        const row = body.insertRow();
        if (recommended) row.classList.add('review-recommended-trade');
        const cashCell = node('td', money(cash));
        const trade = node('th');
        trade.scope = 'row';
        if (recommended) {
          const steps = node('ol');
          steps.append(node('li', 'Buy to close ' + currentCall + ' · quoted ask ' + money(quote.ask) + ' per share'));
          const nextStep = roll
            ? 'Sell to open ' + callLabel(roll.strike, roll.expiry) + ' · quoted bid ' + money(roll.bid) + ' per share'
            : 'Sell ' + shares + ' ' + item.ticker + ' shares · quoted bid ' + money(quote.stock_bid) + ' per share';
          steps.append(node('li', nextStep));
          const why = roll
            ? 'Why this fits weekly income: This roll ranks highest among screened rolls with recent quotes that meet your target. '
              + 'The one-time net credit works out to ' + money(roll.weeklyCredit)
              + ' per week through expiry. The shares remain exposed to losses and the new call caps upside above its strike.'
            : 'Why this reduces downside: Selling the covered shares removes their exposure to further declines once both legs fill. '
              + 'You also give up any future gains on those shares.';
          trade.append(node('strong', roll ? 'Recommended action · Roll the call'
            : 'Recommended action · Close the position'), steps, node('div', why));
          if (roll) {
            const hasPremium = Number.isFinite(premium);
            cashCell.replaceChildren(
              node('div', 'Old call premium received ' + money(premium)),
              node('div', 'Buyback cost ' + money(-close)),
              node('div', 'New call premium +' + money(roll.bid * shares)),
              node('strong', 'Net option gain/loss ' + money(hasPremium ? premium + cash : null)),
              node('div', 'Assumes the new call expires worthless.'),
              node('div', 'Net cash today ' + money(cash)),
            );
          } else {
            cashCell.replaceChildren(
              node('div', 'Buyback cost ' + money(close)),
              node('div', 'Share sale proceeds ' + money(quote.stock_bid * shares)),
              node('strong', 'Net exit cash ' + money(cash)),
            );
            if (Number.isFinite(exitProfit)) {
              cashCell.append(node('div', 'Position gain/loss ' + money(exitProfit)));
            }
          }
        } else {
          trade.append(node('strong', name), ...details.map(detail => node('div', detail, 'review-status')));
        }
        const down = assignmentCell(strike, 0.8);
        const up = assignmentCell(strike, 1.2);
        row.append(trade, cashCell, down, up);
        if (recommended) {
          const lines = element => Array.from(element.children, child => child.textContent);
          const [title, steps, why] = trade.children;
          const sections = [
            {title: title.textContent, items: [...lines(steps).map((step, index) => (index + 1) + '. ' + step), why.textContent]},
            {title: roll ? 'Roll premium and cash breakdown' : 'Cash now', items: lines(cashCell)},
            {title: 'Stock −20% · Per share', items: lines(down)},
            {title: 'Stock +20% · Per share', items: lines(up)},
            {title: 'Quote and scenario assumptions', items: [feedback.textContent,
              'Cash estimates are before fees and taxes. At expiry, the model assumes assignment above the strike.']},
          ].filter(section => section.items.length);
          const print = button('Print preview', async () => {
            print.disabled = true;
            printStatus.textContent = 'Preparing PDF…';
            try {
              await window.openRecommendedTradePreview({
                subtitle: [item.call.account, stockQuote].filter(Boolean).join(' · '), sections,
              }, print);
              printStatus.textContent = '';
            } catch (error) {
              printStatus.textContent = error.message;
            } finally {
              print.disabled = false;
            }
          });
          const printStatus = node('div', '', 'review-status');
          printStatus.setAttribute('role', 'status');
          down.classList.add('review-trade-print-cell');
          print.classList.add('review-trade-print-button');
          down.append(print, printStatus);
        }
      };
      add('Keep covered call', [currentCall, closingAsk], 0, item.call.strike);
      add('Buy back call, keep shares', [currentCall, closingAsk], close == null ? null : -close, null);
      add('Buy back call and sell ' + shares + ' shares', [currentCall, closingAsk], exit, null,
        {recommended: recommendExit});
      for (const roll of rolled) {
        add('Roll to ' + callLabel(roll.strike, roll.expiry), [
          'Close ' + currentCall + ' · ask ' + money(quote.ask) + ' per share',
          'Replacement bid ' + money(roll.bid) + ' per share · ' + money(roll.weeklyCredit) + '/week',
        ], roll.credit, roll.strike, {recommended: roll === recommendedRoll, roll});
      }
      comparison.replaceChildren(node('div', stockQuote, 'review-status'), table);
      if (recommendation) comparison.prepend(node('strong', recommendation));
      if (exitProfit != null && !recommendExit) comparison.append(node('p', 'Estimated gain/loss if you close both legs now: ' + money(exitProfit)
        + ' using the recorded share basis and original premium.'));
      if (Number.isFinite(premium)) comparison.append(node('p', 'Original premium already received: ' + money(premium) + '.'));
      comparison.append(node('p', 'Cash estimates use quoted bid and ask before fees or taxes. Weekly credit spreads a one-time credit over the weeks to expiry. At expiry, the model assumes assignment when the modeled stock price exceeds the strike. Net per share is the strike minus recorded holding cost. Option premiums appear under Cash and option P/L. The exit row assumes both trades fill.', 'review-status'));
    }
    goal.addEventListener('change', render);
    minimum.addEventListener('input', render);
    return {panel, load};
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
    const check = node('button', 'Check custom roll');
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
    const trades = tradeComparison(item);
    const manual = node('details');
    manual.append(node('summary', 'Price a custom roll'), form, result);
    details.append(node('summary', 'Compare trades and outcomes'), trades.panel, manual);
    details.addEventListener('toggle', () => {
      if (details.open && !details.dataset.loaded) {
        details.dataset.loaded = 'true';
        trades.load();
      }
    });
    return details;
  }

  function decisionItem(item) {
    const row = node('article', '', 'review-item');
    const actions = node('div', '', 'review-actions');
    const dismissStatus = node('span', '', 'review-status');
    dismissStatus.setAttribute('role', 'status');
    const dismiss = button('Dismiss', async () => {
      dismiss.disabled = true;
      try {
        await request(path + '/decisions/' + encodeURIComponent(item.id) + '/dismiss', {method: 'POST'});
        dismissedDecisions.add(item.id);
        if (visibleDecisions.some(decision => decision.id === item.id)) drawDecisions();
      } catch (error) {
        dismissStatus.textContent = error.message;
      } finally {
        dismiss.disabled = false;
      }
    });
    dismiss.setAttribute('aria-label', 'Dismiss ' + [item.ticker, item.title].filter(Boolean).join(' · '));
    actions.append(link('Ask about this', askUrl(item.title, {ticker: item.ticker, scope: item.call?.account || account.value})),
      dismiss, dismissStatus);
    if (item.source) actions.prepend(link('Official document', item.source));
    row.append(node('strong', [item.ticker, item.title].filter(Boolean).join(' · ')),
      node('p', [item.due, item.detail].filter(Boolean).join(' · '), 'review-status'), actions);
    if (item.call) row.append(callForm(item));
    if (item.call?.target && item.call.saved_premium > 0 && automatedChecks < 8) {
      ++automatedChecks;
      const capture = node('p', 'Checking premium capture…', 'review-status');
      row.insertBefore(capture, actions);
      checkCall(item, null, false, true).then(quote => {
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
      if (market.expected_resolution_at) detail.append(node('p', 'Expected resolution: ' + market.expected_resolution_at));
      if (market.resolution_source) detail.append(node('p', 'Resolution source: ' + market.resolution_source));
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

  function catalystDetails(item, e) {
    const outcome = catalystOutcome(e);
    if (outcome) item.append(outcome);
    const prediction = catalystPrediction(e.prediction_intelligence);
    if (prediction) item.append(prediction);
    if (Number.isFinite(e.probability)) {
      item.append(node('p', 'Recorded probability: ' + (e.probability * 100).toFixed(1) + '%'));
    }
    if (Array.isArray(e.scenarios) && e.scenarios.length) {
      const scenario = node('details');
      scenario.append(node('summary', 'Recorded scenarios'));
      for (const value of e.scenarios) scenario.append(node('p', typeof value === 'string' ? value : JSON.stringify(value)));
      item.append(scenario);
    }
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
    } else if (e.status === 'confirmed') {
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
  }

  const calendar = window.createCatalystCalendar(find('review-catalysts'), {
    node, button, link, stamp, request, path, askUrl, catalystDetails, refresh,
  });

  function updateRemoveSelected() {
    removeSelected.disabled = removingSelected || !review || selectedRules.size === 0;
  }

  removeSelected.addEventListener('click', async () => {
    if (removeSelected.disabled) return;
    const ids = [...selectedRules];
    const noun = ids.length === 1 ? 'entry' : 'entries';
    if (!window.confirm(`Remove ${ids.length} selected tracker ${noun}?`)) return;
    const scope = account.value;
    removingSelected = true;
    updateRemoveSelected();
    removeSelectedStatus.textContent = 'Removing selected entries…';
    try {
      const result = await request(path + '/rules/remove', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ids})
      });
      ids.forEach(id => selectedRules.delete(id));
      await refresh();
      if (account.value === scope) {
        removeSelectedStatus.textContent = result.removed === 1 ? '1 tracker entry removed.' :
          `${result.removed} tracker entries removed.`;
      }
    } catch (error) {
      if (account.value === scope) removeSelectedStatus.textContent = error.message;
    } finally {
      removingSelected = false;
      updateRemoveSelected();
    }
  });

  function trackerTitle(rule) {
    return [rule.ticker, rule.title].filter(Boolean).join(' · ');
  }

  function trackerSection(rules) {
    ruleList.replaceChildren();
    const activeIds = new Set(rules.map(rule => rule.id));
    for (const id of selectedRules) if (!activeIds.has(id)) selectedRules.delete(id);
    const sortedRules = [...rules].sort((left, right) =>
      trackerTitle(left).localeCompare(trackerTitle(right), 'en', {sensitivity: 'base'}));
    for (const rule of sortedRules) {
      const title = trackerTitle(rule);
      const item = node('div', '', 'review-item review-rule-item');
      const label = node('label', '', 'review-rule-select');
      const checkbox = node('input');
      checkbox.type = 'checkbox';
      checkbox.checked = selectedRules.has(rule.id);
      checkbox.setAttribute('aria-label', 'Select ' + title);
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) selectedRules.add(rule.id);
        else selectedRules.delete(rule.id);
        updateRemoveSelected();
      });
      label.append(checkbox);
      const row = node('details', '', 'review-rule-entry');
      row.open = ruleDetailOverrides.get(rule.id) ?? openRuleDetailsByDefault;
      row.addEventListener('toggle', () => {
        if (!row.isConnected) return;
        if (row.open === openRuleDetailsByDefault) ruleDetailOverrides.delete(rule.id);
        else ruleDetailOverrides.set(rule.id, row.open);
        updateRuleDetailsControl();
      });
      row.append(node('summary', title),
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
      item.append(label, row);
      ruleList.append(item);
    }
    if (!rules.length) ruleList.append(node('p', 'No active tracker entries.', 'review-status'));
    updateRemoveSelected();
    updateRuleDetailsControl();
  }

  function isKeepCallDecision(call, quote) {
    const covered = call.shares >= Math.max(call.contracts * 100, call.committed_shares ?? 0);
    const reachedCapture = call.target && capturePercent(call, quote) >= call.target;
    return covered && !reachedCapture && quote.ask > 0 && recent(quote.as_of)
      && quote.replacement_search_failed === false && Array.isArray(quote.alternatives)
      && quote.alternatives.every(roll => recent(roll.bid_date) && roll.net_per_share <= 0);
  }

  function decisionAccountLabel(scope) {
    if (scope === 'Schwab PRCA') return 'Schwab PCRA';
    if (scope === 'No account') return 'Unassigned holdings';
    return scope;
  }

  function decisionEmptyMessage(scope) {
    if (scope === 'All Accounts') return 'No decisions need attention across all accounts.';
    if (scope === 'No account') return 'No decisions need attention for unassigned holdings.';
    return 'No decisions need attention for ' + decisionAccountLabel(scope) + '.';
  }

  function drawDecisions() {
    const wasExpanded = decisionList.querySelector(':scope > details')?.open;
    automatedChecks = 0;
    compactList('review-decisions', visibleDecisions.filter(item => !dismissedDecisions.has(item.id)), decisionItem,
      decisionEmptyMessage(account.value));
    const more = decisionList.querySelector(':scope > details');
    if (more && wasExpanded) more.open = true;
  }

  async function screenDecisions() {
    if (!decisionPanel.open || !pendingDecisions) return;
    const {decisions, screen, reviewSequence} = pendingDecisions;
    pendingDecisions = undefined;
    const current = () => screen === decisionScreen && reviewSequence === sequence;
    const keep = decisions.map(() => true);
    let next = 0;
    async function worker() {
      while (current() && next < decisions.length) {
        const index = next++;
        const item = decisions[index];
        if (dismissedDecisions.has(item.id)) {
          keep[index] = false;
        } else if (item.call) {
          try {
            keep[index] = !isKeepCallDecision(item.call, await checkCall(item, null, false, true));
          } catch {
            // Unavailable quotes cannot establish that no action is needed.
          }
        }
      }
    }
    await Promise.all([worker(), worker()]);
    if (current()) {
      const visible = decisions.filter((_, index) => keep[index]);
      visible.sort((a, b) => (a.due || '9999').localeCompare(b.due || '9999'));
      visibleDecisions = visible;
      drawDecisions();
    }
  }

  function renderDecisions(decisions) {
    quoteChecks = new Map();
    automatedChecks = 0;
    visibleDecisions = [];
    pendingDecisions = {decisions, screen: ++decisionScreen, reviewSequence: sequence};
    decisionList.replaceChildren();
    if (decisions.some(item => item.call)) {
      const pending = node('p', 'Checking trade alternatives…', 'review-status');
      pending.setAttribute('role', 'status');
      decisionList.append(pending);
    }
    void screenDecisions();
  }

  decisionPanel.addEventListener('toggle', screenDecisions);

  function positionsChecked(asOf) {
    positionsCheckedAt = Date.now();
    positionsStatus.textContent = 'Holdings checked ' + stamp(asOf);
  }

  async function refreshPositions(force = false) {
    if (document.hidden || find('options-view').hidden) return;
    if (!review) {
      if (force) await refresh();
      return;
    }
    if (!force && Date.now() - positionsCheckedAt < 60000) return;
    positionsCheckedAt = Date.now();
    const current = ++positionsRequest;
    const reviewSequence = sequence;
    const scope = account.value;
    const stillCurrent = () => current === positionsRequest && reviewSequence === sequence && review && account.value === scope;
    try {
      const data = await request(path + '?' + new URLSearchParams({account: scope, positions_only: 'true'}));
      if (!stillCurrent()) return;
      if (JSON.stringify(data.decisions) !== JSON.stringify(review.decisions)) renderDecisions(data.decisions);
      if (force || JSON.stringify(data.catalysts) !== JSON.stringify(review.catalysts)) {
        calendar.update(data.catalysts, scope, review.accounts);
      } else calendar.recheckAccounts();
      review.decisions = data.decisions;
      review.catalysts = data.catalysts;
      positionsChecked(data.as_of);
    } catch (error) {
      if (stillCurrent()) positionsStatus.textContent = 'Could not recheck holdings. ' + error.message;
    }
  }

  async function refresh() {
    const current = ++sequence;
    pendingDecisions = undefined;
    visibleDecisions = [];
    const scope = account.value;
    review = null;
    updateRemoveSelected();
    calendar.setScope(scope);
    mark.disabled = true;
    status.textContent = 'Loading review…';
    find('review-decision-account').textContent = decisionAccountLabel(scope);
    positionsStatus.textContent = 'Checking holdings…';
    for (const id of ['review-changes', 'review-decisions', 'review-rules', 'review-suggestions']) {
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
      renderDecisions(data.decisions);
      positionsChecked(data.as_of);
      compactList('review-suggestions', data.suggestions, suggestionCard,
        'No new suggestions from saved research and open calls.');
      trackerSection(data.rules);
      calendar.update(data.catalysts, scope, data.accounts);
      mark.disabled = markPending;
      find('review-add-rule').disabled = false;
    } catch (error) {
      if (current === sequence) {
        status.textContent = error.message;
        positionsStatus.textContent = 'Holdings check unavailable.';
      }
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
  account.addEventListener('change', () => {
    selectedRules.clear();
    removeSelectedStatus.textContent = '';
    refresh();
  });
  document.addEventListener('rhtc:watchlist-changed', () => refreshPositions(true));
  document.addEventListener('visibilitychange', () => refreshPositions());
  setInterval(refreshPositions, 60000);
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
  function revealReviewPanel() {
    const id = location.hash.slice(1);
    if (id !== 'review-changes' && id !== 'review-decisions') return;
    const panel = find(id).closest('details');
    panel.open = true;
    requestAnimationFrame(() => panel.scrollIntoView({block: 'start'}));
  }
  window.addEventListener('hashchange', revealReviewPanel);
  revealReviewPanel();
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
