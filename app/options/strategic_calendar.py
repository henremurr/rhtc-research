"""Account-scoped strategic catalyst calendar, sourced from saved portfolio evidence.

Dates not supplied by a source are never inferred for corporate/regulatory events.
"""
from datetime import date, timedelta
from hashlib import sha256

SOURCES = (
    ("Macro", "Federal Reserve FOMC", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"),
    ("Macro", "BLS", "https://www.bls.gov/schedule/"),
    ("Macro", "BEA", "https://www.bea.gov/news/schedule"),
    ("Macro", "Treasury auctions", "https://www.treasurydirect.gov/auctions/upcoming/"),
    ("Macro", "Federal Reserve releases", "https://www.federalreserve.gov/data/releaseschedule.htm"),
    ("Macro", "ISM", "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/"),
    ("Macro", "ECB", "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"),
    ("Macro", "Bank of Japan", "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"),
    ("Macro", "Bank of England", "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates"),
    ("Macro", "Federal Register", "https://www.federalregister.gov/"),
    ("AI/I", "BIS export controls", "https://www.bis.gov/"),
    ("AI/I", "NVIDIA GTC", "https://www.nvidia.com/gtc/"),
    ("EFM/I", "NRC", "https://www.nrc.gov/public-involve/public-meetings/"),
    ("EFM/I", "DOE", "https://www.energy.gov/"),
    ("EFM/I", "FERC", "https://www.ferc.gov/"),
    ("EFM/I", "EIA", "https://www.eia.gov/"),
    ("EFM/I", "USGS", "https://www.usgs.gov/centers/national-minerals-information-center"),
    ("EFM/I", "PJM", "https://www.pjm.com/"),
    ("DS/I", "Defense contracts", "https://www.defense.gov/News/Contracts/"),
    ("DS/I", "NASA", "https://www.nasa.gov/"),
    ("DS/I", "Space Force", "https://www.spaceforce.mil/"),
    ("DS/I", "FAA", "https://www.faa.gov/space"),
    ("DS/I", "FCC", "https://www.fcc.gov/"),
    ("Portfolio", "NYSE", "https://www.nyse.com/markets/hours-calendars"),
    ("Portfolio", "SEC", "https://www.sec.gov/"),
    ("Portfolio", "IRS", "https://www.irs.gov/"),
)
KEY = "strategic_catalysts_v1"

def calendar(today, rows, earnings, positions, rules, saved=(), health=None):
    """Merge dated portfolio evidence and vetted persisted source records."""
    events = {}
    tickers = {}
    for row in rows:
        symbol = row["symbol"]
        prior = tickers.get(symbol, {})
        tickers[symbol] = {**prior, **row, "quantity": (prior.get("quantity") or 0) + (row.get("quantity") or 0)}
    def exposure(category, ticker):
        relevant = [ticker] if ticker else sorted(symbol for symbol, row in tickers.items()
            if category in {"Macro", "Portfolio"} or row.get("peak") == category)
        return {"holdings": [symbol for symbol in relevant if (tickers.get(symbol, {}).get("quantity") or 0) > 0],
                "watchlist": relevant}

    def add(title, day, category, source, status="reported", ticker="", **extra):
        try:
            d = date.fromisoformat(str(day)[:10])
        except (ValueError, TypeError):
            return
        if not today - timedelta(days=365) <= d <= today + timedelta(days=366):
            return
        if ticker and ticker not in tickers:
            return
        key = sha256(f"{category}|{ticker}|{title.casefold()}|{d}".encode()).hexdigest()
        row = tickers.get(ticker, {})
        events[key] = dict(id=key, title=title, date=d.isoformat(), category=category,
                           source=source, status=status, ticker=ticker,
                           peak=row.get("peak") or (category if category in {"AI/I","EFM/I","DS/I"} else "Cross-Peak"),
                           priority="Critical" if category == "Macro" or ticker and (row.get("quantity") or 0)>0 else "High",
                           exposure=exposure(category, ticker), **extra)
    for ticker, event in earnings.items():
        add(f"{ticker} earnings", event.get("date"), "Portfolio", "/options/", ticker=ticker,
            verified_at=event.get("as_of"))
    for row in positions:
        for call in row.get("saved_calls", []):
            if call.get("contracts"):
                add(f"{row['ticker']} covered-call expiration", call.get("expiry"), "Portfolio",
                    "/options/long-game-report", status="recorded", ticker=row["ticker"])
    for rule in rules:
        if rule.get("due") and rule.get("status") == "Watching":
            add(rule["title"], rule["due"], rule["peak"] if rule["peak"] != "Cross-Peak" else "Portfolio",
                rule.get("source") or "/options/", status="review target", ticker=rule.get("ticker",""))
    for event in saved:
        if event.get("category") not in {"Macro","AI/I","EFM/I","DS/I","Portfolio"}:
            continue
        add(event["title"], event["date"], event["category"], event["source"],
            status=event.get("status","tentative"), ticker=event.get("ticker",""),
            verified_at=event.get("verified_at"), feed=event.get("feed"), source_uid=event.get("uid"), consensus=event.get("consensus"),
            outcome=event.get("outcome"), probability=event.get("probability"),
            scenarios=event.get("scenarios"), reaction=event.get("reaction"),
            schedule_history=event.get("schedule_history", []))
    return {"events": sorted(events.values(), key=lambda e:(e["date"],e["title"])),
            "sources": [{"category":c,"name":n,"url":u,"coverage":(health or {}).get(n, {}).get("status", "snapshot" if n == "Federal Reserve FOMC" else "not synchronized"), "last_success":(health or {}).get(n, {}).get("last_success")} for c,n,u in SOURCES],
            "as_of":today.isoformat()}


def records(state):
    """Return persisted records and a clearly labeled initial FOMC snapshot."""
    from .strategic_calendar_feeds import fed_seed
    items = state.get("events", []) if isinstance(state, dict) else state
    live_fomc = any(e.get("feed") == "Federal Reserve FOMC" for e in items)
    return [*([] if live_fomc else fed_seed()), *items]


def merge_feeds(state, results, stamp):
    """Preserve last successful records on failures; retain historical events."""
    prior = state if isinstance(state, dict) else {"events": state, "feeds": {}}
    items = list(prior.get("events", []))
    health = dict(prior.get("feeds", {}))
    today = stamp[:10]
    for name, result in results.items():
        old = health.get(name, {})
        if isinstance(result, Exception):
            health[name] = {**old, "status": "stale" if old.get("last_success") else "unavailable",
                            "last_attempt": stamp, "error": type(result).__name__}
            continue
        incoming = {e.get("uid"): e for e in result if e.get("uid")}
        # Update rescheduled UID in place; retain past events not repeated in the feed.
        items = [e for e in items if e.get("feed") != name or
                 (e.get("uid") not in incoming and e.get("date","") < today)]
        for event in result:
            previous = next((e for e in prior.get("events", [])
                             if e.get("feed") == name and e.get("uid") == event.get("uid")), None)
            if previous:
                event = dict(event)
                for field in ("consensus", "outcome", "probability", "scenarios", "reaction"):
                    if field not in event and field in previous:
                        event[field] = previous[field]
                history = list(previous.get("schedule_history", []))
                if previous.get("date") != event.get("date"):
                    history.append({"previous_date": previous.get("date"),
                                    "new_date": event.get("date"), "observed_at": stamp})
                if history:
                    event["schedule_history"] = history[-30:]
            items.append(event)
        health[name] = {"status": "current", "last_attempt": stamp, "last_success": stamp,
                        "count": len(result)}
    return {"events": items, "feeds": health}


def market_reaction(event_date, closes):
    """Calculate unadjusted close-to-close reactions using observed trading sessions.

    closes is a sequence of (ISO session date, consistently adjusted close) pairs.
    No calendar-day substitution or forward filling is permitted.
    """
    from math import isfinite
    event_day = date.fromisoformat(event_date)
    sessions = {}
    for day, price in closes:
        day = date.fromisoformat(day)
        price = float(price)
        if not isfinite(price) or price <= 0:
            raise ValueError("Invalid closing price")
        if day in sessions and sessions[day] != price:
            raise ValueError("Conflicting closing prices")
        sessions[day] = price
    prior = sorted(d for d in sessions if d < event_day)
    after = sorted(d for d in sessions if d >= event_day)
    result = {"baseline_date": None, "baseline_close": None, "windows": {}}
    if not prior:
        return result
    base = prior[-1]
    result.update(baseline_date=base.isoformat(), baseline_close=sessions[base])
    for n in (1, 5, 20):
        if len(after) >= n:
            day = after[n-1]
            result["windows"][str(n)] = {"date":day.isoformat(), "close":sessions[day],
                "return_pct":round(100*(sessions[day]/sessions[base]-1), 6)}
        else:
            result["windows"][str(n)] = None
    return result


async def historical_reactions(provider, event, symbols, today, max_symbols=5):
    """Calculate per-symbol observations for explicitly verified past events.

    The caller must supply the effective reaction session and independently
    establish that the provider's closing prices are consistently adjusted.
    """
    if event.get("status") != "confirmed" or not event.get("outcome"):
        return {}
    if event.get("price_adjustment_verified") is not True:
        return {}
    effective = event.get("reaction_date")
    if not effective:
        return {}
    day = date.fromisoformat(effective)
    if day >= today:
        return {}
    end = min(today - timedelta(days=1), day + timedelta(days=45))
    start = day - timedelta(days=10)
    results = {}
    for symbol in sorted(set(symbols))[:max(0, min(max_symbols, 10))]:
        try:
            closes = await provider.daily_history(symbol, start, end)
            result = market_reaction(effective, closes)
            if result["baseline_date"] and result["windows"].get("1"):
                results[symbol] = result
        except (ValueError, TypeError, KeyError):
            continue
    return results


class CachedHistory:
    """Bounded persistent exact-range cache; never cache empty provider responses."""
    KEY = "strategic_history_cache_v1"

    def __init__(self, provider, connect, namespace, today):
        self.provider = provider
        self.connect = connect
        self.namespace = namespace
        self.today = today

    async def daily_history(self, symbol, start, end):
        from contextlib import closing
        from .dashboard_review import load, save
        key = f"{self.namespace}:{symbol}:{start}:{end}"
        with closing(self.connect()) as db:
            cached = load(db, self.KEY, {}).get(key)
        if cached and self.today - date.fromisoformat(cached["saved"]) < timedelta(days=7):
            return cached["closes"]
        closes = await self.provider.daily_history(symbol, start, end)
        if closes:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                records = load(db, self.KEY, {})
                records[key] = {"saved": self.today.isoformat(), "closes": closes}
                records = dict(sorted(records.items(), key=lambda item: item[1]["saved"], reverse=True)[:128])
                save(db, self.KEY, records)
        return closes
