"""Exchange-reported short interest distributed by FINRA by settlement date."""

import asyncio
from calendar import monthrange
from collections import OrderedDict
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import StringIO
import json
import logging
import re
import time
from zoneinfo import ZoneInfo

import httpx

DATASET = "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"
CDN = "https://cdn.finra.org/equity/otcmarket/biweekly"
SOURCE = "https://www.finra.org/finra-data/browse-catalog/equity-short-interest"
EASTERN = ZoneInfo("America/New_York")
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_AGE = timedelta(days=45)
CHANGE_WINDOW = timedelta(days=30)
SETTLEMENT_TOLERANCE = timedelta(days=7)
FIELDS = (
    "symbolCode", "settlementDate", "currentShortPositionQuantity",
    "daysToCoverQuantity", "averageDailyVolumeQuantity",
)
_CACHE = OrderedDict()
_CACHE_LIMIT = 256
_REQUESTS = asyncio.Semaphore(4)
_FILE_LOCK = asyncio.Lock()
_file_snapshot = None
_file_refresh_after = 0.0
_file_comparison = None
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


def _report(row, settlement):
    shares = _shares(row.get("currentShortPositionQuantity"))
    if shares is None:
        return None
    cover = _nonnegative(row.get("daysToCoverQuantity"))
    return {
        "settlement_date": settlement.isoformat(),
        "short_interest_shares": shares,
        "days_to_cover": float(cover) if cover is not None else None,
        "average_daily_volume_shares": _shares(row.get("averageDailyVolumeQuantity")),
        "source": "FINRA Equity Short Interest",
        "source_url": SOURCE,
    }


def parse_equity_short_interest(rows, symbol, today):
    """Select the most recent usable report for the requested issue."""
    if not isinstance(rows, list):
        raise ValueError("Unexpected FINRA equity short interest response")
    reports = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("symbolCode") != symbol:
            continue
        raw_date = row.get("settlementDate")
        if not isinstance(raw_date, str) or not DATE.fullmatch(raw_date):
            continue
        try:
            settlement = date.fromisoformat(raw_date)
        except ValueError:
            continue
        if not today - MAX_AGE - CHANGE_WINDOW - SETTLEMENT_TOLERANCE <= settlement <= today:
            continue
        report = _report(row, settlement)
        if report is None:
            continue
        if settlement in reports and reports[settlement] != report:
            raise ValueError("Conflicting FINRA settlement-date short interest reports")
        reports[settlement] = report
    if not reports or max(reports) < today - MAX_AGE:
        return None
    latest = max(reports)
    target = latest - CHANGE_WINDOW
    candidates = sorted(reports, key=lambda day: (abs(day - target), day))
    baseline = candidates[0]
    return _with_change(reports[latest], reports[baseline]
                        if abs(baseline - target) <= SETTLEMENT_TOLERANCE else None)


def _with_change(latest, baseline):
    shares = baseline["short_interest_shares"] if baseline else 0
    return {
        **latest,
        "short_interest_change_30d_pct": round(100 * (latest["short_interest_shares"] - shares) / shares, 2)
        if shares else None,
        "comparison_settlement_date": baseline["settlement_date"] if shares else None,
    }


async def _response_body(response, max_size):
    response.raise_for_status()
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > max_size:
            raise ValueError("FINRA short interest response exceeded size limit")
    return body


async def _fetch(client, symbol, today):
    # The date filter bounds the response to a few semi-monthly observations.
    # Select the latest settlement locally after validating the requested symbol.
    query = {
        "fields": list(FIELDS),
        "domainFilters": [{"fieldName": "symbolCode", "values": [symbol]}],
        "dateRangeFilters": [{
            "fieldName": "settlementDate",
            "startDate": (today - MAX_AGE - CHANGE_WINDOW - SETTLEMENT_TOLERANCE).isoformat(),
            "endDate": today.isoformat(),
        }],
        "limit": 10,
    }
    async with client.stream("POST", DATASET, json=query, headers={"Accept": "application/json"}) as response:
        body = await _response_body(response, 65_536)
    return parse_equity_short_interest(json.loads(body) if body.strip() else [], symbol, today)


def _settlement_candidates(today, max_age=MAX_AGE):
    """Probe likely midmonth and month-end dates in newest-first order."""
    month = today.replace(day=1)
    days = set()
    for _ in range(4):
        for anchor in (15, monthrange(month.year, month.month)[1]):
            day = month.replace(day=anchor)
            weekdays = 0
            while weekdays < 3:
                if day.weekday() < 5:
                    weekdays += 1
                    if today - max_age <= day <= today:
                        days.add(day)
                day -= timedelta(days=1)
        month = (month - timedelta(days=1)).replace(day=1)
    return sorted(days, reverse=True)


def _parse_snapshot(body, settlement):
    reader = csv.DictReader(StringIO(body), delimiter="|")
    if not set(FIELDS) <= set(reader.fieldnames or []):
        raise ValueError("Unexpected FINRA short interest file header")
    records, ambiguous = {}, set()
    expected = settlement.isoformat()
    for row in reader:
        symbol = row.get("symbolCode")
        if not symbol or not SYMBOL.fullmatch(symbol) or row.get("settlementDate") != expected:
            continue
        report = _report(row, settlement)
        if report is not None:
            if symbol in records and records[symbol] != report:
                ambiguous.add(symbol)
            records[symbol] = report
    for symbol in ambiguous:
        records.pop(symbol)
    if not records:
        raise ValueError("FINRA published no usable short interest rows for this settlement date")
    return records


async def _fetch_snapshot(client, today, *, comparison_target=None):
    candidates = _settlement_candidates(today)
    if comparison_target is not None:
        candidates = sorted(
            (day for day in _settlement_candidates(today, MAX_AGE + CHANGE_WINDOW + SETTLEMENT_TOLERANCE)
             if abs(day - comparison_target) <= SETTLEMENT_TOLERANCE),
            key=lambda day: (abs(day - comparison_target), day),
        )
    for settlement in candidates:
        url = f"{CDN}/shrt{settlement:%Y%m%d}.csv"
        async with client.stream("GET", url) as response:
            if response.status_code in {403, 404}:
                # The public CDN can return either response for an unpublished date.
                continue
            body = await _response_body(response, 6_000_000)
        return settlement, await asyncio.to_thread(_parse_snapshot, body.decode("utf-8-sig"), settlement)
    return None


async def _snapshot_report(client, symbol, today, *, include_change=False):
    global _file_snapshot, _file_refresh_after, _file_comparison

    async with _FILE_LOCK:
        if time.monotonic() >= _file_refresh_after:
            snapshot = None
            try:
                async with asyncio.timeout(6):
                    snapshot = await _fetch_snapshot(client, today)
            except (httpx.HTTPError, TimeoutError, ValueError) as error:
                logger.warning("FINRA published short interest file unavailable (%s)", type(error).__name__)
            if snapshot is not None:
                _file_snapshot = snapshot
                _file_comparison = None
                if include_change:
                    try:
                        async with asyncio.timeout(3):
                            _file_comparison = await _fetch_snapshot(
                                client, today, comparison_target=snapshot[0] - CHANGE_WINDOW
                            )
                    except (httpx.HTTPError, TimeoutError, ValueError) as error:
                        logger.warning("FINRA comparison file unavailable (%s)", type(error).__name__)
            _file_refresh_after = time.monotonic() + (3600 if snapshot is not None else 120)
        if _file_snapshot is not None and today - MAX_AGE <= _file_snapshot[0] <= today:
            latest = _file_snapshot[1].get(symbol)
            if latest is not None:
                baseline = _file_comparison[1].get(symbol) if _file_comparison else None
                return _with_change(latest, baseline)
    return None


async def short_interest(symbol):
    """Return settlement-date short interest, or None if FINRA has no usable report."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol := symbol.strip().upper()):
        return None
    cached = _CACHE.get(symbol)
    if cached is not None and cached[0] > time.monotonic():
        _CACHE.move_to_end(symbol)
        return cached[1].copy() if cached[1] is not None else None
    today = datetime.now(EASTERN).date()
    async with httpx.AsyncClient(timeout=3, follow_redirects=False) as client:
        result = None
        try:
            async with asyncio.timeout(4), _REQUESTS:
                result = await _fetch(client, symbol, today)
        except (httpx.HTTPError, TimeoutError, ValueError) as error:
            logger.warning("FINRA short interest query unavailable (%s)", type(error).__name__)
        if result is None:
            result = await _snapshot_report(client, symbol, today, include_change=True)
    _CACHE[symbol] = (time.monotonic() + (3600 if result else 60), result)
    _CACHE.move_to_end(symbol)
    while len(_CACHE) > _CACHE_LIMIT:
        _CACHE.popitem(last=False)
    return result.copy() if result is not None else None
