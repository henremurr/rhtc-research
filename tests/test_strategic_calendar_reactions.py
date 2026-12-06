import asyncio
from contextlib import closing
from datetime import date, datetime, time, timedelta
import sqlite3
import tempfile
import unittest

import httpx

from app.options.dashboard_review import load, save
from app.options.strategic_calendar import (
    KEY, MARKET_ZONE, YahooAdjustedHistory, calendar, market_reaction, merge_feeds,
    refresh_verified_reactions,
)


def sessions(start, end):
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() < 5:
            yield day


class HistoricalReactionTests(unittest.TestCase):
    def test_benchmark_defines_shared_windows_and_exposes_gap(self):
        benchmark = [(day.isoformat(), 100 + index) for index, day in enumerate(
            sessions(date(2026, 12, 7), date(2027, 1, 8)))]
        security = [(day, 200 + index * 4) for index, (day, _) in enumerate(benchmark)]
        complete = market_reaction("2026-12-08", security, benchmark)
        self.assertEqual(complete["baseline_date"], "2026-12-07")
        self.assertEqual(complete["windows"]["5"], {
            "date": "2026-12-14", "close": 220, "return_pct": 10,
            "benchmark_return_pct": 5, "excess_return_pp": 5,
        })
        with_gap = market_reaction("2026-12-08", security[:4] + security[5:], benchmark)
        self.assertEqual(with_gap["windows"]["1"]["excess_return_pp"], 1)
        self.assertIsNone(with_gap["windows"]["5"])
        self.assertIsNone(with_gap["windows"]["20"])

    def test_refresh_verifies_occurrence_and_limits_reactions_to_account_exposure(self):
        class Provider:
            adjustment_basis = "Fixture adjusted close"

            def __init__(self):
                self.calls = []

            async def daily_history(self, symbol, start, end):
                self.calls.append(symbol)
                return [(day.isoformat(), 100 + i) for i, day in enumerate(sessions(start, end))]

        verified = {
            "feed": "NVIDIA GTC", "uid": "done", "title": "GTC keynote",
            "date": "2026-11-10", "reaction_date": "2026-11-10", "category": "AI/I",
            "status": "confirmed", "outcome": {"released": True},
            "source": "https://www.nvidia.com/gtc/", "outcome_source": "https://www.nvidia.com/gtc/",
        }
        scheduled = {**verified, "uid": "scheduled", "title": "Other event", "status": "reported"}
        state = {"events": [verified, scheduled]}
        watchlist = [
            {"symbol": "NVDA", "peak": "AI/I", "quantity": 1},
            {"symbol": "MSFT", "peak": "AI/I", "quantity": 0},
            {"symbol": "XOM", "peak": "EFM/I", "quantity": 1},
        ]
        today = date(2026, 12, 10)
        with tempfile.TemporaryDirectory() as tmp:
            def connect():
                return sqlite3.connect(f"{tmp}/watchlist.sqlite")

            with closing(connect()) as db, db:
                db.execute("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT)")
                db.row_factory = sqlite3.Row
                save(db, KEY, state)

            def database():
                db = connect()
                db.row_factory = sqlite3.Row
                return db

            provider = Provider()
            updated = asyncio.run(refresh_verified_reactions(
                database, provider, "hermetic", today, today.isoformat(), watchlist=watchlist,
            ))
            self.assertEqual(updated, 1)
            self.assertEqual(provider.calls, ["SPY", "NVDA", "MSFT"])
            with closing(database()) as db:
                saved = load(db, KEY, {})["events"]
            self.assertNotIn("reactions_by_symbol", saved[1])
            scoped = calendar(today, watchlist[:1], {}, [], [], saved)["events"]
            self.assertEqual(set(scoped[0]["reactions_by_symbol"]), {"NVDA"})
            self.assertEqual(scoped[0]["reactions_by_symbol"]["NVDA"]["benchmark"], "SPY")
            self.assertTrue(scoped[0]["reactions_by_symbol"]["NVDA"]["windows"]["20"])

    def test_outcome_details_are_bound_to_the_release_date(self):
        scheduled = {"date": "2026-12-10", "feed": "BLS", "uid": "cpi", "status": "reported"}
        evidence = {
            "status": "confirmed", "outcome": {"value": 1}, "outcome_source": "https://bls.gov",
            "outcome_verified_at": "2026-12-10T15:00Z", "outcome_checked_at": "2026-12-10T15:00Z",
            "consensus": {"value": 2}, "consensus_checked_at": "2026-12-09T15:00Z",
            "surprise": {"value": -1}, "release_time_et": "08:30", "reference_period": "2026-11",
        }
        state = {"events": [{**scheduled, **evidence}]}
        refreshed = merge_feeds(state, {"BLS": [scheduled]}, "2026-12-11")
        for field, value in evidence.items():
            self.assertEqual(refreshed["events"][0][field], value)
        revised = merge_feeds(state, {"BLS": [{**scheduled, "date": "2026-12-12"}]}, "2026-12-11")
        self.assertTrue(set(evidence).difference({"status"}).isdisjoint(revised["events"][0]))

    def test_adjusted_provider_requires_a_matching_adjusted_series(self):
        day = date(2026, 12, 8)
        timestamp = int(datetime.combine(day, time(9, 30), MARKET_ZONE).timestamp())
        payload = {"chart": {"error": None, "result": [{
            "meta": {"symbol": "NVDA", "currency": "USD", "exchangeTimezoneName": MARKET_ZONE.key,
                     "instrumentType": "EQUITY"},
            "timestamp": [timestamp],
            "indicators": {"adjclose": [{"adjclose": [10]}], "quote": [{"close": [100]}]},
        }]}}

        def respond(request):
            self.assertEqual(request.url.host, "query2.finance.yahoo.com")
            self.assertEqual(request.url.params["includeAdjustedClose"], "true")
            return httpx.Response(200, json=payload)

        async def run():
            async with YahooAdjustedHistory(httpx.MockTransport(respond)) as provider:
                self.assertEqual(await provider.daily_history("NVDA", day, day), [("2026-12-08", 10)])
                with self.assertRaises(ValueError):
                    await provider.daily_history("SPY", day, day)
                del payload["chart"]["result"][0]["indicators"]["adjclose"]
                with self.assertRaises(ValueError):
                    await provider.daily_history("NVDA", day, day)

        asyncio.run(run())
