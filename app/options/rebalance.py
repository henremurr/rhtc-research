"""Bounded, read-only market snapshot for comparing one rotation at a time."""

import asyncio
from datetime import datetime, timedelta, timezone
import math
import os
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field


class Scan(BaseModel):
    account: str
    focus: str = ""
    candidates: list[str] = Field(max_length=12)
    days: int = Field(ge=14, le=90)


def price(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else 0
    except (ValueError, TypeError):
        return 0


def fresh(value, now):
    return 0 < price(value) and -300 <= now.timestamp() - price(value) / 1000 <= 4 * 86400


def covered_position(row, today):
    recorded = []
    shares = math.floor(price(row.get("quantity")))
    for call in [row, *row.get("additional_calls", [])]:
        if not any(
            call.get(k) not in ("", None) for k in ("lt_call", "lt_qty", "lt_expy", "lt_premium")
        ):
            continue
        expiry = str(call.get("lt_expy") or "")
        if len(expiry) == 6:
            expiry = "20" + expiry[:2] + "-" + expiry[2:4] + "-" + expiry[4:]
        try:
            if datetime.strptime(expiry, "%Y-%m-%d").date() < today:
                continue
        except ValueError:
            return 0, [], True
        qty = price(call.get("lt_qty"))
        if not qty or not qty.is_integer() or not price(call.get("lt_call")):
            return 0, [], True
        recorded.append(dict(expiry=expiry, strike=price(call["lt_call"]), qty=int(qty)))
        shares -= int(qty) * 100
    return (shares, recorded, False) if shares >= 0 else (0, [], True)


def calls(payload, symbol, expiry, spot, now):
    rows = (payload.get("options") or {}).get("option") or []
    for r in ([rows] if isinstance(rows, dict) else rows):
        bid, ask, strike = map(lambda k: price(r.get(k)), ("bid", "ask", "strike"))
        if (
            r.get("option_type") == "call"
            and r.get("expiration_date") == expiry
            and r.get("root_symbol") == symbol
            and price(r.get("contract_size")) == 100
            and spot < strike
            and 0 < bid < spot
            and bid <= ask <= 1.25 * bid
            and price(r.get("open_interest")) >= 10
            and fresh(r.get("bid_date"), now)
            and fresh(r.get("ask_date"), now)
        ):
            yield dict(strike=strike, bid=bid, ask=ask, stamp=r["bid_date"])


async def snapshot(scan):
    from .api import Tradier, data_source, read_watchlist

    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    watch = await asyncio.to_thread(read_watchlist)
    targets = set(scan.candidates)
    if targets - {r["symbol"] for r in watch}:
        raise HTTPException(422, "Select current watchlist tickers.")
    rows = [r for r in watch if (r.get("account") or "") == scan.account and price(r.get("quantity"))]
    if not rows or any(
        float(r.get("quantity") or 0) < 0 for r in watch if (r.get("account") or "") == scan.account
    ):
        raise HTTPException(422, "Select an account with long positions and no shorts.")
    stocks = {}
    for row in rows:
        symbol = row["symbol"]
        entry = stocks.setdefault(symbol, dict(quantity=0, free=0, calls=[]))
        entry["quantity"] += float(row["quantity"])
        free, recorded, blocked = covered_position(row, today)
        entry["free"] += free
        entry.setdefault("recorded", []).extend(recorded)
        if blocked:
            entry["blocked"] = True
    for entry in stocks.values():
        if entry.get("blocked"):
            entry.update(free=0, recorded=[])
    for symbol in targets:
        stocks.setdefault(symbol, dict(quantity=0, free=0, calls=[]))
    source = data_source()
    if source == "demo":
        raise HTTPException(503, "Tradier is required. Demo prices cannot be used for rebalancing.")
    provider = Tradier(os.environ["TRADIER_API_TOKEN"])
    symbols = sorted(set(stocks) - {"SPAXX", "SWEEP"})
    for cash in {"SPAXX", "SWEEP"} & stocks.keys():
        stocks[cash].update(spot=1, free=0, cash=True)

    def next_expiry(start):
        target = start + timedelta(days=scan.days)
        # Monthly third Fridays also cover issuers without weekly options.
        while target.weekday() != 4 or not 15 <= target.day <= 21:
            target += timedelta(days=1)
        return target.isoformat()

    expiry = next_expiry(today)
    chains = {}

    async def chain(symbol, day):
        if (symbol, day) not in chains:
            chains[symbol, day] = asyncio.create_task(
                provider.get("/markets/options/chains", {"symbol": symbol, "expiration": day})
            )
        return await chains[symbol, day]

    async def roll(symbol, old):
        async with sem:
            current = datetime.strptime(old["expiry"], "%Y-%m-%d").date()
            new = next_expiry(current)
            old.update(new=new, extra=(datetime.fromisoformat(new).date() - current).days)
            payload = await chain(symbol, old["expiry"])
            options = (payload.get("options") or {}).get("option") or []
            for r in ([options] if isinstance(options, dict) else options):
                if (
                    r.get("option_type") == "call"
                    and r.get("root_symbol") == symbol
                    and r.get("expiration_date") == old["expiry"]
                    and price(r.get("contract_size")) == 100
                    and price(r.get("strike")) == old["strike"]
                    and fresh(r.get("ask_date"), now)
                    and price(r.get("ask")) > 0
                    and price(r.get("ask")) >= price(r.get("bid"))
                ):
                    old.update(ask=price(r["ask"]), stamp=r["ask_date"])
                    old["calls"] = list(
                        calls(await chain(symbol, new), symbol, new, stocks[symbol]["spot"], now)
                    )
                    break

    sem = asyncio.Semaphore(3)

    async def enrich(symbol):
        entry = stocks[symbol]
        async with sem:
            try:
                closes = await provider.daily_history(
                    symbol, today - timedelta(days=110), today - timedelta(days=1)
                )
                if len(closes) >= 64 and closes[-1][0] >= (today - timedelta(days=5)).isoformat():
                    move = 100 * (closes[-1][1] / closes[-64][1] - 1)
                    if math.isfinite(move):
                        entry.update(move=round(move, 2), start=closes[-64][0], end=closes[-1][0])
            except (ValueError, KeyError, TypeError, RuntimeError, OSError, httpx.HTTPError):
                pass
            payload = await chain(symbol, expiry) if entry["free"] >= 100 or symbol in targets else {}
            entry["calls"] = list(calls(payload, symbol, expiry, entry["spot"], now))

    try:
        for i in range(0, len(symbols), 50):
            payload = await provider.get("/markets/quotes", {"symbols": ",".join(symbols[i : i + 50])})
            quotes = (payload.get("quotes") or {}).get("quote") or []
            for q in ([quotes] if isinstance(quotes, dict) else quotes):
                symbol = q.get("symbol")
                if symbol in symbols and fresh(q.get("trade_date"), now) and price(q.get("last")):
                    stocks[symbol].update(spot=price(q["last"]), stamp=q["trade_date"])
        missing = [s for s, r in stocks.items() if r["quantity"] and not r.get("spot")]
        if missing:
            raise HTTPException(
                422, "Missing or stale prices prevent account sizing for " + ", ".join(missing)
            )
        # Bound chain/history calls even on large accounts. Explicit candidates come first.
        ranked = sorted(
            symbols,
            key=lambda s: (
                s == scan.focus,
                s in targets,
                stocks[s]["quantity"] * stocks[s].get("spot", 0),
            ),
            reverse=True,
        )
        scanned = [
            s for s in ranked if stocks[s].get("spot") and (stocks[s]["quantity"] or s in targets)
        ][:24]
        results = await asyncio.gather(*(enrich(s) for s in scanned), return_exceptions=True)
        rolls = [(s, old) for s in ranked for old in stocks[s].get("recorded", [])]
        await asyncio.gather(*(roll(s, old) for s, old in rolls[:12]), return_exceptions=True)
        for s, result in zip(scanned, results):
            stocks[s]["scanned"] = True
            stocks[s]["failed"] = isinstance(result, Exception)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, "Unable to price the account. Try again later.") from exc
    finally:
        await provider.close()
    return dict(
        stocks=stocks,
        expiry=expiry,
        source=source,
        days=(datetime.fromisoformat(expiry).date() - today).days,
        as_of=now.isoformat(),
        account=scan.account,
    )
