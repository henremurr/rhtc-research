import asyncio
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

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
