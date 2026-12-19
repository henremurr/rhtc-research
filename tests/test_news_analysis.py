import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.options import news


class NewsAnalysisTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_model_retries_with_web_search_and_citations(self):
        error = Exception("Model unavailable")
        error.status_code = 404
        citation = SimpleNamespace(type="url_citation", url="https://example.org/news", title="Source")
        message = SimpleNamespace(content=[SimpleNamespace(annotations=[citation])])
        response = SimpleNamespace(output_text="Impact", output=[message])
        create = AsyncMock(side_effect=[error, response])
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "RHTC_DATA_DIR": directory,
            "OPENAI_API_KEY": "test",
            "OPENAI_ANALYSIS_MODEL": "gpt-5-mini",
            "RHTC_NEWS_ANALYSIS_FALLBACK_MODEL": "gpt-5.4-mini",
        }), patch("app.options.api.read_watchlist", return_value=[]), patch("openai.AsyncOpenAI") as client:
            client.return_value.responses.create = create
            result = await news.analyze_news_story(news.NewsAnalysisInput(title="Story", url=citation.url))

        primary, retry = [call.kwargs for call in create.await_args_list]
        self.assertEqual(primary["model"], "gpt-5-mini")
        self.assertEqual(retry["model"], "gpt-5.4-mini")
        self.assertEqual(retry["reasoning"], {"effort": "low"})
        self.assertEqual(retry["tools"], [{"type": "web_search"}])
        self.assertEqual(retry["input"], primary["input"])
        self.assertEqual(result["analysis"], "Impact")
        self.assertEqual(result["citations"], [{"url": citation.url, "title": "Source"}])
