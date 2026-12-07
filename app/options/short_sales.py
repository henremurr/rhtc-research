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


async def fetch_latest(client, today):
    for offset in range(8):
        day = today - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        url = f"{BASE}/CNMSshvol{day:%Y%m%d}.txt"
        async with client.stream("GET", url) as response:
            if response.status_code in {403, 404}:
                continue
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 4_000_000:
                    raise ValueError("FINRA file exceeded the download limit")
        return day, parse_daily_file(data.decode("utf-8-sig"), day)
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
