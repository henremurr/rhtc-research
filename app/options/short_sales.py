"""FINRA consolidated daily short-sale volume for off-exchange trades."""
import asyncio
import csv
import io
import logging
import time
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import httpx

BASE = "https://cdn.finra.org/equity/regsho/daily"
SOURCE = "https://www.finra.org/finra-data/browse-catalog/short-sale-volume-data"
EASTERN = ZoneInfo("America/New_York")
_lock = asyncio.Lock()
_cached_until = 0.0
_snapshot = None
_history_lock = asyncio.Lock()
_history_files = {}
_history_snapshot = ()
_history_until = 0.0
logger = logging.getLogger(__name__)


def parse_daily_file(body, day):
    """Read the published ShortVolume and TotalVolume columns for one session."""
    expected = day.strftime("%Y%m%d")
    rows = {}
    reader = csv.DictReader(io.StringIO(body), delimiter="|")
    if not {"Date", "Symbol", "ShortVolume", "TotalVolume"} <= set(reader.fieldnames or []):
        raise ValueError("Unexpected FINRA file header")
    for row in reader:
        symbol = row.get("Symbol")
        if not symbol or row["Date"] != expected:
            continue
        try:
            short = Decimal(row["ShortVolume"])
            total = Decimal(row["TotalVolume"])
        except (TypeError, InvalidOperation):
            continue
        if short.is_finite() and total.is_finite() and 0 <= short <= total and total > 0:
            rows[symbol] = (short, total)
    if not rows:
        raise ValueError("FINRA file had no valid trade rows")
    return rows


async def _fetch_day(client, day):
    url = f"{BASE}/CNMSshvol{day:%Y%m%d}.txt"
    async with client.stream("GET", url) as response:
        if response.status_code in {403, 404}:
            return None
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > 4_000_000:
                raise ValueError("FINRA file exceeded the download limit")
    return await asyncio.to_thread(parse_daily_file, data.decode("utf-8-sig"), day)


async def fetch_latest(client, today):
    for offset in range(8):
        day = today - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        rows = await _fetch_day(client, day)
        if rows is not None:
            return day, rows
    return None


async def short_sales_for_symbol(symbol):
    # Share one published file across all symbols, including on concurrent requests.
    global _cached_until, _snapshot
    async with _lock:
        if time.monotonic() >= _cached_until:
            try:
                async with asyncio.timeout(8), httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
                    now = datetime.now(EASTERN)
                    latest = now.date() if now.hour >= 18 else now.date() - timedelta(days=1)
                    snapshot = await fetch_latest(client, latest)
                    if snapshot:
                        _snapshot = snapshot
            except (TimeoutError, httpx.HTTPError, ValueError) as error:
                logger.warning("FINRA daily file unavailable (%s)", type(error).__name__)
            _cached_until = time.monotonic() + (900 if _snapshot else 60)
    if _snapshot is None or _snapshot[0] < datetime.now(EASTERN).date() - timedelta(days=7):
        return None, "feed_unavailable"
    day, rows = _snapshot
    if symbol not in rows:
        return None, "symbol_missing"
    short, total = rows[symbol]
    return {"date": day.isoformat(), "short_volume": float(short), "total_volume": float(total),
            "short_volume_pct": float(round(100 * short / total, 2)), "source_url": SOURCE}, "available"



async def _history(client, latest):
    days = [latest - timedelta(days=offset) for offset in range(40)]
    days = [day for day in days if day.weekday() < 5]
    for day in list(_history_files):
        if day not in days:
            del _history_files[day]
    if _snapshot is not None and _snapshot[0] in days:
        _history_files[_snapshot[0]] = _snapshot[1]

    async def rows_for(day):
        if day not in _history_files:
            rows = await _fetch_day(client, day)
            if rows is not None:
                _history_files[day] = rows
            return rows
        return _history_files[day]

    sessions = []
    for offset in range(0, len(days), 5):
        batch = days[offset:offset + 5]
        results = await asyncio.gather(*(rows_for(day) for day in batch), return_exceptions=True)
        for day, rows in zip(batch, results):
            if isinstance(rows, BaseException):
                raise rows
            if rows is not None:
                sessions.append((day, rows))
                if len(sessions) == 20:
                    return tuple(sessions)
    return ()


def _symbol_average(symbol, sessions):
    if len(sessions) != 20 or any(symbol not in rows for _, rows in sessions):
        return None
    observations = [rows[symbol] for _, rows in sessions]
    mean_pct = sum(100 * short / total for short, total in observations) / len(observations)
    return {
        "average_short_volume_pct": float(round(mean_pct, 2)),
        "start_date": sessions[-1][0].isoformat(),
        "end_date": sessions[0][0].isoformat(),
        "source_url": SOURCE,
    }


async def short_sales_average(symbol):
    global _history_snapshot, _history_until
    async with _history_lock:
        if time.monotonic() >= _history_until:
            now = datetime.now(EASTERN)
            latest = now.date() if now.hour >= 18 else now.date() - timedelta(days=1)
            try:
                async with asyncio.timeout(18), httpx.AsyncClient(timeout=4, follow_redirects=False) as client:
                    _history_snapshot = await _history(client, latest)
            except (TimeoutError, httpx.HTTPError, ValueError) as error:
                logger.warning("FINRA daily history unavailable (%s)", type(error).__name__)
                _history_snapshot = ()
            _history_until = time.monotonic() + (900 if _history_snapshot else 60)
        return _symbol_average(symbol, _history_snapshot)
