from datetime import date
import unittest
from app.options.strategic_calendar import calendar, merge_feeds, records
from app.options.strategic_calendar_feeds import parse_ics

class StrategicCalendarTests(unittest.TestCase):
    def test_account_scope_and_duplicate_calls(self):
        rows = [{"symbol":"MU","peak":"AI/I","quantity":100,"account":"Fidelity IRA"}]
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


    def test_overnight_boundaries_and_holidays(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from app.options.api import _fallback_market_session
        eastern = ZoneInfo("America/New_York")
        for value, expected in (
            ("2026-12-06T20:59", "closed"),
            ("2026-12-06T21:00", "overnight"),
            ("2026-12-07T03:59", "overnight"),
            ("2026-12-07T04:00", "premarket"),
            ("2026-12-07T09:30", "open"),
            ("2026-12-07T16:00", "postmarket"),
            ("2026-12-07T20:00", "closed"),
            ("2026-12-07T21:00", "overnight"),
            ("2026-12-11T21:00", "closed"),
            ("2026-12-12T03:00", "closed"),
            ("2026-12-24T13:00", "postmarket"),
            ("2026-12-24T17:00", "closed"),
            ("2026-12-24T21:00", "closed"),
            ("2026-12-25T03:00", "closed"),
            ("2027-07-04T21:00", "closed"),
            ("2027-07-05T21:00", "overnight"),
        ):
            with self.subTest(value=value):
                self.assertEqual(_fallback_market_session(datetime.fromisoformat(value).replace(tzinfo=eastern)), expected)


    def test_exposure_aggregates_accounts_and_limits_sector(self):
        rows = [
            {"symbol":"MU","peak":"AI/I","quantity":100,"account":"Fidelity IRA"},
            {"symbol":"MU","peak":"AI/I","quantity":0},
            {"symbol":"OKLO","peak":"EFM/I","quantity":100},
        ]
        saved = [
            {"title":"Macro release","date":"2026-12-09","category":"Macro","source":"https://example.org"},
            {"title":"AI milestone","date":"2026-12-09","category":"AI/I","source":"https://example.org"},
        ]
        result = calendar(date(2026,12,6),rows,{},[],[],saved)
        events = {e["title"]:e for e in result["events"]}
        self.assertEqual(events["Macro release"]["exposure"],{"holdings":["MU"],"watchlist":["MU","OKLO"]})
        self.assertEqual(events["AI milestone"]["exposure"],{"holdings":["MU"],"watchlist":["MU"]})


    def test_live_fomc_calendar_and_snapshot_replacement(self):
        from app.options.strategic_calendar_feeds import parse_fomc
        body = "<h4>2027 FOMC Meetings</h4>" + "".join(
            f'<div class="fomc-meeting__month">{month}</div><div class="fomc-meeting__date">{days}</div>'
            "<p>Press conference recap March 17-20</p>" for month, days in (
                ("January","26-27"), ("March","16-17"), ("April","27-28"),
                ("June","8-9"), ("July","27-28"), ("September","14-15"),
                ("October","26-27 Monetary Policy Strategy Meeting"), ("November","16-17"),
            ))
        events = parse_fomc(body, "2026-12-06T00:00:00+00:00")
        self.assertEqual(len(events), 8)
        self.assertEqual(events[6]["title"], "FOMC strategy meeting")
        self.assertEqual(events[6]["date"], "2027-10-27")
        self.assertEqual([event for event in records({"events": events}) if event["feed"] != "NYSE snapshot"], events)
        with self.assertRaises(ValueError):
            parse_fomc("<h4>2027 FOMC Meetings</h4>January 26-27", "2026-12-06")


    def test_ferc_annual_schedule_and_failure_preservation(self):
        from app.options.strategic_calendar_feeds import parse_ferc
        from calendar import month_name
        source = "https://ferc.gov/news-events/news/ferc-announces-2027-commission-meeting-schedule"
        dates = " ".join(f"{month_name[m]} 21" for m in range(1,13) if m != 8)
        body = f"<p>Open meeting dates for calendar year 2027 are as follows:</p><div>{dates}</div><p>The meetings, subject to change.</p>"
        events = parse_ferc(body, "2026-12-06", 2027, source)
        self.assertEqual(len(events),11)
        self.assertTrue(all(e["category"] == "EFM/I" and e["feed"] == "FERC" for e in events))
        self.assertEqual(events[0]["date"],"2027-01-21")
        with self.assertRaises(ValueError):
            parse_ferc(body.replace("December 21",""), "2026-12-06", 2027, source)
        state = merge_feeds([], {"FERC":events}, "2026-12-06")
        failed = merge_feeds(state, {"FERC":ValueError()}, "2026-12-07")
        self.assertEqual(failed["events"], state["events"])
        self.assertEqual(failed["feeds"]["FERC"]["status"],"stale")


    def test_nrc_relevance_and_empty_calendar(self):
        from app.options.strategic_calendar_feeds import parse_nrc
        body = """<table>
        <tr><td>Tuesday, December 8, 2026 9:30 a.m.</td><td>All Employees Meeting (Public Meeting)</td></tr>
        <tr><td>Thursday, December 10, 2026 9:00 a.m.</td><td>Advanced Reactor Licensing Briefing (Public Meeting) Additional Information: test</td></tr>
        </table>"""
        events = parse_nrc(body,"2026-12-06")
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]["date"],"2026-12-10")
        self.assertEqual(events[0]["category"],"EFM/I")
        self.assertEqual(events[0]["status"],"tentative")
        self.assertEqual(events[0]["title"],"NRC: Advanced Reactor Licensing Briefing")
        self.assertEqual(parse_nrc("<p>There are no meetings scheduled for the week of December 7.</p>" * 6,"2026-12-06"),[])
        with self.assertRaises(ValueError):
            parse_nrc("<html>Service unavailable</html>","2026-12-06")


    def test_eia_explicit_schedule_and_holiday_adjustment(self):
        from app.options.strategic_calendar_feeds import parse_eia
        from calendar import month_name
        body = "<table>" + "".join(
            f"<tr><td>{month_name[m]} 2027</td><td>{m:02d}/{7 if m == 7 else 10:02d}/2027</td></tr>"
            for m in range(1, 13)
        ) + "</table>"
        events = parse_eia(body, "2026-12-06")
        self.assertEqual(len(events), 12)
        self.assertEqual(events[6]["date"], "2027-07-07")
        self.assertTrue(all(e["category"] == "EFM/I" for e in events))
        with self.assertRaises(ValueError):
            parse_eia(body.replace("12/10/2027", ""), "2026-12-06")
        with self.assertRaises(ValueError):
            parse_eia(body.replace("12/10/2027", "11/10/2027"), "2026-12-06")


    def test_doe_edf_event_filter_and_source_validation(self):
        from app.options.strategic_calendar_feeds import parse_doe
        body = """<h1>EDF Events Calendar</h1>
        <p>Starts January 12, 2027 - 9 AM</p>
        <a href="/edf/events/nuclear-financing">View Event Details for Nuclear Financing</a>
        <p>Starts January 14, 2027 - 10 AM</p>
        <a href="/edf/events/administration">View Event Details for Administration</a>
        <p>Starts January 15, 2027 - 10 AM</p>
        <a href="https://example.org/edf/events/reactor">View Event Details for Reactor Financing</a>"""
        events = parse_doe(body, "2026-12-06")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["date"], "2027-01-12")
        self.assertEqual(events[0]["category"], "EFM/I")
        self.assertEqual(events[0]["source"], "https://www.energy.gov/edf/events/nuclear-financing")
        with self.assertRaises(ValueError):
            parse_doe("<html>Service unavailable</html>", "2026-12-06")


    def test_refresh_preserves_research_and_schedule_history(self):
        original = {"uid":"cpi","feed":"BLS","date":"2026-12-10",
                    "consensus":2.8,"outcome":2.9,"probability":0.65,
                    "scenarios":["above consensus"],"reaction":{"one_day":-0.02}}
        state = {"events":[original],"feeds":{}}
        updated = {"uid":"cpi","feed":"BLS","date":"2026-12-11"}
        state = merge_feeds(state, {"BLS":[updated]}, "2026-12-07")
        event = state["events"][0]
        for field in ("consensus","outcome","probability","scenarios","reaction"):
            self.assertNotIn(field,event)
        self.assertEqual(event["schedule_history"],[{"previous_date":"2026-12-10",
            "new_date":"2026-12-11","observed_at":"2026-12-07"}])
        state = merge_feeds(state, {"BLS":[updated]}, "2026-12-08")
        self.assertEqual(len(state["events"][0]["schedule_history"]),1)
        self.assertNotIn("reaction",state["events"][0])

    def test_verified_outcome_survives_unchanged_schedule_only_refresh(self):
        original = {"uid":"fomc1","feed":"Federal Reserve FOMC","date":"2026-12-09",
                    "status":"confirmed","outcome":"Target range published",
                    "outcome_source":"https://www.federalreserve.gov/newsevents/",
                    "reaction_date":"2026-12-09","price_adjustment_verified":True,
                    "reactions_by_symbol":{"MU":{"windows":{"1":{"return_pct":1.2}}}}}
        incoming = {"uid":"fomc1","feed":"Federal Reserve FOMC","date":"2026-12-09","status":"reported"}
        state = merge_feeds({"events":[original],"feeds":{}},{"Federal Reserve FOMC":[incoming]},"2026-12-10")
        self.assertEqual(state["events"][0]["status"],"confirmed")
        self.assertEqual(state["events"][0]["outcome_source"],original["outcome_source"])
        self.assertEqual(state["events"][0]["reactions_by_symbol"],original["reactions_by_symbol"])
        changed = merge_feeds(state,{"Federal Reserve FOMC":[{**incoming,"date":"2026-12-11"}]},"2026-12-10")
        self.assertEqual(changed["events"][0]["status"],"reported")
        for field in ("outcome","outcome_source","reaction_date","price_adjustment_verified","reactions_by_symbol"):
            self.assertNotIn(field,changed["events"][0])
        cancelled = merge_feeds(state,{"Federal Reserve FOMC":[{**incoming,"status":"cancelled"}]},"2026-12-10")
        self.assertEqual(cancelled["events"][0]["status"],"cancelled")


    def test_market_reaction_observed_sessions(self):
        from app.options.strategic_calendar import market_reaction
        from datetime import timedelta
        days = [date(2026,12,7)+timedelta(days=i) for i in range(35)]
        sessions = [d for d in days if d.weekday() < 5 and d != date(2026,12,25)]
        closes = [(d.isoformat(),100+i) for i,d in enumerate(sessions)]
        result = market_reaction("2026-12-08", closes)
        self.assertEqual(result["baseline_date"],"2026-12-07")
        for n in (1,5,20):
            self.assertEqual(result["windows"][str(n)]["return_pct"],n)
            self.assertEqual(result["windows"][str(n)]["date"],sessions[n].isoformat())
        partial = market_reaction("2026-12-08",closes[:2])
        self.assertIsNone(partial["windows"]["5"])
        self.assertIsNone(partial["windows"]["20"])
        self.assertIsNone(market_reaction("2026-12-06",closes)["baseline_date"])
        with self.assertRaises(ValueError):
            market_reaction("2026-12-08",closes+[("2026-12-07",99)])
        with self.assertRaises(ValueError):
            market_reaction("2026-12-08",[("2026-12-07",0)])


    def test_calendar_tracker_proposals_scope_relevance_and_reschedule(self):
        from app.options.tracker_suggestions import calendar_proposals
        from app.options.dashboard_review import ALL
        today = date(2026,12,6)
        base = {"id":"event1","source_uid":"license-1","feed":"NRC",
                "title":"Advanced reactor licensing briefing","category":"EFM/I",
                "date":"2026-12-10","status":"tentative",
                "source":"https://www.nrc.gov/public-meetings-hearings/commission-meeting-schedule",
                "exposure":{"holdings":["OKLO"],"watchlist":["OKLO"]}}
        items = calendar_proposals([base],today,ALL)
        self.assertEqual(len(items),1)
        key, item = next(iter(items.items()))
        self.assertEqual(item["rule"]["due"],"2026-12-10")
        self.assertEqual(item["rule"]["peak"],"EFM/I")
        self.assertEqual(item["rule"]["account"],ALL)
        self.assertTrue(item["calendar"])
        revised = calendar_proposals([{**base,"date":"2026-12-12","id":"event2"}],today,ALL)
        self.assertIn(key,revised)
        self.assertEqual(revised[key]["rule"]["due"],"2026-12-12")
        scoped = calendar_proposals([base],today,"Fidelity IRA")
        self.assertEqual(len(scoped),1)
        self.assertNotIn(key,scoped)
        self.assertEqual(next(iter(scoped.values()))["rule"]["account"],"Fidelity IRA")
        for change in ({"status":"cancelled"},{"date":"2027-02-01"},
                       {"exposure":{"holdings":[],"watchlist":["OKLO"]}},
                       {"category":"Macro"},{"title":"Routine administrative meeting"},
                       {"source":"/options/"}):
            self.assertEqual(calendar_proposals([{**base,**change}],today,ALL),{})


    def test_fomc_statement_exact_date_and_target_range(self):
        from app.options.strategic_calendar_feeds import parse_fomc_statement
        body = """<h1>Federal Reserve issues FOMC statement</h1>
        <p>December 9, 2026</p>
        <p>The Committee decided to maintain the target range for the federal funds rate
        at 3½ to 3¾ percent.</p>"""
        expected = {"target_lower_pct":3.5,"target_upper_pct":3.75}
        self.assertEqual(parse_fomc_statement(body,"2026-12-09"),expected)
        self.assertEqual(parse_fomc_statement(body.replace("3½ to 3¾","3.50–3.75"),"2026-12-09"),expected)
        statement = body.replace("at 3½ to 3¾", "by 1/4 percentage point to 3-1/2 to 3-3/4")
        self.assertEqual(parse_fomc_statement(statement, "2026-12-09"), expected)
        with self.assertRaises(ValueError):
            parse_fomc_statement(body,"2026-12-10")
        with self.assertRaises(ValueError):
            parse_fomc_statement(body.replace("FOMC statement","meeting minutes"),"2026-12-09")
        with self.assertRaises(ValueError):
            parse_fomc_statement(body.replace("3½ to 3¾","4 to 3"),"2026-12-09")
        with self.assertRaises(ValueError):
            parse_fomc_statement(body + "<p>target range for the federal funds rate at 4 to 4.25 percent</p>","2026-12-09")
