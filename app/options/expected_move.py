"""Estimate horizon-specific moves from near-the-money Tradier option IV."""
import asyncio
from datetime import date, datetime, timezone
from math import isfinite, sqrt
from zoneinfo import ZoneInfo
import httpx

HORIZONS = {30: 8, 90: 21, 180: 45}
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


def paired_iv(contracts, spot, now):
    by_strike = {}
    for option in contracts:
        kind = option.get("option_type")
        strike = positive(option.get("strike"))
        bid, ask = positive(option.get("bid")), positive(option.get("ask"))
        iv = positive((option.get("greeks") or {}).get("mid_iv"))
        if (kind not in {"put", "call"} or option.get("contract_size") != 100
                or strike is None or abs(strike - spot) > spot * .05 or iv is None or iv > 5
                or bid is None or ask is None or bid > ask
                or not recent_quote(option.get("bid_date"), now)
                or not recent_quote(option.get("ask_date"), now)):
            continue
        by_strike.setdefault(strike, {}).setdefault(kind, iv)
    paired = [strike for strike, values in by_strike.items() if len(values) == 2]
    if not paired:
        return None
    strike = min(paired, key=lambda value: (abs(value - spot), value))
    return strike, sum(by_strike[strike].values()) / 2


async def expected_moves(provider, symbol, now):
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
            pair = paired_iv([options] if isinstance(options, dict) else options, spot, now)
            if pair:
                strike, iv = pair
                move = spot * iv * sqrt(horizon / 365)
                return {"days": horizon, "spot": spot, "lower": round(max(0, spot - move), 2),
                        "upper": round(spot + move, 2), "move_pct": round(100 * move / spot, 2),
                        "iv_pct": round(iv * 100, 2), "expiry": expiry, "expiry_days": dte,
                        "iv_strike": strike, "quote_time": quote["trade_date"]}
        return None

    return [row for row in await asyncio.gather(*(estimate(h, c) for h, c in candidates.items())) if row]
