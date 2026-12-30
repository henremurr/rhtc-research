from datetime import date
from unittest import TestCase
from unittest.mock import patch

from app.options.strategic_calendar import calendar, records
from app.options.strategic_calendar_feeds import fed_seed, parse_fomc


class FomcMeetingCalendarTests(TestCase):
    def test_all_2027_meeting_days_and_projections(self):
        result = calendar(date(2026, 12, 30), [], {}, [], [], fed_seed())
        events = [e for e in result["events"] if e["date"].startswith("2027-")]
        self.assertEqual(len(events), 16)
        self.assertEqual(len({e["id"] for e in events}), 16)
        self.assertEqual([e["date"] for e in events if e["title"] == "FOMC policy decision"], [
            "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09",
            "2027-07-28", "2027-09-15", "2027-11-17",
        ])
        self.assertEqual([e["date"] for e in events if e.get("projections")], [
            "2027-03-17", "2027-06-09", "2027-09-15", "2027-11-17",
        ])
        self.assertEqual([(e["date"], e["title"]) for e in events if e["date"].startswith("2027-10")], [
            ("2027-10-26", "FOMC strategy meeting begins"), ("2027-10-27", "FOMC strategy meeting"),
        ])
        self.assertTrue(all(e["category"] == "Macro" and e["priority"] == "Critical" for e in events))

    def test_prior_year_or_superseded_cache_cannot_hide_revised_schedule(self):
        older = {"feed": "Federal Reserve FOMC", "date": "2026-12-09", "title": "FOMC policy decision"}
        outdated = {"feed": "Federal Reserve FOMC", "date": "2027-12-08", "verified_at": "2026-08-19"}
        with patch("app.options.strategic_calendar_public_feeds.nyse_snapshot", return_value=[]):
            result = records({"events": [older, outdated]})
        self.assertEqual(len([e for e in result if e["date"].startswith("2027-")]), 8)
        self.assertNotIn("2027-12-08", [e["date"] for e in result])
        self.assertEqual(result[-1]["meeting_start_date"], "2026-12-08")

    def test_live_feed_has_full_range_and_replaces_snapshot(self):
        body = "<h4>2027 FOMC Meetings</h4>" + "".join(
            f'<div class="fomc-meeting__month">{month}</div><div class="fomc-meeting__date">{days}</div>'
            for month, days in (
                ("January", "26-27"), ("March", "16-17*"), ("April", "27-28"),
                ("June", "8-9*"), ("July", "27-28"), ("September", "14-15*"),
                ("October", "26-27 Monetary Policy Strategy Meeting"), ("November", "16-17*"),
            )
        )
        live = parse_fomc(body, "2026-12-30")
        self.assertEqual(len(live), 8)
        self.assertEqual(live[1]["meeting_start_date"], "2027-03-16")
        self.assertTrue(live[1]["projections"])
        self.assertFalse(live[6]["projections"])
        with patch("app.options.strategic_calendar_public_feeds.nyse_snapshot", return_value=[]):
            result = records({"events": live})
        self.assertEqual(result, live)
        rendered = calendar(date(2026, 12, 30), [], {}, [], [], result)["events"]
        self.assertEqual(len(rendered), 16)
        self.assertEqual(len([e for e in rendered if e.get("event_type") == "fomc_opening"]), 8)
        self.assertEqual(len([e for e in rendered if e.get("source_uid")]), 8)
