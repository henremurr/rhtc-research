import asyncio
import csv
from datetime import date
import io
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from reportlab.pdfgen.canvas import Canvas

from app.options import api
from app.options.ask_three_peaks import Answer, Brief, Point, collect_evidence, response_payload
from app.options.ask_transactions import transaction_window
from app.options.trading_import import HEADERS, import_history
from main import app


class AskThreePeaksTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "RHTC_DATA_DIR": directory,
            "RHTC_PASSKEY_MODE": "required",
            "OPENAI_API_KEY": "fixture-only",
        }))
        self.client = TestClient(app, base_url="https://dashboard.rhtc2025.com")

    def import_rows(self, account, rows):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(HEADERS)
        writer.writerows(rows)
        import_history(api.watchlist_db_path(), account, buffer.getvalue().encode())

    def test_research_page_and_both_model_routes_require_signin(self):
        self.assertEqual(self.client.get("/options/ask-three-peaks", follow_redirects=False).status_code, 303)
        for route in ("/options/api/ask-three-peaks", "/options/api/ask-three-peaks/discussion-summary"):
            self.assertEqual(self.client.post(route, json={}).status_code, 401)
        with patch("app.options.api.dashboard_authenticated", return_value=True):
            page = self.client.get("/options/ask-three-peaks")
            self.assertEqual(page.status_code, 200)
            self.assertIn("Print discussion summary", page.text)
            self.assertIn("no-store", page.headers["cache-control"])

    def test_pasted_image_ocr_requires_login_and_returns_text_before_analysis(self):
        path = "/options/api/ask-three-peaks/ocr"
        self.assertEqual(self.client.post(path, content=b"image").status_code, 401)
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.news_ocr.extract", return_value=("Revenue $500", [])
        ) as extract, patch("app.options.api.ask_three_peaks") as ask:
            self.assertEqual(self.client.post(path, content=b"not an image").status_code, 422)
            image = bytes.fromhex("ffd8ff")
            result = self.client.post(path, content=image)
            self.assertEqual(result.json(), {"text": "Revenue $500", "partial": False})
            self.assertIn("no-store", result.headers["cache-control"])
            extract.return_value = ("", ["No readable text"])
            self.assertEqual(self.client.post(path, content=image).status_code, 422)
            ask.assert_not_called()

    def test_uploads_are_citable_and_not_echoed_in_source_details(self):
        path = "/options/api/ask-three-peaks/uploads"
        self.assertEqual(self.client.post(path).status_code, 401)
        answer = Answer(status="answered", bottom_line=Point(text="Reviewed.", sources=["S1", "S2", "S3"]),
                        developments=[], risks_and_gaps=[], hypotheses=[], what_to_watch=[])
        result = type("Result", (), {"status": "completed", "model": "fixture", "output_text": answer.model_dump_json()})
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.collect_evidence", side_effect=lambda *_: ([], [])
        ), patch("app.options.ask_three_peaks.response_with_fallback", new_callable=AsyncMock, return_value=result) as model:
            files = [("files", ("report.pdf", b"%PDF-1.7")), ("files", ("photo.jpg", b"\xff\xd8\xffimage")),
                     ("files", ("prices.csv", b"private,123"))]
            response = self.client.post(path, data={"question": "{}"}, files=files)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["coverage"]["Attachment"], 3)
            self.assertNotIn("private,123", response.text)
            parts = model.call_args.kwargs["input"][0]["content"]
            self.assertTrue(parts[2]["file_data"].startswith("data:application/pdf;base64,"))
            self.assertTrue(parts[4]["image_url"].startswith("data:image/jpeg;base64,"))
            self.assertEqual(parts[6]["text"], "private,123")
            for invalid in [[("files", ("bad.jpg", b"not an image"))], files * 2,
                            [("files", ("large.txt", b"x" * 60001))]]:
                self.assertIn(self.client.post(path, data={"question": "{}"}, files=invalid).status_code, (400, 422))
            model.assert_awaited_once()
            response = self.client.post(path, data={"question": "{}", "ocr-1": "Adjusted 501"}, files=files)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("Adjusted 501", response.text)
            parts = model.call_args.kwargs["input"][0]["content"]
            self.assertEqual(parts[4]["type"], "input_image")
            self.assertEqual(parts[5]["text"], "Reviewed OCR for S2\nAdjusted 501")
            self.assertEqual(parts[7]["text"], "private,123")
            self.assertEqual(response.json()["coverage"]["Attachment"], 3)

    def test_transactions_aggregate_all_accounts_and_match_narrow_scope(self):
        rows = [
            ["06/17/2026", "YOU BOUGHT", "OKLO", "", "", "10", "2", "0.4", "", "", "-20.4", "", ""],
            ["06/20/2026", "MARGIN INTEREST", "", "", "", "", "", "", "", "", "-5.23", "", ""],
        ]
        self.import_rows("Fidelity Brokerage", rows)
        self.import_rows("Fidelity IRA", [rows[0]])
        self.import_rows("private-id-123", [["06/21/2026", "DIVIDEND RECEIVED", "MU", "", "", "", "", "",
                                            "", "", "4", "", ""]])

        with patch("app.options.prediction_markets.research_context", return_value={"selected": []}):
            broad, _ = collect_evidence("What happened in all accounts during June 2026?", [])
            narrow, _ = collect_evidence("What did I buy in OKLO in Fidelity IRA during June 2026?", [])
        transaction_records = [row for row in broad if row["kind"] == "Account transactions"]
        detail = "".join(record["detail"] for record in transaction_records)
        self.assertIn('"count":4', detail)
        self.assertIn('"Margin interest":[1,1,"-5.23"', detail)
        self.assertIn('"stock_buy":[1,1,"-20.4","0.4"', detail)
        self.assertIn("Unclassified account 1", detail)
        self.assertNotIn("private-id-123", detail)
        scoped = "".join(row["detail"] for row in narrow if row["kind"] == "Account transactions")
        self.assertIn('"count":1', scoped)
        self.assertIn("Fidelity IRA", scoped)
        self.assertNotIn("Fidelity Brokerage", scoped)

    def test_calendar_periods(self):
        self.assertEqual(transaction_window("last week", date(2026, 12, 4)),
                         (date(2026, 11, 23), date(2026, 11, 29)))
        self.assertEqual(transaction_window("in February 2024", date(2026, 12, 4)),
                         (date(2024, 2, 1), date(2024, 2, 29)))

    def test_unknown_citation_is_rejected_and_insufficient_data_is_valid(self):
        answer = Answer(status="insufficient_evidence", bottom_line=Point(text="No record", sources=[]),
                        developments=[], risks_and_gaps=[], hypotheses=[], what_to_watch=[])
        self.assertEqual(response_payload(answer, [], [])["status"], "insufficient_evidence")
        answer.bottom_line.sources = ["S99"]
        with self.assertRaises(ValueError):
            response_payload(answer, [], [])

    def test_print_summary_uses_all_turns_and_only_valid_references(self):
        turns = [{"question": "What changed?", "findings": "Demand grew [R1]", "source_ids": ["R1"]},
                 {"question": "What is missing?", "findings": "Power delivery dates remain unknown.", "source_ids": []}]
        brief = Brief(title="Demand and power delivery",
                      sections=[{"heading": "",
                                 "paragraphs": [{"text": "Demand grew.", "sources": ["R1"]}]},
                                {"heading": "What remains uncertain",
                                 "paragraphs": [{"text": "Power delivery dates remain unknown.", "sources": []}]}])
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.generate", new_callable=AsyncMock, return_value=brief
        ) as provider:
            response = self.client.post("/options/api/ask-three-peaks/discussion-summary", json={"turns": turns})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["title"], brief.title)
            self.assertEqual(provider.await_args.args[-1]["turns"], turns)
            brief.sections[0].paragraphs[0].sources = ["R99"]
            self.assertEqual(self.client.post("/options/api/ask-three-peaks/discussion-summary",
                                              json={"turns": turns}).status_code, 502)

    def test_print_summary_retries_a_transient_provider_response(self):
        requests = []

        def respond(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(503, headers={"retry-after": "0.01"})
            return httpx.Response(200, json={
                "status": "completed",
                "output": [{"type": "message", "content": [{
                    "type": "output_text",
                    "text": '{"title":"Demand","sections":[{"heading":"","paragraphs":[{"text":"Demand grew.","sources":["R1"]}]}]}',
                }]}],
            })

        def model_client(**kwargs):
            return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))

        turns = [{"question": "What changed?", "findings": "Demand grew [R1]", "source_ids": ["R1"]}]
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.AsyncOpenAI", side_effect=model_client
        ):
            response = self.client.post("/options/api/ask-three-peaks/discussion-summary", json={"turns": turns})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["title"], "Demand")
        self.assertEqual(len(requests), 2)

    def test_exhausted_credits_are_distinct_from_throttling(self):
        def model_client(**kwargs):
            transport = httpx.MockTransport(lambda request: httpx.Response(
                429, json={"error": {"code": "credit_balance_exhausted", "message": "private"}}))
            return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=transport))

        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.collect_evidence", return_value=([], [])
        ), patch("app.options.ask_three_peaks.AsyncOpenAI", side_effect=model_client):
            response = self.client.post("/options/api/ask-three-peaks", json={"question": "What changed?"})
            audit = self.client.get("/options/api/infrastructure-inventory").json()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["X-Analysis-Status"], "credits")
        self.assertIn("credits are exhausted", response.json()["detail"])
        self.assertTrue(audit["analysis_health"]["billing"])
        self.assertNotIn("private", response.text)

    def test_answer_retries_an_unavailable_model_with_the_same_schema(self):
        requests = []
        answer = Answer(
            status="answered", bottom_line=Point(text="A filing is available.", sources=["S1"]),
            developments=[], risks_and_gaps=[], hypotheses=[], what_to_watch=[],
        )

        def respond(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                return httpx.Response(404, json={"error": {"code": "model_not_found"}})
            return httpx.Response(200, json={
                "status": "completed",
                "output": [{"type": "message", "content": [{
                    "type": "output_text", "text": answer.model_dump_json(),
                }]}],
            })

        def model_client(**kwargs):
            return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))

        evidence = [{"id": "S1", "kind": "News", "title": "Filing", "detail": "A filing is available."}]
        with patch.dict(os.environ, {"OPENAI_ANALYSIS_MODEL": "unavailable-model",
                                     "RHTC_ASK_THREE_PEAKS_FALLBACK_MODEL": "gpt-5.4-mini"}), patch(
            "app.options.api.dashboard_authenticated", return_value=True
        ), patch("app.options.ask_three_peaks.collect_evidence", return_value=(evidence, [])), patch(
            "app.options.ask_three_peaks.AsyncOpenAI", side_effect=model_client
        ):
            response = self.client.post("/options/api/ask-three-peaks", json={"question": "What changed?"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["bottom_line"]["sources"], ["S1"])
        self.assertEqual([request["model"] for request in requests], ["unavailable-model", "gpt-5.4-mini"])
        self.assertEqual(requests[0]["text"], requests[1]["text"])
        self.assertEqual(requests[0]["input"], requests[1]["input"])

    def test_source_fetch_extracts_pdf_without_filename_extension(self):
        pdf = io.BytesIO()
        page = Canvas(pdf)
        page.drawString(60, 700, "Rocket Lab backlog reached $3.57 billion.")
        page.save()
        client = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf.getvalue())
        ))
        url = "https://investors.example.com/static-files/abc"
        with patch("app.options.api.httpx.AsyncClient", return_value=client), patch(
            "app.options.api.pinned_public_request", new_callable=AsyncMock,
            return_value=("https://192.0.2.1/static-files/abc", {"Host": "investors.example.com"}, {}),
        ):
            documents, audit = asyncio.run(api.fetch_saved_stock_sources(
                [{"url": url}], excerpt_limit=11000, excerpt_terms=("backlog",),
            ))
        self.assertEqual(audit[0]["status"], "reviewed")
        self.assertEqual(documents[0]["url"], url)
        self.assertIn("$3.57 billion", documents[0]["content"])

    def test_link_only_followup_adds_source_and_reports_unavailable_link(self):
        pdf = "https://investors.example.com/static-files/abc"
        missing = "https://example.com/unavailable"
        answer = Answer(status="answered", bottom_line=Point(text="Backlog grew.", sources=["S1"]),
                        developments=[], risks_and_gaps=[], hypotheses=[], what_to_watch=[])

        async def fetch(links, **kwargs):
            url = links[0]["url"]
            return ([{"title": "Earnings presentation", "content": "Backlog grew."}], []) if url == pdf else ([], [])

        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.collect_evidence", return_value=([], [])
        ), patch("app.options.api.fetch_saved_stock_sources", side_effect=fetch) as fetch_source, patch(
            "app.options.ask_three_peaks.generate", new_callable=AsyncMock, return_value=answer
        ) as provider:
            response = self.client.post("/options/api/ask-three-peaks", json={
                "question": pdf, "source_urls": [pdf, missing],
                "history": [{"question": "What is the backlog?", "answer": "No saved figure."}],
            })

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["sources"][0]["url"], pdf)
        self.assertEqual(payload["sources"][0]["kind"], "Linked source")
        self.assertEqual(payload["source_urls"], [pdf, missing])
        self.assertIn(missing, payload["coverage_gaps"][0])
        self.assertEqual(fetch_source.await_count, 2)
        self.assertIn("previous research question", provider.await_args.args[-1]["question"])

    def test_ask_retries_unknown_evidence_reference(self):
        record = {"id": "S1", "kind": "News"}
        valid = Answer(status="answered", bottom_line=Point(text="Backlog grew.", sources=["S1"]),
                       developments=[], risks_and_gaps=[], hypotheses=[], what_to_watch=[])
        invalid = valid.model_copy(update={"bottom_line": Point(text="Backlog grew.", sources=["S99"])})
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.collect_evidence", return_value=([record], [])
        ) as collect, patch(
            "app.options.ask_three_peaks.generate", new_callable=AsyncMock, side_effect=[invalid, valid]
        ) as provider:
            response = self.client.post("/options/api/ask-three-peaks", json={"question": "What changed?"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sources"], [record])
        collect.assert_called_once()
        self.assertEqual(provider.await_count, 2)
        self.assertIn("exact evidence IDs", provider.await_args.args[1])

    def test_ask_route_forwards_followup_and_saved_citations(self):
        record = {"id": "S1", "kind": "News", "title": "Saved article", "date": "2026-06-17",
                  "url": "https://example.com/news", "detail": "An event occurred."}
        answer = Answer(status="answered", bottom_line=Point(text="The event occurred", sources=["S1"]),
                        developments=[], risks_and_gaps=[], hypotheses=[], what_to_watch=[])
        with patch("app.options.api.dashboard_authenticated", return_value=True), patch(
            "app.options.ask_three_peaks.collect_evidence", return_value=([record], [])
        ), patch("app.options.ask_three_peaks.generate", new_callable=AsyncMock, return_value=answer) as provider:
            history = [{"question": "What changed?", "answer": "An event occurred."}]
            response = self.client.post("/options/api/ask-three-peaks",
                                        json={"question": "When was that?", "history": history})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["sources"], [record])
            self.assertEqual(provider.await_args.args[-1]["history"], history)
