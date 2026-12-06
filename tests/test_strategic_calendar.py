from datetime import date
import unittest
from app.options.strategic_calendar import calendar, merge_feeds, records
from app.options.strategic_calendar_feeds import parse_ics

class StrategicCalendarTests(unittest.TestCase):
    def test_account_scope_and_duplicate_calls(self):
        rows = [{"symbol":"MU","peak":"AI/I","quantity":100}]
        positions = [{"ticker":"MU","saved_calls":[{"contracts":1,"expiry":"2026-12-18"},{"contracts":2,"expiry":"2026-12-18"}]}]
        result = calendar(date(2026,12,6), rows, {"MU":{"date":"2026-12-16"},"OKLO":{"date":"2026-12-17"}}, positions, [])
        self.assertEqual([e["title"] for e in result["events"]], ["MU earnings","MU covered-call expiration"])
        self.assertEqual(result["events"][0]["priority"],"Critical")

    def test_feed_parse_and_reschedule(self):
        body = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:cpi1\r\nDTSTART;TZID=America/New_York:20261210T083000\r\nSUMMARY:Consumer Price Index\r\nEND:VEVENT\r\nEND:VCALENDAR"
        initial = parse_ics(body,"BLS","2026-12-06T00:00:00+00:00")
        self.assertEqual(initial[0]["date"],"2026-12-10")
        state = merge_feeds([],{"BLS":initial},"2026-12-06T00:00:00+00:00")
        updated = parse_ics(body.replace("20261210","20261211"),"BLS","2026-12-07T00:00:00+00:00")
        state = merge_feeds(state,{"BLS":updated},"2026-12-07T00:00:00+00:00")
        self.assertEqual(len(state["events"]),1)
        self.assertEqual(state["events"][0]["date"],"2026-12-11")
        failed = merge_feeds(state,{"BLS":RuntimeError()},"2026-12-08T00:00:00+00:00")
        self.assertEqual(failed["events"],state["events"])
        self.assertEqual(failed["feeds"]["BLS"]["status"],"stale")

    def test_reject_partial_feed(self):
        with self.assertRaises(ValueError):
            parse_ics("BEGIN:VCALENDAR","BLS","2026-12-06")

    def test_fomc_strategy_meeting_is_not_policy_decision(self):
        seed = records([])
        strategy = [e for e in seed if e["date"]=="2027-10-27"]
        self.assertEqual(len(strategy),1)
        self.assertEqual(strategy[0]["title"],"FOMC strategy meeting")
