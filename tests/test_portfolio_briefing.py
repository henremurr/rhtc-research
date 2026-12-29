import asyncio
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from app.options import edgar, intelligence_briefing, rebalance, usaspending


class PortfolioTests(unittest.TestCase):
    def test_calls(self):
        day = date(2026, 12, 29)
        row = dict(
            quantity=350,
            lt_expy="270101",
            lt_qty=1,
            lt_call=55,
            additional_calls=[dict(lt_expy="2027-02-19", lt_qty=2, lt_call=60)],
        )
        free, legs, blocked = rebalance.covered_position(row, day)
        self.assertEqual((free, len(legs), blocked), (50, 2, False))
        row["lt_qty"] = None
        self.assertTrue(rebalance.covered_position(row, day)[2])
        row["lt_expy"] = "261201"
        self.assertEqual(rebalance.covered_position(row, day)[0], 150)

    def test_snapshot(self):
        from app.options import api

        stamp = datetime.now(timezone.utc).timestamp() * 1000

        class Broker:
            def __init__(self, token):
                pass

            async def get(self, path, params):
                if path.endswith("quotes"):
                    return {"quotes": {"quote": dict(symbol="ABC", trade_date=stamp, last=50)}}
                day = params["expiration"]
                call = dict(
                    option_type="call",
                    strike=55,
                    contract_size=100,
                    root_symbol="ABC",
                    ask=2,
                    bid=1.9,
                    ask_date=stamp,
                    bid_date=stamp,
                    expiration_date=day,
                    open_interest=100,
                )
                return {
                    "options": {"option": [call, dict(call, bid_date=1), dict(call, contract_size=10)]}
                }

            async def daily_history(self, *args):
                return []

            async def close(self):
                pass

        rows = [
            dict(symbol="ABC", quantity=200, account="IRA", lt_expy="301215", lt_qty=1, lt_call=55),
            dict(symbol="ABC", quantity=400, account="Other"),
        ]
        with patch.object(api, "Tradier", Broker), patch.object(
            api, "read_watchlist", return_value=rows
        ), patch.dict(os.environ, TRADIER_API_TOKEN="mock"):
            data = asyncio.run(rebalance.snapshot(rebalance.Scan(account="IRA", days=30, candidates=[])))
            r = data["stocks"]["ABC"]
            self.assertEqual(r["free"], 100)
            self.assertEqual(len(r["calls"]), 1)
            self.assertEqual(r["recorded"][0]["ask"], 2)
            self.assertGreaterEqual(data["days"], 30)

    def test_ranking(self):
        with tempfile.TemporaryDirectory() as path, patch.dict(os.environ, RHTC_DATA_DIR=path):
            usaspending.db().close()
            c = edgar.db()
            self.addCleanup(c.close)
            c.execute("CREATE TABLE symbols(symbol,quantity,account,peak,share_price)")
            c.execute("INSERT INTO symbols VALUES('ABC',100,'IRA','AI/I',100)")
            stamp = "2026-12-27"
            for i in range(3):
                c.execute(
                    "INSERT INTO news_items(url,title,source,first_seen_at,last_seen_at) VALUES(?,?,?,?,?)",
                    (str(i), "News for $ABC", "example.org", stamp, stamp),
                )
            c.execute(
                "INSERT INTO edgar_executive VALUES(?,?,?)",
                (
                    "a",
                    "ABC",
                    json.dumps(dict(saved_at=stamp, briefing="## Takeaway\n- [positive] Good")),
                ),
            )
            periods = [
                dict(end=end, values=dict(revenue=value), tags=dict(revenue="Revenue"), filed=stamp)
                for end, value in [("2026-09-30", 70), ("2026-06-30", 100)]
            ]
            c.execute(
                "INSERT INTO edgar_financials VALUES(?,?,?)",
                ("ABC", stamp, json.dumps(dict(periods=periods))),
            )
            now = datetime(2026, 12, 29, tzinfo=timezone.utc)
            row = intelligence_briefing.build(c, now, 7)["rows"][0]
            self.assertIn("Conflict", row["kinds"])
            self.assertEqual(row["points"]["News"], 5)
            self.assertEqual(row["cost"], 10000)
            self.assertEqual(intelligence_briefing.build(c, now, 1)["rows"], [])
            periods[1]["end"] = "2026-03-31"
            self.assertFalse(list(intelligence_briefing.quarterly_signals(periods)))
