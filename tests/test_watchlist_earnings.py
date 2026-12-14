import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock

from app.options import api


def test_watchlist_refresh_saves_multiple_forward_dates_and_reports_distinct_counts(monkeypatch, tmp_path):
    monkeypatch.setenv("RHTC_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINNHUB_API_KEY", "test-token")
    monkeypatch.setattr(api, "read_watchlist", lambda: [
        {"symbol": "AAA", "quantity": 100}, {"symbol": "AAA"}, {"symbol": "BBB"},
    ])
    monkeypatch.setattr(api, "_WATCHLIST_EARNINGS_WINDOWS", 4)
    monkeypatch.setattr(api, "_watchlist_earnings_task", None)
    monkeypatch.setattr(api, "_watchlist_earnings_progress", {"state": "idle"})
    today = date.today()
    old_date = today + timedelta(days=3)
    api.persist_ticker_earnings("AAA", {"next_earnings": {"date": old_date.isoformat()}})
    api.persist_ticker_earnings("ZZZ", {"next_earnings": {"date": old_date.isoformat()}})
    api._save_watchlist_earnings_window(
        {"AAA"}, today + timedelta(days=31), today + timedelta(days=61),
        {("AAA", (today + timedelta(days=40)).isoformat()): {"date": (today + timedelta(days=40)).isoformat()}},
    )

    async def calendar(_client, path, params):
        assert path == "/calendar/earnings"
        start = date.fromisoformat(params["from"])
        if start == today:
            event = {"symbol": "AAA", "date": (today + timedelta(days=4)).isoformat(), "epsEstimate": 1.5}
            return {"earningsCalendar": [event, event, {"symbol": "OTHER", "date": params["from"]}]}
        if start == today + timedelta(days=31):
            raise ValueError("Missing calendar")
        if start == today + timedelta(days=62):
            return {"earningsCalendar": [{"symbol": "BBB", "date": params["from"]}]}
        return {"earningsCalendar": [{"symbol": "AAA", "date": params["from"]}]}

    request = AsyncMock(side_effect=calendar)
    monkeypatch.setattr(api, "_finnhub_api_json", request)

    async def refresh_and_verify():
        assert (await api.start_watchlist_earnings_refresh())["state"] == "running"
        task = api._watchlist_earnings_task
        assert (await api.start_watchlist_earnings_refresh())["state"] == "running"
        assert task is api._watchlist_earnings_task
        await task
        assert await api.watchlist_earnings_refresh_status() == {
            "state": "complete", "completed": 4, "total": 4, "dates": 3, "tickers": 2, "failed_windows": 1,
        }
        events = (await api.get_earnings_report(max_investment=None, eps_sign="all"))["events"]
        assert [(row["symbol"], (date.fromisoformat(row["date"]) - today).days) for row in events] == [
            ("ZZZ", 3), ("AAA", 4), ("AAA", 40), ("BBB", 62), ("AAA", 93),
        ]
        assert events[1]["eps_estimate"] == 1.5
        assert events[1]["is_holding"]

    asyncio.run(refresh_and_verify())
