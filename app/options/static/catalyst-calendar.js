'use strict';

window.createCatalystCalendar = (host, {node, button, link, stamp, request, path, askUrl, catalystDetails, refresh}) => {
  const get = selector => host.querySelector(selector);
  const all = selector => [...host.querySelectorAll(selector)];
  const categories = {'Manual': 'manual', 'Macro': 'macro', 'AI/I': 'ai', 'EFM/I': 'energy', 'DS/I': 'defense',
    'Holding': 'holding', 'Watchlist only': 'watchlist'};
  const dimensions = {category: 'Category', account: 'Account', holdings: 'Holdings',
    watchlist: 'Watchlist', status: 'Event status', priority: 'Priority'};
  const filters = Object.fromEntries(Object.keys(dimensions).map(key => [key, new Set()]));
  const groups = {};
  const cache = new Map();
  const pending = new Map();
  const reactionExplanations = new Map();
  const surface = get('[data-catalyst-list]');
  const heading = get('[data-calendar-heading]');
  const feedback = get('[data-catalyst-status]');
  const dialog = get('dialog');
  const month = get('[data-month]');
  const year = get('[data-calendar-year]');
  const listPeriod = get('[data-list-period]');
  const direction = get('[data-catalyst-direction]');
  const fmt = options => new Intl.DateTimeFormat('en-US', {...options, timeZone: 'UTC'});
  const monthName = fmt({month: 'long'});
  const monthYear = fmt({month: 'long', year: 'numeric'});
  const shortDay = fmt({month: 'short', day: 'numeric'});
  const longDay = fmt({weekday: 'long', month: 'long', day: 'numeric', year: 'numeric'});
  const parse = day => new Date(day + 'T00:00:00Z');
  const iso = day => day.toISOString().slice(0, 10);
  const addDays = (day, amount) => new Date(day.getTime() + amount * 86400000);
  const weekStart = day => addDays(day, -day.getUTCDay());
  const withMonth = (day, y, m) => {
    const first = new Date(Date.UTC(y, m, 1));
    const last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0));
    return addDays(first, Math.min(day.getUTCDate(), last.getUTCDate()) - 1);
  };
  const unique = values => [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b));
  let view = 'month';
  let selected;
  let today;
  let scope = '';
  let accounts = [];
  let base;
  let generation = 0;
  const storageKey = 'rhtc-catalyst-calendar';

  for (let m = 0; m < 12; m++) month.add(new Option(monthName.format(new Date(Date.UTC(2020, m, 1))), m));
  for (const [category, color] of Object.entries(categories)) {
    get('[data-legend]').append(node('span', category, 'catalyst-label catalyst-' + color));
  }
  const reactionLabels = {positive: 'Positive', negative: 'Negative', neutral: 'Neutral'};
  for (const [direction, label] of Object.entries(reactionLabels)) {
    const item = node('span', '', 'catalyst-reaction-legend');
    item.append(node('i', '', 'catalyst-reaction catalyst-reaction-' + direction), label + ' reaction');
    get('[data-legend]').append(item);
  }
  get('[data-legend]').append(node('span',
    'Daily closes, latest quote today · Nasdaq / S&P 500 / NYSE · Red down, white flat, green up, hollow unavailable',
    'review-status'));
  const marketBlocks = new Map();
  const marketStart = parse('2025-01-01');
  const indices = [['^IXIC', 'Nasdaq'], ['^GSPC', 'S&P 500'], ['^NYA', 'NYSE']];
  const easternDate = new Intl.DateTimeFormat('sv-SE', {timeZone: 'America/New_York'});
  let marketDay = easternDate.format(new Date());
  let currentQuotes;
  async function currentMarketMoves(day) {
    const snapshot = await request('/options/api/market-snapshot', {cache: 'no-store'});
    const values = {};
    for (const [key, symbol] of [['COMP', '^IXIC'], ['SPX', '^GSPC'], ['NYA', '^NYA']]) {
      const quote = snapshot.indices?.[key];
      if (!Number.isFinite(quote?.trade_time_ms) || easternDate.format(quote.trade_time_ms) !== day
          || !Number.isFinite(quote.price) || !Number.isFinite(quote.change)) continue;
      const previous = quote.price - quote.change;
      if (previous > 0) values[symbol] = Number((100 * quote.change / previous).toFixed(2));
    }
    return values;
  }
  function marketDots(parent, day) {
    if (day < marketStart) return;
    const dots = node('span', '', 'calendar-market');
    dots.setAttribute('role', 'img');
    parent.append(dots);
    function paint(values) {
      dots.replaceChildren();
      const labels = indices.map(([symbol, name]) => {
        const pct = values?.[symbol];
        const state = !Number.isFinite(pct) ? 'missing' : pct > 0 ? 'positive' : pct < 0 ? 'negative' : 'neutral';
        dots.append(reactionDot(state));
        return name + ' ' + (state === 'missing' ? 'no close' : (pct > 0 ? '+' : '') + pct.toFixed(2) + '%');
      });
      dots.title = labels.join(' · ');
      dots.setAttribute('aria-label', dots.title);
    }
    paint();
    if (!host.open || iso(day) > marketDay || [0, 6].includes(day.getUTCDay())) return;
    if (iso(day) === marketDay) {
      currentQuotes ??= currentMarketMoves(marketDay).catch(() => ({}));
      currentQuotes.then(paint);
    }
    // Match the server's 80-day blocks so a month needs at most two requests.
    const block = Math.floor((day - marketStart) / (86400000 * 80));
    const start = iso(addDays(marketStart, block * 80));
    if (!marketBlocks.has(start)) {
      marketBlocks.set(start, request(path + '/catalysts/market-days?day=' + start).catch(() => {
        marketBlocks.delete(start);
        return {};
      }));
    }
    const historical = marketBlocks.get(start);
    if (iso(day) === marketDay) {
      Promise.all([historical, currentQuotes]).then(([data, quotes]) => paint({...data[iso(day)], ...quotes}));
    } else {
      historical.then(data => paint(data[iso(day)]));
    }
  }
  host.addEventListener('toggle', () => {
    if (host.open) {
      marketDay = easternDate.format(new Date());
      currentQuotes = undefined;
      marketBlocks.clear();
      if (base) draw();
    }
  });
  for (const [key, label] of Object.entries(dimensions)) {
    const group = node('details');
    const summary = node('summary', label);
    const options = node('div', '', 'catalyst-filter-options');
    const search = document.createElement('input');
    search.type = 'search';
    search.placeholder = 'Find ' + label.toLowerCase();
    search.setAttribute('aria-label', search.placeholder);
    search.hidden = !['holdings', 'watchlist'].includes(key);
    search.addEventListener('input', () => {
      for (const option of options.children) {
        option.hidden = !option.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
      }
    });
    options.addEventListener('change', ({target}) => {
      if (target.checked) filters[key].add(target.value);
      else filters[key].delete(target.value);
      if (key === 'account') {
        if (dialog.open) dialog.close();
        loadScopes();
      }
      draw();
    });
    group.append(summary, search, options);
    get('[data-filters]').append(group);
    groups[key] = {summary, options, search, values: []};
  }

  function setChoices(key, values) {
    const group = groups[key];
    if (JSON.stringify(values) !== JSON.stringify(group.values)) {
      group.values = values;
      group.options.replaceChildren(...values.map(value => {
        const item = node('label');
        const check = document.createElement('input');
        check.type = 'checkbox';
        check.value = value;
        item.hidden = !value.toLowerCase().includes(group.search.value.trim().toLowerCase());
        item.append(check, value);
        return item;
      }));
    }
    for (const option of group.options.children) {
      option.firstChild.checked = filters[key].has(option.firstChild.value);
    }
    const count = filters[key].size;
    group.summary.textContent = dimensions[key] + (count ? ' (' + count + ')' : '');
  }

  function move(amount) {
    if (!selected) return;
    if (view === 'day' || view === 'week') selected = addDays(selected, amount * (view === 'week' ? 7 : 1));
    else if (view === 'list') selected = addDays(selected, amount * Number(listPeriod.value));
    else selected = withMonth(selected, selected.getUTCFullYear(), selected.getUTCMonth() + amount);
    draw();
  }

  function saveNavigation() {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({
        date: iso(selected), view, scope, period: listPeriod.value, direction: direction.value,
        filters: Object.fromEntries(Object.entries(filters).map(([key, selection]) => [key, [...selection]])),
      }));
    } catch {
      // The calendar remains usable when browser storage is unavailable.
    }
  }

  function restoreNavigation() {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey));
      if (!saved || saved.scope !== scope) return;
      if (['month', 'week', 'day', 'list'].includes(saved.view)) view = saved.view;
      if (/^\d{4}-\d{2}-\d{2}$/.test(saved.date) && Number.isFinite(+parse(saved.date))) selected = parse(saved.date);
      if (['7', '30', '90', '366'].includes(saved.period)) listPeriod.value = saved.period;
      if (saved.direction === 'past') direction.value = 'past';
      for (const key of Object.keys(filters)) {
        const values = saved.filters?.[key];
        if (!Array.isArray(values)) continue;
        for (const value of values) {
          if (key === 'category' && value === 'Portfolio') {
            filters.category.add('Holding');
            filters.category.add('Watchlist only');
            continue;
          }
          if (typeof value === 'string' && (key !== 'account' || accounts.includes(value))) filters[key].add(value);
        }
      }
    } catch {
      // A missing or invalid preference leaves the defaults in place.
    }
  }

  function loadScopes(recheck = false) {
    const loadGeneration = generation;
    for (const name of filters.account) {
      if ((!recheck && cache.has(name)) || pending.has(name) || !accounts.includes(name)) continue;
      const loading = request(path + '?' + new URLSearchParams({account: name, calendar_only: 'true'}));
      pending.set(name, loading);
      let redraw = !cache.has(name);
      loading.then(result => {
        if (generation !== loadGeneration) return;
        redraw ||= JSON.stringify(cache.get(name)) !== JSON.stringify(result.catalysts);
        cache.set(name, result.catalysts);
      }).catch(error => {
        if (generation === loadGeneration && filters.account.has(name)) feedback.textContent = error.message;
      }).finally(() => {
        if (generation !== loadGeneration) return;
        pending.delete(name);
        if (redraw) draw();
      });
    }
  }

  function scopedEvents() {
    const names = scope === 'All Accounts' && filters.account.size ? [...filters.account] : [scope];
    return names.flatMap(name => (cache.get(name)?.events || [])
      .filter(event => !filters.account.size || event.ticker || !event.feed || event.exposure?.watchlist?.length)
      .map(event => ({event, name})));
  }

  const includes = (key, values) => !filters[key].size || values.some(value => filters[key].has(value));
  const holdings = event => event.exposure?.holdings || [];
  const watchlist = event => event.exposure?.watchlist || [];

  function displayCategory(event) {
    if (event.ticker) return holdings(event).includes(event.ticker) ? 'Holding' : 'Watchlist only';
    if (event.category === 'Portfolio') return holdings(event).length ? 'Holding' : 'Watchlist only';
    return event.category;
  }

  function draw() {
    if (!base || !selected) {
      surface.replaceChildren(node('p', 'Loading calendar…', 'review-status'));
      return;
    }
    saveNavigation();
    const rows = [...(base.manual_events || []).map(event => ({event, name: scope})), ...scopedEvents()];
    const events = rows.map(row => row.event);
    setChoices('account', scope === 'All Accounts' ? accounts.filter(name => name !== scope) : [scope]);
    setChoices('category', Object.keys(categories));
    setChoices('holdings', unique([...filters.holdings, ...events.flatMap(holdings)]));
    setChoices('watchlist', unique([...filters.watchlist, ...events.flatMap(watchlist)]));
    setChoices('status', unique([...filters.status, ...events.map(e => e.status)]));
    setChoices('priority', unique([...filters.priority, ...events.map(e => e.priority)]));
    get('[data-filter-count]').textContent = Object.values(filters).reduce((sum, set) => sum + set.size, 0) || '';
    month.value = selected.getUTCMonth();
    year.value = selected.getUTCFullYear();
    for (const control of all('[data-view]')) control.setAttribute('aria-pressed', control.dataset.view === view);
    get('[data-list-controls]').hidden = view !== 'list';
    const byDay = new Map();
    for (const {event, name} of rows) {
      if (removed.has(event.id)) continue;
      if (!includes('category', [displayCategory(event)])
          || !includes('holdings', holdings(event)) || !includes('watchlist', watchlist(event))
          || !includes('status', [event.status]) || !includes('priority', [event.priority])) continue;
      if (!byDay.has(event.date)) byDay.set(event.date, new Map());
      const day = byDay.get(event.date);
      if (!day.has(event.id)) day.set(event.id, []);
      day.get(event.id).push({event, name});
    }
    surface.replaceChildren();
    surface.dataset.layout = view;
    if (view === 'month' || view === 'week') {
      const first = view === 'month' ? parse(iso(selected).slice(0, 7) + '-01') : selected;
      const start = weekStart(first);
      const weeks = view === 'month'
        ? Math.ceil((first.getUTCDay() + new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate()) / 7) : 1;
      heading.textContent = view === 'month' ? monthYear.format(selected)
        : shortDay.format(start) + ' – ' + shortDay.format(addDays(start, 6)) + ', ' + addDays(start, 6).getUTCFullYear();
      const grid = node('div', '', 'catalyst-grid');
      for (const day of ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']) grid.append(node('div', day, 'catalyst-weekday'));
      for (let i = 0; i < weeks * 7; i++) {
        const day = addDays(start, i);
        const cell = node('section', '', 'catalyst-cell');
        cell.setAttribute('aria-label', longDay.format(day));
        cell.classList.toggle('catalyst-outside', view === 'month' && day.getUTCMonth() !== selected.getUTCMonth());
        cell.classList.toggle('catalyst-today', iso(day) === iso(today));
        const dateButton = button(String(day.getUTCDate()), () => {
          selected = day;
          view = 'day';
          draw();
          heading.focus();
        });
        dateButton.className = 'catalyst-date';
        dateButton.setAttribute('aria-label', 'Open ' + longDay.format(day));
        if (iso(day) === iso(today)) dateButton.setAttribute('aria-current', 'date');
        const row = node('div', '', 'calendar-date-row');
        row.append(dateButton);
        marketDots(row, day);
        cell.append(row);
        const events = [...(byDay.get(iso(day))?.values() || [])];
        const limit = view === 'month' ? 3 : events.length;
        for (const variants of events.slice(0, limit)) cell.append(eventButton(variants));
        if (events.length > limit) cell.append(button('+' + (events.length - limit), () => {
          selected = day;
          view = 'day';
          draw();
          heading.focus();
        }));
        grid.append(cell);
      }
      surface.append(grid);
    } else {
      const past = view === 'list' && direction.value === 'past';
      const end = view === 'list' ? addDays(selected, (past ? -1 : 1) * (Number(listPeriod.value) - 1)) : selected;
      const start = iso(past ? end : selected);
      const finish = iso(past ? selected : end);
      heading.textContent = view === 'day' ? longDay.format(selected)
        : shortDay.format(past ? end : selected) + ' – ' + shortDay.format(past ? selected : end) + ', ' + (past ? selected : end).getUTCFullYear();
      if (view === 'day') marketDots(heading, selected);
      const days = [...byDay.keys()].filter(day => day >= start && day <= finish).sort();
      if (past) days.reverse();
      for (const day of days) {
        const group = node('section', '', 'catalyst-agenda');
        if (view === 'list') {
          const title = node('h4', longDay.format(parse(day)));
          marketDots(title, parse(day));
          group.append(title);
        }
        for (const variants of byDay.get(day).values()) group.append(eventButton(variants));
        surface.append(group);
      }
      if (!days.length) surface.append(node('p', 'No events for this period and filters.', 'review-status'));
    }
    if ([...filters.account].some(name => pending.has(name) && !cache.has(name))) {
      surface.append(node('p', 'Loading selected accounts…', 'review-status'));
    }
  }

  function eventTitle(event) {
    const first = event.title.split(/[\s:·]+/, 1)[0];
    return event.ticker && first !== event.ticker ? event.ticker + ' · ' + event.title : event.title;
  }

  function reactionText(mark) {
    return reactionLabels[mark.direction] + ' reaction (' + (mark.change_pct > 0 ? '+' : '')
      + mark.change_pct.toFixed(2) + '%)';
  }

  function reactionDot(direction) {
    const dot = node('span', '', 'catalyst-reaction catalyst-reaction-' + direction);
    dot.setAttribute('aria-hidden', 'true');
    return dot;
  }

  function reactionDetails(event, account) {
    const mark = event.reaction_mark;
    const colors = {positive: 'Green', negative: 'Red', neutral: 'White'};
    const subject = event.ticker ? event.ticker + ' closing price' : 'equal-weighted market index average';
    const movement = mark.direction === 'neutral' ? 'was flat to two decimal places'
      : (mark.direction === 'positive' ? 'rose ' : 'fell ') + Math.abs(mark.change_pct).toFixed(2) + '%';
    const section = node('div', '', 'catalyst-reaction-detail');
    const title = node('p');
    title.append(reactionDot(mark.direction), node('strong', reactionText(mark)));
    section.append(title, node('p', colors[mark.direction] + ' because the ' + subject + ' ' + movement
      + ' from the ' + mark.baseline + ' close to the ' + mark.session + ' close.'));
    if (!event.ticker) {
      const names = {'^GSPC': 'S&P 500', '^IXIC': 'Nasdaq Composite', '^NYA': 'NYSE Composite'};
      const components = Object.entries(mark.components || {}).map(([symbol, value]) =>
        (names[symbol] || symbol) + ' ' + (value > 0 ? '+' : '') + value.toFixed(2) + '%');
      if (components.length) section.append(node('p', components.join(' · '), 'review-status'));
    }
    if (event.ticker && Number.isFinite(mark.market_change_pct) && Number.isFinite(mark.relative_change_pp)) {
      const signed = value => (value > 0 ? '+' : '') + value.toFixed(2);
      section.append(node('p', 'Broad market ' + signed(mark.market_change_pct) + '% over the same closes. '
        + event.ticker + ' relative move ' + signed(mark.relative_change_pp) + ' percentage points.'));
    }
    const earnings = event.earnings_context;
    if (earnings) {
      const dollars = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
      const compact = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', notation: 'compact'});
      const results = [
        ['EPS', earnings.eps_actual, earnings.eps_estimate, dollars],
        ['Revenue', earnings.revenue_actual, earnings.revenue_estimate, compact],
      ].filter(([,actual]) => Number.isFinite(actual)).map(([label, actual, estimate, formatter]) =>
        label + ' ' + formatter.format(actual) + (Number.isFinite(estimate)
          ? ' vs. ' + formatter.format(estimate) + ' estimated' : ' reported'));
      if (results.length) section.append(node('p', results.join(' · ')));
      const afterClose = /^(amc|after[ -](market[ -])?close)$/i.test(earnings.hour || '');
      if (afterClose && mark.session === event.date) {
        section.append(node('p', 'Earnings were scheduled after the market close. This move ends at the close, before the scheduled release.', 'review-status'));
      }
    }
    section.append(node('p', 'The dot records the price move over these closes. Several factors can contribute to that move.', 'review-status'));
    const result = node('div');
    result.setAttribute('aria-live', 'polite');
    const params = new URLSearchParams({account, event_id: event.id});
    const key = JSON.stringify([account, event.id, mark, earnings]);
    const render = explanation => {
      result.replaceChildren(node('p', explanation.summary), node('p',
        'News searched from ' + explanation.start + ' through ' + explanation.end + '.', 'review-status'));
      if (explanation.sources.length) {
        const list = node('ul');
        for (const source of explanation.sources) {
          const item = node('li');
          item.append(link(source.title, source.url), ' · ' + source.date);
          list.append(item);
        }
        result.append(list);
      }
    };
    const control = button('Explain reaction', async () => {
      control.disabled = true;
      result.textContent = 'Searching dated news…';
      try {
        const explanation = await request(path + '/catalysts/reaction-explanation?' + params, {method: 'POST'});
        if (reactionExplanations.size >= 50) reactionExplanations.delete(reactionExplanations.keys().next().value);
        reactionExplanations.set(key, explanation);
        render(explanation);
        control.hidden = true;
      } catch (error) {
        result.textContent = error.message;
      } finally {
        control.disabled = false;
      }
    });
    if (reactionExplanations.has(key)) {
      render(reactionExplanations.get(key));
    } else {
      section.append(control);
    }
    section.append(result);
    return section;
  }

  function eventButton(variants) {
    const event = variants[0].event;
    const label = variants.some(({event}) => displayCategory(event) === 'Holding') ? 'Holding' : displayCategory(event);
    const title = eventTitle(event);
    const control = button(title, () => openEvent(variants));
    control.className = 'catalyst-event catalyst-' + categories[label];
    if (event.event_type === 'covered_call_expiration') control.classList.add('catalyst-covered-call-expiration');
    const mark = event.reaction_mark;
    const marked = mark && reactionLabels[mark.direction];
    if (marked) control.prepend(reactionDot(mark.direction));
    control.title = label + ': ' + title + (marked ? ' · ' + reactionText(mark) : '');
    control.setAttribute('aria-label', control.title);
    return control;
  }

  const editor = get('[data-manual-event]');
  const form = editor.querySelector('form');
  const message = editor.querySelector('[role=status]');
  let editingId;
  const edit = get('[data-edit-event]');
  get('[data-create-event]').onclick = () => openEditor();
  function openEditor(item) {
    editingId = item?.id;
    get('#manual-event-title').textContent = item ? 'Edit calendar event' : 'Create calendar event';
    form.reset();
    form.elements.day.value = item?.date ?? (selected ? iso(selected) : '');
    form.elements.text.value = item?.title ?? '';
    message.textContent = '';
    editor.showModal();
  }
  editor.querySelector('[data-cancel]').onclick = () => editor.close();
  form.onsubmit = async e => {
    e.preventDefault();
    const save = form.querySelector('[type=submit]');
    if (save.disabled) return;
    const text = form.elements.text.value.trim();
    if (!text) {
      message.textContent = 'Enter event text.';
      return;
    }
    save.disabled = true;
    message.textContent = 'Saving…';
    try {
      const event = await request(path + '/catalysts/manual' + (editingId ? '/' + editingId : ''), {method: editingId ? 'PUT' : 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({day: form.elements.day.value, text})});
      editor.close();
      selected = parse(event.date);
      if (base) base.manual_events = [event, ...(base.manual_events || []).filter(row => row.id !== event.id)];
      draw();
      feedback.textContent = 'Saved for ' + longDay.format(selected) + '.' +
        (Object.values(filters).some(set => set.size) ? ' Active filters may hide this event.' : '');
    } catch (error) {
      message.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  };

  const removed = new Set();
  const remove = get('[data-remove-event]');
  const removeError = get('[data-remove-error]');

  function openEvent(variants) {
    removeError.textContent = '';
    remove.disabled = false;
    const item = variants[0].event;
    edit.hidden = item.category !== 'Manual';
    edit.disabled = false;
    edit.onclick = () => {
      dialog.close();
      openEditor(item);
    };
    remove.onclick = async () => {
      const manual = item.category === 'Manual';
      const prompt = manual ? 'Delete this manual event from all calendar views?'
        : 'Remove this occurrence from all calendar views? The underlying record and future dates will stay unchanged.';
      if (!window.confirm(prompt)) return;
      edit.disabled = remove.disabled = true;
      try {
        if (manual) await request(path + '/catalysts/manual/' + item.id, {method: 'DELETE'});
        else await request(path + '/catalysts/' + item.id + '/dismiss', {method: 'POST'});
        removed.add(item.id);
        if (dialog.open && dialog.dataset.eventId === item.id) dialog.close();
        draw();
        feedback.textContent = 'Event removed from the calendar.';
      } catch (error) {
        if (dialog.dataset.eventId === item.id) {
          removeError.textContent = error.message;
          edit.disabled = remove.disabled = false;
        }
      }
    };
    dialog.dataset.eventId = item.id;
    const body = get('[data-event-details]');
    const title = get('#catalyst-event-title');
    const toggle = document.createElement('select');
    toggle.setAttribute('aria-label', 'Event account');
    for (const {name} of variants) toggle.add(new Option(name, name));
    const show = ({event, name}) => {
      title.textContent = eventTitle(event);
      body.replaceChildren(node('p', [longDay.format(parse(event.date)), displayCategory(event), event.status, event.priority, event.ticker]
        .filter(Boolean).join(' · ')));
      if (event.category === 'Manual') return;
      const mark = event.reaction_mark;
      if (mark && reactionLabels[mark.direction]) {
        body.append(reactionDetails(event, name));
      }
      if (variants.length > 1) body.append(toggle);
      const source = node('p');
      if (/^https:\/\//.test(event.source || '') || /^\/options(?:\/|$)/.test(event.source || '')) {
        source.append(link(event.source.startsWith('https://') ? 'Authoritative schedule source' : 'Dashboard record', event.source));
      }
      if (event.feed) source.append(' · ' + event.feed);
      if (event.verified_at) source.append(' · Verified ' + (stamp(event.verified_at) || event.verified_at));
      if (event.release_time_et) source.append(' · Release: ' + event.release_time_et);
      if (source.textContent) body.append(source);
      if (event.meeting_start_date) {
        const end = event.meeting_end_date || event.date;
        body.append(node('p', 'Meeting: ' + shortDay.format(parse(event.meeting_start_date)) +
          ' – ' + longDay.format(parse(end))));
        if (event.projections) body.append(node('p', 'Economic projections (dot plot) scheduled.'));
        if (event.title === 'FOMC policy decision') body.append(node('p', 'Policy announcement: 2 p.m. ET / 11 a.m. PT; press conference: 2:30 p.m. ET / 11:30 a.m. PT.'));
        if (event.title.startsWith('FOMC strategy meeting')) body.append(node('p', 'Monetary policy strategy discussion; no rate decision scheduled.'));
      }
      const actions = node('div', '', 'review-actions');
      actions.append(link('Ask Three Peaks', askUrl(event.title + ' (' + event.date + ')',
        {ticker: event.ticker, scope: name, period: false, day: event.date})));
      const result = node('p', '', 'review-status');
      result.setAttribute('role', 'status');
      const track = button('Add to Suggested Tracking', async () => {
        track.disabled = true;
        try {
          const response = await request(path + '/suggestions', {method: 'POST',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text: event.title,
              catalyst_id: event.id, context: {account: name}})});
          if (response.decision === 'pending') {
            const showTracking = link('View Suggested Tracking', '#review-suggestions');
            showTracking.addEventListener('click', () => {
              dialog.close();
              document.dispatchEvent(new Event('rhtc:show-suggestions'));
            });
            result.replaceChildren('Added to Suggested Tracking. ', showTracking);
          } else result.textContent = 'This suggestion has already been reviewed.';
        } catch (error) {
          result.textContent = error.message;
          track.disabled = false;
        }
      });
      actions.append(track);
      body.append(actions, result);
      catalystDetails(body, event);
      for (const details of body.querySelectorAll('details')) details.open = true;
    };
    toggle.onchange = () => show(variants[toggle.selectedIndex]);
    show(variants[0]);
    dialog.showModal();
  }

  heading.tabIndex = -1;
  for (const control of all('[data-view]')) control.onclick = () => { view = control.dataset.view; draw(); };
  for (const control of all('[data-period]')) control.onclick = () => move(Number(control.dataset.period));
  for (const control of all('[data-year]')) control.onclick = () => {
    if (!selected) return;
    selected = withMonth(selected, selected.getUTCFullYear() + Number(control.dataset.year), selected.getUTCMonth());
    draw();
  };
  for (const control of all('[data-today]')) control.onclick = () => {
    if (!today) return;
    selected = today;
    view = 'month';
    draw();
  };
  month.onchange = year.onchange = () => {
    if (!selected || !year.checkValidity() || !Number.isInteger(year.valueAsNumber)) return;
    selected = withMonth(selected, year.valueAsNumber, Number(month.value));
    draw();
  };
  listPeriod.onchange = direction.onchange = draw;
  get('[data-clear-filters]').onclick = () => {
    for (const set of Object.values(filters)) set.clear();
    draw();
  };
  let touch;
  surface.addEventListener('touchstart', event => {
    touch = event.touches.length === 1 ? event.touches[0] : null;
  }, {passive: true});
  surface.addEventListener('touchcancel', () => { touch = null; });
  surface.addEventListener('touchend', event => {
    if (!touch || event.touches.length) { touch = null; return; }
    const deltaX = event.changedTouches[0].clientX - touch.clientX;
    const deltaY = event.changedTouches[0].clientY - touch.clientY;
    touch = null;
    if (Math.abs(deltaX) < 55 || Math.abs(deltaX) < 1.5 * Math.abs(deltaY)) return;
    if (event.cancelable) event.preventDefault();
    move(deltaX < 0 ? 1 : -1);
  }, {passive: false});
  const refreshButton = get('[data-catalyst-refresh]');
  refreshButton.onclick = async () => {
    refreshButton.disabled = true;
    feedback.textContent = 'Refreshing official calendars…';
    try {
      const result = await request(path + '/catalysts/refresh', {method: 'POST'});
      await refresh();
      const feeds = Object.values(result.feeds || {});
      const issues = feeds.filter(feed => ['partial', 'stale', 'unavailable'].includes(feed.status)).length;
      feedback.textContent = issues
        ? issues + (issues === 1 ? ' source needs attention. ' : ' sources need attention. ') + 'See calendar sources and coverage.'
        : 'See calendar sources and coverage for the latest checks.';
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      refreshButton.disabled = false;
    }
  };

  function reveal() {
    if (location.hash !== '#review-catalysts') return;
    host.open = true;
    requestAnimationFrame(() => host.scrollIntoView({block: 'start'}));
  }
  window.addEventListener('hashchange', reveal);
  reveal();

  return {
    recheckAccounts() {
      if (host.open) loadScopes(true);
    },
    setScope(name) {
      if (name === scope) return;
      scope = name;
      generation++;
      base = undefined;
      cache.clear();
      pending.clear();
      filters.account.clear();
      for (const key of ['holdings', 'watchlist']) filters[key].clear();
      if (dialog.open) dialog.close();
      draw();
    },
    update(data, name, availableAccounts) {
      if (!data || name !== scope) return;
      generation++;
      pending.clear();
      cache.clear();
      cache.set(name, data);
      accounts = availableAccounts;
      today = parse(data.as_of);
      if (!selected) restoreNavigation();
      selected ||= today;
      base = data;
      loadScopes();
      draw();
      const sourcePanel = get('[data-catalyst-sources]');
      sourcePanel.replaceChildren(...data.sources.map(source => {
        const item = node('p', (source.category === 'Portfolio' ? '' : source.category + ' · ') + source.name + ' · ' + source.coverage);
        if (Number.isInteger(source.count) && ['current', 'partial'].includes(source.coverage)) {
          item.append(source.count ? ' · ' + source.count + ' dated events read' : ' · No qualifying dated events in this check');
        }
        if (source.last_success) item.append(' · Last success ' + stamp(source.last_success));
        if (source.reason) item.append(' · ' + source.reason);
        if (source.retry_at && Date.parse(source.retry_at) > Date.now()) {
          item.append(' · Retry after ' + stamp(source.retry_at));
        }
        if (source.last_attempt && source.last_attempt !== source.last_success) {
          item.append(' · Last checked ' + stamp(source.last_attempt));
        }
        if (source.url?.startsWith('https://')) item.append(' · ', link('Official source', source.url));
        return item;
      }));
    },
  };
};

