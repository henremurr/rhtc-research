from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest

from app.options.expected_move import expected_moves

NOW = datetime(2026, 12, 7, 18, tzinfo=timezone.utc)
STAMP = int(NOW.timestamp() * 1000)


class ExpectedMoveTest(unittest.IsolatedAsyncioTestCase):
    async def test_uses_independent_paired_iv_for_each_horizon(self):
        days = {30: .40, 90: .50, 180: .60}
        dates = {(NOW.date() + timedelta(days=d)).isoformat(): iv for d, iv in days.items()}

        async def get(path, args):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100, "trade_date": STAMP}}}
            if path.endswith("/expirations"):
                return {"expirations": {"date": list(dates)}}
            iv = dates[args["expiration"]]
            return {"options": {"option": [
                {"option_type": kind, "strike": strike, "contract_size": 100, "bid": 1, "ask": 2,
                 "bid_date": stamp, "ask_date": stamp, "greeks": {"mid_iv": vol}}
                for kind, strike, vol, stamp in (
                    ("call", 101, iv, STAMP), ("put", 101, iv, STAMP),
                    ("call", 100, .10, 1), ("put", 100, .10, STAMP),
                )
            ]}}

        result = await expected_moves(SimpleNamespace(get=get), "TEST", NOW)
        self.assertEqual([r["days"] for r in result], [30, 90, 180])
        self.assertEqual([r["iv_pct"] for r in result], [40, 50, 60])
        self.assertEqual([r["iv_strike"] for r in result], [101, 101, 101])
        self.assertEqual((result[0]["lower"], result[0]["upper"], result[0]["move_pct"]), (88.53, 111.47, 11.47))

    async def test_suppresses_ranges_for_stale_underlying(self):
        async def get(path, args):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100, "trade_date": 1}}}
            return {"expirations": {"date": "2027-01-06"}}

        self.assertEqual(await expected_moves(SimpleNamespace(get=get), "TEST", NOW), [])
