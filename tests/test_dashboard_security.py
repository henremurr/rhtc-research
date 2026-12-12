import asyncio
import os
from pathlib import Path
import socket
import tempfile
import re
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.api import app
from app.options.api import DASHBOARD_SESSION_COOKIE
from app.options.public_http import pinned_public_request, resolve_public_source
from app.options.security_state import charge_limit
from app.reporting import create_pdf, is_batch_report_filename


class DashboardSecurityTests(unittest.TestCase):
    password = "example-dashboard-password-for-tests"

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {
            "RHTC_DATA_DIR": directory,
            "RHTC_DASHBOARD_PASSWORD": self.password,
        }))
        self.directory = Path(directory)
        self.enterContext(patch("app.api.REPORT_DIR", self.directory))

    def test_research_routes_require_sign_in_on_both_hosts(self):
        for host in ("dashboard.rhtc2025.com", "rhtc-research-production-3320.up.railway.app"):
            with self.subTest(host=host):
                client = TestClient(app, base_url=f"https://{host}")
                self.assertEqual(client.get("/holdings").status_code, 401)
                self.assertEqual(client.post("/batch-analyze", json={}).status_code, 401)
                self.assertEqual(client.get("/reports/RHTC_Research_Report_2026-01-01.pdf").status_code, 401)
                self.assertEqual(client.get("/health").json(), {"status": "running"})

    def test_stock_market_context_routes_require_sign_in(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        with patch.dict("os.environ", {"RHTC_PASSKEY_MODE": "required"}):
            self.assertEqual(client.get("/options/api/short-interest/PL").status_code, 401)
            self.assertEqual(client.get("/options/api/options-flow/PL").status_code, 401)
            self.assertEqual(client.post("/options/api/funded-backlog/PL").status_code, 401)

    def test_stock_market_context_forwards_ticker_and_expiration(self):
        from datetime import date
        from unittest.mock import AsyncMock

        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.options_flow.options_flow", new_callable=AsyncMock, return_value={"status": "available"}
        ) as flow:
            response = client.get("/options/api/options-flow/pl?expiry=2027-01-15")
            self.assertEqual(response.json(), {"status": "available"})
            self.assertEqual(client.get("/options/api/options-flow/PL?expiry=invalid").status_code, 422)
            flow.assert_awaited_once_with("PL", date(2027, 1, 15))

    def test_html_security_policy_and_passkey_nonce(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        with patch.dict("os.environ", {"RHTC_PASSKEY_MODE": "required"}):
            first = client.get("/options/login")
            second = client.get("/options/login")
        policy = first.headers["content-security-policy"]
        nonce = re.search(r"script-src 'nonce-([^']+)'", policy).group(1)
        self.assertEqual(first.text.count(f'nonce="{nonce}"'), 2)
        self.assertIn(f"style-src 'nonce-{nonce}'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("unsafe-inline", policy)
        self.assertNotIn(nonce, second.headers["content-security-policy"])
        with patch("app.options.api.dashboard_authenticated", return_value=True):
            dashboard = client.get("/options/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("object-src 'none'", dashboard.headers["content-security-policy"])
        self.assertIn("script-src 'self'; script-src-attr 'none'", dashboard.headers["content-security-policy"])
        self.assertNotIn("unsafe-inline", dashboard.headers["content-security-policy"])
        self.assertNotIn("content-security-policy-report-only", dashboard.headers)
        self.assertNotRegex(dashboard.text, r"<script\s*>|\son(?:click|cancel)=['\"]")
        self.assertRegex(dashboard.text, r'src="/options/static/dashboard-actions\.js\?v=[\w-]+"')

    def test_public_logo_supports_normal_byte_ranges(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        path = "/options/static/rhtc-passkey-logo.jpeg"
        whole = client.get(path)
        self.assertEqual(whole.status_code, 200)
        self.assertEqual(whole.headers["content-type"], "image/jpeg")
        partial = client.get(path, headers={"Range": "bytes=0-15"})
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial.content, whole.content[:16])
        self.assertEqual(partial.headers["content-range"], f"bytes 0-15/{len(whole.content)}")

    def test_login_allows_report_download_and_logout_revokes_copied_cookie(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        report = create_pdf("Example", [], self.directory)
        login = client.post("/options/auth/login", json={"password": self.password})
        self.assertEqual(login.status_code, 200)
        for flag in ("Secure", "HttpOnly", "Path=/", "SameSite=strict"):
            self.assertIn(flag, login.headers["set-cookie"])
        copied = client.cookies.get(DASHBOARD_SESSION_COOKIE)
        response = client.get(f"/reports/{report.name}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(client.post("/options/auth/logout").status_code, 200)
        client.cookies.set(DASHBOARD_SESSION_COOKIE, copied)
        self.assertEqual(client.get("/holdings").status_code, 401)

    def test_authenticated_trade_sheet_recovers_after_session_revocation(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        route = "/options/api/trade-sheet/pdf"
        snapshot = {
            "account": "Fidelity Brokerage", "timestamp": "Dec 11, 2026",
            "headings": ["Ticker", "Account", "Shares held", "Last", "Call contract", "Contracts",
                         "Bid / Ask", "Cost", "Income", "Return %", "Assigned", "Maximum"],
            "rows": [["ABC", "Fidelity Brokerage", "100", "$25.00", "20261218-30", "1",
                      "$9.80 / $10.80", "$2,000.00", "$1,030.00", "51.50%", "$1,000.00", "$2,030.00"]],
            "summary": "Selected calls", "total_rows": [],
        }
        self.assertEqual(client.post(route, json=snapshot).status_code, 401)
        for _ in range(2):
            self.assertEqual(client.post("/options/auth/login", json={"password": self.password}).status_code, 200)
            self.assertIn('id="trade-sheet-open"', client.get("/options/").text)
            response = client.post(route, json=snapshot)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "application/pdf")
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            self.assertTrue(response.content.startswith(b"%PDF-"))
            self.assertEqual(client.post("/options/auth/logout").status_code, 200)
            self.assertEqual(client.post(route, json=snapshot).status_code, 401)

    def test_long_game_history_and_checkpoint_survive_an_isolated_backup_restore(self):
        import sqlite3
        from contextlib import closing
        from app.options.api import long_game_storage
        from app.options.long_game_storage import LongGameStorage

        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        storage = long_game_storage()
        storage.save_state("interrupted", {"status": "running", "activity": ["Started"]})
        storage.save_inputs("interrupted", {"as_of": "Dec 11, 2026"})
        storage.save_checkpoint("interrupted", "overview", "Already completed.")
        storage.save_state("finished", {"status": "completed", "as_of": "Dec 11, 2026",
                                         "analysis": "# Long Game\n\nSaved portfolio analysis."})
        target = self.directory / "restored.sqlite3"
        with storage.connection() as source, closing(sqlite3.connect(target)) as backup:
            source.backup(backup)
            self.assertEqual(backup.execute("PRAGMA integrity_check").fetchone()[0], "ok")

        route = "/options/api/long-game-report"
        self.assertEqual(client.get(route + "/history").status_code, 401)
        self.assertEqual(client.post("/options/auth/login", json={"password": self.password}).status_code, 200)
        with patch("app.options.api.long_game_storage", return_value=LongGameStorage(target, retain_reports=True)):
            self.assertEqual(client.get(route + "/history").json()["reports"][0]["job_id"], "finished")
            preview = client.get(route + "/pdf/finished")
            self.assertTrue(preview.headers["content-disposition"].startswith("inline"))
            self.assertTrue(preview.content.startswith(b"%PDF-"))
            interrupted = client.get(route + "/analyze/interrupted").json()
            self.assertTrue(interrupted["resumable"])
            self.assertEqual(interrupted["status"], "failed")
        self.assertEqual(LongGameStorage(target).load_work("interrupted"),
                         ({"as_of": "Dec 11, 2026"}, {"overview": "Already completed."}))

    def test_passkey_enrollment_and_required_mode(self):
        domain = "https://dashboard.rhtc2025.com"
        client = TestClient(app, base_url=domain)
        public_api = "/options/auth/passkey/"
        auth = {"Origin": domain}
        enrollment_key = "example-enrollment-key-for-tests-only"
        env = {"RHTC_PASSKEY_MODE": "enroll", "RHTC_PASSKEY_ENROLLMENT_KEY": enrollment_key}
        with patch.dict("os.environ", env):
            self.assertIn("Sign in with passkey", client.get("/options/login").text)
            self.assertEqual(client.post(public_api + "register/begin", json={"enrollment_key": enrollment_key}).status_code, 403)
            init = client.post(public_api + "register/begin", json={"enrollment_key": enrollment_key}, headers=auth)
            self.assertEqual(init.status_code, 200, init.text)
            self.assertEqual(init.json()["options"]["authenticatorSelection"]["userVerification"], "required")
            reg = {"challenge_id": init.json()["id"], "credential": {}, "enrollment_key": enrollment_key}
            result = SimpleNamespace(credential_id=b"example", credential_public_key=b"example-public", sign_count=0)
            with patch("app.options.dashboard_passkeys.verify_registration_response", return_value=result) as verify:
                self.assertEqual(client.post(public_api + "register/finish", json=reg, headers=auth).status_code, 200)
                self.assertEqual(client.post(public_api + "register/finish", json=reg, headers=auth).status_code, 400)
                self.assertTrue(verify.call_args.kwargs["require_user_verification"])

        with patch.dict("os.environ", {"RHTC_PASSKEY_MODE": "required"}):
            self.assertEqual(client.post("/options/auth/login", json={"password": self.password}).status_code, 403)
            self.assertEqual(client.post(public_api + "register/begin", json={"enrollment_key": enrollment_key}, headers=auth).status_code, 403)
            begin = client.post(public_api + "authenticate/begin", json={}, headers=auth)
            self.assertEqual(begin.status_code, 200, begin.text)
            assertion = {"challenge_id": begin.json()["id"], "credential": {"id": "ZXhhbXBsZQ"}}
            with patch("app.options.dashboard_passkeys.verify_authentication_response",
                       return_value=SimpleNamespace(new_sign_count=0)) as verify:
                self.assertEqual(client.post(public_api + "authenticate/finish", json=assertion, headers=auth).status_code, 200)
                self.assertTrue(verify.call_args.kwargs["require_user_verification"])
                self.assertEqual(client.post(public_api + "authenticate/finish", json=assertion, headers=auth).status_code, 400)
            self.assertEqual(client.get("/holdings").status_code, 200)
            self.assertEqual(client.post("/options/auth/logout").status_code, 200)
            self.assertEqual(client.get("/holdings").status_code, 401)

    def test_railway_fails_closed_on_missing_or_invalid_passkey_mode(self):
        client = TestClient(app, base_url="https://dashboard.rhtc2025.com")
        endpoint = "/options/auth/login"
        from app.options.api import DASHBOARD_SESSION_COOKIE, dashboard_session_token

        client.cookies.set(DASHBOARD_SESSION_COOKIE, dashboard_session_token(self.password))
        with patch.dict("os.environ", {"RAILWAY_ENVIRONMENT_ID": "testing-production"}):
            for setting in (None, "legacy", "misspelled", "enroll"):
                with self.subTest(setting=setting), patch.dict("os.environ", {}):
                    if setting is None:
                        os.environ.pop("RHTC_PASSKEY_MODE", None)
                    else:
                        os.environ["RHTC_PASSKEY_MODE"] = setting
                    self.assertEqual(client.post(endpoint, json={"password": self.password}).status_code, 403)
                    self.assertEqual(client.get("/holdings").status_code, 401)

    def test_passkey_limits_apply_before_request_parsing(self):
        domain = "https://dashboard.rhtc2025.com"
        client = TestClient(app, base_url=domain)
        headers = {"Origin": domain, "Content-Type": "application/json"}
        with patch.dict("os.environ", {"RHTC_PASSKEY_MODE": "required"}):
            for phase in ("begin", "finish"):
                endpoint = f"/options/auth/passkey/authenticate/{phase}"
                self.assertEqual(client.post(endpoint, headers=headers, content=b" " * 32769).status_code, 413)
                self.assertEqual(client.post(endpoint, headers=headers, content=iter([b" " * 20000] * 2)).status_code, 413)
                with patch("app.options.dashboard_passkeys.charge_limit", return_value=False):
                    response = client.post(endpoint, headers=headers, content=b"invalid JSON")
                    self.assertEqual(response.status_code, 429)
                    self.assertEqual(response.headers["retry-after"], "300")

    def test_curated_feed_validates_redirects_and_caps_stream_before_buffering(self):
        from app.options.news import read_curated_feed

        class FeedStream(httpx.AsyncByteStream):
            delivered = 0

            async def __aiter__(self):
                for _ in range(5):
                    self.delivered += 1
                    yield b"a" * 16384

        stream = FeedStream()

        async def verify():
            def dispatch(request):
                if request.url.path == "/first":
                    return httpx.Response(302, headers={"Location": "https://publisher.example/feed"})
                return httpx.Response(200, stream=stream)

            async with httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as client:
                with patch("app.options.news.pinned_public_request", side_effect=[
                    ("https://93.184.216.34/first", {"Host": "origin.example"}, {}),
                    ("https://93.184.216.34/feed", {"Host": "publisher.example"}, {}),
                ]) as validate, patch("app.options.news.CURATED_FEED_MAX_BYTES", 20_000):
                    with self.assertRaisesRegex(ValueError, "size limit"):
                        await read_curated_feed(client, "https://origin.example/first")
                self.assertEqual([c.args[0] for c in validate.call_args_list], [
                    "https://origin.example/first", "https://publisher.example/feed",
                ])
                self.assertEqual(stream.delivered, 2)

        asyncio.run(verify())

    def test_paid_quota_is_atomic_across_connections(self):
        self.assertTrue(charge_limit("batch-analysis", 80, 100, 3600))
        self.assertFalse(charge_limit("batch-analysis", 25, 100, 3600))
        self.assertTrue(charge_limit("batch-analysis", 20, 100, 3600))
        self.assertFalse(charge_limit("batch-analysis", 1, 100, 3600))

    def test_pdfs_escape_text_and_use_unique_names(self):
        title = "Research <draft> & review"
        first = create_pdf(title, [{"pillar": "AI/I", "summary": "Revenue < estimates & consensus"}], self.directory)
        second = create_pdf(title, [], self.directory)
        self.assertNotEqual(first, second)
        self.assertTrue(is_batch_report_filename(first.name))
        self.assertTrue(first.read_bytes().startswith(b"%PDF"))

    def test_public_fetch_pins_the_validated_address(self):
        record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("app.options.public_http.socket.getaddrinfo", return_value=[record]) as dns:
            url, headers, tls = asyncio.run(pinned_public_request("https://news.example.com/story"))
        self.assertEqual(url, "https://93.184.216.34/story")
        self.assertEqual(headers["Host"], "news.example.com")
        self.assertEqual(tls["sni_hostname"], "news.example.com")
        dns.assert_called_once()

    def test_public_fetch_rejects_mixed_dns_answers(self):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))
                   for ip in ("93.184.216.34", "192.168.1.10")]
        with patch("app.options.public_http.socket.getaddrinfo", return_value=records):
            with self.assertRaises(ValueError):
                resolve_public_source("https://news.example.com/story")
