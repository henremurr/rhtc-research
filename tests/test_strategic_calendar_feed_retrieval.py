from calendar import month_name
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, call, patch

import httpx

from app.options.strategic_calendar_feeds import (
    FERC_ANNUAL_SCHEDULE,
    fetch_ferc_schedule,
    parse_ics,
)


def meeting_schedule(year):
    dates = " ".join(f"{month_name[month]} 21" for month in range(1, 13) if month != 8)
    return f"<p>Open meeting dates for calendar year {year} are as follows:</p><ul>{dates}</ul><p>The meetings, subject to change.</p>"


class FercRetrievalTests(IsolatedAsyncioTestCase):
    async def test_current_eastern_year_and_next_year(self):
        current = FERC_ANNUAL_SCHEDULE.format(2027)
        upcoming = FERC_ANNUAL_SCHEDULE.format(2028)
        with patch("app.options.strategic_calendar_feeds.fetch_public_text",
                   new_callable=AsyncMock, side_effect=[meeting_schedule(2027), meeting_schedule(2028)]) as fetch:
            events = await fetch_ferc_schedule("2028-01-01T02:00:00+00:00")
        self.assertEqual(fetch.await_args_list, [call(current), call(upcoming)])
        self.assertEqual(len(events), 22)
        self.assertEqual(events[-1]["uid"], "ferc:2028:12")
        self.assertEqual(events[-1]["source"], upcoming)

    async def test_unpublished_future_year_is_optional_but_access_failure_is_not(self):
        request = httpx.Request("GET", FERC_ANNUAL_SCHEDULE.format(2029))
        for status in (404, 503):
            error = httpx.HTTPStatusError("request failed", request=request,
                                          response=httpx.Response(status, request=request))
            with self.subTest(status=status), patch("app.options.strategic_calendar_feeds.fetch_public_text",
                                                    new_callable=AsyncMock, side_effect=[meeting_schedule(2028), error]):
                if status == 404:
                    events = await fetch_ferc_schedule("2028-03-01T12:00:00+00:00")
                    self.assertEqual(len(events), 11)
                else:
                    with self.assertRaises(httpx.HTTPStatusError):
                        await fetch_ferc_schedule("2028-03-01T12:00:00+00:00")


class IcsIntegrityTests(TestCase):
    def test_incomplete_event_and_conflicting_uid_reject_whole_refresh(self):
        cpi = "BEGIN:VEVENT\nUID:release\nDTSTART;TZID=US-Eastern:20261210T083000\nSUMMARY:Consumer Price Index\n"
        for events in (cpi, cpi + "END:VEVENT\n" + cpi.replace("20261210", "20261211") + "END:VEVENT\n"):
            with self.subTest(events=events), self.assertRaises(ValueError):
                parse_ics(f"BEGIN:VCALENDAR\n{events}END:VCALENDAR", "BLS", "2026-12-08")

    def test_ics_preserves_unfolded_summary_and_the_cancellation_flag(self):
        calendar = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:release
DTSTART;TZID=US-Eastern:20261210T083000
SUMMARY:Employment Situa
 tion
STATUS:CANCELLED
END:VEVENT
END:VCALENDAR"""
        rows = parse_ics(calendar, "BLS", "2026-12-08")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["title"], rows[0]["status"]), ("Employment Situation", "cancelled"))
