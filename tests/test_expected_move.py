from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest

from app.options.expected_move import expected_moves, paired_iv

NOW = datetime(2026, 12, 7, 18, tzinfo=timezone.utc)
STAMP = int(NOW.timestamp() * 1000)


class ExpectedMoveTest(unittest.IsolatedAsyncioTestCase):
    def test_uses_paired_quotes_when_provider_iv_is_missing(self):
        options = [{"option_type": kind, "strike": 100, "contract_size": 100,
                    "bid": 4.50, "ask": 4.65, "bid_date": STAMP, "ask_date": STAMP}
                   for kind in ("call", "put")]
        strike, iv, method = paired_iv(options, 100, NOW, 30)
        self.assertEqual((strike, method), (100, "paired_mids"))
        self.assertAlmostEqual(iv, 0.40, places=2)
        self.assertIsNone(paired_iv(options[:1], 100, NOW, 30))

    async def test_uses_independent_paired_iv_for_each_horizon(self):
        days = {30: .40, 90: .50, 180: .60, 270: .65, 360: .70}
        dates = {(NOW.date() + timedelta(days=d)).isoformat(): iv for d, iv in days.items()}

        selected = NOW.date() + timedelta(days=409)
        dates[selected.isoformat()] = .80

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
        self.assertEqual([r["days"] for r in result], [30, 90, 180, 270, 360])
        self.assertEqual([r["iv_pct"] for r in result], [40, 50, 60, 65, 70])
        self.assertEqual([r["iv_strike"] for r in result], [101, 101, 101, 101, 101])
        self.assertEqual((result[0]["lower"], result[0]["upper"], result[0]["move_pct"]), (88.53, 111.47, 11.47))
        exact = await expected_moves(SimpleNamespace(get=get), "TEST", NOW, selected)
        self.assertEqual([(row["days"], row["expiry"], row["iv_pct"]) for row in exact],
                         [(409, selected.isoformat(), 80)])
        self.assertEqual(await expected_moves(SimpleNamespace(get=get), "TEST", NOW, selected + timedelta(days=1)), [])


    async def test_suppresses_ranges_for_stale_underlying(self):
        async def get(path, args):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100, "trade_date": 1}}}
            return {"expirations": {"date": "2027-01-06"}}

        self.assertEqual(await expected_moves(SimpleNamespace(get=get), "TEST", NOW), [])

    async def test_saved_call_mid_provides_exact_expiry_range_without_a_put(self):
        expiry = NOW.date() + timedelta(days=190)
        call = {"option_type": "call", "strike": 3, "contract_size": 100,
                "bid": .70, "ask": 1.10, "bid_date": STAMP, "ask_date": STAMP}

        async def get(path, args):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 2.85, "trade_date": STAMP}}}
            if path.endswith("/expirations"):
                return {"expirations": {"date": expiry.isoformat()}}
            return {"options": {"option": call}}

        provider = SimpleNamespace(get=get)
        self.assertEqual(await expected_moves(provider, "TEST", NOW, expiry), [])
        [row] = await expected_moves(provider, "TEST", NOW, expiry, saved_strike=3)
        self.assertEqual((row["days"], row["iv_strike"], row["method"]), (190, 3, "saved_call_mid"))
        self.assertLess(row["lower"], 2.85)
        self.assertGreater(row["upper"], 2.85)
        call["greeks"] = {"mid_iv": 1.2}
        [row] = await expected_moves(provider, "TEST", NOW, expiry, saved_strike=3)
        self.assertEqual((row["method"], row["iv_pct"]), ("saved_call_iv", 120))
        call["ask_date"] = 1
        self.assertEqual(await expected_moves(provider, "TEST", NOW, expiry, saved_strike=3), [])
