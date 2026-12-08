import os
import unittest
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from app.options import api, strategic_calendar
from app.options.dashboard_review import load
from app.options.strategic_calendar_feeds import FEEDS, fetch_public_text, synchronize
from main import app


class CalendarRefreshTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_feeds_are_throttled_even_for_manual_refresh(self):
        fetch = AsyncMock(side_effect=ValueError("Unrecognized provider response"))
        with TemporaryDirectory() as data, patch.dict(os.environ, {"RHTC_DATA_DIR": data}):
            with patch("app.options.strategic_calendar_feeds.fetch_feed", fetch):
                first = await synchronize(force=True)
                second = await synchronize(force=True)
            self.assertEqual(fetch.await_count, len(FEEDS))
            self.assertEqual(first["feeds"], second["feeds"])
            self.assertTrue(all(entry["status"] == "unavailable" for entry in first["feeds"].values()))
            with closing(api.connect_watchlist_db()) as db:
                self.assertFalse(load(db, strategic_calendar.KEY, {})["events"])

    async def test_official_transport_rejects_unconfigured_origins(self):
        with patch("app.options.strategic_calendar_feeds.httpx.AsyncClient") as client:
            for source in ("https://example.org/schedule", "http://www.bls.gov/schedule",
                           "https://reader@www.bls.gov/schedule", "https://www.bls.gov:444/schedule"):
                with self.subTest(source=source), self.assertRaises(ValueError):
                    await fetch_public_text(source)
            client.assert_not_called()


class CalendarCoverageTest(unittest.TestCase):
    def test_every_listed_calendar_has_a_sync_adapter(self):
        self.assertEqual({name for _, name, _ in strategic_calendar.SOURCES}, set(FEEDS))

    def test_nyse_published_snapshot_is_replaced_by_live_source(self):
        self.assertTrue(any(event["feed"] == "NYSE snapshot" for event in strategic_calendar.records([])))
        official = {"feed": "NYSE", "date": "2026-12-25"}
        events = strategic_calendar.records([official])
        self.assertIn(official, events)
        self.assertFalse(any(event["feed"] == "NYSE snapshot" for event in events))

    def test_partial_bls_check_preserves_last_full_schedule(self):
        release = {"feed": "BLS", "uid": "bls-annual:cpi:october-2027",
                   "title": "Consumer Price Index", "date": "2027-11-10", "consensus": {"estimate": 2.5}}
        state = strategic_calendar.merge_feeds([], {"BLS": [release]}, "2026-12-07")
        partial = strategic_calendar.PartialFeed([], "Only the subscription responded")
        state = strategic_calendar.merge_feeds(state, {"BLS": partial}, "2026-12-08")
        self.assertEqual(state["events"], [release])
        self.assertEqual(state["feeds"]["BLS"]["last_success"], "2026-12-07")
        self.assertEqual(state["feeds"]["BLS"]["status"], "partial")
        subscription = {key: value for key, value in release.items() if key != "consensus"}
        subscription["uid"] = "official-calendar-uid"
        state = strategic_calendar.merge_feeds(state, {"BLS": [subscription]}, "2026-12-09")
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["consensus"], release["consensus"])

    def test_rolling_index_does_not_erase_previously_published_deadline(self):
        publication = {"feed": "Federal Register", "uid": "notice:comments", "date": "2027-01-07"}
        stamp = "2026-12-07T10:00:00+00:00"
        state = strategic_calendar.merge_feeds([], {"Federal Register": [publication]}, stamp)
        state = strategic_calendar.merge_feeds(state, {"Federal Register": []}, stamp)
        self.assertEqual(state["events"], [publication])
        revised = {**publication, "date": "2027-01-08"}
        state = strategic_calendar.merge_feeds(state, {"Federal Register": [revised]}, stamp)
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["schedule_history"][0]["previous_date"], publication["date"])

    def test_failed_check_keeps_read_count_and_exposes_safe_reason(self):
        checked = "2026-12-07T10:00:00+00:00"
        failed = "2026-12-07T16:00:00+00:00"
        official = httpx.Request("GET", "https://www.bls.gov/schedule/news_release/bls.ics")
        error = httpx.HTTPStatusError("internal details", request=official,
                                      response=httpx.Response(403, request=official))
        state = strategic_calendar.merge_feeds([], {"BLS": []}, checked)
        state = strategic_calendar.merge_feeds(state, {"BLS": error}, failed)
        sources = {source["name"]: source for source in strategic_calendar.source_coverage(state["feeds"])}
        self.assertEqual(sources["BLS"]["coverage"], "stale")
        self.assertEqual(sources["BLS"]["last_success"], checked)
        self.assertEqual(sources["BLS"]["last_attempt"], failed)
        self.assertEqual(sources["BLS"]["reason"], "Source returned HTTP 403")
        self.assertEqual(sources["BLS"]["count"], 0)
        self.assertEqual(sources["BEA"]["coverage"], "awaiting first check")
        self.assertEqual(sources["Federal Reserve FOMC"]["coverage"], "snapshot")


class CalendarRouteTest(unittest.TestCase):
    def test_review_reads_and_refreshes_require_authentication(self):
        with patch.dict(os.environ, {"RHTC_PASSKEY_MODE": "required"}):
            client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
            for method, path in (
                ("GET", "/options/api/dashboard-review"),
                ("POST", "/options/api/dashboard-review/catalysts/refresh"),
                ("POST", "/options/api/dashboard-review/catalysts/reaction-explanation"),
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.request(method, path).status_code, 401)
