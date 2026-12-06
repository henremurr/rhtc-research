from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from app.options import strategic_calendar, strategic_calendar_prediction as prediction
from app.options.dashboard_review import save


class CalendarPredictionTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = Path(directory.name) / "calendar.db"
        def connect():
            db = sqlite3.connect(database)
            db.row_factory = sqlite3.Row
            return db

        self.connect = connect
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.now = datetime(2026, 8, 9, 16, tzinfo=timezone.utc)
        self.event = {
            "title": "Consumer Price Index for July 2026", "date": "2026-08-12",
            "category": "Macro", "status": "scheduled", "feed": "BLS",
            "uid": "example", "source": "https://www.bls.gov/schedule/",
        }
        with closing(self.connect()) as db, db:
            save(db, strategic_calendar.KEY, {"events": [self.event], "feeds": {}})
        self.exclusion = self.enterContext(patch(
            "app.options.prediction_exclusions.predicate", return_value=lambda title: False
        ))
        self.poly = self.enterContext(patch("app.options.prediction_markets.latest"))
        self.kalshi = self.enterContext(patch("app.options.kalshi_ingestion.latest"))
        self.kalshi.return_value = (None, [])

    def market(self, market_id, **kwargs):
        return {
            "id": market_id, "title": "Will U.S. CPI exceed 3% in July?",
            "description": "Resolves using the July Bureau of Labor Statistics release.",
            "probabilities": {"Yes": 0.44, "No": 0.56}, "quality": "higher liquidity",
            "end_date": "2026-08-12T17:00:00+00:00",
            "observed_at": self.now.isoformat(), "slug": market_id,
        } | kwargs

    def scan(self, *markets, stamp=None, partial=False):
        return {"stamp": (stamp or self.now).isoformat(), "partial": partial}, list(markets)

    def contexts(self, *events, now=None):
        with closing(self.connect()) as db:
            prediction.enrich(db, events, now or self.now)
        return [event.get("prediction_intelligence") for event in events]

    def test_provider_observations_and_comparisons_require_both_live_leads(self):
        self.poly.return_value = self.scan(self.market("poly"))
        self.kalshi.return_value = self.scan(self.market("kalshi:cpi", probabilities={"Yes": 0.63}))
        self.assertEqual(prediction.synchronize(self.connect, self.now), 1)
        [context] = self.contexts(dict(self.event))
        self.assertEqual([m["provider"] for m in context["markets"]], ["polymarket", "kalshi"])
        self.assertEqual(context["cross_provider_comparisons"][0]["kalshi_minus_polymarket_pp"], 19)
        self.assertEqual(context["markets"][0]["url"], "https://polymarket.com/market/poly")
        self.assertEqual(self.contexts(dict(self.event), now=self.now + timedelta(hours=13)), [None])

    def test_independent_rules_and_account_scoped_events(self):
        self.poly.return_value = self.scan(self.market("poly"))
        self.kalshi.return_value = self.scan(self.market(
            "kalshi:cpi", description="Resolves using revised United States annual figures."
        ))
        prediction.synchronize(self.connect, self.now)
        personal = {**self.event, "feed": None, "status": "review target"}
        rescheduled = {**self.event, "date": "2026-08-13"}
        confirmed = {**self.event, "status": "confirmed"}
        context, *other = self.contexts(dict(self.event), personal, rescheduled, confirmed)
        self.assertEqual(other, [None, None, None])
        self.assertEqual(len(context["markets"]), 2)
        self.assertEqual(context["cross_provider_comparisons"], [])

    def test_filters_partial_stale_unrelated_and_foreign_markets(self):
        self.poly.return_value = self.scan(self.market("partial"), partial=True)
        self.kalshi.return_value = self.scan(
            self.market("kalshi:stale", observed_at=(self.now - timedelta(hours=13)).isoformat()),
            self.market("kalshi:other", title="Will US retail sales grow?"),
            self.market("kalshi:foreign", title="Will China CPI grow?", description="China NBS releases."),
            self.market("kalshi:old", end_date="2026-08-09T15:00:00Z"),
            self.market("kalshi:later", end_date="2026-09-12T17:00:00Z"),
        )
        self.assertEqual(prediction.synchronize(self.connect, self.now), 0)
        self.assertEqual(self.contexts(dict(self.event)), [None])

    def test_expected_expiration_mismatch_blocks_cross_provider_comparison(self):
        self.poly.return_value = self.scan(self.market("poly"))
        self.kalshi.return_value = self.scan(self.market(
            "kalshi:cpi", expected_expiration="2026-08-12T12:30:00Z"
        ))
        prediction.synchronize(self.connect, self.now)
        [context] = self.contexts(dict(self.event))
        self.assertEqual(len(context["markets"]), 2)
        self.assertEqual(context["cross_provider_comparisons"], [])

    def test_exclusions_apply_to_persisted_context(self):
        self.poly.return_value = self.scan(self.market("poly"))
        prediction.synchronize(self.connect, self.now)
        self.exclusion.return_value = lambda title: True
        self.assertEqual(self.contexts(dict(self.event)), [None])
