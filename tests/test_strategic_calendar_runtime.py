import os
import unittest
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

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
