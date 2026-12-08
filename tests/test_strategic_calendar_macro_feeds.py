import json
import unittest

from app.options.strategic_calendar_macro_feeds import parse_macro_feed


STAMP = "2026-12-08T12:00:00+00:00"


class MacroScheduleTest(unittest.TestCase):
    def test_fed_material_releases_and_undated_rows(self):
        doc = {
            "events": [
                {"title": "G.17 - Industrial Production and Capacity Utilization",
                 "time": "9:15 a.m.", "month": "2026-12", "days": "16", "type": "Stat"},
                {"title": "H.8 - Assets and Liabilities of Commercial Banks in the U.S.",
                 "time": "4:15 p.m.", "month": "2026-12", "days": "4, 11, 18, 24", "type": "Stat"},
                {"title": "G.19 - Consumer Credit", "month": "", "days": "", "type": "events"},
                {"title": "CP - Commercial Paper", "month": "2026-12", "days": "11", "type": "Stat"},
                {},
            ],
            "announcement": [{}],
        }
        result = parse_macro_feed("Federal Reserve releases", json.dumps(doc), STAMP)
        self.assertEqual(len(result), 5)
        self.assertEqual(result[0]["date"], "2026-12-16")
        self.assertEqual(result[0]["uid"], "fed-stat:G.17:2026-12")
        self.assertEqual(result[-1]["date"], "2026-12-24")

    def test_fed_does_not_publish_truncated_or_stale_data(self):
        for days in ("4", "99", ""):
            doc = {"events": [{"title": "G.17 - Industrial Production and Capacity Utilization",
                               "month": "2026-12", "days": days, "type": "Stat"}]}
            with self.assertRaises(ValueError):
                parse_macro_feed("Federal Reserve releases", json.dumps(doc), STAMP)

    def test_treasury_uses_auction_date_and_distinguishes_reopenings(self):
        bond = {"cusip": "912810SF6", "securityType": "Bond", "securityTerm": "29-Year 10-Month",
                "auctionDate": "2026-12-09T00:00:00", "issueDate": "2026-12-15T00:00:00"}
        second = {**bond, "auctionDate": "2027-01-13T00:00:00", "issueDate": "2027-01-15T00:00:00"}
        result = parse_macro_feed("Treasury auctions", json.dumps([bond, second]), STAMP)
        self.assertEqual(result[0]["date"], "2026-12-09")
        self.assertNotEqual(result[0]["uid"], result[1]["uid"])

    def test_ecb_uses_decision_day_and_ignores_non_policy_meetings(self):
        body = """<h1>Governing Council meetings</h1><h2>2026</h2>
        <dl><dt>16-17 December 2026</dt>
        <dd>Governing Council of the ECB: monetary policy meeting in Frankfurt</dd>
        <dt>17 December 2026</dt><dd>Press conference following the Governing Council meeting of the ECB</dd>
        <dt>3 December 2026</dt><dd>Governing Council of the ECB: non-monetary policy meeting</dd></dl>"""
        self.assertEqual([row["date"] for row in parse_macro_feed("ECB", body, STAMP)], ["2026-12-17"])

    def test_ecb_uses_last_day_of_explicit_policy_range_without_conference_listing(self):
        body = """<h1>Governing Council meetings</h1><h2>2027</h2>
        <dl><dt>20-21 January 2027</dt>
        <dd>Governing Council of the ECB: monetary policy meeting in Frankfurt</dd>
        <dt>10-11 February 2027</dt>
        <dd>Governing Council of the ECB: non-monetary policy meeting in Frankfurt</dd>
        <dt>31 March – 1 April 2027</dt>
        <dd>Governing Council of the ECB: monetary policy meeting in Frankfurt</dd></dl>"""
        self.assertEqual(
            [row["date"] for row in parse_macro_feed("ECB", body, STAMP)],
            ["2027-01-21", "2027-04-01"],
        )

    def test_boj_uses_meeting_close_and_excludes_minutes_and_summary_dates(self):
        body = """<h1>Schedule of Monetary Policy Meetings</h1><h2>2026</h2>
        <table><tr><th>Meeting Dates</th><th>Summary of Opinions</th><th>Minutes</th></tr>
        <tr><td>December 17 (Thu.) and 18 (Fri.)</td><td>December 28, 2026</td><td>January 27, 2027</td></tr>
        </table>"""
        self.assertEqual([row["date"] for row in parse_macro_feed("Bank of Japan", body, STAMP)],
                         ["2026-12-18"])

    def test_boe_uses_full_dates_and_marks_provisional_schedule(self):
        body = """<h1>Upcoming MPC dates</h1>
        <h2>2026 confirmed dates</h2>
        <p>Thursday 17 December 2026: Monetary Policy Summary and minutes</p>
        <h2>2027 provisional dates</h2>
        <ul><li>Thursday 4 February</li></ul>
        <h2>Other meetings</h2><p>Thursday 25 February</p>"""
        result = parse_macro_feed("Bank of England", body, STAMP)
        self.assertEqual([(row["date"], row["status"]) for row in result],
                         [("2026-12-17", "scheduled"), ("2027-02-04", "tentative")])

    def test_ism_distinguishes_release_days_from_table_columns(self):
        body = """<h1>ISM PMI Release Dates</h1><h2>2027</h2>
        <table><tr><th>Month</th><th>Manufacturing PMI®</th><th>Services PMI®</th></tr>
        <tr><td>January</td><td>January 4</td><td>January 6</td></tr></table>"""
        result = parse_macro_feed("ISM", body, STAMP)
        self.assertEqual([(row["date"], row["title"]) for row in result],
                         [("2027-01-04", "ISM Manufacturing PMI"), ("2027-01-06", "ISM Services PMI")])

    def test_html_adapters_reject_unrecognized_pages(self):
        for source in ("ISM", "ECB", "Bank of Japan", "Bank of England"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                parse_macro_feed(source, "<html><main>Service unavailable</main></html>", STAMP)
