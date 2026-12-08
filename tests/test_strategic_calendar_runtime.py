import os
import unittest
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.testclient import TestClient

from app.options import api, strategic_calendar
from app.options.dashboard_review import load
from app.options.strategic_calendar_feeds import FEEDS, fetch_ferc_with_fallback, fetch_public_text, synchronize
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

    async def test_transport_checks_each_redirect_before_requesting(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(Mock(side_effect=[
            httpx.Response(301, headers={"Location": "/canonical"}),
            httpx.Response(200, text="official schedule"),
        ])))
        with patch("app.options.strategic_calendar_feeds.httpx.AsyncClient", return_value=client):
            self.assertEqual(await fetch_public_text("https://www.bls.gov/calendar"), "official schedule")

        respond = Mock(return_value=httpx.Response(302, headers={"Location": "https://www.bea.gov/other"}))
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch("app.options.strategic_calendar_feeds.httpx.AsyncClient", return_value=client):
            with self.assertRaisesRegex(ValueError, "allowlist"):
                await fetch_public_text("https://www.bls.gov/calendar")
        respond.assert_called_once()

    async def test_manual_refresh_respects_host_retry_after(self):
        request = httpx.Request("GET", FEEDS["NASA"])
        error = httpx.HTTPStatusError("limit", request=request, response=httpx.Response(
            429, headers={"Retry-After": "7200"}, request=request))
        def read(name):
            if name.startswith("NASA"):
                raise error
            return []

        fetch = AsyncMock(side_effect=read)
        with TemporaryDirectory() as data, patch.dict(os.environ, {"RHTC_DATA_DIR": data}):
            with patch("app.options.strategic_calendar_feeds.fetch_feed", fetch):
                first = await synchronize(force=True)
                second = await synchronize(force=True)
        self.assertEqual(first["feeds"]["NASA"]["retry_at"], second["feeds"]["NASA press releases"]["retry_at"])
        self.assertEqual(sum(call.args[0].startswith("NASA") for call in fetch.await_args_list), 1)

    async def test_ferc_monthly_fallback_respects_retry_after(self):
        stamp = "2026-12-08T00:00:00+00:00"
        request = httpx.Request("GET", FEEDS["FERC"])
        annual = AsyncMock(side_effect=[
            httpx.HTTPStatusError("denied", request=request, response=httpx.Response(403, request=request)),
            httpx.HTTPStatusError("limit", request=request, response=httpx.Response(429, request=request)),
        ])
        events = [{"uid": "ferc:2026:12", "date": "2026-12-17"}]
        with patch("app.options.strategic_calendar_feeds.fetch_ferc_schedule", annual), patch(
            "app.options.strategic_calendar_feeds.fetch_ferc_event_calendar", return_value=events
        ) as monthly:
            recovered = await fetch_ferc_with_fallback(stamp)
            self.assertEqual(recovered.events, events)
            with self.assertRaises(httpx.HTTPStatusError):
                await fetch_ferc_with_fallback(stamp)
        monthly.assert_awaited_once()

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
