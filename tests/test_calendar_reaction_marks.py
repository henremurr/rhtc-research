from contextlib import closing
from datetime import date
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from app.options import api
from app.options.calendar_reaction_marks import KEY, enrich, refresh_marks
from app.options.dashboard_review import load


class CalendarReactionMarksTest(unittest.IsolatedAsyncioTestCase):
    async def test_daily_market_moves_without_events(self):
        from app.options.calendar_reaction_marks import daily_market_moves, MARKET_START

        async def history(symbol, start, end):
            return [("2024-12-31", 100), ("2025-01-02", {"^IXIC": 99, "^GSPC": 100, "^NYA": 101}[symbol])]

        provider = AsyncMock(side_effect=history)
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"RHTC_DATA_DIR": directory}):
            for _ in range(2):
                moves = await daily_market_moves(api.connect_watchlist_db, MARKET_START, date(2025, 1, 2), provider)
                self.assertEqual(moves, {"2025-01-02": {"^IXIC": -1, "^GSPC": 0, "^NYA": 1}})
        self.assertEqual(provider.await_count, 3)

    async def test_persists_position_and_market_marks_without_overwriting(self):
        today = date(2026, 12, 7)
        events = [
            {"ticker": "PL", "date": "2026-12-04", "status": "reported"},
            {"ticker": "MU", "date": "2026-12-04", "status": "reported"},
            {"ticker": "", "date": "2026-12-04", "status": "scheduled"},
            {"ticker": "BAD", "date": "2026-12-04", "status": "cancelled"},
            {"ticker": "NEW", "date": "2026-12-07", "status": "reported"},
        ]
        price = {"PL": 101, "MU": 100, "^GSPC": 97, "^IXIC": 98, "^NYA": 99}

        async def history(symbol, start, end):
            return [("2026-12-03", 100), ("2026-12-04", price[symbol])]

        stock, indices = AsyncMock(side_effect=history), AsyncMock(side_effect=history)
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"RHTC_DATA_DIR": directory}):
            await refresh_marks(api.connect_watchlist_db, events, today, stock, indices)
            with closing(api.connect_watchlist_db()) as db:
                saved = load(db, KEY, {})
            await refresh_marks(api.connect_watchlist_db, events, today, stock, indices)
        enrich({"events": events}, saved, today)
        self.assertEqual(stock.await_count, 2)
        self.assertEqual(indices.await_count, 3)
        self.assertEqual([event.get("reaction_mark", {}).get("direction") for event in events],
                         ["positive", "neutral", "negative", None, None])
        self.assertEqual(events[2]["reaction_mark"]["change_pct"], -2)
        self.assertEqual(events[0]["reaction_mark"]["market_change_pct"], -2)
        self.assertEqual(events[0]["reaction_mark"]["relative_change_pp"], 3)
        self.assertEqual(events[2]["reaction_mark"]["session"], "2026-12-04")

    async def test_missing_index_prices_do_not_create_a_neutral_mark(self):
        today = date(2026, 12, 7)
        events = [{"ticker": "", "date": "2026-12-04", "status": "reported"}]
        history = AsyncMock(return_value=[])
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"RHTC_DATA_DIR": directory}):
            await refresh_marks(api.connect_watchlist_db, events, today, history, history)
            with closing(api.connect_watchlist_db()) as db:
                enrich({"events": events}, load(db, KEY, {}), today)
        self.assertNotIn("reaction_mark", events[0])
