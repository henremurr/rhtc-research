"""Account-scoped review of saved Three Peaks research and decision triggers."""

import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math
import os
import re
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from .account_policy import ACCOUNT_TYPES, account_name
from .ask_three_peaks import DashboardContext, PEAKS, safe_url
from .ask_transactions import decimal_amount
from .long_game import portfolio_facts
from .trading_import import cash_activity_type, tax_lot_rows

router = APIRouter(prefix="/api/dashboard-review")
PACIFIC = ZoneInfo("America/Los_Angeles")
UNASSIGNED = "No account"
ALL = "All Accounts"
ACCOUNTS = (ALL, *ACCOUNT_TYPES, UNASSIGNED)
SCORE_FIELDS = ("stock_score", "call_score", "forward_adjustment", "rhtc_composite_score")


class Rule(BaseModel):
    account: Literal["All Accounts", "Fidelity Brokerage", "Fidelity IRA", "Schwab PRCA",
                     "Vanguard 401k", "Vanguard IRA-M", "No account"]
    ticker: str = Field(pattern=r"^(?:[A-Z][A-Z0-9.\-]{0,9})?$")
    peak: Literal["AI/I", "EFM/I", "DS/I", "Cross-Peak"]
    title: str = Field(min_length=1, max_length=160)
    window: str = Field(default="", max_length=80)
    due: date | None = None
    confirms: str = Field(default="", max_length=400)
    weakens: str = Field(default="", max_length=400)
    source: str = Field(default="", max_length=2048)
    shares: int | None = Field(default=None, gt=0, le=1_000_000)
    capture: float | None = Field(default=None, gt=0, le=100)
    status: Literal["Watching", "Confirmed", "Weakened", "Complete"] = "Watching"


def load(db, key, default):
    row = db.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def save(db, key, value):
    db.execute("INSERT INTO app_state(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value, allow_nan=False)))


def strike_price(value):
    try:
        strike = float(str(value).strip().removeprefix("$").replace(",", ""))
    except ValueError:
        return None
    return strike if math.isfinite(strike) and 0 < strike < 1_000_000 else None


def label(account):
    name = account_name(account)
    return name if name in ACCOUNT_TYPES else UNASSIGNED


def check_account(account):
    if account not in ACCOUNTS:
        raise HTTPException(422, "Choose an account.")


def parse_stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def tracked_rows(rows, account):
    return [row for row in rows if account == ALL or label(row.get("account")) == account]


def snapshot(rows, earnings, rules):
    return {
        "scores": {row["symbol"]: {key: row.get(key) for key in SCORE_FIELDS} for row in rows},
        "earnings": {symbol: event["date"] for symbol, event in earnings.items()},
        "rules": {rule["id"]: [rule["window"], rule["due"], rule["status"]] for rule in rules},
    }


def fingerprint(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def read_review(account):
    from . import api

    rows = api.read_watchlist()
    scope = tracked_rows(rows, account)
    symbols = {row["symbol"] for row in scope}
    key = "dashboard_review_v1:" + account
    with closing(api.connect_watchlist_db()) as db:
        previous = load(db, key, {})
        rules = [rule for rule in load(db, "dashboard_rules_v1", {}).values()
                 if account == ALL or rule["account"] == account
                 or (rule["account"] == ALL and rule["ticker"] in symbols)]
        earnings = {}
        for row in db.execute("SELECT symbol,next_json,updated_at FROM ticker_earnings WHERE next_json IS NOT NULL"):
            if row["symbol"] not in symbols:
                continue
            try:
                event = json.loads(row["next_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(event, dict) and parse_stamp(event.get("date")):
                earnings[row["symbol"]] = {"date": event["date"][:10], "as_of": row["updated_at"]}
    return rows, scope, previous, rules, earnings


def change_list(rows, scope, previous, current, earnings, rules, account, now):
    from . import news, prediction_markets

    cutoff = parse_stamp(previous.get("at")) or now - timedelta(days=7)
    by_symbol = {row["symbol"]: row for row in scope}
    holdings = {}
    for row in rows:
        if (row.get("quantity") or 0) > 0:
            holdings.setdefault(row["symbol"], set()).add(label(row.get("account")))
    items = []

    def add(title, why, tickers, peak, source, url, stamp, rank=0, kind=""):
        exposure = sorted({name for ticker in tickers for name in holdings.get(ticker, ())
                           if account == ALL or account == name})
        items.append({"title": title, "why": why, "tickers": sorted(tickers), "peak": peak,
                      "accounts": exposure, "kind": kind, "source": source, "url": safe_url(url), "at": stamp,
                      "rank": rank + (5 if exposure else 2 if tickers else 0)})

    for symbol, score in current["scores"].items():
        old = previous.get("scores", {}).get(symbol) or {}
        peak = by_symbol[symbol]["peak"]
        before, after = old.get("rhtc_composite_score"), score["rhtc_composite_score"]
        if before is not None and after is not None and abs(round(after - before, 2)) >= 0.5:
            component_names = ("Stock score", "Call score", "Forward adjustment")
            changes = [f"{name} {old.get(key)} → {score[key]}" for key, name in zip(SCORE_FIELDS, component_names)
                       if old.get(key) != score[key]]
            add(f"{symbol} composite score {before} → {after}", " · ".join(changes), {symbol}, peak,
                "Saved watchlist scores", "/options/", now.isoformat(), 6)
        old_date, new_date = previous.get("earnings", {}).get(symbol), earnings.get(symbol)
        if old_date and new_date and old_date != new_date["date"]:
            add(f"{symbol} earnings date moved", f"{old_date} → {new_date['date']}", {symbol}, peak,
                "Saved earnings calendar", "/options/", new_date["as_of"], 6)
    for rule in rules:
        old = previous.get("rules", {}).get(rule["id"])
        new = current["rules"][rule["id"]]
        if previous and old is None:
            add(rule["title"], "Added to the thesis tracker. " + rule["confirms"], {rule["ticker"]},
                rule["peak"], "Thesis tracker", rule["source"], now.isoformat(), 7)
        elif old is not None and old != new:
            prior = old[1] or old[0] or "Undated"
            revised = new[1] or new[0] or "Undated"
            add(rule["title"], f"{prior} → {revised} · {old[2]} → {new[2]}. {rule['confirms']}",
                {rule["ticker"]} - {""}, rule["peak"], "Thesis tracker", rule["source"], now.isoformat(), 8)

    with closing(news.connect_db()) as db:
        stories = db.execute("""
            SELECT title, snippet, peak, source, url, published_at, first_seen_at, relevance_score
            FROM news_items
            WHERE julianday(COALESCE(NULLIF(published_at,''),first_seen_at))
                  > julianday(?)
              AND julianday(COALESCE(NULLIF(published_at,''),first_seen_at)) <= julianday(?)
              AND relevance_score >= 4
            ORDER BY relevance_score DESC, COALESCE(NULLIF(published_at,''),first_seen_at) DESC
            LIMIT 600
        """, (cutoff.isoformat(), now.isoformat())).fetchall()
        rooms = db.execute("SELECT symbol,company,domain FROM watchlist_newsrooms").fetchall()
    aliases = [(row["symbol"], row["company"], row["domain"]) for row in rooms if row["symbol"] in by_symbol]
    seen = set()
    for story in stories:
        headline = " ".join(re.findall(r"\w+", story["title"].casefold()))
        if headline in seen:
            continue
        raw = f"{story['title']} {story['snippet'] or ''}"
        tickers = set(re.findall(r"(?<![\w.])[A-Z][A-Z0-9.\-]{2,9}\b", raw)) & by_symbol.keys()
        tickers.update(set(re.findall(r"(?:\$|[:(])([A-Z][A-Z0-9])\b", raw)) & by_symbol.keys())
        tickers.update(symbol for symbol, company, domain in aliases if
                       (domain and story["source"] == domain)
                       or (company and re.search(r"\b" + re.escape(company) + r"\b", raw, re.I)))
        if not tickers and (account != ALL or story["peak"] not in (*PEAKS, "Cross-Peak")):
            continue
        seen.add(headline)
        source = story["source"] if story["published_at"] else f"{story['source']} · first seen"
        add(story["title"], story["snippet"], tickers, story["peak"], source, story["url"],
            story["published_at"] or story["first_seen_at"], min(5, story["relevance_score"]), kind="news")

    predictions = prediction_markets.research_context()
    for market in predictions.get("selected", []):
        stamp = parse_stamp(market.get("snapshot_as_of"))
        if not stamp or not cutoff < stamp <= now:
            continue
        matches = set(market.get("watchlist_matches") or []) & by_symbol.keys()
        peak = next((peak for peak in PEAKS if peak in (market.get("topics") or [])), "")
        if not matches and (account != ALL or not peak):
            continue
        windows = market.get("changes_pp") or {}
        window = next((key for key in ("1", "7", "30") if windows.get(key)), None)
        changes = windows.get(window, {})
        movement = [(side, delta) for side, delta in changes.items()
                    if isinstance(delta, (float, int)) and abs(delta) >= 5]
        if not movement:
            continue
        side, delta = max(movement, key=lambda entry: abs(entry[1]))
        add(market["title"], f"{side.capitalize()} {delta:+.1f} percentage points over {window} day(s) in saved observations.",
            matches, peak, f"{market['provider'].capitalize()} · market expectations",
            "/options/prediction-markets", stamp.isoformat(), 4)
    milestone_sources = {item["url"]: item for item in items if item["source"] == "Thesis tracker" and item["url"]}
    grouped_items = []
    for item in items:
        milestone = milestone_sources.get(item["url"])
        if milestone and item["source"] != "Thesis tracker" and set(item["tickers"]) & set(milestone["tickers"]):
            milestone.setdefault("related", []).append(item)
        else:
            grouped_items.append(item)
    items = grouped_items
    items.sort(key=lambda item: (item["rank"], parse_stamp(item["at"]) or cutoff), reverse=True)
    return items[:30], predictions.get("as_of")


def decision_queue(positions, rules, earnings, today):
    queue = []
    for rule in rules:
        if rule["status"] != "Watching":
            continue
        ticker = rule["ticker"]
        matching = [row for row in positions if row["ticker"] == ticker
                    and (rule["account"] == ALL or label(row["account"]) == rule["account"])]
        if rule["shares"]:
            shares = sum(row["shares"] or 0 for row in matching)
            queue.append({"id": fingerprint(["shares", rule["id"], rule["shares"], rule["due"], shares >= rule["shares"]]),
                          "ticker": ticker, "title": "Share target reached" if shares >= rule["shares"] else "Share target",
                          "detail": f"{shares:g} / {rule['shares']} recorded shares · {rule['account']}",
                          "due": rule["due"], "priority": 4 if shares >= rule["shares"] else 1})
        if rule["due"]:
            due = date.fromisoformat(rule["due"])
            if due <= today + timedelta(days=30):
                queue.append({"id": fingerprint(["rule", rule["id"], rule["due"]]),
                              "ticker": ticker, "title": rule["title"], "detail": rule["confirms"], "due": rule["due"],
                              "priority": 4 if due <= today else 2})
    for row in positions:
        ticker, account = row["ticker"], label(row["account"])
        for call in row["saved_calls"]:
            expiry = parse_stamp(call["expiry"])
            strike = strike_price(call["strike"])
            if not expiry or expiry.date() < today or not call["contracts"] or not strike:
                continue
            earning = earnings.get(ticker)
            overlap = earning and today.isoformat() <= earning["date"] <= call["expiry"]
            matching_rules = [rule for rule in rules if rule["ticker"] == ticker and rule["status"] == "Watching"
                              and rule["capture"] and rule["account"] in {account, ALL}]
            matching_rules.sort(key=lambda rule: rule["account"] != account)
            target = matching_rules[0]["capture"] if matching_rules else None
            queue.append({"id": fingerprint(["call", row["account"], ticker, call["expiry"], strike, call["contracts"]]),
                          "ticker": ticker, "title": "Earnings before expiry" if overlap else "Covered call",
                          "detail": f"{account} · {call['contracts']} contract(s) at {call['strike']} · "
                                    f"{(earning or {}).get('date', 'date unavailable')} earnings",
                          "due": call["expiry"], "priority": 5 if overlap else 3 if target else 1,
                          "call": {**call, "strike": strike, "target": target, "account": account,
                                   "cost_per_share": row["cost_per_share"], "shares": row["shares"],
                                   "committed_shares": row["saved_unexpired_call_share_equivalent"]}})
    return sorted(queue, key=lambda item: (-item["priority"], item["due"] or "9999", item["ticker"]))


def cash_buying_power(rows):
    totals = {}
    for row in rows:
        name = label(row.get("account"))
        if row["symbol"] != "CASH" or name not in ACCOUNT_TYPES:
            continue
        quantity, amount = row.get("quantity"), row.get("share_price")
        if quantity is not None and amount is not None:
            totals[name] = totals.get(name, Decimal(0)) + Decimal(str(quantity)) * Decimal(str(amount))
    return {name: float(total) for name, total in totals.items()}


def financing(account, today, positions, buying_power):
    from . import api

    since = today.replace(month=1, day=1).isoformat()
    through = today.isoformat()
    result = {"since": since, "through": through, "accounts": [],
              "brokerage_cost_basis": sum(
                  row["shares"] * row["cost_per_share"] for row in positions
                  if row["ticker"] != "CASH" and label(row["account"]) == "Fidelity Brokerage"
                  and row["shares"] and row["cost_per_share"] is not None
              ) or None}
    with closing(api.connect_watchlist_db()) as db:
        has_transactions = db.execute("SELECT 1 FROM sqlite_master WHERE name='trading_transactions'").fetchone()
        imported = db.execute(
            "SELECT DISTINCT account FROM trading_transactions WHERE trade_date <= ?", (through,)
        ).fetchall() if has_transactions else []
        grouped = {name: [] for name in ACCOUNT_TYPES if account in (ALL, name)}
        for record in imported:
            name = label(record["account"])
            if account not in (ALL, name):
                continue
            grouped.setdefault(name, []).append(record)
        for name, records in grouped.items():
            gains, charges, balances = [], [], []
            coverage = None
            for record in records:
                key = record["account"]
                cash_date, cash_value = "", None
                gains.extend(lot["gain"] for lot in tax_lot_rows(db, key, today.year)
                             if lot["is_option"] and since <= lot["sold"] <= through)
                for txn in db.execute("""
                    SELECT trade_date,action,symbol,description,amount,cash_balance
                    FROM trading_transactions WHERE account=? AND trade_date <= ?
                    ORDER BY trade_date DESC,rowid DESC
                """, (key, through)):
                    coverage = max(coverage or "", txn["trade_date"])
                    if cash_value is None and txn["cash_balance"] not in (None, ""):
                        cash_value = decimal_amount(str(txn["cash_balance"]).replace(",", "").replace("$", "").replace("(", "-").replace(")", ""))
                        cash_date = txn["trade_date"]
                    if txn["trade_date"] >= since and cash_activity_type(
                            txn["action"], txn["symbol"], txn["description"], txn["amount"]) == "Margin interest":
                        charges.append(decimal_amount(txn["amount"]))
                if cash_value is not None:
                    balances.append((cash_date, cash_value))
            income = float(sum(Decimal(gain) for gain in gains)) if gains and None not in gains else None
            cost = float(-sum(charges)) if charges and None not in charges else None
            cash = max(balances, default=("", None)) if len(balances) <= 1 else ("", None)
            result["accounts"].append({"account": name, "through": coverage, "option_income": income,
                                       "margin_cost": cost, "cash": float(cash[1]) if cash[1] is not None else None,
                                       "cash_date": cash[0], "buying_power": buying_power.get(name),
                                       "net": None if income is None or (name == "Fidelity Brokerage" and cost is None)
                                       else round(income - (cost or 0), 2)})
    return result


MANUAL_PREFIX = "manual-calendar:"
DISMISSED_EVENT_PREFIX = "dismissed-calendar:"


@router.post("/catalysts/{event_id}/dismiss")
def dismiss_calendar_event(event_id: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]):
    from . import api

    # Generated IDs include the date, so future occurrences are unaffected.
    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("INSERT OR IGNORE INTO app_state(key,value) VALUES (?,?)",
                   (DISMISSED_EVENT_PREFIX + event_id, "true"))
    return {"dismissed": event_id}


class ManualEvent(BaseModel):
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    text: str = Field(min_length=1, max_length=2000)


def _manual_event(entry: ManualEvent, event_id: str):
    try:
        day = date.fromisoformat(entry.day)
    except ValueError:
        raise HTTPException(422, "Choose a valid calendar date.")
    title = entry.text.strip()
    if day.year < 1900 or not title:
        raise HTTPException(422, "Enter event text and choose a date from 1900 onward.")
    return {"id": event_id, "date": day.isoformat(), "title": title,
             "category": "Manual", "status": "User entered"}


@router.put("/catalysts/manual/{event_id}")
def edit_manual_event(event_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")], entry: ManualEvent):
    from . import api

    event = _manual_event(entry, event_id)
    with closing(api.connect_watchlist_db()) as db, db:
        updated = db.execute("UPDATE app_state SET value=? WHERE key=?",
                             (json.dumps(event), MANUAL_PREFIX + event_id))
        if not updated.rowcount:
            raise HTTPException(404, "This calendar event no longer exists.")
    return event


@router.post("/catalysts/manual")
def create_manual_event(entry: ManualEvent):
    from . import api

    event = _manual_event(entry, uuid4().hex)
    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("INSERT INTO app_state(key,value) VALUES (?,?)",
                   (MANUAL_PREFIX + event["id"], json.dumps(event)))
    return event


@router.delete("/catalysts/manual/{event_id}")
def delete_manual_event(event_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]):
    from . import api

    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("DELETE FROM app_state WHERE key=?", (MANUAL_PREFIX + event_id,))
    return {"deleted": event_id}


def review_calendar(db, today, scope, earnings, positions, rules):
    from . import calendar_reaction_marks, strategic_calendar, govinfo, edgar

    state = load(db, strategic_calendar.KEY, {})
    result = strategic_calendar.calendar(today, scope, earnings, positions, rules,
        [*strategic_calendar.records(state), *govinfo.calendar_records(today, db), *edgar.calendar_records(today, db)], state.get("feeds", {}) if isinstance(state, dict) else {})
    dismissed = {row[0].removeprefix(DISMISSED_EVENT_PREFIX) for row in db.execute(
        "SELECT key FROM app_state WHERE key LIKE ?", (DISMISSED_EVENT_PREFIX + "%",))}
    result["events"] = [event for event in result["events"] if event["id"] not in dismissed]
    # Keep personal notes out of automated research and tracking proposals.
    result["manual_events"] = [json.loads(row[0]) for row in db.execute(
        "SELECT value FROM app_state WHERE key LIKE ? ORDER BY key", (MANUAL_PREFIX + "%",))]
    result["sources"].append(govinfo.calendar_health(db))
    result["sources"].append(edgar.calendar_health(db))
    calendar_reaction_marks.enrich(result, load(db, calendar_reaction_marks.KEY, {}), today)
    reported = {(event["ticker"], event["date"]): event for event in result["events"]
                if event["date"] <= today.isoformat() and event["ticker"]
                and event["category"] == "Portfolio" and event["title"] == f"{event['ticker']} earnings"}
    if reported:
        for row in db.execute("SELECT symbol, prior_json FROM ticker_earnings WHERE prior_json IS NOT NULL"):
            try:
                release = json.loads(row["prior_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(release, dict) and (event := reported.get((row["symbol"], str(release.get("date"))))):
                event["earnings_context"] = release
    return result


DECISION_DISMISSAL_PREFIX = "review-decision-dismissed:"


def visible_decisions(db, positions, rules, earnings, today):
    dismissed = {row["key"].removeprefix(DECISION_DISMISSAL_PREFIX) for row in db.execute(
        "SELECT key FROM app_state WHERE key LIKE ?", (DECISION_DISMISSAL_PREFIX + "%",)
    )}
    from . import govinfo, edgar
    queue = decision_queue(positions, rules, earnings, today) + govinfo.holding_reviews(positions,today,db) + edgar.holding_reviews(positions,today,db)
    return sorted([item for item in queue if item["id"] not in dismissed],key=lambda item:(-item["priority"],item["due"] or "9999",item["ticker"]))


@router.post("/decisions/{decision_id}/dismiss")
def dismiss_decision(decision_id: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]):
    from . import api

    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("INSERT OR IGNORE INTO app_state(key,value) VALUES (?,?)",
                   (DECISION_DISMISSAL_PREFIX + decision_id, "true"))
    return {"dismissed": decision_id}


@router.get("")
def dashboard_review(response: Response, account: str = ALL, calendar_only: bool = False,
                     positions_only: bool = False):
    from . import api, strategic_calendar_prediction, tracker_suggestions

    check_account(account)
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(timezone.utc)
    today = now.astimezone(PACIFIC).date()
    rows, scope, previous, rules, earnings = read_review(account)
    positions = portfolio_facts(scope, {}, today.isoformat())["positions"]
    if calendar_only or positions_only:
        with closing(api.connect_watchlist_db()) as db:
            catalysts = review_calendar(db, today, scope, earnings, positions, rules)
            strategic_calendar_prediction.enrich(db, catalysts["events"], now)
            result = {"catalysts": catalysts}
            if positions_only:
                result["decisions"] = visible_decisions(db, positions, rules, earnings, today)
        if positions_only:
            result["as_of"] = now.isoformat()
            result["buying_power"] = cash_buying_power(scope)
        return result
    state = snapshot(scope, earnings, rules)
    changes, prediction_as_of = change_list(rows, scope, previous, state, earnings, rules, account, now)
    evidence = [source for change in changes for source in (change, *change.get("related", []))]
    generated = tracker_suggestions.proposals(positions, rules, evidence, today)
    from . import govinfo
    generated.update(govinfo.tracker_proposals(positions,today,account,rules))
    with closing(api.connect_watchlist_db()) as db, db:
        catalysts = review_calendar(db, today, scope, earnings, positions, rules)
        strategic_calendar_prediction.enrich(db, catalysts["events"], now)
        generated.update(tracker_suggestions.calendar_proposals(catalysts["events"], today, account, rules=rules))
        suggestions = tracker_suggestions.inbox(db, generated, account, {row["symbol"] for row in scope}, rules, today)
        decisions = visible_decisions(db, positions, rules, earnings, today)
    reviewed = parse_stamp(previous.get("at"))
    return {"accounts": ACCOUNTS, "reviewed_at": previous.get("at"), "as_of": now.isoformat(),
            "reviewed_date": reviewed.astimezone(PACIFIC).date().isoformat() if reviewed else None,
            "initial_from": (today - timedelta(days=7)).isoformat(),
            "revision": fingerprint(state), "changes": changes, "suggestions": suggestions, "rules": rules, "decisions": decisions,
            "earnings_as_of": max((event["as_of"] for event in earnings.values()), default=None),
            "prediction_as_of": prediction_as_of, "catalysts": catalysts,
            "financing": financing(account, today, positions, cash_buying_power(scope))}


def historical_catalyst(account, event_id, today):
    from . import api

    _, scope, _, rules, earnings = read_review(account)
    positions = portfolio_facts(scope, {}, today.isoformat())["positions"]
    with closing(api.connect_watchlist_db()) as db:
        calendar = review_calendar(db, today, scope, earnings, positions, rules)
    return next((event for event in calendar["events"]
                 if event["id"] == event_id and event["date"] < today.isoformat()
                 and event.get("reaction_mark")), None)


@router.get("/catalysts/market-days")
async def calendar_market_days(day: date):
    from . import api
    from .calendar_reaction_marks import MARKET_BLOCK, MARKET_START, daily_market_moves
    from .strategic_calendar import MARKET_ZONE, YahooAdjustedHistory

    now = datetime.now(MARKET_ZONE)
    last = now.date() - timedelta(days=int((now.hour, now.minute) < (16, 15)))
    if day < MARKET_START or day > last or os.getenv("RHTC_CALENDAR_REACTIONS", "1") != "1":
        return {}
    start = day - timedelta(days=(day - MARKET_START).days % MARKET_BLOCK)
    end = min(last, start + timedelta(days=MARKET_BLOCK - 1))
    async with YahooAdjustedHistory(adjusted=False) as provider:
        return await daily_market_moves(api.connect_watchlist_db, start, end, provider.daily_history)


@router.post("/catalysts/reaction-explanation")
async def reaction_explanation(response: Response, event_id: str = Query(pattern=r"^[0-9a-f]{64}$"),
                               account: str = ALL):
    from openai import OpenAIError

    from .calendar_reaction_explanation import explain
    from .security_state import charge_limit

    check_account(account)
    response.headers["Cache-Control"] = "private, no-store"
    today = datetime.now(PACIFIC).date()
    event = await asyncio.to_thread(historical_catalyst, account, event_id, today)
    if event is None:
        raise HTTPException(404, "No saved historical reaction for this event.")
    search_key = os.getenv("PERPLEXITY_API_KEY", "").strip()
    analysis_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not search_key or not analysis_key:
        raise HTTPException(503, "Reaction news search is unavailable.")
    if not await asyncio.to_thread(charge_limit, "calendar-reaction-explanation", 1, 15, 600):
        raise HTTPException(429, "Reaction news search limit reached. Try again in a few minutes.")
    try:
        return await explain(event, today, search_key, analysis_key)
    except (httpx.HTTPError, OpenAIError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Reaction news search could not finish. Try again shortly.") from None


@router.post("/catalysts/refresh")
async def refresh_catalysts():
    from .strategic_calendar_feeds import synchronize
    return await synchronize(force=True)


@router.post("/checkpoint")
def checkpoint(account: str = ALL, through: datetime = Query(),
               revision: str = Query(pattern=r"^[0-9a-f]{64}$")):
    from . import api

    check_account(account)
    if through.tzinfo is None or through > datetime.now(timezone.utc):
        raise HTTPException(422, "Choose a valid review time.")
    _, scope, _, rules, earnings = read_review(account)
    state = snapshot(scope, earnings, rules)
    if fingerprint(state) != revision:
        raise HTTPException(409, "Saved research changed. Refresh before marking this review.")
    key = "dashboard_review_v1:" + account
    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = parse_stamp(load(db, key, {}).get("at"))
        if not current or current < through:
            save(db, key, {"at": through.isoformat(), **state})
    return {"saved": True}


class WatchSource(BaseModel):
    title: str = Field(default="", max_length=300)
    url: str = Field(default="", max_length=2048)


class WatchSuggestion(BaseModel):
    text: str = Field(min_length=1, max_length=12000)
    context: DashboardContext | None = None
    sources: list[WatchSource] = Field(default_factory=list, max_length=32)
    catalyst_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("/suggestions")
def add_watch_suggestion(data: WatchSuggestion):
    from . import api, tracker_suggestions

    today = datetime.now(PACIFIC).date()
    if data.catalyst_id:
        account = data.context.account if data.context else ALL
        _, scope, _, rules, earnings = read_review(account)
        positions = portfolio_facts(scope, {}, today.isoformat())["positions"]
        with closing(api.connect_watchlist_db()) as db, db:
            events = review_calendar(db, today, scope, earnings, positions, rules)["events"]
            event = next((event for event in events if event["id"] == data.catalyst_id), None)
            if not event:
                raise HTTPException(404, "This catalyst is unavailable for this account.")
            return tracker_suggestions.add_calendar_suggestion(db, event, account)

    with closing(api.connect_watchlist_db()) as db, db:
        return tracker_suggestions.add_from_research(db, data, api.read_watchlist(), today)


class SuggestionDecision(BaseModel):
    decision: Literal["confirm", "deny", "defer"]


@router.post("/suggestions/{item_id}")
def decide_suggestion(item_id: str, data: SuggestionDecision):
    from . import api, tracker_suggestions

    with closing(api.connect_watchlist_db()) as db, db:
        return tracker_suggestions.resolve(db, item_id, data.decision, datetime.now(PACIFIC).date())


@router.put("/rules/{rule_id}")
def store_rule(rule_id: str, rule: Rule):
    from . import api

    if not rule.title.strip() or (rule.source and not safe_url(rule.source)):
        raise HTTPException(422, "Enter a title and, optionally, a valid source URL.")
    if not rule.ticker and (rule.shares or rule.capture):
        raise HTTPException(422, "Enter a ticker for a share or premium capture target.")
    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rules = load(db, "dashboard_rules_v1", {})
        if rule_id == "new":
            if len(rules) >= 100:
                raise HTTPException(409, "The thesis tracker allows up to 100 entries.")
            rule_id = uuid4().hex
        elif rule_id not in rules:
            raise HTTPException(404, "Tracker entry is unavailable.")
        rules[rule_id] = {**rules.get(rule_id, {}), "id": rule_id, **rule.model_dump(mode="json")}
        save(db, "dashboard_rules_v1", rules)
    return rules[rule_id]


class RuleRemoval(BaseModel):
    ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(min_length=1, max_length=100)


def remove_rules(rule_ids: list[str]) -> int:
    from . import api

    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rules = load(db, "dashboard_rules_v1", {})
        removed = [rule_id for rule_id in dict.fromkeys(rule_ids) if rules.pop(rule_id, None) is not None]
        if not removed:
            return 0
        save(db, "dashboard_rules_v1", rules)
        suggestions = load(db, "dashboard_suggestions_v1", {})
        for rule_id in removed:
            if (item := suggestions.get(rule_id)) and item["decision"] == "confirm":
                item.update(decision="removed", until=None)
        save(db, "dashboard_suggestions_v1", suggestions)
        return len(removed)


@router.post("/rules/remove")
def remove_selected_rules(data: RuleRemoval):
    return {"removed": remove_rules(data.ids)}


@router.delete("/rules/{rule_id}")
def remove_rule(rule_id: str):
    if not remove_rules([rule_id]):
        raise HTTPException(404, "Tracker entry is unavailable.")
    return {"removed": True}


@router.get("/brokerage-exposure")
async def brokerage_exposure(response: Response):
    from starlette.concurrency import run_in_threadpool
    from . import api

    response.headers["Cache-Control"] = "private, no-store"
    rows = await run_in_threadpool(api.read_watchlist)
    holdings = [row for row in tracked_rows(rows, "Fidelity Brokerage")
                if row["symbol"] != "CASH" and (row.get("quantity") or 0) > 0]
    prices = await api.long_game_quotes(holdings)
    value = sum(row["quantity"] * prices[row["symbol"]]["last"] for row in holdings if row["symbol"] in prices)
    timestamps = [quote["trade_timestamp_ms"] for quote in prices.values()
                  if isinstance(quote["trade_timestamp_ms"], (int, float)) and quote["trade_timestamp_ms"] > 0]
    return {"quoted_value": round(value, 2) if prices else None, "priced": len(prices),
            "positions": len(holdings), "oldest_quote_ms": min(timestamps, default=None),
            "source": api.data_source()}


class TradePrintSection(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    items: list[Annotated[str, Field(min_length=1, max_length=1200)]] = Field(max_length=10)


class TradePrintSnapshot(BaseModel):
    subtitle: str = Field(max_length=400)
    sections: list[TradePrintSection] = Field(min_length=1, max_length=6)


@router.post("/recommended-trade/pdf")
def recommended_trade_pdf(snapshot: TradePrintSnapshot):
    from .trade_pdf import build_section_report

    pdf = build_section_report("Recommended Covered Call Trade", snapshot.subtitle,
                               [section.model_dump() for section in snapshot.sections])
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": 'inline; filename="RHTC_Recommended_Trade.pdf"',
        "Cache-Control": "no-store",
    })


@router.get("/call/{ticker}")
async def call_quote(ticker: str, expiry: date, strike: float = Query(gt=0, lt=1_000_000),
                     roll_expiry: date | None = None, roll_strike: float | None = Query(None, gt=0, lt=1_000_000),
                     alternatives: bool = False):
    from . import api

    today = datetime.now(PACIFIC).date()
    if (not api.SYMBOL_PATTERN.fullmatch(ticker) or expiry < today
            or (roll_expiry is None) != (roll_strike is None)
            or (roll_expiry is not None and roll_expiry <= expiry)):
        raise HTTPException(422, "Choose a valid call and a later expiration for a replacement.")
    token = os.getenv("TRADIER_API_TOKEN", "").strip()
    if not token:
        raise HTTPException(503, "Tradier quotes are unavailable.")
    provider = api.Tradier(token)
    def valid_price(value):
        return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else None

    async def chain(day):
        data = await provider.get("/markets/options/chains", {"symbol": ticker, "expiration": day.isoformat()})
        options = (data.get("options") or {}).get("option") or []
        if isinstance(options, dict):
            options = [options]
        return [item for item in options if item.get("option_type") == "call" and item.get("contract_size") == 100]

    def parsed_expiry(value):
        try:
            return date.fromisoformat(value)
        except (ValueError, TypeError):
            return expiry

    async def find_replacements(close_ask):
        data = await provider.get("/markets/options/expirations", {"symbol": ticker, "includeAllRoots": "false"})
        dates = (data.get("expirations") or {}).get("date") or []
        if isinstance(dates, str):
            dates = [dates]
        dates = sorted({parsed_expiry(day) for day in dates})
        near = [day for day in dates if today + timedelta(days=5) <= day <= today + timedelta(days=35) and day != expiry][:3]
        later = [day for day in dates if expiry < day <= expiry + timedelta(days=90) and day not in near][:2]
        dates = sorted(near + later)
        chains = await asyncio.gather(*(chain(day) for day in dates), return_exceptions=True)
        replacements = []
        for day, options in zip(dates, chains):
            if isinstance(options, Exception):
                continue
            for option in options:
                candidate_strike = valid_price(option.get("strike"))
                bid = valid_price(option.get("bid"))
                ask = valid_price(option.get("ask"))
                if candidate_strike is None or candidate_strike < strike or bid is None or ask is None or bid > ask:
                    continue
                replacements.append({"expiry": day.isoformat(), "strike": candidate_strike, "bid": bid,
                                     "bid_date": option.get("bid_date"), "net_per_share": round(bid - close_ask, 4)})
        replacements.sort(key=lambda row: (
            -row["net_per_share"] / (date.fromisoformat(row["expiry"]) - today).days,
            row["expiry"], -row["strike"]))
        return replacements[:5], any(isinstance(options, Exception) for options in chains)

    replacements = []
    replacement_search_failed = False
    try:
        contracts = [(expiry, strike)]
        if roll_expiry is not None:
            contracts.append((roll_expiry, roll_strike))
        quotes = []
        for day, price in contracts:
            quotes.append(next((item for item in await chain(day) if item.get("strike") == price), {}))
        stock = await provider.get("/markets/quotes", {"symbols": ticker})
        underlying = (stock.get("quotes") or {}).get("quote") or {}
        if alternatives and (close_ask := valid_price(quotes[0].get("ask"))) is not None:
            try:
                replacements, replacement_search_failed = await find_replacements(close_ask)
            except (ValueError, TypeError, AttributeError, httpx.HTTPError):
                replacement_search_failed = True
    except Exception as exc:
        raise HTTPException(502, "Tradier could not return the requested quotes.") from exc
    finally:
        await provider.close()

    opened = quotes[0]
    ask = valid_price(opened.get("ask"))
    bid = valid_price(quotes[1].get("bid")) if len(quotes) > 1 else None
    if isinstance(underlying, list):
        underlying = next((item for item in underlying if item.get("symbol") == ticker), {})
    return {"ask": ask, "last": valid_price(underlying.get("last")),
            "stock_bid": valid_price(underlying.get("bid")), "stock_bid_date": underlying.get("bid_date"),
            "roll_bid_date": quotes[1].get("bid_date") if len(quotes) > 1 else None,
            "alternatives": replacements, "replacement_search_failed": replacement_search_failed,
            "roll_bid": bid, "net_per_share": round(bid - ask, 4) if ask is not None and bid is not None else None,
            "as_of": opened.get("ask_date"), "source": api.data_source()}
