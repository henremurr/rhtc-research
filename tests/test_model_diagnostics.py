import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from app import application_metrics as metrics, costs, model_diagnostics as diag


class FakePage:
    async def __aiter__(self):
        yield SimpleNamespace(id="gpt-5-mini", shutdown_date="2027-02-01")
        yield SimpleNamespace(id="gpt-5.4-mini")


def fake_client(monkeypatch, response=None, error=None):
    api = SimpleNamespace(models=SimpleNamespace(list=AsyncMock(return_value=FakePage())),
                          responses=SimpleNamespace(create=AsyncMock(return_value=response, side_effect=error)))
    class Context:
        async def __aenter__(self):
            return api
        async def __aexit__(self, *args):
            pass
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_ANALYSIS_MODEL", "gpt-5-mini")
    monkeypatch.setattr(diag, "client", Context)
    return api


def test_catalog_only_lists_and_reports_unknown_retirement(monkeypatch):
    api = fake_client(monkeypatch)
    result = asyncio.run(diag.catalog())
    assert result["status"] == "ok"
    assert result["candidates"][0] == "gpt-5-mini"
    assert result["models"] == [{"id": "gpt-5-mini", "shutdown_date": "2027-02-01"},
                                {"id": "gpt-5.4-mini", "shutdown_date": None}]
    api.responses.create.assert_not_called()


def test_probe_one_request_no_fallback(monkeypatch):
    api = fake_client(monkeypatch, SimpleNamespace(status="completed", output_text="OK",
                       _request_id="req_test", usage=SimpleNamespace(input_tokens=7, output_tokens=1)))
    assert asyncio.run(diag.probe("not-configured"))["status"] == "not_configured"
    api.responses.create.assert_not_called()
    assert asyncio.run(diag.probe("gpt-5-mini"))["status"] == "success"
    api.responses.create.assert_awaited_once_with(model="gpt-5-mini", input="Reply with OK.",
            max_output_tokens=128, store=False, reasoning={"effort":"low"})


def test_probe_rejection_reports_only_safe_identifiers(monkeypatch):
    exc = Exception("secret prompt")
    exc.status_code, exc.code, exc.request_id = 400, "invalid_prompt", "req_safe"
    api = fake_client(monkeypatch, error=exc)
    result = asyncio.run(diag.probe("gpt-5-mini"))
    assert result == {"status": "failed", "model": "gpt-5-mini", "http_status": 400,
                      "code": "invalid_prompt", "request_id": "req_safe"}
    assert api.responses.create.await_count == 1


def test_catalog_bypasses_budget_but_probe_does_not(monkeypatch):
    monkeypatch.setattr(metrics, "_enabled", True)
    monkeypatch.setattr(metrics, "_installed", False)
    monkeypatch.setattr(metrics, "record", lambda *a, **kw: None)
    reserved = []
    def reserve(req, *args):
        reserved.append(req.url.path)
        return (1, "pending")
    monkeypatch.setattr(costs, "reserve", reserve)
    monkeypatch.setattr(costs, "finish", lambda *args: None)
    # Restore patched methods even when running in the full suite.
    monkeypatch.setattr(httpx.AsyncClient, "send", inspect.unwrap(httpx.AsyncClient.send))
    monkeypatch.setattr(httpx.Client, "send", inspect.unwrap(httpx.Client.send))
    metrics.install_http_observers()
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={}))) as client:
            await client.get("https://api.openai.com/v1/models")
            await client.post("https://api.openai.com/v1/responses", json={"model":"gpt-5-mini"})
    asyncio.run(run())
    assert reserved == ["/v1/responses"]
