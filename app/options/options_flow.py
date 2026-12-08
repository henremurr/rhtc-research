"""Summarize observed Tradier contract volume for one option expiration."""

import asyncio
from collections import OrderedDict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import os
import re
import time
from zoneinfo import ZoneInfo

import httpx

EASTERN = ZoneInfo("America/New_York")
_VOLUME_TTL = 60
_UNAVAILABLE_TTL = 15
_MAX_CACHE_ENTRIES = 256
_CACHE = OrderedDict()
_BUY_WRITE_REASON = (
    "Tradier option chains do not identify the trade aggressor or whether either side opened a position."
)


def _result(symbol, expiry, source, now, reason):
    return {
        "symbol": symbol,
        "expiry": expiry,
        "source": source,
        "as_of": now.isoformat(),
        "session_date": None,
        "status": "unavailable",
        "reason": reason,
        "call_volume": None,
        "put_volume": None,
        "put_call_ratio": None,
        "buy_write": {"status": "unavailable", "reason": _BUY_WRITE_REASON},
    }


def _expiry(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _volume(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and re.fullmatch(r"\d{1,12}", value):
        value = int(value)
    if isinstance(value, int) and 0 <= value < 10**12:
        return value
    return None


def _trade_session(value, now):
    if isinstance(value, bool):
        return None
    try:
        instant = datetime.fromtimestamp(float(value) / 1000, timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        return None
    if not now - timedelta(days=7) <= instant <= now + timedelta(minutes=5):
        return None
    session = instant.astimezone(EASTERN).date()
    return session if session.weekday() < 5 else None


def summarize_volume(payload, *, symbol, expiry, source, now):
    """Count each returned contract once and keep volume in one observed session."""
    result = _result(symbol, expiry, source, now, "Tradier returned no usable option chain for this expiry.")
    container = payload.get("options") if isinstance(payload, dict) else None
    options = container.get("option") if isinstance(container, dict) else None
    if isinstance(options, dict):
        options = [options]
    if not isinstance(options, list) or not options or len(options) > 3_000:
        return result

    expiration = _expiry(expiry)
    if expiration is None:
        return result
    contracts = {}
    conflicting = set()
    excluded = 0
    for row in options:
        if not isinstance(row, dict):
            excluded += 1
            continue
        kind = row.get("option_type")
        identifier = row.get("symbol")
        volume = _volume(row.get("volume"))
        underlying = row.get("underlying")
        session = _trade_session(row.get("trade_date"), now) if volume else None
        if (kind not in ("call", "put") or not isinstance(identifier, str) or not identifier
                or row.get("expiration_date") != expiry or (underlying is not None and underlying != symbol)
                or volume is None or (volume > 0 and (session is None or session > expiration))):
            excluded += 1
            continue
        record = (kind, volume, session)
        if identifier in contracts and contracts[identifier] != record:
            conflicting.add(identifier)
        contracts[identifier] = record

    for identifier in conflicting:
        del contracts[identifier]
    excluded += len(conflicting)
    latest = max((session for _, _, session in contracts.values() if session), default=None)
    totals = {"call": None, "put": None}
    for kind, volume, session in contracts.values():
        if session is not None and session != latest:
            excluded += 1
            continue
        totals[kind] = (totals[kind] or 0) + volume

    if all(value is None for value in totals.values()):
        result["reason"] = "Tradier did not return valid traded volume for this expiry."
        return result
    call, put = totals["call"], totals["put"]
    partial = bool(excluded or call is None or put is None)
    reason = "Some contracts had missing, invalid, or different-session volume." if partial else None
    if latest is None:
        message = "The chain reports zero volume and provides no trade session timestamp."
        reason = f"{reason} {message}" if reason else message
    return {
        **result,
        "session_date": latest.isoformat() if latest else None,
        "status": "partial" if partial else "available",
        "reason": reason,
        "call_volume": call,
        "put_volume": put,
        "put_call_ratio": put / call if not partial and call and put is not None else None,
    }


async def _nearest_expiry(provider, symbol, today):
    response = await provider.get("/markets/options/expirations", {"symbol": symbol, "includeAllRoots": "false"})
    expirations = response.get("expirations") if isinstance(response, dict) else None
    rows = expirations.get("date") if isinstance(expirations, dict) else None
    if isinstance(rows, str):
        rows = [rows]
    if not isinstance(rows, list):
        return None
    day = min((day for row in rows if (day := _expiry(row)) and day >= today), default=None)
    return day.isoformat() if day else None


def _cached(key):
    item = _CACHE.get(key)
    if item and item[0] > time.monotonic():
        _CACHE.move_to_end(key)
        return item[1]
    return None


async def options_flow(symbol, expiry=None):
    """Return recent option contract volume, without inferring trade intent."""
    from .api import SYMBOL_PATTERN, Tradier, data_source

    symbol = symbol.strip().upper()
    expiry = expiry.isoformat() if isinstance(expiry, date) else expiry
    now = datetime.now(timezone.utc)
    today = now.astimezone(EASTERN).date()
    if not SYMBOL_PATTERN.fullmatch(symbol):
        return _result(symbol, expiry, None, now, "Invalid ticker symbol.")
    if expiry is not None and ((day := _expiry(expiry)) is None or day < today):
        return _result(symbol, expiry, None, now, "Choose a current option expiration.")
    token = os.getenv("TRADIER_API_TOKEN", "").strip()
    if not token:
        return _result(symbol, expiry, None, now, "Tradier market data is not configured.")

    source = data_source()
    base_url = os.getenv("TRADIER_BASE_URL", "https://sandbox.tradier.com/v1")
    requested = (base_url, symbol, expiry)
    if cached := _cached(requested):
        return deepcopy(cached)

    provider = Tradier(token)
    resolved = requested
    try:
        async with asyncio.timeout(8):
            if expiry is None:
                expiry = await _nearest_expiry(provider, symbol, today)
            if expiry is None:
                result = _result(symbol, expiry, source, now, "Tradier returned no current option expirations.")
            else:
                resolved = (base_url, symbol, expiry)
                if cached := _cached(resolved):
                    _CACHE[requested] = _CACHE[resolved]
                    if len(_CACHE) > _MAX_CACHE_ENTRIES:
                        _CACHE.popitem(last=False)
                    return deepcopy(cached)
                payload = await provider.get("/markets/options/chains", {
                    "symbol": symbol, "expiration": expiry, "greeks": "false",
                })
                result = summarize_volume(payload, symbol=symbol, expiry=expiry, source=source,
                                          now=datetime.now(timezone.utc))
    except (httpx.HTTPError, TimeoutError, ValueError):
        result = _result(symbol, expiry, source, now, "Tradier option volume is temporarily unavailable.")
    finally:
        await provider.close()

    ttl = _UNAVAILABLE_TTL if result["status"] == "unavailable" else _VOLUME_TTL
    for key in (resolved, requested):
        _CACHE[key] = (time.monotonic() + ttl, result)
        _CACHE.move_to_end(key)
    while len(_CACHE) > _MAX_CACHE_ENTRIES:
        _CACHE.popitem(last=False)
    return deepcopy(result)
