"""Account-scoped strategic catalyst calendar, sourced from saved portfolio evidence.

Dates not supplied by a source are never inferred for corporate/regulatory events.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from math import isfinite
import json
import re
from zoneinfo import ZoneInfo

import httpx

from .account_policy import ACCOUNT_TYPES, account_name
from .strategic_calendar_sector_feeds import SECTOR_FEEDS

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
    ("AI/I", "BIS export controls", "https://www.bis.gov/regulations/federal-register-notices"),
    ("AI/I", "NVIDIA GTC", "https://www.nvidia.com/gtc/"),
    ("EFM/I", "NRC", "https://www.nrc.gov/public-involve/public-meetings/"),
    ("EFM/I", "DOE", "https://www.energy.gov/"),
    ("EFM/I", "FERC", "https://www.ferc.gov/news-events/events"),
    ("EFM/I", "EIA", "https://www.eia.gov/"),
    ("EFM/I", "EIA petroleum release", "https://www.eia.gov/petroleum/supply/weekly/schedule.php"),
    ("EFM/I", "USGS", "https://www.usgs.gov/centers/national-minerals-information-center/news"),
    ("EFM/I", "PJM", "https://www.pjm.com/markets-and-operations/rpm"),
    ("DS/I", "Defense contracts", "https://www.war.gov/News/Contracts/"),
    ("DS/I", "NASA", "https://www.nasa.gov/event-type/launch-schedule/"),
    ("DS/I", "NASA press releases", SECTOR_FEEDS["NASA press releases"]),
    ("DS/I", "Space Force", "https://www.spaceforce.mil/"),
    ("DS/I", "FAA", "https://www.faa.gov/space"),
    ("DS/I", "FCC", "https://www.fcc.gov/"),
    ("Portfolio", "NYSE", "https://www.nyse.com/trade/hours-calendars"),
    ("Portfolio", "SEC", "https://www.sec.gov/newsroom/meetings-events"),
    ("Portfolio", "IRS", "https://www.irs.gov/filing/individuals/when-to-file"),
)
KEY = "strategic_catalysts_v1"
ROLLING_PUBLICATION_FEEDS = frozenset({
    "Federal Register", "BIS export controls", "FAA", "FCC", "NASA press releases", "Space Force",
})
OUTCOME_FIELDS = (
    "outcome", "outcome_source", "outcome_verified_at", "outcome_checked_at",
    "consensus", "consensus_checked_at", "surprise", "release_time_et", "reference_period",
)
REACTION_FIELDS = (
    "reaction", "reaction_date", "reaction_date_source", "price_adjustment_verified",
    "reaction_symbols", "reactions_by_symbol", "reaction_checked_at", "reaction_attempts",
)
RESEARCH_FIELDS = (*OUTCOME_FIELDS, *REACTION_FIELDS, "probability", "scenarios")
REACTION_WINDOWS = (1, 5, 20)
REACTION_BENCHMARK = "SPY"
MARKET_ZONE = ZoneInfo("America/New_York")
MARKET_SYMBOL = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")
REACTION_INDICES = ("^GSPC", "^IXIC", "^NYA")

def calendar(today, rows, earnings, positions, rules, saved=(), health=None):
    """Merge dated portfolio evidence and vetted persisted source records."""
    events = {}
    tickers = {row["symbol"]: row for row in rows}
    held = {row["symbol"] for row in rows
            if account_name(row.get("account")) in ACCOUNT_TYPES and (row.get("quantity") or 0) > 0}
    def exposure(category, ticker):
        relevant = [ticker] if ticker else sorted(symbol for symbol, row in tickers.items()
            if category in {"Macro", "Portfolio"} or row.get("peak") == category)
        return {"holdings": [symbol for symbol in relevant if symbol in held],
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
                           priority="Critical" if category == "Macro" or ticker in held else "High",
                           exposure=exposure(category, ticker), **extra)
    for ticker, event in earnings.items():
        add(f"{ticker} earnings", event.get("date"), "Portfolio", "/options/", ticker=ticker,
            verified_at=event.get("as_of"))
    for row in positions:
        for call in row.get("saved_calls", []):
            if call.get("contracts"):
                add(f"{row['ticker']} covered-call expiration", call.get("expiry"), "Portfolio",
                    "/options/long-game-report", status="recorded", ticker=row["ticker"], event_type="covered_call_expiration")
    for rule in rules:
        if rule.get("due") and rule.get("status") == "Watching":
            add(rule["title"], rule["due"], rule["peak"] if rule["peak"] != "Cross-Peak" else "Portfolio",
                rule.get("source") or "/options/", status="review target", ticker=rule.get("ticker",""))
    for event in saved:
        if event.get("category") not in {"Macro","AI/I","EFM/I","DS/I","Portfolio"}:
            continue
        covered = set(exposure(event["category"], event.get("ticker", ""))["watchlist"])
        status = event.get("status", "tentative")
        meeting_start = event.get("meeting_start_date")
        if event.get("feed") in {"Federal Reserve FOMC", "FOMC snapshot"} and meeting_start and status != "cancelled":
            # Display the opening session independently; the decision date and
            # its existing identity/outcome/reaction records stay unchanged.
            opening = "FOMC strategy meeting begins" if event["title"] == "FOMC strategy meeting" else "FOMC meeting begins"
            add(opening, meeting_start, "Macro", event["source"],
                status="tentative" if status == "tentative" else "scheduled",
                verified_at=event.get("verified_at"), feed=event.get("feed"),
                meeting_start_date=meeting_start, meeting_end_date=event["date"],
                event_type="fomc_opening")
        add(event["title"], event["date"], event["category"], event["source"],
            status=status, ticker=event.get("ticker",""),
            verified_at=event.get("verified_at"), feed=event.get("feed"), source_uid=event.get("uid"),
            **({"meeting_start_date": meeting_start, "projections": event.get("projections")}
               if meeting_start else {}),
            **{field: event.get(field) for field in OUTCOME_FIELDS},
            probability=event.get("probability"), reaction_date=event.get("reaction_date"),
            scenarios=event.get("scenarios"), reaction=event.get("reaction"),
            reactions_by_symbol={s: v for s, v in (event.get("reactions_by_symbol") or {}).items() if s in covered}
            if status == "confirmed" else {},
            schedule_history=event.get("schedule_history", []))
    return {"events": sorted(events.values(), key=lambda e:(e["date"],e["title"])),
            "sources": source_coverage(health or {}), "as_of":today.isoformat()}


def source_coverage(health):
    from .strategic_calendar_feeds import FEEDS

    sources = []
    for category, name, url in SOURCES:
        state = health.get(name, {})
        if name not in FEEDS:
            status = "reference only"
        elif name in {"Federal Reserve FOMC", "NYSE"} and not state.get("last_success"):
            status = "snapshot"
        else:
            status = state.get("status", "awaiting first check")
        sources.append({"category": category, "name": name, "url": url, "coverage": status,
                        "last_success": state.get("last_success"), "last_attempt": state.get("last_attempt"),
                        "count": state.get("count"), "reason": state.get("reason"),
                        "retry_at": state.get("retry_at")})
    return sources


class ScheduleFormatError(ValueError):
    """A source parser rejected the response with a fixed diagnostic."""


def feed_failure(error):
    if isinstance(error, httpx.HTTPStatusError):
        return f"Source returned HTTP {error.response.status_code}"
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return "Source request timed out"
    if isinstance(error, httpx.TransportError):
        return "Source connection failed"
    if isinstance(error, ScheduleFormatError):
        return str(error)
    if isinstance(error, json.JSONDecodeError):
        return "Source did not return valid JSON"
    if isinstance(error, ValueError):
        return "Source response could not be read as calendar data"
    return "Calendar check failed"


def retry_after(error, stamp):
    if not isinstance(error, httpx.HTTPStatusError) or error.response.status_code != 429:
        return None
    now = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    raw = error.response.headers.get("retry-after", "")
    retry = now + timedelta(hours=1)
    try:
        if raw.isascii() and raw.isdecimal():
            retry = now + timedelta(seconds=int(raw))
        elif raw:
            retry = parsedate_to_datetime(raw)
            if retry.tzinfo is None:
                retry = retry.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, TypeError):
        pass
    return max(retry, now + timedelta(minutes=5)).astimezone(timezone.utc).isoformat()


def records(state):
    """Return persisted records and labeled published snapshots when needed."""
    from .strategic_calendar_feeds import fed_seed
    from .strategic_calendar_public_feeds import nyse_snapshot
    items = state.get("events", []) if isinstance(state, dict) else state
    snapshots = fed_seed()
    # A cached prior year must not suppress the next year's published schedule.
    # The November 12 revision supersedes any earlier cached 2027 dates.
    items = [e for e in items if not (
        e.get("feed") == "Federal Reserve FOMC" and e.get("date", "").startswith("2027-")
        and (e.get("verified_at") or "")[:10] < "2026-11-12"
    )]
    live_fomc = [e for e in items if e.get("feed") == "Federal Reserve FOMC"]
    snapshot_by_day = {e["date"]: e for e in snapshots}
    # Backfill ranges in persisted records from the matching official snapshot
    # until the live feed next refreshes using the new parser.
    items = [
        {**{k: snapshot_by_day[e["date"]][k] for k in ("meeting_start_date", "projections")}, **e}
        if e.get("feed") == "Federal Reserve FOMC" and e.get("date") in snapshot_by_day
        else e for e in items
    ]
    if live_fomc:
        has_2027 = any(e.get("date", "").startswith("2027-") for e in live_fomc)
        snapshots = [] if has_2027 else [e for e in snapshots if e["date"].startswith("2027-")]
    live_nyse = any(e.get("feed") == "NYSE" for e in items)
    return [*snapshots, *([] if live_nyse else nyse_snapshot()), *items]


@dataclass(frozen=True)
class PartialFeed:
    events: list[dict]
    reason: str


def merge_feeds(state, results, stamp):
    """Preserve last successful records on failures; retain historical events."""
    prior = state if isinstance(state, dict) else {"events": state, "feeds": {}}
    items = list(prior.get("events", []))
    previous_events = {}
    for event in items:
        previous_events.setdefault((event.get("feed"), event.get("uid")), event)
    health = dict(prior.get("feeds", {}))
    today = stamp[:10]
    for name, result in results.items():
        old = health.get(name, {})
        if isinstance(result, Exception):
            health[name] = {**old, "status": "stale" if old.get("last_success") else "unavailable",
                            "last_attempt": stamp, "error": type(result).__name__,
                            "reason": feed_failure(result)}
            if retry := retry_after(result, stamp):
                health[name]["retry_at"] = retry
            else:
                health[name].pop("retry_at", None)
            continue
        partial = result if isinstance(result, PartialFeed) else None
        if partial:
            result = partial.events
        incoming = {e.get("uid"): e for e in result if e.get("uid")}
        incoming_slots = {(e.get("title"), e.get("date")) for e in result} if name == "BLS" else set()
        older_bls_slots = {(e.get("title"), e.get("date")): e for e in items
                           if name == "BLS" and e.get("feed") == "BLS"}
        # A rolling bulletin can drop an old notice before its upcoming deadline.
        # Retain it until a revision arrives under the same stable source identity.
        items = [e for e in items if e.get("feed") != name or
                 (e.get("uid") not in incoming and (e.get("title"), e.get("date")) not in incoming_slots
                  and (partial is not None or e.get("date", "") < today or name in ROLLING_PUBLICATION_FEEDS))]
        for event in result:
            previous = previous_events.get((name, event.get("uid")))
            if not previous and name == "BLS":
                previous = older_bls_slots.get((event.get("title"), event.get("date")))
            if previous:
                event = dict(event)
                if previous.get("date") == event.get("date") and event.get("status") != "cancelled":
                    for field in RESEARCH_FIELDS:
                        if field not in event and field in previous:
                            event[field] = previous[field]
                    # Preserve independently sourced evidence through a schedule-only refresh.
                    if (previous.get("status") == "confirmed" and previous.get("outcome")
                            and previous.get("outcome_source")):
                        event["status"] = "confirmed"
                history = list(previous.get("schedule_history", []))
                if previous.get("date") != event.get("date"):
                    history.append({"previous_date": previous.get("date"),
                                    "new_date": event.get("date"), "observed_at": stamp})
                if history:
                    event["schedule_history"] = history[-30:]
            items.append(event)
        health[name] = (
            {**old, "status": "partial", "last_attempt": stamp, "count": len(result), "reason": partial.reason}
            if partial else {"status": "current", "last_attempt": stamp, "last_success": stamp, "count": len(result)}
        )
    return {**prior, "events": items, "feeds": health}


def market_reaction(event_date, closes, benchmark_closes=None):
    """Calculate close-to-close reactions using observed US equity trading sessions.

    closes is a sequence of (ISO session date, consistently adjusted close) pairs.
    When supplied, benchmark closes define the window and allow market comparison.
    """
    event_day = date.fromisoformat(event_date)
    sessions = historical_closes(closes)
    benchmark = historical_closes(benchmark_closes) if benchmark_closes is not None else None
    calendar_sessions = sessions if benchmark is None else benchmark
    prior = sorted(d for d in calendar_sessions if d < event_day)
    after = sorted(d for d in calendar_sessions if d >= event_day)
    result = {"baseline_date": None, "baseline_close": None, "windows": {}}
    if not prior or prior[-1] not in sessions:
        return result
    base = prior[-1]
    result.update(baseline_date=base.isoformat(), baseline_close=sessions[base])
    for length in REACTION_WINDOWS:
        window = None
        dates = after[:length]
        if len(dates) == length and all(day in sessions for day in dates):
            day = dates[-1]
            pct = 100 * (sessions[day] / sessions[base] - 1)
            window = {"date": day.isoformat(), "close": sessions[day], "return_pct": round(pct, 6)}
            if benchmark is not None:
                benchmark_pct = 100 * (benchmark[day] / benchmark[base] - 1)
                window.update(benchmark_return_pct=round(benchmark_pct, 6),
                              excess_return_pp=round(pct - benchmark_pct, 6))
        result["windows"][str(length)] = window
    return result


def historical_closes(closes):
    sessions = {}
    for day, price in closes:
        day = date.fromisoformat(day)
        if isinstance(price, bool):
            raise ValueError("Invalid closing price")
        price = float(price)
        if not isfinite(price) or price <= 0 or day.weekday() >= 5:
            raise ValueError("Invalid closing price")
        if day in sessions and sessions[day] != price:
            raise ValueError("Conflicting closing prices")
        sessions[day] = price
    return sessions


class YahooAdjustedHistory:
    """Read Yahoo Finance daily closes, with explicit adjusted prices by default."""

    namespace = "yahoo-finance-adjusted-close-v1"
    adjustment_basis = "Yahoo Finance adjusted close"

    def __init__(self, transport=None, *, adjusted=True):
        self.adjusted = adjusted
        self.client = httpx.AsyncClient(
            base_url="https://query2.finance.yahoo.com", timeout=8,
            headers={"User-Agent": "Mozilla/5.0"}, transport=transport,
        )

    async def __aenter__(self):
        await self.client.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self.client.__aexit__(*exc)

    async def daily_history(self, symbol, start, end):
        is_index = not self.adjusted and symbol in REACTION_INDICES
        if (not is_index and not MARKET_SYMBOL.fullmatch(symbol)) or not start <= end <= start + timedelta(days=90):
            raise ValueError("Invalid historical price request")
        period_start = datetime.combine(start, time.min, MARKET_ZONE)
        period_end = datetime.combine(end + timedelta(days=1), time.min, MARKET_ZONE)
        response = await self.client.get(f"/v8/finance/chart/{symbol}", params={
            "period1": int(period_start.timestamp()), "period2": int(period_end.timestamp()),
            "interval": "1d", "includeAdjustedClose": str(self.adjusted).lower(),
        })
        response.raise_for_status()
        chart = response.json()["chart"]
        if chart.get("error") or len(chart.get("result") or []) != 1:
            raise ValueError("Invalid historical price response")
        series = chart["result"][0]
        meta = series["meta"]
        if (meta.get("symbol") != symbol or meta.get("currency") != "USD"
                or meta.get("exchangeTimezoneName") != MARKET_ZONE.key
                or meta.get("instrumentType") not in ({"INDEX"} if is_index else {"EQUITY", "ETF"})):
            raise ValueError("Unexpected historical series identity")
        group, field = ("adjclose", "adjclose") if self.adjusted else ("quote", "close")
        indicators = series["indicators"].get(group) or []
        timestamps = series.get("timestamp") or []
        prices = indicators[0].get(field) if len(indicators) == 1 else None
        if not isinstance(prices, list) or len(timestamps) != len(prices):
            raise ValueError("Requested closes are unavailable")
        closes = []
        for timestamp, price in zip(timestamps, prices):
            session = datetime.fromtimestamp(timestamp, MARKET_ZONE).date()
            if not start <= session <= end:
                raise ValueError("Unexpected historical price session")
            if price is not None:
                closes.append((session.isoformat(), price))
        return [(day.isoformat(), price) for day, price in sorted(historical_closes(closes).items())]


async def historical_reactions(provider, event, symbols, today, max_symbols=5):
    """Calculate per-symbol observations for explicitly verified past events.

    The caller must supply an evidence-backed reaction date. An adjusted
    provider is required unless prior verification explicitly covers the series.
    """
    if event.get("status") != "confirmed" or not event.get("outcome") or not event.get("outcome_source"):
        return {}
    adjustment = getattr(provider, "adjustment_basis", None)
    if not adjustment and event.get("price_adjustment_verified") is not True:
        return {}
    effective = event.get("reaction_date")
    if not effective:
        return {}
    try:
        day = date.fromisoformat(effective)
    except (TypeError, ValueError):
        return {}
    if day >= today:
        return {}
    end = min(today - timedelta(days=1), day + timedelta(days=45))
    start = day - timedelta(days=10)
    results = {}
    try:
        benchmark = await provider.daily_history(REACTION_BENCHMARK, start, end) if adjustment else None
        if adjustment and not benchmark:
            return {}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError, OSError):
        return {}
    for symbol in list(dict.fromkeys(symbols))[:max(0, min(max_symbols, 10))]:
        try:
            closes = (benchmark if benchmark is not None and symbol == REACTION_BENCHMARK
                      else await provider.daily_history(symbol, start, end))
            result = market_reaction(effective, closes, benchmark)
            if result["baseline_date"] and result["windows"].get("1"):
                if adjustment:
                    result.update(adjustment_basis=adjustment, benchmark=REACTION_BENCHMARK)
                results[symbol] = result
        except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError, OSError):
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
        self.adjustment_basis = getattr(provider, "adjustment_basis", None)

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


def reaction_symbols(event, watchlist):
    """Prioritize explicit symbols, then held names, for a bounded relevance search."""
    if event.get("ticker"):
        return [event["ticker"]] if any(row.get("symbol") == event["ticker"] for row in watchlist) else []
    category = event.get("category")
    held = {}
    for row in watchlist:
        symbol = row.get("symbol")
        if symbol and (category == "Macro" or row.get("peak") == category):
            held[symbol] = held.get(symbol, False) or (row.get("quantity") or 0) > 0
    return sorted(held, key=lambda symbol: (not held[symbol], symbol))


async def refresh_verified_reactions(connect, provider, namespace, today, stamp, max_events=3, *, watchlist=()):
    """Persist market observations only for verified events and relevant securities.

    The provider and verification evidence are supplied by the caller. Scheduled
    events alone never qualify. Avoid holding a database lock during network I/O.
    """
    from contextlib import closing
    from .dashboard_review import load, save
    with closing(connect()) as db:
        state = load(db, KEY, {})
    if not isinstance(state, dict):
        return 0
    cached = CachedHistory(provider, connect, namespace, today)
    watchlist = tuple(watchlist)
    candidates = []
    for event in state.get("events", []):
        if not (event.get("feed") and event.get("uid") and event.get("status") == "confirmed"
                and event.get("outcome") and event.get("outcome_source")
                and (cached.adjustment_basis or event.get("price_adjustment_verified") is True)
                and event.get("reaction_date")):
            continue
        try:
            effective = date.fromisoformat(event["reaction_date"])
        except (ValueError, TypeError):
            continue
        if not today - timedelta(days=365) <= effective < today:
            continue
        if str(event.get("reaction_checked_at", ""))[:10] == today.isoformat():
            continue
        prior = event.get("reactions_by_symbol") or {}
        attempts = event.get("reaction_attempts") or {}
        relevant = event.get("reaction_symbols") or reaction_symbols(event, watchlist)
        missing = [symbol for symbol in relevant if MARKET_SYMBOL.fullmatch(symbol)
                   and not (prior.get(symbol, {}).get("windows", {}).get("20")
                            and prior[symbol].get("adjustment_basis") == cached.adjustment_basis)]
        missing.sort(key=lambda symbol: attempts.get(symbol, ""))
        if missing:
            candidates.append((event, missing[:5]))
    candidates.sort(key=lambda item: (item[0].get("reaction_checked_at") or "",
                                      -date.fromisoformat(item[0]["reaction_date"]).toordinal()))
    updated = 0
    for event, symbols in candidates[:max(0, min(max_events, 3))]:
        results = await historical_reactions(cached, event, symbols, today)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = load(db, KEY, {})
            if not isinstance(current, dict):
                continue
            for row in current.get("events", []):
                if (row.get("feed"), row.get("uid")) != (event["feed"], event["uid"]):
                    continue
                guards = ("date", "status", "outcome", "outcome_source", "reaction_date",
                          "price_adjustment_verified", "reaction_symbols", "ticker", "category")
                if any(row.get(k) != event.get(k) for k in guards):
                    break
                old = row.setdefault("reactions_by_symbol", {})
                for symbol, result in results.items():
                    if (symbol not in old or old[symbol].get("adjustment_basis") != cached.adjustment_basis
                        or sum(bool(v) for v in result["windows"].values()) >= sum(
                            bool(v) for v in old[symbol].get("windows", {}).values())):
                        old[symbol] = result
                row.setdefault("reaction_attempts", {}).update(dict.fromkeys(symbols, stamp))
                row["reaction_checked_at"] = stamp
                save(db, KEY, current)
                updated += 1
                break
    return updated

