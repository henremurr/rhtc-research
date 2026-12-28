import json
from contextlib import closing

from app.options import edgar, news


def test_saved_research_is_scoped_bounded_and_read_only(monkeypatch, tmp_path):
    path = tmp_path / "research.sqlite"
    monkeypatch.setattr(news, "db_path", lambda: path)
    assert edgar.saved_research(["ABC"]) == {}
    assert not path.exists()
    with closing(edgar.db()) as db:
        for symbol in ["ABC", "XYZ"]:
            for i in range(4):
                key = symbol + str(i)
                db.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",
                           (key, symbol, f"2026-01-0{i+1}", "4", "{}"))
                db.execute("INSERT INTO edgar_briefs VALUES (?,?)",
                           (key, json.dumps({"briefing": key, "private_field": "excluded"})))
        for i, body in enumerate(["older", "## Outlook\nintro\n## Takeaway\n- [negative] debt\n## Risk\nother"]):
            db.execute("INSERT INTO edgar_executive VALUES (?,?,?)",
                       (str(i), "ABC", json.dumps({"briefing": body, "partial": True, "saved_at": "2026-02-01"})))
        db.commit()
    records = edgar.ticker_context("ABC")["saved_research"]["ABC"]
    assert records[0]["excerpt"] == "- [negative] debt"
    assert records[0]["partial"] and records[0]["saved_at"] == "2026-02-01"
    assert [r["excerpt"] for r in records[1:]] == ["ABC3", "ABC2", "ABC1"]
    assert "excluded" not in json.dumps(records)
    assert edgar.saved_research(["NONE"]) == {}
    assert list(edgar.saved_research(["xyz", "ABC"], max_tickers=1)) == ["XYZ"]
    assert edgar.saved_research(["ABC"], chars=3)["ABC"][0]["excerpt"] == "- […"
    portfolio = edgar.portfolio_research([{"symbol":"ABC"},{"symbol":"XYZ","quantity":10}])
    assert list(portfolio["records"]) == ["XYZ", "ABC"]


def test_news_uses_only_selected_ticker_commentary(monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.options import api

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(news, "db_path", lambda: tmp_path / "news.sqlite")
    url = "https://example.org/news"
    with closing(news.connect_db()) as db:
        db.execute("INSERT INTO news_items(url,title,source,first_seen_at,last_seen_at) VALUES (?, 'Story','Press','','')", (url,))
        db.commit()

    def attach(db, stories):
        for story in stories:
            story["tickers"] = ["ABC", "XYZ"]

    monkeypatch.setattr(news, "attach_brief_tickers", attach)
    monkeypatch.setattr(edgar, "saved_research", lambda symbols, **kw: {s: s+"-prior" for s in symbols})
    response = SimpleNamespace(output_text="Impact", output=[])
    article = AsyncMock(return_value=response)
    summary = AsyncMock(return_value=response)
    monkeypatch.setattr(api, "request_analysis_with_web_search", article)
    monkeypatch.setattr(news, "response_with_fallback", summary)
    asyncio.run(news.analyze_news_story(news.NewsAnalysisInput(title="Story", url=url, tickers=["ABC"])))
    asyncio.run(news._build_news_summary(news.NewsSummaryInput(urls=[url], tickers=["ABC"])))
    for prompt in [article.await_args.args[2], summary.await_args.kwargs["input"]]:
        assert "ABC-prior" in prompt and "XYZ-prior" not in prompt
