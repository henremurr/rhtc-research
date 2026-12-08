import asyncio
from datetime import date, timedelta
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest

from app.options import funded_backlog as backlog


SEC = "https://www.sec.gov/Archives/edgar/data/123456/000012345626000001/issuer-10q.htm"
DAY = date.today() - timedelta(days=30)
STAMP = f"{DAY:%B} {DAY.day}, {DAY.year}"
QUOTE = f"As of {STAMP}, funded backlog was approximately $2 billion."
CONVERSION = "We expect to recognize $720 million of funded backlog over the next 12 months."


@pytest.fixture
def anyio_backend():
    return "asyncio"


def response(**changes):
    payload = {
        "symbol": "DEMO", "amount": "$2 billion", "as_of": DAY.isoformat(), "source_url": SEC,
        "evidence": QUOTE,
        "schedule": [{"amount": "$720 million", "period": "next 12 months", "evidence": CONVERSION}],
    }
    payload.update(changes)
    citation = NS(type="url_citation", url=SEC, title="Quarterly filing")
    return NS(status="completed", output_text=json.dumps(payload),
              output=[NS(content=[NS(annotations=[citation])])])


@pytest.mark.anyio
async def test_filing_issuer_and_source_text_verify_amount_and_conversion():
    async def read(_, url, limit):
        assert limit <= 6_000_000
        assert url == SEC
        return f"<p>{QUOTE}</p><p>{CONVERSION}</p>"

    with patch.object(backlog, "_issuer_cik", new=AsyncMock(return_value=123456)), patch.object(backlog, "_read_sec", side_effect=read):
        result = await backlog._verify("DEMO", response())
    assert result["status"] == "available"
    assert result["source_url"] == SEC
    assert result["amount"] == "$2 billion"
    assert result["as_of"] == DAY.isoformat()
    assert result["schedule"] == [
        {"amount": "$720 million", "period": "next 12 months", "evidence": CONVERSION, "source_url": SEC},
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("changes", [
    {"source_url": "https://example.com/not-an-sec-filing"},
    {"amount": "$2"},
    {"amount": "$2 million"},
    {"evidence": f"As of {STAMP}, total backlog was $2 billion."},
    {"symbol": "OTHER"},
])
async def test_unsupported_amount_or_source_cannot_become_a_verified_result(changes):
    with patch.object(backlog, "_read_sec", new_callable=AsyncMock) as read:
        result = await backlog._verify("DEMO", response(**changes))
    assert result["status"] == "unavailable"
    assert result["amount"] is None
    read.assert_not_awaited()


@pytest.mark.anyio
async def test_citation_from_another_issuer_is_rejected_without_document_fetch():
    with patch.object(backlog, "_issuer_cik", new=AsyncMock(return_value=4321)), patch.object(backlog, "_read_sec", new_callable=AsyncMock) as read:
        result = await backlog._verify("DEMO", response())
    assert result["status"] == "unavailable"
    read.assert_not_awaited()


@pytest.mark.anyio
async def test_conversion_value_must_match_funded_amount_period_and_quoted_document():
    schedule = "We expect to recognize 20% of funded backlog in 2027 and 50% in 2028."
    candidates = [{"amount": "50%", "period": "2027", "evidence": schedule},
                  {"amount": "20%", "period": "2027", "evidence": schedule}]
    with patch.object(backlog, "_issuer_cik", new=AsyncMock(return_value=123456)), patch.object(
        backlog, "_read_sec", new=AsyncMock(return_value=f"<p>{QUOTE}</p><p>{schedule}</p>"),
    ):
        result = await backlog._verify("DEMO", response(schedule=candidates))
    assert result["status"] == "available"
    assert [row["amount"] for row in result["schedule"]] == ["20%"]


@pytest.mark.anyio
async def test_same_ticker_coalesces_research_and_global_launch_limit(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setattr(backlog, "_ACTIVE", {})
    monkeypatch.setattr(backlog, "_ATTEMPTS", backlog.deque())
    waiting = asyncio.Event()

    async def fake_lookup(symbol, key):
        await waiting.wait()
        return {"symbol": symbol, "schedule": []}

    with patch.object(backlog, "_lookup", side_effect=fake_lookup) as provider:
        first = asyncio.create_task(backlog.funded_backlog("demo"))
        duplicate = asyncio.create_task(backlog.funded_backlog("DEMO"))
        other = asyncio.create_task(backlog.funded_backlog("OTHER"))
        await asyncio.sleep(0)
        limit = await backlog.funded_backlog("THIRD")
        assert limit["status"] == "unavailable"
        assert "busy" in limit["detail"]
        waiting.set()
        a, b, c = await asyncio.gather(first, duplicate, other)
    assert provider.call_count == 2
    assert (a["symbol"], b["symbol"], c["symbol"]) == ("DEMO", "DEMO", "OTHER")
    assert a is not b
