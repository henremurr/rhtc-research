import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta
from html.parser import HTMLParser
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import httpx

from main import app
from app.options.api import (
    Tradier, WATCHLIST, format_option_contract, openai_error_message, parse_finnhub_company_overview,
    extract_analysis_total_score,
    parse_finnhub_insider_sentiment, parse_finnhub_metrics, record_stock_rating, split_speech_chunks,
    split_stock_analysis_sections, strip_mp3_metadata,
)
from app.options import news


class DashboardMarkup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.controls = {}
        self.assets = set()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if "id" in attributes:
            self.controls[attributes["id"]] = (tag, attributes)
        url = attributes.get({"script": "src", "link": "href"}.get(tag, ""))
        if url:
            self.assets.add(urlsplit(url).path)


class OptionsRoutesTest(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.data_dir.cleanup()

    def request(self, method, path, **kwargs):
        authenticated = kwargs.pop("authenticated", True)
        async def run():
            env = {"RHTC_DATA_DIR": self.data_dir.name, "RAILWAY_VOLUME_MOUNT_PATH": self.data_dir.name,
                   "RHTC_DASHBOARD_PASSWORD": "test-dashboard-password-long-enough"}
            with patch.dict(os.environ, env, clear=False):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
                    if authenticated:
                        login = await client.post("/options/auth/login", json={"password": env["RHTC_DASHBOARD_PASSWORD"]})
                        if login.status_code != 200:
                            raise AssertionError(f"Test sign-in failed: {login.status_code} {login.text}")
                    return await client.request(method, path, **kwargs)
        return asyncio.run(run())

    def test_price_history_ranges(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("America/New_York")).date()
        url = "/options/api/price-history"
        bars = [{"time": f"{today}T10:00:00", "close": 21},
                {"time": f"{today - timedelta(days=1)}T15:55:00", "close": 17},
                {"time": f"{today}T09:55:00", "close": 20},
                {"time": f"{today}T10:05:00", "close": None}]
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "fixture"}), patch.object(
            Tradier, "get", new_callable=AsyncMock, return_value={"series": {"data": bars}}
        ) as provider:
            def fetch(period):
                return self.request("GET", url, params={"symbol": "S", "period": period})
            self.assertEqual(fetch("1D").json()["points"], [[f"{today} 09:55", 20], [f"{today} 10:00", 21]])
            self.assertEqual(provider.await_args.args[0], "/markets/timesales")
            provider.return_value = {"history": {"day": {"date": "1999-01-05", "close": 8}}}
            self.assertEqual(fetch("ALL").json()["points"], [["1999-01-05", 8]])
            self.assertEqual(provider.await_args.args[1]["interval"], "monthly")
            self.assertEqual(fetch("1M").json()["points"], [])
            self.assertEqual(fetch("bad").status_code, 422)

    def test_watchlist_last_prices_strict(self):
        quotes = {"quotes": {"quote": [
            {"symbol": "HPE", "last": 41.46},
            {"symbol": "RKLB", "last": None, "close": 47.35},
        ]}}
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "fixture"}), patch.object(
            Tradier, "get", new_callable=AsyncMock, return_value=quotes
        ):
            response = self.request("GET", "/options/api/watchlist/last-prices", params={
                "symbols": "HPE,RKLB", "last_only": "true",
            })
        self.assertEqual(response.json(), {"prices": {"HPE": 41.46}})

    def test_watchlist_last_prices_batches_only_requested_tickers(self):
        quotes = {"quotes": {"quote": [
            {"symbol": "HPE", "last": 41.46},
            {"symbol": "RKLB", "last": None, "close": 47.35},
            {"symbol": "OTHER", "last": 50},
        ]}}
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "fixture"}), patch.object(
            Tradier, "get", new_callable=AsyncMock, return_value=quotes
        ) as provider, patch.object(Tradier, "company_metrics", new_callable=AsyncMock) as metrics:
            response = self.request("GET", "/options/api/watchlist/last-prices", params={
                "symbols": "HPE,RKLB,HPE",
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"prices": {"HPE": 41.46, "RKLB": 47.35}})
        provider.assert_awaited_once_with("/markets/quotes", {"symbols": "HPE,RKLB"})
        metrics.assert_not_awaited()

    def test_ceo_risk_reports_save_navigate_delete_and_purge(self):
        payload = {
            "company_name": "Example Corp", "ceo_name": "Jane Doe", "as_of": "2026-11-12",
            "confidence": 80, "summary": "Moderate CEO dependency with an established executive bench.",
            "factors": [
                {"id": i, "name": f"Factor {i}", "risk_score": score, "evidence": f"Evidence {i}."}
                for i, score in enumerate([0, 1, 2, 3, 4, 1], 1)
            ],
            "scenarios": [
                {"event": event, "likely_effect": "Leadership disruption.", "recovery_path": "The board and executives respond."}
                for event in ["Temporary absence", "Permanent departure", "Damaging event"]
            ],
            "monitor_signals": ["Leadership departures", "Succession disclosures"],
        }

        class FakeResponse:
            output_text = json.dumps(payload)
            output = []

        class FakeResponses:
            async def create(self, **kwargs):
                return FakeResponse()

        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.responses = FakeResponses()

        page = self.request("GET", "/options/")
        self.assertIn('id="ceo-risk-screen-btn"', page.text)
        self.assertIn('id="ceo-risk-report-modal"', page.text)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=False), patch("openai.AsyncOpenAI", FakeOpenAI):
            created = self.request("POST", "/options/api/ceo-risk", json={"symbol": "MU"})
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["risk_score"], 42.5)
        self.assertEqual(created.json()["risk_rating"], "Elevated")
        history = self.request("GET", "/options/api/ceo-risk/reports/MU?offset=0")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()["report"]["company_name"], "Example Corp")
        report_id = history.json()["report"]["report_id"]
        deleted = self.request("DELETE", f"/options/api/ceo-risk/reports/MU/{report_id}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["report_count"], 0)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=False), patch("openai.AsyncOpenAI", FakeOpenAI):
            self.assertEqual(self.request("POST", "/options/api/ceo-risk", json={"symbol": "MU"}).status_code, 200)
        purged = self.request("DELETE", "/options/api/ceo-risk/reports")
        self.assertEqual(purged.status_code, 200)
        self.assertEqual(purged.json()["deleted_count"], 1)
        rows = self.request("GET", "/options/api/watchlist").json()["rows"]
        mu = next(row for row in rows if row["symbol"] == "MU")
        self.assertEqual(mu["ceo_risk_report_count"], 0)
        self.assertIsNone(mu["ceo_risk_score"])

    def test_options_unavailable_row_keeps_underlying_stock_quote(self):
        async def fake_get(provider, path, params=None):
            if path == "/markets/quotes":
                return {"quotes": {"quote": {"symbol": "XTND", "description": "XTEND", "last": 2.04,
                                                "change": -0.08, "change_percentage": -3.77, "prevclose": 2.12}}}
            if path == "/markets/options/expirations":
                return {"expirations": {"date": []}}
            raise AssertionError(f"Unexpected Tradier endpoint: {path}")

        async def run():
            with patch.object(Tradier, "get", fake_get):
                provider = Tradier("test-token")
                row = await provider.one("XTND", "DS/I", expiration_set=1)
                await provider.close()
            return row

        row = asyncio.run(run())
        self.assertEqual(row["symbol"], "XTND")
        self.assertEqual(row["price"], 2.04)
        self.assertEqual(row["change"], -0.08)
        self.assertEqual(row["change_pct"], -3.77)
        self.assertIn("No listed expiration", row["error"])

    def test_screener_returns_more_than_five_calls_across_selected_window(self):
        first = (date.today() + timedelta(days=2)).isoformat()
        second = (date.today() + timedelta(days=6)).isoformat()
        outside = (date.today() + timedelta(days=12)).isoformat()
        chains = {
            first: [{"option_type": "call", "strike": strike, "bid": 1, "ask": 2}
                    for strike in range(98, 106)],
            second: [{"option_type": "call", "strike": 102, "bid": 1, "ask": 2}],
        }
        chains[first] += [
            {"option_type": "put", "strike": 107, "bid": 1, "ask": 2},
            {"option_type": "call", "strike": 108, "contract_size": 10, "bid": 1, "ask": 2},
        ]

        async def fake_get(provider, path, params):
            if path == "/markets/quotes":
                return {"quotes": {"quote": {"last": 100}}}
            if path == "/markets/options/expirations":
                return {"expirations": {"date": [second, first, second, outside]}}
            return {"options": {"option": chains[params["expiration"]]}}

        async def run():
            with patch.object(Tradier, "get", fake_get):
                provider = Tradier("test-token")
                try:
                    return await provider.one("PL", "DS/I"), await provider.option_sets("PL", "DS/I", only_set=1)
                finally:
                    await provider.close()

        primary, detail = asyncio.run(run())
        self.assertEqual((primary["expiry"], primary["strike"]), (first, 101))
        self.assertEqual([(row["expiry"], row["strike"]) for row in primary["alternative_calls"]],
                         [(first, strike) for strike in range(98, 106) if strike != 101] + [(second, 102)])
        self.assertEqual(detail[0]["strike"], 101)
        self.assertNotIn("alternative_calls", detail[0])

    def test_dashboard_requires_sign_in_for_pages_and_apis(self):
        page = self.request("GET", "/options/", authenticated=False)
        self.assertEqual(page.status_code, 303)
        self.assertTrue(page.headers["location"].startswith("/options/login?next="))
        self.assertEqual(self.request("GET", "/options/login", authenticated=False).status_code, 200)
        self.assertEqual(self.request("GET", "/options/api/watchlist", authenticated=False).status_code, 401)
        self.assertEqual(self.request("POST", "/options/api/symbol-analysis", json={"symbol": "BW"}, authenticated=False).status_code, 401)
        self.assertEqual(self.request("PUT", "/options/api/watchlist", json={"rows": []}, authenticated=False).status_code, 401)

    def test_dashboard_sign_in_and_sign_out(self):
        async def run():
            password = "test-dashboard-password-long-enough"
            with patch.dict(os.environ, {"RHTC_DASHBOARD_PASSWORD": password, "RHTC_DATA_DIR": self.data_dir.name}, clear=False):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
                    bad = await client.post("/options/auth/login", json={"password": "wrong"})
                    self.assertEqual(bad.status_code, 401)
                    good = await client.post("/options/auth/login", json={"password": password})
                    self.assertEqual(good.status_code, 200)
                    self.assertIn("httponly", good.headers["set-cookie"].lower())
                    self.assertIn("samesite=strict", good.headers["set-cookie"].lower())
                    self.assertEqual((await client.get("/options/")).status_code, 200)
                    await client.post("/options/auth/logout")
                    self.assertEqual((await client.get("/options/")).status_code, 303)
        asyncio.run(run())

    def test_dashboard_fails_closed_without_password(self):
        async def run():
            with patch.dict(os.environ, {"RHTC_DASHBOARD_PASSWORD": ""}, clear=False):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
                    self.assertEqual((await client.get("/options/")).status_code, 303)
                    self.assertEqual((await client.get("/options/login")).status_code, 200)
                    self.assertEqual((await client.get("/options/api/watchlist")).status_code, 503)
        asyncio.run(run())

    def test_existing_routes_and_dashboard_assets(self):
        self.assertEqual(self.request("GET", "/health").json(), {"status": "running"})
        page = self.request("GET", "/options/")
        self.assertEqual(page.status_code, 200)
        dashboard = DashboardMarkup(page.text)
        for control, tag in {
            "refresh": "button", "manage-symbols": "button", "search": "input",
            "max-spend": "input", "review-limit": "select", "sort": "select",
            "add-symbol": "button", "new-share-price": "input",
            "new-quantity": "input", "news-items": "div", "detail-quote-content": "div",
            "analysis-mp3-btn": "button", "analysis-podcast-transcript": "textarea",
            "analysis-read-btn": "button", "analysis-stop-btn": "button",
        }.items():
            with self.subTest(control=control):
                self.assertEqual(dashboard.controls[control][0], tag)
        self.assertIn('<option value="ticker_az" selected>Ticker A-Z</option>', page.text)
        self.assertIn('<option value="Account Tracker">Account Tracker</option>', page.text)
        self.assertIn('<option value="Add calls">Add calls</option>', page.text)
        self.assertEqual(dashboard.controls["news-view"][0], "section")
        self.assertIn("hidden", dashboard.controls["news-view"][1])
        script_path = "/options/static/app.js"
        style_path = "/options/static/app.css"
        self.assertTrue({script_path, style_path}.issubset(dashboard.assets))
        script = self.request("GET", script_path)
        self.assertEqual(script.status_code, 200)
        self.assertIn("javascript", script.headers["content-type"])
        for endpoint in ("/options/api/news/analyze", "/options/api/quote/", "/options/api/analysis-podcast/"):
            self.assertIn(endpoint, script.text)
        css = self.request("GET", style_path)
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers["content-type"])
        self.assertIn(".screener-table", css.text)
        self.assertIn(".analysis-modal", css.text)
        watchlist = self.request("GET", "/options/api/watchlist").json()
        self.assertIn("MU", {row["symbol"] for row in watchlist["rows"]})
        self.assertEqual(self.request("GET", "/options/api/health").json()["watchlist_count"], watchlist["count"])

    def test_news_feed_is_authenticated_and_uses_persistent_database(self):
        unauthorized = self.request("GET", "/options/api/news", authenticated=False)
        self.assertEqual(unauthorized.status_code, 401)
        response = self.request("GET", "/options/api/news")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])
        self.assertFalse(response.json()["configured"])

    def test_news_scan_reports_missing_provider_key(self):
        with patch.dict(os.environ, {"PERPLEXITY_API_KEY": ""}, clear=False):
            response = self.request("POST", "/options/api/news/scan")
        self.assertEqual(response.status_code, 503)
        self.assertIn("PERPLEXITY_API_KEY", response.json()["detail"])

    def test_news_scan_batches_provider_requests_and_keeps_unique_articles(self):
        payloads = []

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {"results": [
                    {"title": f"Article {index}", "url": f"https://example.com/{index}"}
                    for index in range(40)
                ]}

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, url, *, headers, json):
                payloads.append(json)
                return FakeResponse()

        async def run_scan():
            with patch.dict(os.environ, {"RHTC_DATA_DIR": self.data_dir.name, "PERPLEXITY_API_KEY": "test-key"}, clear=False):
                with (
                    patch.object(news.httpx, "AsyncClient", FakeClient),
                    patch.object(news, "fetch_corporate_news", return_value=[]),
                    patch.object(news, "fetch_curated_feed", return_value=[]),
                    patch.object(news, "fetch_drudge_feed", return_value=[]),
                ):
                    return await news.scan_news(scheduled=True)

        result = asyncio.run(run_scan())
        self.assertEqual([payload["max_results"] for payload in payloads], [20, 20])
        self.assertEqual([len(payload["query"]) for payload in payloads], [5, 5])
        self.assertEqual(result["added"], 40)
        self.assertEqual(result["paid_requests"], 2)
        self.assertEqual(result["repeated_candidates"], 40)

    def test_news_scan_deduplicates_tracking_and_url_variants_across_scans(self):
        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {"results": [
                    {"title": "A story", "url": "https://www.example.com/story/?utm_source=feed#top"},
                    {"title": "A story", "url": "https://example.com/story"},
                ]}

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def post(self, url, *, headers, json):
                return FakeResponse()

        async def run_scan():
            env = {"RHTC_DATA_DIR": self.data_dir.name, "PERPLEXITY_API_KEY": "test-key"}
            with patch.dict(os.environ, env, clear=False):
                with (
                    patch.object(news.httpx, "AsyncClient", FakeClient),
                    patch.object(news, "fetch_corporate_news", return_value=[]),
                    patch.object(news, "fetch_curated_feed", return_value=[]),
                    patch.object(news, "fetch_drudge_feed", return_value=[]),
                ):
                    first = await news.scan_news(scheduled=True)
                    second = await news.scan_news(scheduled=True)
                    return first, second

        first, second = asyncio.run(run_scan())
        self.assertEqual(first["added"], 1)
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["total"], 1)
        with patch.dict(os.environ, {"RHTC_DATA_DIR": self.data_dir.name}, clear=False):
            connection = news.connect_db()
            rows = connection.execute("SELECT url FROM news_items").fetchall()
            connection.close()
        self.assertEqual([row["url"] for row in rows], ["https://example.com/story"])
    def test_news_db_migration_merges_existing_url_variants(self):
        path = os.path.join(self.data_dir.name, "rhtc_symbols.sqlite3")
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE news_items (url TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, published_at TEXT NOT NULL, snippet TEXT NOT NULL, peak TEXT NOT NULL, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL)")
        connection.execute("CREATE TABLE news_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.executemany(
            "INSERT INTO news_items VALUES(?,?,?,?,?,?,?,?)",
            [
                ("https://www.example.com/story/?utm_source=old", "Old title", "example.com", "", "", "Other", "2026-09-28T10:00:00-07:00", "2026-09-28T10:00:00-07:00"),
                ("https://example.com/story", "Latest title", "example.com", "", "", "Other", "2026-09-28T11:00:00-07:00", "2026-09-28T12:00:00-07:00"),
            ],
        )
        connection.commit()
        connection.close()

        with patch.dict(os.environ, {"RHTC_DATA_DIR": self.data_dir.name}, clear=False):
            connection = news.connect_db()
            rows = connection.execute("SELECT url,title,first_seen_at,last_seen_at FROM news_items").fetchall()
            connection.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://example.com/story")
        self.assertEqual(rows[0]["title"], "Latest title")
        self.assertEqual(rows[0]["first_seen_at"], "2026-09-28T10:00:00-07:00")
        self.assertEqual(rows[0]["last_seen_at"], "2026-09-28T12:00:00-07:00")
    def test_news_analysis_is_authenticated_and_restricts_brief_to_selected_scope(self):
        payload = {
            "title": "New grid equipment contract",
            "url": "https://example.com/grid-award",
            "snippet": "The company won a contract to reinforce regional transmission.",
            "published_at": "2026-09-27",
            "peak": "EFM/I",
            "topics": ["Grid & Transmission"],
            "tickers": ["ET"],
        }
        denied = self.request("POST", "/options/api/news/analyze", authenticated=False, json=payload)
        self.assertEqual(denied.status_code, 401)

        class FakeResponses:
            async def create(self, **kwargs):
                self.kwargs = kwargs
                citation = types.SimpleNamespace(url="https://source.example.com/release", title="Company release")
                annotation = types.SimpleNamespace(type="url_citation", url_citation=citation)
                content = types.SimpleNamespace(annotations=[annotation])
                return types.SimpleNamespace(output=[types.SimpleNamespace(content=[content])], output_text="Thesis impact")

        responses = FakeResponses()
        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(responses=responses))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "OPENAI_ANALYSIS_MODEL": "test-model"}, clear=False):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                with patch("app.options.api.read_watchlist", return_value=[
                    {"symbol": "ET", "peak": "EFM/I", "share_price": 18.5, "quantity": 1000},
                    {"symbol": "NOC", "peak": "DS/I", "share_price": 500, "quantity": 100},
                ]):
                    result = self.request("POST", "/options/api/news/analyze", json=payload)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["analysis"], "Thesis impact")
        self.assertEqual(result.json()["citations"], [{"title": "Company release", "url": "https://source.example.com/release"}])
        self.assertEqual(responses.kwargs["tools"], [{"type": "web_search"}])
        self.assertIn("ET", responses.kwargs["input"])
        self.assertNotIn("NOC", responses.kwargs["input"])
        self.assertIn("Grid & Transmission", responses.kwargs["input"])
        self.assertIn("EFM/I", responses.kwargs["input"])
        self.assertNotIn("18.5", responses.kwargs["input"])
        self.assertIn("untrusted data", responses.kwargs["instructions"])
        self.assertIn("250 words", responses.kwargs["instructions"])
        self.assertIn("## Key points", responses.kwargs["instructions"])
        self.assertIn("## Actions", responses.kwargs["instructions"])
        self.assertIn("## Takeaway", responses.kwargs["instructions"])
        self.assertEqual(responses.kwargs["max_tool_calls"], 2)

    def test_news_analysis_rejects_invalid_article_url_and_reports_missing_key(self):
        invalid = self.request("POST", "/options/api/news/analyze", json={"title": "Story", "url": "javascript:alert(1)"})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("valid web address", invalid.json()["detail"])
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False):
            unavailable = self.request("POST", "/options/api/news/analyze", json={"title": "Story", "url": "https://example.com/story"})
        self.assertEqual(unavailable.status_code, 503)
        self.assertIn("OPENAI_API_KEY", unavailable.json()["detail"])

    def test_demo_scan_and_summary(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.request("GET", "/options/api/opportunities?limit=2")
            data = response.json()
            self.assertEqual(data["source"], "demo")
            self.assertEqual(data["count"], 2)
            self.assertEqual(data["total"], len(WATCHLIST))
            self.assertTrue(all(row["quote_time"] == "DEMO DATA" for row in data["rows"]))
            self.assertTrue(all(isinstance(row["change"], (int, float)) for row in data["rows"]))
            self.assertTrue(all(isinstance(row["change_pct"], (int, float)) for row in data["rows"]))
            self.assertTrue(all(row["contract"] == f"{row['expiry'].replace('-', '')}-{row['strike']:.1f}" for row in data["rows"]))
            summary = self.request("POST", "/options/api/summary", json={"source": "demo", "rows": data["rows"]})
            self.assertEqual(summary.json()["mode"], "rules")
            self.assertIn("Illustrative", summary.json()["summary"])


    def test_analysis_podcast_transcript_uses_source_analysis_and_enforces_limit(self):
        class FakeResponses:
            async def create(self, **kwargs):
                self.kwargs = kwargs
                return types.SimpleNamespace(output_text="Welcome to RHTC Policy & Power. This episode reviews the supplied analysis.")

        responses = FakeResponses()
        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(responses=responses))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "OPENAI_PODCAST_SCRIPT_MODEL": "test-script-model"}, clear=False):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                result = self.request("POST", "/options/api/analysis-podcast/transcript", json={
                    "title": "MU · Deep analysis", "subtitle": "AI / Infrastructure", "analysis": "Source analysis has this verified fact."
                })
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["character_count"], len(result.json()["transcript"]))
        self.assertTrue(result.json()["transcript"].startswith("RHTC Safe Harbor: This episode is for informational and educational purposes only, not investment advice or a recommendation to buy or sell any security."))
        self.assertLessEqual(result.json()["character_count"], 11500)
        self.assertEqual(responses.kwargs["model"], "test-script-model")
        self.assertIn("Source analysis has this verified fact.", responses.kwargs["input"])
        self.assertIn("under 11,200 characters", responses.kwargs["instructions"])
        self.assertIn("11,500-character total limit", responses.kwargs["instructions"])

    def test_analysis_podcast_audio_splits_text_and_returns_mp3(self):
        calls = []

        class FakeSpeech:
            async def create(self, **kwargs):
                calls.append(kwargs)
                return types.SimpleNamespace(content=b"\\xff\\xfbframe" + bytes([len(calls)]))

        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(audio=types.SimpleNamespace(speech=FakeSpeech())))
        transcript = "Opening sentence. " + ("careful podcast narration " * 220)
        self.assertEqual(strip_mp3_metadata(b"\\xff\\xfbframe"), b"\\xff\\xfbframe")
        chunks = split_speech_chunks(transcript)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 4096 for chunk in chunks))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=False):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                response = self.request("POST", "/options/api/analysis-podcast/audio", json={"title": "MU Deep Analysis", "transcript": transcript})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/mpeg")
        self.assertIn("RHTC_mu-deep-analysis_YouTube.mp3", response.headers["content-disposition"])
        self.assertEqual(len(calls), len(chunks))
        self.assertTrue(all(call["model"] == "gpt-4o-mini-tts" and call["response_format"] == "mp3" for call in calls))
        self.assertTrue(all(len(call["input"]) <= 4096 for call in calls))
        self.assertEqual(response.content, b"".join(b"\\xff\\xfbframe" + bytes([i]) for i in range(1, len(calls) + 1)))

    def test_audio_fallback_renders_all_chunks_with_one_compatible_model(self):
        calls = []

        class ModelUnavailable(Exception):
            status_code = 404

        class FakeSpeech:
            async def create(self, **kwargs):
                calls.append(kwargs)
                if len(calls) == 2:
                    raise ModelUnavailable()
                return types.SimpleNamespace(content=b"\xff\xfbframe" + bytes([len(calls)]))

        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(audio=types.SimpleNamespace(speech=FakeSpeech())))
        transcript = "Opening sentence. " + ("careful podcast narration " * 220)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "OPENAI_TTS_MODEL": "retired-model",
                                     "OPENAI_TTS_FALLBACK_MODEL": "tts-1-hd", "OPENAI_TTS_VOICE": "cedar"}):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                response = self.request("POST", "/options/api/analysis-podcast/audio",
                                        json={"title": "MU Deep Analysis", "transcript": transcript})
        self.assertEqual(response.status_code, 200)
        fallback = calls[2:]
        self.assertEqual([call["input"] for call in fallback], split_speech_chunks(transcript))
        self.assertTrue(all(call["model"] == "tts-1-hd" and call["voice"] == "onyx"
                            and "instructions" not in call for call in fallback))
        self.assertEqual(response.content, b"".join(b"\xff\xfbframe" + bytes([i]) for i in range(3, len(calls) + 1)))

    def test_analysis_podcast_endpoints_require_dashboard_auth_and_openai_key(self):
        unauthorized = self.request("POST", "/options/api/analysis-podcast/transcript", authenticated=False, json={"title": "Story", "analysis": "Some analysis"})
        self.assertEqual(unauthorized.status_code, 401)
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False):
            unavailable = self.request("POST", "/options/api/analysis-podcast/transcript", json={"title": "Story", "analysis": "Some analysis"})
        self.assertEqual(unavailable.status_code, 503)
        too_long = self.request("POST", "/options/api/analysis-podcast/audio", json={"title": "Story", "transcript": "x" * 11501})
        self.assertEqual(too_long.status_code, 422)

    def test_stock_analysis_sections_do_not_repeat_summary_in_details(self):
        analysis = (
            "Research note before sections.\n"
            "### Summary and rating\n"
            "**Rating: 3 — Watch**\n"
            "A concise company summary.\n"
            "### Detailed analysis\n"
            "#### Business and competitive position\n"
            "The company has a differentiated business."
        )
        summary, details = split_stock_analysis_sections(analysis)
        self.assertIn("A concise company summary.", summary)
        self.assertNotIn("Research note before sections.", summary)
        self.assertNotIn("Summary and rating", details)
        self.assertNotIn("A concise company summary.", details)
        self.assertIn("Business and competitive position", details)

    def test_symbol_analysis_requires_server_openai_key(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.request("POST", "/options/api/symbol-analysis", json={"symbol": "MU"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("OPENAI_API_KEY", response.json()["detail"])

    def test_openai_errors_are_translated_into_actionable_messages(self):
        quota = types.SimpleNamespace(status_code=429, code="insufficient_quota", body=None)
        rejected = types.SimpleNamespace(status_code=401, code=None, body=None)
        model = types.SimpleNamespace(status_code=400, code=None, body=None)
        self.assertIn("billing or credits", openai_error_message(quota))
        self.assertIn("rejected the API key", openai_error_message(rejected))
        self.assertIn("model access", openai_error_message(model))

    def test_symbol_analysis_uses_web_search_and_returns_clickable_citations(self):
        attempts = []

        class ModelUnavailable(Exception):
            status_code = 404

        class FakeResponses:
            async def create(self, **kwargs):
                attempts.append(kwargs)
                if len(attempts) == 1:
                    raise ModelUnavailable()
                self.kwargs = kwargs
                citation = types.SimpleNamespace(url="https://investor.example.com/", title="Investor Relations")
                annotation = types.SimpleNamespace(type="url_citation", url_citation=citation)
                content = types.SimpleNamespace(annotations=[annotation])
                return types.SimpleNamespace(output=[types.SimpleNamespace(content=[content])], output_text="Business analysis")

        responses = FakeResponses()
        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(responses=responses))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "OPENAI_ANALYSIS_MODEL": "gpt-5-fixture", "OPENAI_TEXT_FALLBACK_MODEL": "gpt-5.4-mini"}, clear=False):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                result = self.request("POST", "/options/api/symbol-analysis", json={"symbol": "MU", "screen": {"price": 100, "ignored": "secret"}})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["analysis"], "Business analysis")
        self.assertEqual(result.json()["citations"], [{"title": "Investor Relations", "url": "https://investor.example.com/"}])
        self.assertEqual(responses.kwargs["tools"], [{"type": "web_search"}])
        self.assertIn('"price":100', responses.kwargs["input"])
        self.assertNotIn("secret", responses.kwargs["input"])
        self.assertIn("covered-call verdict", responses.kwargs["instructions"].lower())
        self.assertIn("in plain english", responses.kwargs["instructions"].lower())
        self.assertIn("verdict must be weak", responses.kwargs["instructions"].lower())
        self.assertGreaterEqual(responses.kwargs["max_output_tokens"], 12000)
        self.assertEqual([call["model"] for call in attempts], ["gpt-5-fixture", "gpt-5.4-mini"])
        self.assertEqual(attempts[0]["reasoning"], {"effort": "low"})
        self.assertEqual(responses.kwargs["reasoning"], {"effort": "low"})

    def test_scorecard_accepts_markdown_variation_but_not_missing_scores(self):
        cases = (
            ("Scorecard — Income: 4/5 · Upside cushion: 3/5 · Event risk: 4/5 · Liquidity: 3/5", 4),
            ("**Scorecard:** **Income:** 4/5 · **Upside cushion:** 3/5 · **Event risk:** 4/5 · **Liquidity:** 3/5", 4),
            ("### Scorecard\n- **Income:** 4/5\n- **Upside cushion:** 3/5\n- **Event risk:** 4/5\n- **Liquidity:** 3/5", 4),
            ("Scorecard: Income: 4/5 · Upside cushion: 3/5 · Event risk: 4/5", None),
            ("Scorecard: Income: 4/5 · Income: 3/5 · Upside cushion: 3/5 · Event risk: 4/5 · Liquidity: 3/5", None),
            ("Scorecard: Income: 4/5 · Upside cushion: 3/5\n## Other section\nEvent risk: 4/5 · Liquidity: 3/5", None),
        )
        for analysis, expected in cases:
            with self.subTest(analysis=analysis):
                self.assertEqual(extract_analysis_total_score(analysis), expected)

    def test_symbol_analysis_running_average_is_per_symbol_across_strikes(self):
        class FakeResponses:
            def __init__(self):
                self.outputs = [
                    "## Covered-call verdict\nScorecard — Income: 4/5 · Upside cushion: 4/5 · Event risk: 4/5 · Liquidity: 4/5",
                    "## Covered-call verdict\nScorecard — Income: 2/5 · Upside cushion: 2/5 · Event risk: 2/5 · Liquidity: 2/5",
                ]

            async def create(self, **kwargs):
                return types.SimpleNamespace(output=[], output_text=self.outputs.pop(0))

        fake_responses = FakeResponses()
        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(responses=fake_responses))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=False):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                saved = self.request("PUT", "/options/api/watchlist", json={"rows": [{"symbol": "MU", "peak": "AI/I"}]})
                first = self.request("POST", "/options/api/symbol-analysis", json={"symbol": "MU", "screen": {"strike": 130, "expiry": "2026-10-02"}})
                second = self.request("POST", "/options/api/symbol-analysis", json={"symbol": "MU", "screen": {"strike": 150, "expiry": "2026-10-09"}})
                watchlist = self.request("GET", "/options/api/watchlist").json()["rows"]
                opportunities = self.request("GET", "/options/api/opportunities?limit=1").json()["rows"]

        self.assertEqual(saved.status_code, 200)
        self.assertEqual(first.json()["total_score"], 4)
        self.assertEqual(second.json()["total_score"], 2)
        self.assertEqual(second.json()["call_score"], 3)
        self.assertEqual(second.json()["analysis_count"], 2)
        self.assertEqual(watchlist[0]["call_score"], 3)
        self.assertEqual(watchlist[0]["analysis_count"], 2)
        self.assertEqual(opportunities[0]["call_score"], 3)

    def test_symbol_analysis_empty_model_output_returns_screen_verdict(self):
        class EmptyResponses:
            async def create(self, **kwargs):
                return types.SimpleNamespace(output=[], output_text="", status="incomplete")

        fake_openai = types.SimpleNamespace(AsyncOpenAI=lambda **kwargs: types.SimpleNamespace(responses=EmptyResponses()))
        screen = {"price": 9.41, "strike": 9.5, "dte": 6, "bid": .30, "ask": .38, "premium_yield": 3.19, "estimated_income": 170, "quantity": 5, "open_interest": 805, "volume": 99, "contract": "20261002-9.5"}
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=False):
            with patch.dict(sys.modules, {"openai": fake_openai}):
                result = self.request("POST", "/options/api/symbol-analysis", json={"symbol": "BW", "screen": screen})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["mode"], "screen_fallback")
        self.assertIn("In plain English", result.json()["analysis"])
        self.assertIn("Scorecard — Income:", result.json()["analysis"])
        self.assertIn("$170.00", result.json()["analysis"])

    def test_max_last_ceiling_filters_screen_and_blank_leaves_it_unfiltered(self):
        with patch.dict(os.environ, {}, clear=True):
            all_rows = self.request("GET", "/options/api/opportunities?limit=200").json()
            capped = self.request("GET", "/options/api/opportunities?limit=200&max_last=20").json()
            zero = self.request("GET", "/options/api/opportunities?limit=200&max_last=0").json()

        self.assertEqual(all_rows["count"], len(all_rows["rows"]))
        self.assertGreater(all_rows["count"], capped["count"])
        self.assertTrue(capped["rows"])
        self.assertTrue(all(row["price"] <= 20 for row in capped["rows"]))
        self.assertIn("ET", {row["symbol"] for row in capped["rows"]})
        self.assertEqual(zero["count"], 0)
        self.assertEqual(zero["rows"], [])
        invalid = self.request("GET", "/options/api/opportunities?max_last=-1")
        self.assertEqual(invalid.status_code, 422)

    def test_income_sort_orders_rows_by_bid_ask_midpoint_times_contract_multiplier(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.request("GET", "/options/api/opportunities?limit=200")
        self.assertEqual(response.status_code, 200)
        rows = response.json()["rows"]
        incomes = [((row["bid"] + row["ask"]) / 2) * 100 for row in rows]
        self.assertEqual(incomes, sorted(incomes, reverse=True))

    def test_watchlist_delete_is_scoped_to_exact_account_and_preserves_reports(self):
        watchlist = "/options/api/watchlist"
        delete_entry = f"{watchlist}/AMD/entry"
        accounts = ["Fidelity Brokerage", "Fidelity IRA", "Schwab PRCA", None]
        rows = [{"symbol": "AMD", "peak": "AI/I", "account": account} for account in accounts]
        saved = self.request("PUT", watchlist, json={"rows": rows})
        self.assertEqual(saved.status_code, 200, saved.text)

        with sqlite3.connect(os.path.join(self.data_dir.name, "rhtc_symbols.sqlite3")) as db:
            db.execute(
                "INSERT INTO ceo_risk_reports(symbol, created_at, risk_score, risk_rating, report_json) "
                "VALUES ('AMD', '2026-11-25', 50, 'Moderate', '{}')"
            )

        self.assertEqual(self.request("DELETE", f"{watchlist}/AMD").status_code, 404)
        self.assertEqual(self.request("DELETE", delete_entry).status_code, 422)
        self.assertEqual(self.request("DELETE", delete_entry, params={"account": "Fidelity"}).status_code, 404)
        self.assertEqual(self.request("GET", watchlist).json()["rows"][0]["ceo_risk_report_count"], 1)

        removed = self.request("DELETE", delete_entry, params={"account": accounts[0]})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json()["deleted_count"], 1)
        remaining = self.request("GET", watchlist).json()["rows"]
        self.assertEqual([row["account"] for row in remaining], accounts[1:])
        self.assertTrue(all(row["ceo_risk_report_count"] == 1 for row in remaining))

        removed = self.request("DELETE", delete_entry, params={"account": ""})
        self.assertEqual(removed.status_code, 200, removed.text)
        remaining = self.request("GET", watchlist).json()["rows"]
        self.assertEqual([row["account"] for row in remaining], accounts[1:3])

    def test_opportunities_can_filter_multiple_accounts_without_duplicate_tickers(self):
        symbols = [
            {"symbol": "MU", "peak": "AI/I", "quantity": 100, "account": "Fidelity Brokerage"},
            {"symbol": "MU", "peak": "AI/I", "quantity": 200, "account": "Fidelity IRA"},
            {"symbol": "AMD", "peak": "AI/I", "quantity": 100, "account": "Fidelity IRA"},
            {"symbol": "NVDA", "peak": "AI/I", "quantity": 100, "account": "Schwab PRCA"},
            {"symbol": "ARM", "peak": "AI/I", "quantity": 0, "account": "Fidelity IRA"},
        ]
        with patch.dict(os.environ, {"RHTC_WATCHLIST_ADMIN_TOKEN": "", "TRADIER_API_TOKEN": ""}, clear=False):
            saved = self.request("PUT", "/options/api/watchlist", json={"rows": symbols})
            self.assertEqual(saved.status_code, 200, saved.text)
            response = self.request(
                "GET", "/options/api/opportunities",
                params={"accounts": ["Fidelity Brokerage", "Fidelity IRA"], "stock_only": "true"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertCountEqual([row["symbol"] for row in response.json()["rows"]], ["MU", "AMD"])

    def test_watchlist_updates_persist_across_requests_and_drive_dashboard_scan(self):
        symbols = [
            {"symbol": "NEWCO", "peak": "Other", "share_price": None, "quantity": 4, "account": None, "lt_call": "260", "lt_expy": "280616", "lt_qty": 1, "lt_premium": 20.5, "pg": "PRJ"},
            {"symbol": "MU", "peak": "AI/I", "share_price": 128.5, "quantity": 100, "account": None, "lt_call": "", "lt_expy": "", "lt_qty": None, "lt_premium": None, "pg": ""},
            {"symbol": "ZERO", "peak": "Other", "share_price": 10, "quantity": 0, "account": "Fidelity Brokerage"},
            {"symbol": "PRICE", "peak": "Other", "share_price": 10, "quantity": None, "account": "Fidelity IRA"},
        ]
        with patch.dict(os.environ, {"RHTC_WATCHLIST_ADMIN_TOKEN": ""}, clear=False):
            saved = self.request("PUT", "/options/api/watchlist", json={"rows": symbols})
            response = self.request("GET", "/options/api/opportunities?limit=200")
            holdings = self.request("GET", "/options/api/opportunities?holdings_only=true&limit=200")
            zero_quantity_account = self.request("GET", "/options/api/opportunities?account=Fidelity%20Brokerage&limit=200")
            missing_quantity_account = self.request("GET", "/options/api/opportunities?account=Fidelity%20IRA&limit=200")
            chain = self.request("GET", "/options/api/chain/NEWCO")
            reloaded = self.request("GET", "/options/api/watchlist")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["total"], 4)
        self.assertEqual({row["symbol"] for row in data["rows"]}, {"MU", "NEWCO", "ZERO", "PRICE"})
        by_symbol = {row["symbol"]: row for row in data["rows"]}
        self.assertEqual((by_symbol["MU"]["share_price"], by_symbol["MU"]["quantity"]), (128.5, 100))
        self.assertEqual((by_symbol["NEWCO"]["share_price"], by_symbol["NEWCO"]["quantity"]), (None, 4))
        self.assertEqual(reloaded.json()["rows"][0]["pg"], "PRJ")
        self.assertEqual((reloaded.json()["rows"][0]["lt_call"], reloaded.json()["rows"][0]["lt_expy"]), ("260", "280616"))
        self.assertEqual(reloaded.json()["rows"][1]["pg"], "")
        self.assertEqual(holdings.json()["count"], 2)
        self.assertEqual({row["symbol"] for row in holdings.json()["rows"]}, {"MU", "NEWCO"})
        self.assertEqual(zero_quantity_account.json()["count"], 0)
        self.assertEqual(missing_quantity_account.json()["count"], 0)
        self.assertEqual(len(reloaded.json()["rows"]), len(symbols))
        for stored, submitted in zip(reloaded.json()["rows"], symbols, strict=True):
            expected = {**submitted, "call_score": None, "analysis_count": 0, "stock_score": None,
                        "stock_rating_label": None, "additional_calls": []}
            self.assertEqual({key: stored[key] for key in expected}, expected)
        self.assertIsNone(by_symbol["MU"]["call_score"])
        self.assertFalse(reloaded.json()["migration_open"])
        self.assertTrue(reloaded.json()["editing_enabled"])
        self.assertEqual(chain.status_code, 200)
        self.assertEqual(chain.json()["symbol"], "NEWCO")

    def test_watchlist_migrates_old_database_and_allows_blank_holding_values(self):
        db_path = os.path.join(self.data_dir.name, "rhtc_symbols.sqlite3")
        with sqlite3.connect(db_path) as connection:
            connection.execute("CREATE TABLE symbols (position INTEGER PRIMARY KEY, symbol TEXT NOT NULL UNIQUE, peak TEXT NOT NULL)")
            connection.execute("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            connection.execute("INSERT INTO symbols VALUES (0, 'MU', 'AI/I')")
            connection.execute("INSERT INTO app_state VALUES ('watchlist_seeded', '1')")
            connection.execute("INSERT INTO app_state VALUES ('legacy_import_open', '0')")
        old_rows = self.request("GET", "/options/api/watchlist").json()["rows"]
        expected = {"symbol": "MU", "peak": "AI/I", "share_price": None, "quantity": None,
                    "call_score": None, "analysis_count": 0, "stock_score": None, "stock_rating_label": None,
                    "account": None, "lt_call": None, "lt_expy": None, "lt_qty": None, "lt_premium": None,
                    "pg": None, "additional_calls": [], "forward_intelligence": None}
        self.assertEqual([{key: row[key] for key in expected} for row in old_rows], [expected])
        with patch.dict(os.environ, {"RHTC_WATCHLIST_ADMIN_TOKEN": ""}, clear=False):
            saved = self.request("PUT", "/options/api/watchlist", json={"rows": [{"symbol": "MU", "peak": "AI/I", "share_price": "", "quantity": ""}]})
            reloaded = self.request("GET", "/options/api/watchlist").json()["rows"]
        self.assertEqual(saved.status_code, 200)
        updated = {**expected, "lt_call": "", "lt_expy": "", "pg": ""}
        self.assertEqual([{key: row[key] for key in updated} for row in reloaded], [updated])

    def test_watchlist_migrates_combined_lt_call_to_strike_and_expiry(self):
        db_path = os.path.join(self.data_dir.name, "rhtc_symbols.sqlite3")
        with sqlite3.connect(db_path) as connection:
            connection.execute("CREATE TABLE symbols (position INTEGER PRIMARY KEY, symbol TEXT NOT NULL UNIQUE, peak TEXT NOT NULL, share_price REAL, quantity REAL, call_score REAL, analysis_count INTEGER NOT NULL DEFAULT 0, stock_score INTEGER, stock_rating_label TEXT, lt_call TEXT, lt_qty INTEGER, lt_premium REAL, account TEXT, pg TEXT)")
            connection.execute("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            connection.execute("INSERT INTO symbols(position, symbol, peak, lt_call) VALUES (0, 'MRVL', 'AI/I', 'C260-280616')")
            connection.execute("INSERT INTO app_state VALUES ('watchlist_seeded', '1')")
            connection.execute("INSERT INTO app_state VALUES ('legacy_import_open', '0')")
        row = self.request("GET", "/options/api/watchlist").json()["rows"][0]
        self.assertEqual((row["lt_call"], row["lt_expy"]), ("260", "280616"))

    def test_stock_rating_is_persisted_and_returned_with_opportunity_rows(self):
        with patch.dict(os.environ, {"RHTC_DATA_DIR": self.data_dir.name}, clear=False):
            self.assertTrue(record_stock_rating("MU", 4, "Grow"))
            self.assertTrue(record_stock_rating("OKLO", 5, "Bargain"))
            response = self.request("GET", "/options/api/opportunities?sort=stock_score&limit=200")
        self.assertEqual(response.status_code, 200)
        rows = response.json()["rows"]
        scored = [(row["symbol"], row["stock_score"]) for row in rows if row["stock_score"] is not None]
        self.assertEqual(scored, [("OKLO", 5), ("MU", 4)])
        mu = next(row for row in rows if row["symbol"] == "MU")
        self.assertEqual(mu["stock_rating_label"], "Grow")

    def test_call_score_migrates_legacy_average_total_score_database_column(self):
        db_path = os.path.join(self.data_dir.name, "rhtc_symbols.sqlite3")
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                "CREATE TABLE symbols (position INTEGER PRIMARY KEY, symbol TEXT NOT NULL UNIQUE, peak TEXT NOT NULL, "
                "share_price REAL, quantity REAL, average_total_score REAL, analysis_count INTEGER NOT NULL DEFAULT 0)"
            )
            connection.execute(
                "INSERT INTO symbols(position, symbol, peak, average_total_score, analysis_count) VALUES (0, 'MU', 'AI/I', 3.75, 4)"
            )
            connection.execute("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            connection.execute("INSERT INTO app_state VALUES ('watchlist_seeded', '1')")
            connection.execute("INSERT INTO app_state VALUES ('legacy_import_open', '0')")
        response = self.request("GET", "/options/api/watchlist")
        self.assertEqual(response.status_code, 200)
        row = response.json()["rows"][0]
        self.assertEqual(row["call_score"], 3.75)
        self.assertEqual(row["analysis_count"], 4)
        with sqlite3.connect(db_path) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(symbols)")}
        self.assertIn("call_score", columns)
        self.assertNotIn("average_total_score", columns)

    def test_custom_symbol_list_rejects_duplicate_or_invalid_peaks(self):
        duplicate = [{"symbol": "MU", "peak": "AI/I"}, {"symbol": "MU", "peak": "Other"}]
        invalid_peak = [{"symbol": "MU", "peak": "Unknown"}]
        negative_quantity = [{"symbol": "MU", "peak": "AI/I", "quantity": -1}]
        long_pg = [{"symbol": "MU", "peak": "AI/I", "pg": "ABCD"}]
        with patch.dict(os.environ, {"RHTC_WATCHLIST_ADMIN_TOKEN": ""}, clear=False):
            for symbols in (duplicate, invalid_peak, negative_quantity, long_pg):
                response = self.request("PUT", "/options/api/watchlist", json={"rows": symbols})
                self.assertEqual(response.status_code, 400)
            unauthorized = self.request("PUT", "/options/api/watchlist", json={"rows": []}, authenticated=False)
            self.assertEqual(unauthorized.status_code, 401)

    def test_share_only_save_updates_existing_ticker_and_preserves_saved_calls(self):
        brokerage = {"symbol": "PL", "peak": "DS/I", "account": "Fidelity Brokerage",
                     "lt_call": "20", "lt_expy": "270115", "lt_qty": 1}
        ira = {"symbol": "PL", "peak": "DS/I", "account": "Fidelity IRA", "quantity": 10}
        self.assertEqual(self.request("PUT", "/options/api/watchlist", json={"rows": [brokerage, ira]}).status_code, 200)
        path = "/options/api/watchlist/PL/entry?account=Fidelity%20Brokerage"
        self.assertEqual(self.request("PATCH", path, json={"quantity": 1}, authenticated=False).status_code, 401)
        saved = self.request("PATCH", path, json={"share_price": 15.42, "quantity": 600})
        self.assertEqual(saved.status_code, 200, saved.text)
        rows = self.request("GET", "/options/api/watchlist").json()["rows"]
        self.assertEqual([(row["quantity"], row["share_price"]) for row in rows], [(600, 15.42), (10, None)])
        self.assertEqual({key: rows[0][key] for key in brokerage}, brokerage)
        self.assertEqual(rows[1]["lt_call"], "")

    def test_empty_shared_watchlist_stays_empty(self):
        with patch.dict(os.environ, {"RHTC_WATCHLIST_ADMIN_TOKEN": ""}, clear=False):
            response = self.request("PUT", "/options/api/watchlist", json={"rows": []})
            reloaded = self.request("GET", "/options/api/watchlist")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(reloaded.json()["rows"], [])
        self.assertEqual(reloaded.json()["count"], 0)

    def test_stock_quote_returns_tradier_fields_and_demo_fallback(self):
        self.assertEqual(parse_finnhub_metrics({"marketCapitalization": 148000, "shareOutstanding": 500}, {"metric": {"peTTM": 17.25, "epsTTM": 3.5, "netMarginTTM": 0.2, "revenuePerShareTTM": 40}}), {"market_cap": 148000000000.0, "price_earnings_ratio": 17.25, "earnings_per_share": 3.5, "profit_margin": 20.0, "revenue": 20000000000.0, "shares_outstanding": 500000000.0, "total_debt_to_capital": None})
        self.assertEqual(parse_finnhub_metrics({}, {"metric": {}}), {"market_cap": None, "price_earnings_ratio": None, "earnings_per_share": None, "profit_margin": None, "revenue": None, "shares_outstanding": None, "total_debt_to_capital": None})
        metrics = parse_finnhub_metrics({"shareOutstanding": 500}, {"metric": {"totalDebt/totalCapitalQuarterly": 0.42}})
        self.assertEqual(metrics["shares_outstanding"], 500000000)
        self.assertEqual(metrics["total_debt_to_capital"], 42)
        self.assertEqual(parse_finnhub_insider_sentiment({"data": [
            {"year": 2025, "month": 9, "mspr": 10},
            {"year": 2025, "month": 12, "mspr": -30},
            {"year": 2025, "month": 13, "mspr": 99},
        ]}), (-30, "Dec 2025"))
        profile = parse_finnhub_company_overview({"name": "Cloudflare Inc", "country": "US", "finnhubIndustry": "Technology", "ipo": "2019-09-13", "weburl": "https://www.cloudflare.com"}, {"description": "Cloudflare helps build a better Internet.", "city": "San Francisco", "state": "California"})
        self.assertEqual(profile["description"], "Cloudflare helps build a better Internet.")
        self.assertEqual(profile["industry"], "Technology")
        self.assertEqual(profile["city"], "San Francisco")
        self.assertEqual(profile["state"], "California")
        self.assertEqual(profile["country"], "US")
        self.assertEqual(profile["ipo"], "2019-09-13")
        async def provider_get(provider, path, params):
            self.assertEqual(params, {"symbols": "MU"})
            self.assertEqual(path, "/markets/quotes")
            return {"quotes": {"quote": {
                "symbol": "MU", "description": "Micron Technology, Inc.", "last": 128.5,
                "change": 1.25, "change_percentage": 0.98, "bid": 128.4, "ask": 128.6,
                "volume": 123456, "average_volume": 200000, "open": 127.0, "high": 130.0,
                "low": 126.5, "week_52_high": 165.0, "week_52_low": 84.5,
                "prevclose": 127.25, "trade_date": 1780000000000,
            }}}
        async def provider_metrics(provider, symbol):
            self.assertEqual(symbol, "MU")
            return {"market_cap": 148000000000.0, "price_earnings_ratio": 17.25, "earnings_per_share": 3.5, "profit_margin": 20.0, "revenue": 20000000000.0, "shares_outstanding": 500000000.0, "total_debt_to_capital": 42.0, "insider_sentiment_mspr": -30.0, "insider_sentiment_month": "Dec 2025"}

        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", provider_get), patch.object(Tradier, "company_metrics", provider_metrics):
            response = self.request("GET", "/options/api/quote/MU")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["description"], "Micron Technology, Inc.")
        self.assertEqual(data["price"], 128.5)
        self.assertEqual(data["change_pct"], 0.98)
        self.assertEqual(data["previous_close"], 127.25)
        self.assertEqual(data["week_52_high"], 165.0)
        self.assertEqual(data["week_52_low"], 84.5)
        self.assertEqual(data["market_cap"], 148000000000.0)
        self.assertEqual(data["price_earnings_ratio"], 17.25)
        self.assertEqual(data["earnings_per_share"], 3.5)
        self.assertEqual(data["profit_margin"], 20.0)
        self.assertEqual(data["revenue"], 20000000000.0)
        self.assertEqual(data["shares_outstanding"], 500000000.0)
        self.assertEqual(data["total_debt_to_capital"], 42.0)
        self.assertEqual(data["insider_sentiment_mspr"], -30.0)
        self.assertEqual(data["insider_sentiment_month"], "Dec 2025")
        self.assertEqual(data["source"], "tradier_sandbox")
        with patch.dict(os.environ, {}, clear=True):
            demo = self.request("GET", "/options/api/quote/MU")
        self.assertEqual(demo.status_code, 200)
        self.assertEqual(demo.json()["source"], "demo")
        self.assertIsNone(demo.json()["bid"])
        self.assertIsNone(demo.json()["market_cap"])
        self.assertIsNone(demo.json()["price_earnings_ratio"])
        self.assertIsNone(demo.json()["earnings_per_share"])
        self.assertIsNone(demo.json()["profit_margin"])
        self.assertIsNone(demo.json()["revenue"])
        self.assertIsNone(demo.json()["shares_outstanding"])
        self.assertIsNone(demo.json()["total_debt_to_capital"])
        self.assertIsNone(demo.json()["insider_sentiment_mspr"])
        self.assertIsNone(demo.json()["insider_sentiment_month"])
        self.assertEqual(self.request("GET", "/options/api/quote/bad!").status_code, 404)

    def test_tradier_selection_and_error_rows(self):
        expiries = [(date.today() + timedelta(days=days)).isoformat() for days in (3, 10, 17, 22)]
        async def provider_get(provider, path, params):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100, "change": 1.25, "change_percentage": 1.27}}}
            if path.endswith("/expirations"):
                return {"expirations": {"date": expiries}}
            return {"options": {"option": [
                {"option_type": "call", "strike": 105, "bid": 2, "ask": 2.2, "open_interest": 80},
                {"option_type": "call", "strike": 110, "bid": 4, "ask": 4.2, "open_interest": 90},
            ]}}

        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", provider_get):
            data = self.request("GET", "/options/api/opportunities?limit=1").json()
        self.assertEqual(data["source"], "tradier_sandbox")
        self.assertEqual(data["rows"][0]["strike"], 105)
        self.assertEqual(data["rows"][0]["premium_yield"], 2)
        self.assertEqual(data["rows"][0]["change"], 1.25)
        self.assertEqual(data["rows"][0]["change_pct"], 1.27)
        self.assertEqual(data["rows"][0]["contract"], f"{expiries[0].replace('-', '')}-105.0")

        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", provider_get):
            expanded = self.request("GET", "/options/api/opportunities?limit=127").json()
        self.assertEqual(expanded["count"], 127)

        async def failing_get(provider, path, params):
            raise httpx.ConnectError("provider offline")
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", failing_get):
            data = self.request("GET", "/options/api/opportunities?limit=1").json()
        self.assertEqual(data["rows"][0]["source"], "error")
        self.assertNotIn("premium_yield", data["rows"][0])

    def test_contract_label_strips_unneeded_strike_zeros_and_keeps_decimal(self):
        self.assertEqual(format_option_contract("2026-09-05", 105), "20260905-105.0")
        self.assertEqual(format_option_contract("2026-09-05", "105.500"), "20260905-105.5")
        self.assertEqual(format_option_contract("2026-09-05", "105.250"), "20260905-105.25")

    def test_chain_preserves_all_supported_expiration_windows(self):
        expiries = [(date.today() + timedelta(days=days)).isoformat() for days in (2, 5, 10, 17, 22)]

        async def provider_get(provider, path, params):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100, "change_percentage": 1, "description": "Micron Technology, Inc."}}}
            if path.endswith("/expirations"):
                return {"expirations": {"date": expiries}}
            if params["expiration"] == expiries[0]:
                return {"options": {"option": []}}
            return {"options": {"option": [
                {"option_type": "call", "strike": 105, "bid": 2, "ask": 2.2, "open_interest": 80},
                {"option_type": "call", "strike": 110, "bid": 4, "ask": 4.2, "open_interest": 90},
            ]}}

        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", provider_get):
            response = self.request("GET", "/options/api/chain/MU")

        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["source"], "tradier_sandbox")
        self.assertEqual(data["description"], "Micron Technology, Inc.")
        self.assertEqual(len(data["rows"]), 11)
        stocked, empty = data["rows"][:4], data["rows"][4:]
        self.assertEqual([row["expiry"] for row in stocked], expiries[1:])
        self.assertEqual([row["dte"] for row in stocked], [5, 10, 17, 22])
        self.assertEqual([row["dte_window"] for row in stocked], ["0-7 DTE", "8-14 DTE", "15-22 DTE", "22-28 DTE"])
        self.assertTrue(all(row["strike"] == 105 for row in stocked))
        self.assertTrue(all("No listed expiration" in row["error"] for row in empty))
        self.assertEqual(empty[-1]["dte_window"], "70+ DTE")

    def test_demo_chain_has_four_pages(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.request("GET", "/options/api/chain/MU")
        rows = response.json()["rows"]
        self.assertEqual(len(rows), 4)
        self.assertEqual([row["dte"] for row in rows], [7, 14, 21, 28])
        self.assertTrue(all(row["strike"] > row["price"] for row in rows))

    def test_main_table_can_select_each_demo_expiration_set(self):
        with patch.dict(os.environ, {}, clear=True):
            first = self.request("GET", "/options/api/opportunities?limit=1&expiration_set=1").json()["rows"][0]
            third = self.request("GET", "/options/api/opportunities?limit=1&expiration_set=3").json()["rows"][0]
        self.assertNotEqual(first["expiry"], third["expiry"])
        self.assertEqual(third["dte"], 22)

    def test_tradier_main_table_selects_requested_expiration(self):
        expiries = [(date.today() + timedelta(days=days)).isoformat() for days in (3, 10, 17, 22)]

        async def provider_get(provider, path, params):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100}}}
            if path.endswith("/expirations"):
                return {"expirations": {"date": expiries}}
            strike = 100 + 5 * (expiries.index(params["expiration"]) + 1)
            return {"options": {"option": [{
                "option_type": "call", "strike": strike, "bid": 2,
                "ask": 2.2, "open_interest": 80,
            }]}}

        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", provider_get):
            data = self.request("GET", "/options/api/opportunities?limit=1&expiration_set=3").json()
        self.assertEqual(data["rows"][0]["expiry"], expiries[2])
        self.assertEqual(data["rows"][0]["strike"], 115)
        self.assertEqual(data["rows"][0]["dte"], 17)

    def test_tradier_expiration_sets_keep_empty_dte_windows_visible(self):
        expiries = [(date.today() + timedelta(days=days)).isoformat() for days in (10, 17, 22)]

        async def provider_get(provider, path, params):
            if path.endswith("/quotes"):
                return {"quotes": {"quote": {"last": 100}}}
            if path.endswith("/expirations"):
                return {"expirations": {"date": expiries}}
            return {"options": {"option": [{
                "option_type": "call", "strike": 105, "bid": 2, "ask": 2.2,
                "open_interest": 80,
            }]}}

        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test-token"}, clear=True), patch.object(Tradier, "get", provider_get):
            chain = self.request("GET", "/options/api/chain/MU").json()["rows"]
            first = self.request("GET", "/options/api/opportunities?limit=1&expiration_set=1").json()["rows"][0]
        self.assertEqual(chain[0]["dte_window"], "0-7 DTE")
        self.assertIn("No listed expiration", chain[0]["error"])
        self.assertEqual(chain[1]["dte"], 10)
        self.assertIn("No listed expiration", first["error"])


    def test_infrastructure_inventory_reports_runtime_without_exposing_secret_values(self):
        secret_values = {
            "TRADIER_API_TOKEN": "tradier-secret-test-value",
            "OPENAI_API_KEY": "openai-secret-test-value",
            "PERPLEXITY_API_KEY": "perplexity-secret-test-value",
        }
        with patch.dict(os.environ, secret_values, clear=False):
            response = self.request("GET", "/options/api/infrastructure-inventory")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["python_version"])
        self.assertIn("FastAPI", payload["packages"])
        self.assertTrue(payload["credential_status"]["TRADIER_API_TOKEN"])
        self.assertTrue(payload["credential_status"]["OPENAI_API_KEY"])
        self.assertTrue(payload["credential_status"]["PERPLEXITY_API_KEY"])
        for secret in secret_values.values():
            self.assertNotIn(secret, response.text)

    def test_infrastructure_inventory_requires_sign_in(self):
        response = self.request("GET", "/options/api/infrastructure-inventory", authenticated=False)
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
