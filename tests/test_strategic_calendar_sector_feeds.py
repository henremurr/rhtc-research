import json
from unittest import TestCase

from app.options.strategic_calendar_sector_feeds import parse_sector_feed


STAMP = "2026-12-06T19:00:00+00:00"


def nasa_card(uid, label, start, href="/event/mission-a/"):
    return f'''
    <li><a class="hds-event-item" href="{href}">
      <span class="hds-event-date" data-event-id="{uid}"
            data-event-start-date="{start}">{label}</span>
      <h3 class="hds-event-title">Test mission</h3>
      <a href="/event-type/launch-schedule/">Launch Schedule</a>
    </a></li>
    '''


def petroleum_table(*rows):
    return f'''
    <h1>Weekly Petroleum Status Report Schedule</h1>
    <p>The standard release time and day of the week will be at 10:30 a.m.
       eastern time on Wednesday with the following exceptions.</p>
    <table class="basic-table schedule"><thead><tr>
      <th>Data for the week ending</th><th>Alternate release date</th>
      <th>Release day</th><th>Release time</th><th>Holiday</th>
    </tr></thead><tbody>{"".join(rows)}</tbody></table>
    '''


def nasa_release(uid, title, excerpt, published="2026-12-04T10:22:27"):
    return {
        "id": uid,
        "date": published,
        "link": f"https://www.nasa.gov/news-release/record-{uid}/",
        "title": {"rendered": title},
        "excerpt": {"rendered": f"<p>{excerpt}</p>"},
    }


class SectorFeedTests(TestCase):
    def test_nvidia_uses_explicit_conference_date(self):
        records = parse_sector_feed("NVIDIA GTC", '''
            <meta property="og:title" content="NVIDIA GTC 2027 Is Coming to San Jose March 15–18">
            <meta name="nv-pub-date" content="2026-11-24T21:04:29.000Z">
        ''', STAMP)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["date"], "2027-03-15")
        self.assertEqual(records[0]["category"], "AI/I")
        self.assertEqual(records[0]["uid"], "gtc:2027")

    def test_nvidia_rejects_invalid_or_conflicting_date_range(self):
        for body in (
            '<meta property="og:title" content="NVIDIA GTC 2027 March 18–15">',
            '<meta property="og:title" content="NVIDIA GTC 2027 March 15–18">'
            '<meta property="og:title" content="NVIDIA GTC 2027 March 22–25">',
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_sector_feed("NVIDIA GTC", body, STAMP)

    def test_eia_applies_published_exception_to_the_same_reference_week(self):
        rows = parse_sector_feed("EIA petroleum release", petroleum_table('''
            <tr><th>January 15, 2027</th><td>January 21, 2027</td>
                <td>Thursday</td><td>12:00 p.m.</td><td>Holiday</td></tr>
        '''), STAMP)
        by_period = {row["uid"]: row for row in rows}
        self.assertEqual(by_period["wpsr:2027-01-15"]["date"], "2027-01-21")
        self.assertEqual(by_period["wpsr:2027-01-08"]["date"], "2027-01-13")
        self.assertEqual({row["category"] for row in rows}, {"EFM/I"})
        self.assertNotIn("2027-01-20", {row["date"] for row in rows})

    def test_eia_rejects_incomplete_or_inconsistent_schedules(self):
        for body in (petroleum_table(), petroleum_table('''
            <tr><th>January 15, 2027</th><td>January 21, 2027</td>
                <td>Friday</td><td>12:00 p.m.</td><td>Holiday</td></tr>
        ''')):
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_sector_feed("EIA petroleum release", body, STAMP)

    def test_nasa_uses_public_day_and_skips_placeholder_timestamps(self):
        body = nasa_card(2, "Late 2026", "2026-12-31T23:59:00-05:00")
        body += nasa_card(3, "Under Review", "2027-01-01T23:59:00-05:00")
        self.assertEqual(parse_sector_feed("NASA", body, STAMP), [])
        body += nasa_card(4, "NET Jan. 7, 2027", "2027-01-07T23:15:00-05:00")
        records = parse_sector_feed("NASA", body, STAMP)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["date"], "2027-01-07")
        self.assertEqual(records[0]["category"], "DS/I")
        self.assertEqual(records[0]["status"], "tentative")
        self.assertEqual(records[0]["source"], "https://www.nasa.gov/event/mission-a/")

    def test_nasa_rejects_invalid_source_and_date_mismatch(self):
        for body in (
            nasa_card(1, "January 1, 2027", "2027-01-02T00:00:00-05:00"),
            nasa_card(1, "January 1, 2027", "2027-01-01T00:00:00-05:00",
                      "https://example.com/event/mission-a/"),
            "<html><body>Service error</body></html>",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_sector_feed("NASA", body, STAMP)

    def test_nasa_uses_metadata_year_only_with_an_exact_visible_month_and_day(self):
        body = nasa_card(1, "NET Jan. 7", "2027-01-07T09:15:00-05:00")
        body += nasa_card(2, "Jan. 2027", "2027-01-31T23:59:00-05:00")
        records = parse_sector_feed("NASA", body, STAMP)
        self.assertEqual([row["date"] for row in records], ["2027-01-07"])

    def test_nasa_press_release_dates_the_advisory_and_the_award_announcement(self):
        briefing = nasa_release(1, "NASA, Italy to Provide Update on Moon Base Plans",
                                "NASA will host the briefing at 10 a.m. EST on Tuesday, Dec. 8. "
                                "Attendees should RSVP on Monday, Dec. 7.")
        award = nasa_release(2, "NASA Awards Moon Base Technology Projects",
                             "NASA has announced a set of awards.")
        records = parse_sector_feed("NASA press releases", json.dumps([briefing, award]), STAMP)
        by_uid = {row["uid"]: row for row in records}
        self.assertEqual(by_uid["nasa-release:1"]["date"], "2026-12-08")
        self.assertEqual(by_uid["nasa-release:1"]["status"], "tentative")
        self.assertNotIn("outcome", by_uid["nasa-release:1"])
        announcement = by_uid["nasa-release:2"]
        self.assertEqual(announcement["date"], "2026-12-04")
        self.assertEqual(announcement["status"], "confirmed")
        self.assertEqual(announcement["source"], announcement["outcome_source"])
        self.assertEqual(announcement["outcome_verified_at"], STAMP)
        self.assertNotIn("reaction_date", announcement)

    def test_nasa_press_advisory_rejects_ambiguous_or_inconsistent_dates(self):
        records = [
            nasa_release(1, "NASA to Host Moon Base Briefing",
                         "NASA will hold the update on Monday, Dec. 8."),
            nasa_release(2, "NASA to Host Moon Base Briefing",
                         "NASA will hold sessions on Tuesday, Dec. 8, and Wednesday, Dec. 9."),
            nasa_release(3, "NASA to Host Moon Base Briefing",
                         "NASA will hold the update in December."),
        ]
        self.assertEqual(parse_sector_feed("NASA press releases", json.dumps(records), STAMP), [])
