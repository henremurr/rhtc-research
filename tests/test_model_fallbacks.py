import asyncio
import json

import httpx

from app.models import BatchItem
from app.perplexity_client import analyze_one


def test_sonar_uses_distinct_builtin_fallback_for_unavailable_model(monkeypatch):
    monkeypatch.setenv("PERPLEXITY_API_KEY", "test")
    monkeypatch.setenv("PERPLEXITY_FALLBACK_MODEL", "sonar-pro")
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(400, json={"error": {"message": "Invalid model"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"summary":"Verified"}'}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await analyze_one(client, BatchItem(id="1", url="https://example.org/story"),
                                     "sonar-pro", asyncio.Semaphore(1))

    assert asyncio.run(run())["parsed"] == {"summary": "Verified"}
    assert [payload["model"] for payload in requests] == ["sonar-pro", "sonar"]
    assert requests[0]["messages"] == requests[1]["messages"]
