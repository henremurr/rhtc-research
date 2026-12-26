import asyncio
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from app import costs as c, application_metrics as metrics
from main import app


def admit(key, module="Ticker News"):
    request = httpx.Request(
        "POST",
        "https://api.openai.com/v1/responses",
        headers={"Authorization": "Bearer secret-value"},
        json={
            "model": "gpt-5-mini",
            "input": str(key),
            "tools": [{"type": "web_search"}],
            "max_output_tokens": 1000,
            "max_tool_calls": 2,
        },
    )
    return c.reserve(request, "OpenAI", module)


class CostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"RHTC_DATA_DIR": tmp.name})
        env.start()
        os.environ.pop("RHTC_METRICS_RATES_JSON", None)
        self.addCleanup(env.stop)

    def test_concurrency(self):
        c.save(c.Policy(normal=0.05, daily=0.05))
        with ThreadPoolExecutor(8) as pool:
            tickets = list(pool.map(admit, range(12)))
        self.assertEqual(sum(t[1] == "pending" for t in tickets), 2)
        self.assertLess(c.report()["totals"]["Today"], 0.05)

    def test_dedupe_recovery_override(self):
        c.save(c.Policy(limits={"*": 2}))
        first = admit("a")
        self.assertEqual(admit("a")[1], "duplicate")
        self.assertEqual(admit("b")[1], "deferred")
        c.finish(first, "OpenAI", httpx.Response(429), 1)
        second = admit("b")
        self.assertEqual(second[1], "pending")
        c.finish(second, "OpenAI", None, 100)
        self.assertEqual(admit("c")[1], "deferred")
        c.save(
            c.Policy(
                override_until=int(time.time() + 300), automatic=False, limits={"*": 0}
            )
        )
        self.assertEqual(admit("c")[1], "pending")
        token = c.scheduled.set(True)
        try:
            self.assertEqual(admit("d")[1], "deferred")
        finally:
            c.scheduled.reset(token)
        self.assertEqual(len(c.report()["audit"]), 2)

    def test_http_capture_and_cache(self):
        calls = []

        def mock(request):
            calls.append(1)
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "instructions": "private-content",
                    "output": [{"type": "web_search_call"}],
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 200,
                        "input_tokens_details": {"cached_tokens": 50},
                        "output_tokens_details": {"reasoning_tokens": 10},
                        "cost": {"total_cost": 0.017},
                    },
                },
            )

        @metrics.workflow("Ticker News")
        async def check():
            async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
                for key in ["original", "original", "changed"]:
                    r = await client.post(
                        "https://api.openai.com/v1/responses",
                        json={
                            "model": "gpt-5-mini",
                            "input": key,
                            "tools": [{"type": "web_search"}],
                            "max_tool_calls": 2,
                        },
                    )
                    self.assertEqual(r.status_code, 200)

        metrics.install_http_observers()
        with patch.object(metrics, "_enabled", True):
            asyncio.run(check())
            metrics.flush()
        self.assertEqual(len(calls), 2)
        row = c.report()["rows"][0]
        self.assertEqual(
            (row["hits"], row["searches"], row["cached"], row["reasoning"]),
            (1, 2, 100, 20),
        )
        self.assertAlmostEqual(row["usd"], 0.034)
        with c.ledger() as db:
            self.assertNotIn(
                b"private-content",
                db.execute("SELECT result FROM research").fetchone()[0],
            )
        c.save(c.Policy(ttl_minutes=0))
        with c.ledger() as db:
            self.assertFalse(db.execute("SELECT 1 FROM research").fetchone())

    def test_priority_and_monthly(self):
        c.save(c.Policy(normal=0.01, daily=3, monthly=0.03))
        token = c.automatic.set(True)
        high = c.priority.set(False)
        try:
            self.assertEqual(admit("a")[1], "deferred")
            c.priority.set(True)
            self.assertEqual(admit("b")[1], "pending")
            self.assertEqual(admit("c")[1], "deferred")
        finally:
            c.automatic.reset(token)
            c.priority.reset(high)

    def test_auth_and_policy(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        url = "/options/api/costs"
        with patch.dict(os.environ, {"RHTC_PASSKEY_MODE": "required"}):
            self.assertEqual(client.get(url).status_code, 401)
            with patch("app.options.api.dashboard_authenticated", return_value=True):
                self.assertEqual(client.get("/options/api-costs").status_code, 200)
                self.assertEqual(client.put(url, json={}).status_code, 400)
                headers = {"x-rhtc-action": "update-costs"}
                self.assertEqual(
                    client.put(url, json={"normal": 4}, headers=headers).status_code,
                    422,
                )
                self.assertEqual(
                    client.put(url, json={"daily": 4}, headers=headers).json()[
                        "policy"
                    ]["daily"],
                    4,
                )
                bill = {"day": "2025-01-01", "provider": "OpenAI", "usd": 1.20}
                self.assertEqual(
                    client.post(url + "/billing", json=bill, headers=headers).json()[
                        "invoices"
                    ],
                    [bill],
                )

    def test_story_revision_archives_evidence(self):
        from app.options import news
        from contextlib import closing

        with closing(news.connect_db()) as db, db:
            db.execute("""INSERT INTO news_items(url,title,source,snippet,first_seen_at,last_seen_at,fact_check)
             VALUES('u','Forecast','s','Revenue up 3%','a','a','saved')""")
            news.archive_changed_checks(
                db, {"u": {"title": " FORECAST ", "snippet": "Revenue up 3%"}}
            )
            self.assertEqual(
                db.execute("SELECT fact_check FROM news_items").fetchone()[0], "saved"
            )
            news.archive_changed_checks(
                db, {"u": {"title": "Forecast", "snippet": "Revenue up 9%"}}
            )
            self.assertEqual(
                db.execute("SELECT fact_check FROM news_check_history").fetchone()[0],
                "saved",
            )
            self.assertEqual(
                db.execute("SELECT scan_fact_check_pending FROM news_items").fetchone()[
                    0
                ],
                1,
            )


def test_fact_check_limit_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("RHTC_DATA_DIR", str(tmp_path))
    c.save(c.Policy(limits={"*": 100, "News Fact Check": 2}))
    admit("first", "News Fact Check")
    ticket = admit("second", "News Fact Check")
    response = c.local_response(ticket, httpx.Request("POST", "https://example.org"))
    assert "2 of 2 used or reserved" in response.json()["error"]["reason"]
    assert response.json()["error"]["code"] == "budget_deferred"
