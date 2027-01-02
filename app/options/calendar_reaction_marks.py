"""Save close-to-close market moves around calendar dates."""
import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import os

import httpx

from .strategic_calendar import MARKET_SYMBOL, MARKET_ZONE, REACTION_INDICES, YahooAdjustedHistory, historical_closes

KEY = "calendar_reaction_marks_v1"
BATCH_SIZE = 16


def reaction_key(event, today):
    if event.get("status") == "cancelled":
        return None
    day = date.fromisoformat(event["date"])
    if not today - timedelta(days=365) <= day < today:
        return None
    ticker = event.get("ticker") or ""
    if ticker and not MARKET_SYMBOL.fullmatch(ticker):
        return None
    return day, ticker


def summarize(day, series):
    common_days = set.intersection(*(set(closes) for closes in series.values()))
    prior = max((d for d in common_days if d < day), default=None)
    after = min((d for d in common_days if d >= day), default=None)
    if prior is None or after is None:
        return None
    changes = {symbol: 100 * (closes[after] / closes[prior] - 1) for symbol, closes in series.items()}
    change = round(sum(changes.values()) / len(changes), 2)
    return {"direction": "positive" if change > 0 else "negative" if change < 0 else "neutral",
            "change_pct": change, "baseline": prior.isoformat(), "session": after.isoformat(),
            "components": {symbol: round(value, 2) for symbol, value in changes.items()}}


def enrich(calendar, saved, today):
    for event in calendar["events"]:
        if key := reaction_key(event, today):
            day, ticker = key
            entry = saved.get(f"{day}:{ticker}")
            if entry and entry.get("mark"):
                mark = dict(entry["mark"])
                benchmark = (saved.get(f"{day}:", {}).get("mark") or {}) if ticker else {}
                if benchmark and all(mark[field] == benchmark[field] for field in ("baseline", "session")):
                    mark["market_change_pct"] = benchmark["change_pct"]
                    mark["relative_change_pp"] = round(mark["change_pct"] - benchmark["change_pct"], 2)
                event["reaction_mark"] = mark


async def refresh_marks(connect, events, today, stock_history, index_history):
    from .dashboard_review import load, save

    with closing(connect()) as db:
        saved = load(db, KEY, {})
    candidates = {key for event in events if (key := reaction_key(event, today))}
    candidates.update((day, "") for day, _ in tuple(candidates))
    def checked(key):
        day, ticker = key
        return saved.get(f"{day}:{ticker}", {}).get("checked", "")

    def mark_exists(key):
        day, ticker = key
        return bool(saved.get(f"{day}:{ticker}", {}).get("mark"))

    candidates = sorted((key for key in candidates if not mark_exists(key) and checked(key) != today.isoformat()),
                        key=lambda key: (checked(key), -key[0].toordinal(), key[1]))[:BATCH_SIZE]
    slots = asyncio.Semaphore(4)

    async def collect(day, ticker):
        provider = stock_history if ticker else index_history
        symbols = (ticker,) if ticker else REACTION_INDICES
        start, end = day - timedelta(days=7), min(day + timedelta(days=4), today - timedelta(days=1))
        try:
            async with slots, asyncio.timeout(12):
                series = {}
                for symbol in symbols:
                    closes = await provider(symbol, start, end)
                    series[symbol] = historical_closes(closes)
                return summarize(day, series)
        except (ValueError, TypeError, KeyError, httpx.HTTPError, TimeoutError):
            return None

    if not candidates:
        return
    results = await asyncio.gather(*(collect(*key) for key in candidates))
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = load(db, KEY, {})
        since = (today - timedelta(days=365)).isoformat()
        current = {key: value for key, value in current.items() if key[:10] >= since}
        for (day, ticker), mark in zip(candidates, results, strict=True):
            key = f"{day}:{ticker}"
            if not current.get(key, {}).get("mark"):
                current[key] = {"checked": today.isoformat(), "mark": mark}
        save(db, KEY, current)


async def synchronize_marks():
    from . import api
    from .dashboard_review import ALL, read_review, review_calendar
    from .long_game import portfolio_facts

    if os.getenv("RHTC_CALENDAR_REACTIONS", "1") != "1":
        return
    today = datetime.now(timezone.utc).astimezone(MARKET_ZONE).date()
    _, scope, _, rules, earnings = await asyncio.to_thread(read_review, ALL)
    positions = portfolio_facts(scope, {}, today.isoformat())["positions"]
    with closing(api.connect_watchlist_db()) as db:
        events = review_calendar(db, today, scope, earnings, positions, rules)["events"]
    token = os.getenv("TRADIER_API_TOKEN", "").strip()
    tradier = api.Tradier(token) if token else None
    try:
        async with YahooAdjustedHistory(adjusted=False) as yahoo:
            await refresh_marks(api.connect_watchlist_db, events, today,
                                tradier.daily_history if tradier else yahoo.daily_history, yahoo.daily_history)
    finally:
        if tradier:
            await tradier.close()


MARKET_START = date(2025, 1, 1)
MARKET_BLOCK = 80


async def daily_market_moves(connect, start, end, history):
    """Compare each index with its prior session. Never borrow a future close."""
    from .dashboard_review import load, save

    key = f"daily_market_v1:{start}"
    with closing(connect()) as db:
        cached = load(db, key, {})
    if cached.get("through") == end.isoformat():
        return cached["moves"]

    async def fetch(symbol):
        try:
            return historical_closes(await history(symbol, start - timedelta(days=8), end))
        except (ValueError, TypeError, KeyError, httpx.HTTPError, TimeoutError):
            return {}

    series = await asyncio.gather(*(fetch(symbol) for symbol in REACTION_INDICES))
    sessions = sorted(set().union(*series))
    moves = cached.get("moves", {})
    for previous, day in zip(sessions, sessions[1:]):
        if start <= day <= end:
            for symbol, prices in zip(REACTION_INDICES, series):
                if previous in prices and day in prices:
                    moves.setdefault(day.isoformat(), {})[symbol] = round(
                        100 * (prices[day] / prices[previous] - 1), 2)
    if sessions and all(set(prices) == set(sessions) for prices in series):
        with closing(connect()) as db, db:
            save(db, key, {"through": end.isoformat(), "moves": moves})
    return moves
