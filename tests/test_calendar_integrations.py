import os
import json
from contextlib import closing
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Response

from app.options import api, dashboard_review, forward_intelligence, strategic_calendar, tracker_suggestions
from app.options.ask_three_peaks import DashboardContext, collect_evidence


class CalendarIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"RHTC_DATA_DIR": directory}))
        self.rows = [
            {"symbol": "NVDA", "peak": "AI/I", "account": "Fidelity IRA", "quantity": 12, "additional_calls": []},
            {"symbol": "AVGO", "peak": "AI/I", "account": "Fidelity Brokerage", "quantity": 30, "additional_calls": []},
        ]
        self.enterContext(patch.object(api, "read_watchlist", return_value=self.rows))
        self.today = datetime.now(ZoneInfo("America/Los_Angeles")).date()

    def event(self, uid, offset, **changes):
        return {
            "feed": "NVIDIA GTC",
            "uid": uid,
            "title": uid,
            "category": "AI/I",
            "status": "scheduled",
            "date": (self.today + timedelta(days=offset)).isoformat(),
            "source": "https://www.nvidia.com/gtc/",
        } | changes

    def save_events(self, *events):
        with closing(api.connect_watchlist_db()) as db, db:
            dashboard_review.save(db, strategic_calendar.KEY, {"events": events, "feeds": {}})

    def test_interactive_calendar_filters_and_tracking_use_the_selected_account(self):
        self.save_events(self.event("IRA catalyst", 3, ticker="NVDA"),
                         self.event("Brokerage catalyst", 4, ticker="AVGO"))
        response = Response()
        events = dashboard_review.dashboard_review(response, "Fidelity IRA", calendar_only=True)["catalysts"]["events"]
        event = next(event for event in events if event["title"] == "IRA catalyst")
        self.assertNotIn("Brokerage catalyst", {event["title"] for event in events})
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        data = dashboard_review.WatchSuggestion(text="Untrusted display title", catalyst_id=event["id"],
                                                  context=DashboardContext(account="Fidelity Brokerage"))
        with self.assertRaises(HTTPException) as invalid:
            dashboard_review.add_watch_suggestion(data)
        self.assertEqual(invalid.exception.status_code, 404)
        data.context = DashboardContext(account="Fidelity IRA")
        first = dashboard_review.add_watch_suggestion(data)
        self.assertEqual(first, dashboard_review.add_watch_suggestion(data))
        with closing(api.connect_watchlist_db()) as db:
            rule = dashboard_review.load(db, "dashboard_suggestions_v1", {})[first["id"]]["rule"]
            self.assertEqual(rule["title"], "Monitor IRA catalyst")
            self.assertEqual(rule["due"], event["date"])
            self.assertEqual(rule["account"], "Fidelity IRA")
            self.assertEqual(dashboard_review.load(db, "dashboard_rules_v1", {}), {})

    def test_position_refresh_rebuilds_decisions_from_latest_saved_calls(self):
        expiry = (self.today + timedelta(days=30)).isoformat()
        self.rows[0].update(lt_call="120", lt_expy=expiry, lt_qty=1)
        before = dashboard_review.dashboard_review(Response(), "Fidelity IRA", positions_only=True)
        self.assertEqual([(item["ticker"], item["call"]["strike"]) for item in before["decisions"]], [("NVDA", 120)])
        self.rows[0].update(lt_call="", lt_expy="", lt_qty=None)
        after = dashboard_review.dashboard_review(Response(), "Fidelity IRA", positions_only=True)
        self.assertEqual(after["decisions"], [])
        self.assertFalse(any(event["title"] == "NVDA covered-call expiration" for event in after["catalysts"]["events"]))

    def test_earnings_context_requires_a_matching_ticker_and_date(self):
        day = (self.today - timedelta(days=1)).isoformat()
        release = {"date": day, "eps_actual": 0.35, "eps_estimate": 0.3, "hour": "amc"}
        with closing(api.connect_watchlist_db()) as db, db:
            db.execute("INSERT INTO ticker_earnings(symbol,prior_json,next_json,updated_at) VALUES (?,?,?,?)",
                       ("NVDA", json.dumps(release), json.dumps({"date": day}), day))
            db.execute("INSERT INTO ticker_earnings(symbol,prior_json,next_json,updated_at) VALUES (?,?,?,?)",
                       ("AVGO", json.dumps({**release, "date": self.today.isoformat()}), json.dumps({"date": day}), day))
        result = dashboard_review.dashboard_review(Response(), calendar_only=True)["catalysts"]
        events = {event["ticker"]: event for event in result["events"] if event["ticker"]}
        self.assertEqual(events["NVDA"]["earnings_context"], release)
        self.assertNotIn("earnings_context", events["AVGO"])

    def test_ask_respects_account_and_date_and_cites_the_outcome(self):
        outcome_url = "https://www.nvidia.com/en-us/events/"
        past = self.event("official outcome", -2, status="confirmed",
                          outcome={"announced": "test"}, outcome_source=outcome_url,
                          reactions_by_symbol={"NVDA": {"return_pct": 1}, "AVGO": {"return_pct": 8}})
        other_account = self.event("portfolio event outside account", -1, ticker="AVGO")
        outside_window = self.event("event outside review window", -14)
        self.save_events(past, other_account, outside_window)
        context = DashboardContext(account="Fidelity IRA", tickers=["NVDA"],
                                   start=self.today - timedelta(days=4), through=self.today)
        with patch("app.options.prediction_markets.research_context", return_value={"selected": []}):
            evidence, _ = collect_evidence("What happened in AI/I?", [], context)
        calendar = [record for record in evidence if record["kind"] in {"Strategic calendar", "Strategic calendar history"}]
        self.assertEqual([record["title"] for record in calendar], ["official outcome"])
        self.assertEqual(calendar[0]["url"], outcome_url)
        self.assertIn("NVDA", calendar[0]["detail"])
        self.assertNotIn("AVGO", calendar[0]["detail"])

    def test_forward_retains_timed_calendar_on_missing_prediction_snapshots(self):
        within = self.event("AI infrastructure GTC keynote", 3)
        beyond = self.event("GTC conference beyond expiry", 14)
        foreign = self.event("different sector", 2, category="DS/I")
        self.save_events(within, beyond, foreign)
        expiry = (self.today + timedelta(days=7)).isoformat()
        with patch.object(forward_intelligence, "ticker_prediction_context",
                          return_value={"status": "no fresh completed scan", "selected": []}):
            result = forward_intelligence.ticker_context("NVDA", "call", expiry)
        self.assertEqual(result["selected"], [])
        self.assertEqual(result["strategic_calendar"]["status"], "available")
        self.assertEqual([item["title"] for item in result["strategic_calendar"]["events"]
                          if item["category"] != "Macro"], [within["title"]])
        self.assertNotIn("Fidelity", str(result))
        self.assertIsNone(forward_intelligence.assess_fis_candidate("NVDA", {}, result, []))

    def test_tracker_rechecks_the_date_before_creating_a_rule(self):
        upcoming = self.event("GTC keynote", 3)
        self.save_events(upcoming)
        with closing(api.connect_watchlist_db()) as db, db:
            events = strategic_calendar.calendar(self.today, self.rows[:1], {}, [], [], [upcoming])["events"]
            account = "Fidelity IRA"
            proposals = tracker_suggestions.calendar_proposals(events, self.today, account)
            item_id, proposal = next(iter(proposals.items()))
            self.assertEqual(proposal["rule"]["account"], account)
            self.assertEqual(proposal["calendar_event"]["source_uid"], upcoming["uid"])
            tracker_suggestions.inbox(db, proposals, account, {"NVDA"}, [], self.today)
            self.assertEqual(dashboard_review.load(db, "dashboard_rules_v1", {}), {})

        self.save_events(upcoming | {"date": (self.today + timedelta(days=5)).isoformat()})
        with closing(api.connect_watchlist_db()) as db, self.assertRaises(HTTPException) as error:
            tracker_suggestions.resolve(db, item_id, "confirm", self.today)
        self.assertEqual(error.exception.status_code, 409)
        self.save_events(upcoming)
        with closing(api.connect_watchlist_db()) as db, db:
            tracker_suggestions.resolve(db, item_id, "confirm", self.today)
            rules = list(dashboard_review.load(db, "dashboard_rules_v1", {}).values())
            self.assertEqual(rules[0]["calendar_event"]["source_uid"], upcoming["uid"])
            self.assertEqual(tracker_suggestions.calendar_proposals(events, self.today, account, rules=rules), {})

    def test_ask_tracker_draft_uses_symbols_in_its_selected_account(self):
        request = SimpleNamespace(text="NVDA and AVGO monitoring",
                                  context=DashboardContext(account="Fidelity IRA"),
                                  sources=[])
        with closing(api.connect_watchlist_db()) as db, db:
            item = tracker_suggestions.add_from_research(db, request, self.rows, self.today)
            draft = dashboard_review.load(db, "dashboard_suggestions_v1", {})[item["id"]]
            self.assertEqual(draft["rule"]["account"], "Fidelity IRA")
            self.assertEqual(draft["rule"]["ticker"], "NVDA")
            self.assertEqual(draft["research"]["tickers"], ["NVDA"])
