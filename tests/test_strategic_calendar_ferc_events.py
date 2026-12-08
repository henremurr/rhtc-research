from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, call

from app.options.strategic_calendar_ferc_events import (
    FERC_EVENTS_URL,
    fetch_ferc_event_calendar,
    parse_ferc_event_calendar,
)


STAMP = "2026-12-08T12:00:00+00:00"
EVENT_URL = "/news-events/events/december-17-2026-open-meeting-10082025"


def calendar_page(*rows):
    return '<table><td data-calendar-view-day="17"><ul>' + "".join(rows) + "</ul></td></table>"


def event_row(title, published_time, href=EVENT_URL):
    return f"""
    <li class="calendar-view-day__row">
       <div class="views-field-title"><a href="{href}"><a href="{href}">{title}</a></a></div>
       <div class="views-field-field-event-date-and-time"><time datetime="{published_time}">10:00</time></div>
    </li>"""


class FercMonthlyCalendarTests(TestCase):
    def test_reads_only_matching_open_meetings_and_honors_cancelled_status(self):
        body = calendar_page(
            event_row("December 17, 2026 Open Meeting (Cancelled)", "2026-12-17T10:00:00-05:00"),
            event_row("Public Scoping Session", "2026-12-02T10:00:00-05:00"),
        )
        events = parse_ferc_event_calendar(body, STAMP, 2026, 12)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["date"], "2026-12-17")
        self.assertEqual(events[0]["uid"], "ferc:2026:12")
        self.assertEqual(events[0]["status"], "cancelled")
        self.assertEqual(events[0]["source"], "https://www.ferc.gov" + EVENT_URL)

    def test_rejects_inconsistent_dates_and_untrusted_sources(self):
        for row in (
            event_row("December 17, 2026 Open Meeting", "2026-12-18T10:00:00-05:00"),
            event_row("December 17, 2026 Open Meeting", "2026-12-17T10:00:00-05:00",
                      "https://example.org/news-events/events/meeting"),
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                parse_ferc_event_calendar(calendar_page(row), STAMP, 2026, 12)


class FercMonthlyFetchTests(IsolatedAsyncioTestCase):
    async def test_fetches_current_and_following_month_at_calendar_year_boundary(self):
        december = calendar_page(event_row("December 17, 2026 Open Meeting", "2026-12-17T10:00:00-05:00"))
        january = calendar_page(event_row("January 21, 2027 Open Meeting", "2027-01-21T10:00:00-05:00"))
        fetch = AsyncMock(side_effect=[december, january])
        events = await fetch_ferc_event_calendar(STAMP, fetch)
        self.assertEqual([e["uid"] for e in events], ["ferc:2026:12", "ferc:2027:1"])
        self.assertEqual(fetch.await_args_list, [
            call(f"{FERC_EVENTS_URL}?calendar_timestamp=1796101200"),
            call(f"{FERC_EVENTS_URL}?calendar_timestamp=1798779600"),
        ])
