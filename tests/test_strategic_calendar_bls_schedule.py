from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock

import httpx

from app.options.strategic_calendar_bls_schedule import (
    BLS_ANNUAL_SCHEDULE,
    fetch_bls_annual_schedule,
    parse_bls_annual_schedule,
    supplement_bls_schedule,
)


STAMP = "2026-12-08T12:00:00+00:00"


def release(title, period, date):
    return f"""
    <tr class="release-list-even-row">
      <td class="date-cell"><p>{date}</p></td>
      <td class="time-cell"><p>8:30 AM</p></td>
      <td class="desc-cell"><p><strong>{title}</strong> {period}</p></td>
    </tr>"""


def annual_page(year, rows):
    return f'<title>Schedule of Selected Releases {year}</title><table>{rows}</table>'


class BlsAnnualScheduleTests(TestCase):
    def test_official_dates_and_uids_follow_the_reference_period(self):
        january = release("Consumer Price Index", "for December 2026", "Wednesday, January 13, 2027")
        veterans = release("Employment Situation of Veterans", "for Annual 2026", "Wednesday, January 13, 2027")
        rows = parse_bls_annual_schedule(annual_page(2027, january + veterans), 2027, STAMP)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["date"], "2027-01-13")
        self.assertEqual(row["uid"], "bls-annual:cpi:december-2026")
        self.assertEqual(row["source"], BLS_ANNUAL_SCHEDULE.format(year=2027))

    def test_conflicting_and_invalid_annual_rows_reject_feed(self):
        january = release("Consumer Price Index", "for December 2026", "Wednesday, January 13, 2027")
        for other in (
            january.replace("Wednesday, January 13", "Thursday, January 14"),
            january.replace("Wednesday, January 13", "Thursday, January 13"),
        ):
            with self.subTest(other=other), self.assertRaises(ValueError):
                parse_bls_annual_schedule(annual_page(2027, january + other), 2027, STAMP)

    def test_calendar_extends_each_release_series_without_replacing_ics_identity(self):
        cpi = release("Consumer Price Index", "for December 2026", "Wednesday, January 13, 2027")
        ppi = release("Producer Price Index", "for December 2026", "Thursday, January 14, 2027")
        annual = parse_bls_annual_schedule(annual_page(2027, cpi + ppi), 2027, STAMP)
        existing = [{"uid": "cpi-ics", "title": "Consumer Price Index", "date": "2027-01-13"}]
        combined = supplement_bls_schedule(existing, annual)
        self.assertEqual([row["uid"] for row in combined], ["cpi-ics", "bls-annual:ppi:december-2026"])


class BlsAnnualFetchTests(IsolatedAsyncioTestCase):
    async def test_unpublished_year_preserves_the_current_official_table(self):
        current = annual_page(2026, release(
            "Consumer Price Index", "for November 2026", "Thursday, December 10, 2026",
        ))
        upcoming = BLS_ANNUAL_SCHEDULE.format(year=2027)
        missing = httpx.HTTPStatusError("unpublished year", request=httpx.Request("GET", upcoming),
                                        response=httpx.Response(404))
        fetch = AsyncMock(side_effect=[current, missing])
        rows = await fetch_bls_annual_schedule(STAMP, fetch)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-12-10")
        self.assertEqual(fetch.await_args.args, (upcoming,))
