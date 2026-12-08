"""Exchange-reported short interest distributed by FINRA by settlement date."""

import asyncio
from collections import OrderedDict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import logging
import re
import time
from zoneinfo import ZoneInfo

import httpx

DATASET = "https://api.finra.org/data/group/otcMarket/name/equityShortInterest"
SOURCE = "https://www.finra.org/finra-data/browse-catalog/equity-short-interest"
EASTERN = ZoneInfo("America/New_York")
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_AGE = timedelta(days=45)
FIELDS = (
    "issueSymbolIdentifier", "settlementDate", "currentShortPositionQuantity",
    "daysToCoverQuantity", "averageDailyVolumeQuantity",
)
_CACHE = OrderedDict()
_CACHE_LIMIT = 256
_REQUESTS = asyncio.Semaphore(4)
logger = logging.getLogger(__name__)


def _nonnegative(value):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    try:
        token = str(value)
        if len(token) > 32:
            return None
        number = Decimal(token)
    except InvalidOperation:
        return None
    if number.is_finite() and 0 <= number <= 10**15:
        return number
    return None


def _shares(value):
    number = _nonnegative(value)
    return int(number) if number is not None and number == number.to_integral_value() else None


def parse_equity_short_interest(rows, symbol, today):
    """Select the most recent usable report for the requested issue."""
    if not isinstance(rows, list):
        raise ValueError("Unexpected FINRA equity short interest response")
    reports = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("issueSymbolIdentifier") != symbol:
            continue
        raw_date = row.get("settlementDate")
        if not isinstance(raw_date, str) or not DATE.fullmatch(raw_date):
            continue
        try:
            settlement = date.fromisoformat(raw_date)
        except ValueError:
            continue
        if not today - MAX_AGE <= settlement <= today:
            continue
        shares = _shares(row.get("currentShortPositionQuantity"))
        if shares is None:
            continue
        cover = _nonnegative(row.get("daysToCoverQuantity"))
        report = {
            "settlement_date": settlement.isoformat(),
            "short_interest_shares": shares,
            "days_to_cover": float(cover) if cover is not None else None,
            "average_daily_volume_shares": _shares(row.get("averageDailyVolumeQuantity")),
            "source": "FINRA Equity Short Interest",
            "source_url": SOURCE,
        }
        if settlement in reports and reports[settlement] != report:
            raise ValueError("Conflicting FINRA settlement-date short interest reports")
        reports[settlement] = report
    return reports[max(reports)] if reports else None


async def _fetch(client, symbol, today):
    query = {
        "fields": list(FIELDS),
        "compareFilters": [{
            "compareType": "EQUAL",
            "fieldName": "issueSymbolIdentifier",
            "fieldValue": symbol,
        }],
        "sortFields": ["-settlementDate"],
        "limit": 10,
    }
    async with client.stream("POST", DATASET, json=query, headers={"Accept": "application/json"}) as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > 65_536:
                raise ValueError("FINRA short interest response exceeded size limit")
    return parse_equity_short_interest(json.loads(body), symbol, today)


async def short_interest(symbol):
    """Return settlement-date short interest, or None if FINRA has no usable report."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol := symbol.strip().upper()):
        return None
    cached = _CACHE.get(symbol)
    if cached is not None and cached[0] > time.monotonic():
        _CACHE.move_to_end(symbol)
        return cached[1].copy() if cached[1] is not None else None
    try:
        async with asyncio.timeout(5), _REQUESTS, httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
            result = await _fetch(client, symbol, datetime.now(EASTERN).date())
    except (httpx.HTTPError, TimeoutError, ValueError) as error:
        logger.warning("FINRA equity short interest unavailable (%s)", type(error).__name__)
        result = None
    _CACHE[symbol] = (time.monotonic() + (3600 if result else 60), result)
    _CACHE.move_to_end(symbol)
    while len(_CACHE) > _CACHE_LIMIT:
        _CACHE.popitem(last=False)
    return result.copy() if result is not None else None
