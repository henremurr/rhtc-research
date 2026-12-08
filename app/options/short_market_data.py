"""Optional public float and broker-specific stock-loan data for the stock detail panel."""

import asyncio
from datetime import date, datetime, timezone
from ftplib import FTP, all_errors
import os
import time

import httpx

from .short_interest import _nonnegative, _shares

FLOAT_SOURCE = "https://site.financialmodelingprep.com/developer/docs/stable/shares-float"
BORROW_SOURCE = "https://www.interactivebrokers.com/en/trading/short-securities-availability.php"
BORROW_HOST = "ftp3.interactivebrokers.com"
_borrow_lock = asyncio.Lock()
_borrow_cache = None, {}
_borrow_until = 0.0


async def public_float(symbol):
    key = os.getenv("FMP_API_KEY", "").strip()
    if not key:
        return None
    try:
        async with httpx.AsyncClient(timeout=4) as client:
            response = await client.get(
                "https://financialmodelingprep.com/stable/shares-float",
                params={"symbol": symbol, "apikey": key},
            )
            response.raise_for_status()
            rows = response.json()
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict) or row.get("symbol") != symbol:
                continue
            shares = _nonnegative(row.get("floatShares"))
            if shares is None or shares < 1:
                continue
            as_of = row.get("date")
            return {"shares": float(shares), "as_of": date.fromisoformat(as_of[:10]).isoformat() if as_of else None}
    except (httpx.HTTPError, ValueError, TypeError):
        return None
    return None


def _download_borrow_file():
    columns = []
    records = {}
    size = 0
    deadline = time.monotonic() + 6
    fields = {"SYM", "CUR", "AVAILABLE", "FEERATE"}

    def read_line(line):
        nonlocal columns, size
        size += len(line)
        if size > 8_000_000 or time.monotonic() > deadline:
            raise ValueError("IBKR short-stock file exceeded its download limit")
        values = line.rstrip("|").split("|")
        if line.startswith("#"):
            values[0] = values[0].lstrip("#")
            if fields <= set(values):
                columns = values
            return
        if not columns or len(values) != len(columns):
            return
        row = dict(zip(columns, values))
        if row["CUR"] != "USD":
            return
        available = _shares(row["AVAILABLE"])
        try:
            fee = float(row["FEERATE"])
        except ValueError:
            fee = None
        if fee is not None and not -100_000 <= fee <= 100_000:
            fee = None
        if available is not None or fee is not None:
            records[row["SYM"]] = {"shares_available": available, "annual_fee_pct": fee}

    with FTP(BORROW_HOST, timeout=3, encoding="latin-1") as ftp:
        ftp.login("shortstock")
        ftp.retrlines("RETR usa.txt", read_line)
    if not records:
        raise ValueError("IBKR short-stock file contained no usable rows")
    return records


async def stock_borrow(symbol):
    if os.getenv("IBKR_SHORT_STOCK_ENABLED", "").lower() != "true":
        return None
    global _borrow_cache, _borrow_until
    async with _borrow_lock:
        if time.monotonic() >= _borrow_until:
            try:
                records = await asyncio.to_thread(_download_borrow_file)
                _borrow_cache = datetime.now(timezone.utc).isoformat(timespec="seconds"), records
            except all_errors + (ValueError,):
                _borrow_cache = None, {}
            _borrow_until = time.monotonic() + (900 if _borrow_cache[1] else 60)
        retrieved_at, records = _borrow_cache
        if symbol in records:
            return {**records[symbol], "retrieved_at": retrieved_at, "source_url": BORROW_SOURCE}
    return None
