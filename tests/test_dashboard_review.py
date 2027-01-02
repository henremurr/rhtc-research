import csv
from contextlib import closing
from datetime import datetime, timedelta, timezone
import io
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.options import api, news
from app.options.ask_three_peaks import DashboardContext, collect_evidence
from app.options.dashboard_review import PACIFIC
from app.options.trading_import import HEADERS, import_history
from main import app


PATH = "/options/api/dashboard-review"


class DashboardReviewTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"RHTC_DATA_DIR": directory, "RHTC_PASSKEY_MODE": "required"}))
        self.client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        self.enterContext(patch("app.options.api.dashboard_authenticated", return_value=True))
        self.predictions = self.enterContext(patch("app.options.prediction_markets.research_context", return_value={}))
        today = datetime.now(PACIFIC).date()
        self.earnings = (today + timedelta(days=7)).isoformat()
        self.expiry = today + timedelta(days=18)
        with closing(api.connect_watchlist_db()) as db, db:
            db.execute("DELETE FROM symbols")
            db.execute("""INSERT INTO symbols(position,symbol,peak,quantity,share_price,account,
                          stock_score,call_score,lt_call,lt_expy,lt_qty,lt_premium)
                          VALUES (1,'OKLO','EFM/I',100,40,'Fidelity Brokerage',3,2,'$50',?,1,200)""",
                       (self.expiry.strftime("%y%m%d"),))
            db.execute("""INSERT INTO symbols(position,symbol,peak,quantity,share_price,account)
                          VALUES (2,'MU','AI/I',100,90,'Fidelity IRA')""")
            db.execute("INSERT INTO ticker_earnings(symbol,next_json,updated_at) VALUES (?,?,?)",
                       ("OKLO", json.dumps({"date": self.earnings}), datetime.now(timezone.utc).isoformat()))

    def test_remove_generated_event(self):
        def events():
            return self.get_review()["catalysts"]["events"]

        original = events()
        event = next(e for e in original if e["title"] == "OKLO earnings")
        url = PATH + "/catalysts/" + event["id"] + "/dismiss"
        for _ in range(2):
            self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual([e["id"] for e in events()], [e["id"] for e in original if e != event])
        with closing(api.connect_watchlist_db()) as db:
            self.assertIn(self.earnings, db.execute("SELECT next_json FROM ticker_earnings WHERE symbol='OKLO'").fetchone()[0])

    def test_manual_calendar_event(self):
        url = PATH + "/catalysts/manual"
        for day, text in [("2026-02-29", "Invalid"), ("2026-12-30", "  ")]:
            self.assertEqual(self.client.post(url, json={"day": day, "text": text}).status_code, 422)
        data = {"day": "2028-02-29", "text": "  Review <NET>  "}
        saved = self.client.post(url, json=data).json()
        self.assertEqual(saved["date"], data["day"])
        self.assertEqual(saved["title"], "Review <NET>")
        self.assertEqual(self.get_review("Fidelity IRA")["catalysts"]["manual_events"], [saved])
        target = url + "/" + saved["id"]
        change = {"day": "2028-03-01", "text": "Updated"}
        self.assertEqual(self.client.put(target, json=change).status_code, 200)
        self.assertEqual(self.client.put(target, json=dict(change, text=" ")).status_code, 422)
        self.assertEqual(self.get_review()["catalysts"]["manual_events"],
                         [dict(saved, date=change["day"], title="Updated")])
        self.assertEqual(self.client.delete(target).status_code, 200)
        self.assertEqual(self.client.put(target, json=change).status_code, 404)
        self.assertEqual(self.get_review()["catalysts"]["manual_events"], [])

    def get_review(self, account="Fidelity Brokerage"):
        response = self.client.get(PATH, params={"account": account})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("no-store", response.headers["cache-control"])
        return response.json()

    def mark(self, data, account="Fidelity Brokerage"):
        return self.client.post(PATH + "/checkpoint", params={
            "account": account, "through": data["as_of"], "revision": data["revision"]
        })

    def test_recommended_trade_preview_returns_private_printable_pdf(self):
        snapshot = {
            "subtitle": "Fidelity Brokerage · AAOI",
            "sections": [
                {"title": "Recommended action", "items": ["Buy to close two calls", "Sell to open two calls"]},
                {"title": "Cash now", "items": ["Net roll credit $520.00"]},
                {"title": "Stock −20% · Per share", "items": ["Not assigned"]},
            ],
        }
        response = self.client.post(PATH + "/recommended-trade/pdf", json=snapshot)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(response.headers["content-disposition"].startswith("inline;"))
        pdf = PdfReader(io.BytesIO(response.content))
        content = pdf.pages[0].extract_text()
        for line in ("Fidelity Brokerage", "Buy to close two calls", "Net roll credit $520.00",
                     "Stock -20%", "Not assigned"):
            self.assertIn(line, content)
        with patch("app.options.api.dashboard_authenticated", return_value=False):
            blocked = self.client.post(PATH + "/recommended-trade/pdf", json=snapshot)
        self.assertEqual(blocked.status_code, 401)

    def test_dismiss_decision_persists_without_removing_the_call(self):
        account = "Fidelity Brokerage"
        before = self.get_review(account)
        decision = next(item for item in before["decisions"] if item["call"])
        dismiss = PATH + f"/decisions/{decision['id']}/dismiss"
        for _ in range(2):
            response = self.client.post(dismiss)
            self.assertEqual(response.status_code, 200, response.text)
        for scope in (account, "All Accounts"):
            for params in ({"account": scope}, {"account": scope, "positions_only": "true"}):
                response = self.client.get(PATH, params=params)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(decision["id"], [item["id"] for item in response.json()["decisions"]])
        after = self.get_review(account)
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["catalysts"]["events"], before["catalysts"]["events"])

    def test_account_review_keeps_checkpoint_and_records_milestone_revision(self):
        rule = {"account": "Fidelity Brokerage", "ticker": "OKLO", "peak": "EFM/I",
                "title": "Aurora milestone", "window": "Q1", "confirms": "Published decision",
                "capture": 75, "source": "https://example.com/aurora"}
        saved = self.client.put(PATH + "/rules/new", json=rule)
        self.assertEqual(saved.status_code, 200)
        first = self.get_review()
        self.assertEqual(first["decisions"][0]["title"], "Earnings before expiry")
        self.assertEqual(first["decisions"][0]["call"]["target"], 75)
        self.assertEqual(first["financing"]["brokerage_cost_basis"], 4000)
        self.assertEqual(self.mark(first).status_code, 200)
        changed = self.client.put(PATH + "/rules/" + saved.json()["id"], json={**rule, "window": "Q2"})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.mark(first).status_code, 409)
        next_review = self.get_review()
        self.assertIn("Q1 → Q2", next_review["changes"][0]["why"])
        self.assertIsNone(self.get_review("Fidelity IRA")["reviewed_at"])
        self.assertEqual(self.get_review("Fidelity IRA")["rules"], [])
        self.assertEqual(self.mark(next_review).status_code, 200)
        self.assertFalse(self.get_review()["changes"])

    def test_news_and_prediction_changes_match_the_selected_account(self):
        recent = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
        with closing(news.connect_db()) as db, db:
            db.executemany("""INSERT INTO news_items(url,title,source,published_at,first_seen_at,last_seen_at,peak,relevance_score)
                              VALUES (?, ?, 'Example', ?, ?, ?, ?, 5)""", [
                ("https://example.com/oklo", "OKLO announces a milestone", recent, recent, recent, "EFM/I"),
                ("https://example.com/mu", "Micron ($MU) releases guidance", recent, recent, recent, "AI/I"),
            ])
        self.predictions.return_value = {"selected": [{
            "snapshot_as_of": recent, "title": "OKLO related contract", "topics": ["EFM/I"],
            "watchlist_matches": ["OKLO"], "provider": "kalshi", "changes_pp": {"1": {"yes": 6.5, "no": -6.5}}
        }]}
        self.assertEqual({item["title"] for item in self.get_review()["changes"]},
                         {"OKLO announces a milestone", "OKLO related contract"})
        self.assertEqual([item["title"] for item in self.get_review("Fidelity IRA")["changes"]],
                         ["Micron ($MU) releases guidance"])

    def test_finance_uses_matched_lot_gain_and_signed_margin_charge(self):
        today = datetime.now(PACIFIC).strftime("%m/%d/%Y")
        payload = io.StringIO()
        writer = csv.writer(payload)
        writer.writerow(HEADERS)
        writer.writerows([
            [today, "YOU SOLD", "OKLO271217C50", "CALL", "", "", "1", "", "", "", "200", "1,250.00", ""],
            [today, "YOU BOUGHT", "OKLO271217C50", "CALL", "", "", "1", "", "", "", "-30", "1,220.00", ""],
            [today, "MARGIN INTEREST", "", "", "", "", "", "", "", "", "-9.00", "1,211.00", ""],
        ])
        import_history(api.watchlist_db_path(), "Fidelity Brokerage", payload.getvalue().encode())
        first = self.get_review()["financing"]["accounts"][0]
        self.assertEqual((first["option_income"], first["margin_cost"], first["cash"], first["net"]),
                         (170, 9, 1211, 161))
        evidence, _ = collect_evidence("What changed?", [], DashboardContext(account="Fidelity IRA", tickers=["MU"]))
        self.assertFalse(any("OKLO" in row["detail"] for row in evidence if row["kind"] == "Holdings"))

    def test_buying_power_uses_cash_quantity_times_recorded_price_per_account(self):
        with closing(api.connect_watchlist_db()) as db, db:
            db.executemany(
                "INSERT INTO symbols(position,symbol,peak,quantity,share_price,account) VALUES (?,'CASH','Other',?,?,?)",
                [(3, 250, 1.01, "Fidelity Brokerage"), (4, 0, 1, "Fidelity IRA"),
                 (5, 400, None, "Vanguard 401k"), (6, 150, 1, None)],
            )
        finance = self.get_review("All Accounts")["financing"]
        by_account = {row["account"]: row["buying_power"] for row in finance["accounts"]}
        self.assertEqual(by_account["Fidelity Brokerage"], 252.50)
        self.assertEqual(by_account["Fidelity IRA"], 0)
        self.assertIsNone(by_account["Vanguard 401k"])
        self.assertEqual(finance["brokerage_cost_basis"], 4000)
        refreshed = self.client.get(PATH, params={"account": "Fidelity IRA", "positions_only": "true"})
        self.assertEqual(refreshed.json()["buying_power"], {"Fidelity IRA": 0})

    def test_call_quote_uses_exact_contract_and_bid_minus_ask(self):
        replacement = self.expiry + timedelta(days=7)
        provider = AsyncMock()
        provider.get.side_effect = [
            {"options": {"option": [
                {"option_type": "call", "strike": 50, "contract_size": 10, "ask": 0.01},
                {"option_type": "call", "strike": 50, "contract_size": 100, "ask": 0.45},
            ]}},
            {"options": {"option": {"option_type": "call", "strike": 55, "contract_size": 100, "bid": 1.2}}},
            {"quotes": {"quote": {"last": 51}}},
        ]
        with patch("app.options.api.Tradier", return_value=provider), patch.dict("os.environ", {"TRADIER_API_TOKEN": "fixture"}):
            response = self.client.get(PATH + "/call/OKLO", params={
                "expiry": self.expiry, "strike": 50, "roll_expiry": replacement, "roll_strike": 55
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["net_per_share"], 0.75)

    def test_call_comparison_selects_shorter_expiry_and_keeps_the_strike_floor(self):
        today = datetime.now(PACIFIC).date()
        expiry = today + timedelta(days=60)
        weekly = today + timedelta(days=7)
        later = expiry + timedelta(days=21)
        provider = AsyncMock()
        provider.get.side_effect = [
            {"options": {"option": {"option_type": "call", "strike": 50, "contract_size": 100, "ask": 0.5}}},
            {"quotes": {"quote": {"last": 51, "bid": 50.9, "bid_date": 1796700000000}}},
            {"expirations": {"date": [str(expiry), str(weekly), str(later)]}},
            {"options": {"option": [
                {"option_type": "call", "strike": 45, "contract_size": 100, "bid": 2, "ask": 2.1},
                {"option_type": "call", "strike": 50, "contract_size": 100, "bid": 0.7, "ask": 0.8},
                {"option_type": "call", "strike": 55, "contract_size": 100, "bid": 2, "ask": 1},
            ]}},
            {"options": {"option": {"option_type": "call", "strike": 55, "contract_size": 100, "bid": 1.6, "ask": 1.7}}},
        ]
        with patch("app.options.api.Tradier", return_value=provider), patch.dict("os.environ", {"TRADIER_API_TOKEN": "fixture"}):
            response = self.client.get(PATH + "/call/OKLO", params={
                "expiry": expiry, "strike": 50, "alternatives": "true"
            })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["stock_bid"], 50.9)
        self.assertEqual([(row["expiry"], row["strike"], row["net_per_share"]) for row in data["alternatives"]],
                         [(str(weekly), 50, 0.2), (str(later), 55, 1.1)])

    def test_suggestions_can_be_deferred_denied_or_confirmed(self):
        from app.options.dashboard_review import load, save

        recent = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
        with closing(news.connect_db()) as db, db:
            db.execute("""INSERT INTO news_items(url,title,source,published_at,first_seen_at,last_seen_at,peak,relevance_score)
                          VALUES ('https://example.com/permit','OKLO reports permit approval','Example',?,?,?,'EFM/I',5)""",
                       (recent, recent, recent))
        review = self.get_review()
        capture = next(item for item in review["suggestions"] if item["rule"]["capture"])
        milestone = next(item for item in review["suggestions"] if not item["rule"]["capture"])
        self.assertEqual(capture["rule"]["capture"], 75)
        self.assertEqual(milestone["rule"]["source"], "https://example.com/permit")
        self.assertFalse(self.get_review("Fidelity IRA")["suggestions"])

        def decide(item, decision):
            return self.client.post(PATH + "/suggestions/" + item["id"], json={"decision": decision})

        deferred = decide(capture, "defer")
        self.assertEqual(deferred.status_code, 200)
        self.assertEqual(deferred.json()["until"], (datetime.now(PACIFIC).date() + timedelta(days=7)).isoformat())
        self.assertEqual(decide(milestone, "deny").status_code, 200)
        self.assertEqual(self.get_review()["suggestions"], [])
        self.assertEqual(self.get_review()["rules"], [])
        with closing(api.connect_watchlist_db()) as db, db:
            history = load(db, "dashboard_suggestions_v1", {})
            history[capture["id"]]["until"] = datetime.now(PACIFIC).date().isoformat()
            save(db, "dashboard_suggestions_v1", history)
        self.assertEqual(self.get_review()["suggestions"][0]["id"], capture["id"])
        self.assertEqual(decide(capture, "confirm").status_code, 200)
        self.assertEqual(decide(capture, "confirm").status_code, 200)
        saved = self.get_review()
        self.assertEqual(len(saved["rules"]), 1)
        self.assertEqual(saved["rules"][0]["status"], "Watching")
        self.assertEqual(saved["decisions"][0]["call"]["target"], 75)
        self.assertFalse(saved["suggestions"])

    def test_ask_watch_item_enters_suggestions_and_keeps_sources_after_confirmation(self):
        item = {
            "text": "Company events: Track OKLO and MU earnings and compare changes to guidance.",
            "sources": [
                {"title": "Earnings calendar", "url": "/options/"},
                {"title": "Filing", "url": "https://example.com/filing"},
                {"title": "Unsafe URL", "url": "javascript:alert(1)"},
            ],
        }
        response = self.client.post(PATH + "/suggestions", json=item)
        self.assertEqual(response.status_code, 200, response.text)
        suggestion_id = response.json()["id"]
        self.assertEqual(self.client.post(PATH + "/suggestions", json=item).json()["id"], suggestion_id)
        review = self.get_review("All Accounts")
        suggestion = review["suggestions"][0]
        self.assertEqual(suggestion["id"], suggestion_id)
        self.assertEqual(suggestion["rule"]["ticker"], "")
        self.assertEqual(suggestion["rule"]["peak"], "Cross-Peak")
        self.assertEqual(suggestion["research"]["tickers"], ["MU", "OKLO"])
        self.assertEqual(len(suggestion["research"]["sources"]), 2)
        self.assertFalse(review["rules"])
        confirmed = self.client.post(PATH + "/suggestions/" + suggestion_id, json={"decision": "confirm"})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        saved = self.get_review("All Accounts")["rules"][0]
        self.assertEqual(saved["research"]["text"], item["text"])
        self.assertEqual(saved["status"], "Watching")
        edited = self.client.put(PATH + "/rules/" + suggestion_id, json={**saved, "title": "Earnings follow-up"})
        self.assertEqual(edited.json()["research"], saved["research"])

        manual = {**saved, "title": "Manual follow-up"}
        selected = self.client.put(PATH + "/rules/new", json=manual).json()["id"]
        kept = self.client.put(PATH + "/rules/new", json=manual).json()["id"]
        removal = {"ids": [suggestion_id, selected, selected]}
        result = self.client.post(PATH + "/rules/remove", json=removal)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {"removed": 2})
        self.assertEqual(self.client.post(PATH + "/rules/remove", json=removal).json(), {"removed": 0})
        review = self.get_review("All Accounts")
        self.assertEqual([rule["id"] for rule in review["rules"]], [kept])
        self.assertEqual(self.client.delete(PATH + "/rules/" + kept).status_code, 200)
        self.assertFalse(any(draft["id"] == suggestion_id for draft in review["suggestions"]))
        self.assertEqual(self.client.post(PATH + "/suggestions", json=item).json()["decision"], "removed")
        self.assertEqual(self.client.delete(PATH + "/rules/" + suggestion_id).status_code, 404)

    def test_routes_require_dashboard_signin(self):
        with patch("app.options.api.dashboard_authenticated", return_value=False):
            self.assertEqual(self.client.get(PATH).status_code, 401)
            self.assertEqual(self.client.put(PATH + "/rules/new", json={}).status_code, 401)
            self.assertEqual(self.client.delete(PATH + "/rules/private-entry").status_code, 401)
            self.assertEqual(self.client.post(PATH + "/rules/remove", json={"ids": ["private-entry"]}).status_code, 401)
            self.assertEqual(self.client.post(PATH + "/suggestions", json={"text": "Watch guidance"}).status_code, 401)
