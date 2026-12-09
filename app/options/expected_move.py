"""Estimate horizon-specific moves from near-the-money Tradier option IV."""
import asyncio
from datetime import date, datetime, timezone
from math import erf, isfinite, log, sqrt
from zoneinfo import ZoneInfo
import httpx

HORIZONS = {30: 8, 90: 21, 180: 45, 270: 45, 360: 60}
EASTERN = ZoneInfo("America/New_York")


def positive(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if not isinstance(value, bool) and isfinite(result) and result > 0 else None


def recent_quote(value, now):
    try:
        stamp = float(value)
        observed = datetime.fromtimestamp(stamp / 1000, timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return False
    return -300 <= (now - observed).total_seconds() <= 4 * 86400


def straddle_iv(call, put, strike, spot, dte):
    """Infer volatility from paired mids using put-call parity and zero discounting."""
    forward = strike + call - put
    target = call + put
    if abs(forward - spot) > spot * .1 or target <= abs(forward - strike):
        return None

    def call_at(iv):
        deviation = iv * sqrt(dte / 365)
        d1 = log(forward / strike) / deviation + deviation / 2
        d2 = d1 - deviation
        return (forward * (1 + erf(d1 / sqrt(2))) - strike * (1 + erf(d2 / sqrt(2)))) / 2

    low, high = .0001, 5.0
    if call > call_at(high) or call < call_at(low):
        return None
    for _ in range(32):
        mid = (low + high) / 2
        if call_at(mid) < call:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def paired_iv(contracts, spot, now, dte):
    by_strike = {}
    for option in contracts:
        kind = option.get("option_type")
        strike = positive(option.get("strike"))
        bid, ask = positive(option.get("bid")), positive(option.get("ask"))
        iv = positive((option.get("greeks") or {}).get("mid_iv"))
        if (kind not in {"put", "call"} or option.get("contract_size") != 100
                or strike is None or abs(strike - spot) > spot * .05
                or bid is None or ask is None or bid > ask
                or not recent_quote(option.get("bid_date"), now)
                or not recent_quote(option.get("ask_date"), now)):
            continue
        by_strike.setdefault(strike, {}).setdefault(kind, ((bid + ask) / 2, iv))
    for strike in sorted(by_strike, key=lambda value: (abs(value - spot), value)):
        values = by_strike[strike]
        if len(values) != 2:
            continue
        call, call_iv = values["call"]
        put, put_iv = values["put"]
        if call_iv is not None and put_iv is not None and max(call_iv, put_iv) <= 5:
            return strike, (call_iv + put_iv) / 2, "provider_iv"
        if iv := straddle_iv(call, put, strike, spot, dte):
            return strike, iv, "paired_mids"
    return None


def saved_call_iv(contracts, strike, spot, now, dte):
    for option in contracts:
        if (option.get("option_type") != "call" or positive(option.get("strike")) != strike
                or positive(option.get("contract_size")) != 100
                or not recent_quote(option.get("bid_date"), now)
                or not recent_quote(option.get("ask_date"), now)):
            continue
        bid, ask = positive(option.get("bid")), positive(option.get("ask"))
        if bid is None or ask is None or bid > ask:
            continue
        iv = positive((option.get("greeks") or {}).get("mid_iv"))
        if iv is not None and iv <= 5:
            return strike, iv, "saved_call_iv"
        mid = (bid + ask) / 2
        if max(0, spot - strike) < mid < spot:
            # Put-call parity gives the equivalent put at zero rates and dividends.
            iv = straddle_iv(mid, mid + strike - spot, strike, spot, dte)
            if iv is not None:
                return strike, iv, "saved_call_mid"
    return None


async def expected_moves(provider, symbol, now, expiry=None, saved_strike=None):
    quotes, expirations = await asyncio.gather(
        provider.get("/markets/quotes", {"symbols": symbol}),
        provider.get("/markets/options/expirations", {"symbol": symbol, "includeAllRoots": "false"}),
    )
    quote = (quotes.get("quotes") or {}).get("quote") or {}
    if isinstance(quote, list):
        quote = next((row for row in quote if row.get("symbol") == symbol), {})
    spot = positive(quote.get("last"))
    if spot is None or not recent_quote(quote.get("trade_date"), now):
        return []
    dates = (expirations.get("expirations") or {}).get("date") or []
    if isinstance(dates, str):
        dates = [dates]
    today = now.astimezone(EASTERN).date()
    available = set()
    for value in dates:
        try:
            day = date.fromisoformat(value)
        except (ValueError, TypeError):
            continue
        available.add(((day - today).days, day.isoformat()))
    candidates = {horizon: sorted(
        [entry for entry in available if abs(entry[0] - horizon) <= window],
        key=lambda entry: (abs(entry[0] - horizon), -entry[0]),
    )[:2] for horizon, window in HORIZONS.items()}
    if expiry is not None:
        days = (expiry - today).days
        entry = (days, expiry.isoformat())
        candidates = {days: [entry]} if days > 0 and entry in available else {}
    slots = asyncio.Semaphore(3)

    async def estimate(horizon, choices):
        for dte, expiry in choices:
            try:
                async with slots:
                    chain = await provider.get("/markets/options/chains", {
                        "symbol": symbol, "expiration": expiry, "greeks": "true",
                    })
            except (ValueError, TimeoutError, httpx.HTTPError):
                continue
            options = (chain.get("options") or {}).get("option") or []
            contracts = [options] if isinstance(options, dict) else options
            pair = saved_call_iv(contracts, saved_strike, spot, now, dte) if saved_strike is not None else None
            pair = pair or paired_iv(contracts, spot, now, dte)
            if pair:
                strike, iv, method = pair
                move = spot * iv * sqrt(horizon / 365)
                return {"days": horizon, "spot": spot, "lower": round(max(0, spot - move), 2),
                        "upper": round(spot + move, 2), "move_pct": round(100 * move / spot, 2),
                        "iv_pct": round(iv * 100, 2), "expiry": expiry, "expiry_days": dte,
                        "iv_strike": strike, "method": method, "quote_time": quote["trade_date"]}
        return None

    return [row for row in await asyncio.gather(*(estimate(h, c) for h, c in candidates.items())) if row]
