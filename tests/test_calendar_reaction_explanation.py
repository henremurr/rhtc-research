import asyncio
from datetime import date
from unittest.mock import AsyncMock, patch

import httpx

from app.options.calendar_reaction_explanation import Explanation, explain


def test_scan_uses_dated_public_evidence_and_keeps_tracker_title_private():
    requests = []

    def search(request):
        requests.append(request)
        coverage = {"date": "2026-12-02", "title": "Company earnings", "snippet": "Results after the bell",
                    "url": "https://example.com/earnings"}
        return httpx.Response(200, json={"results": [
            {**coverage, "date": "2026-12-07", "url": "https://example.com/later"},
            {**coverage, "url": "javascript:alert(1)"},
            coverage,
        ]})

    event = {"ticker": "OKTA", "date": "2026-12-01", "title": "Private note",
             "source": "https://example.com", "status": "review target", "category": "AI/I",
             "reaction_mark": {"baseline": "2026-11-30", "session": "2026-12-01", "change_pct": -4.59},
             "earnings_context": {"hour": "amc"}}
    client = httpx.AsyncClient(transport=httpx.MockTransport(search))
    analysis = AsyncMock(return_value=Explanation(summary="The move closed before the release.", citations=[1]))
    with patch("app.options.calendar_reaction_explanation.httpx.AsyncClient", return_value=client), \
         patch("app.options.calendar_reaction_explanation.generate", analysis):
        result = asyncio.run(explain(event, date(2026, 12, 7), "search-key", "analysis-key"))
    assert b"OKTA" in requests[0].content
    assert b"Private note" not in requests[0].content
    context = analysis.await_args.args[-1]
    assert context["public_event"] == ""
    assert context["earnings_session"] == "amc"
    assert len(context["sources"]) == 1
    assert result["sources"] == [{"title": "Company earnings", "url": "https://example.com/earnings",
                                  "date": "2026-12-02"}]
