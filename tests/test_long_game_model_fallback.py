import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.options.long_game import analyze_long_game


class ModelUnavailable(Exception):
    status_code = 404
    code = "model_not_found"


class LongGameModelFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def analyze(self, create, activity, checkpoint):
        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        with patch("app.options.long_game.evidence_batches", return_value=[[["record", i]] for i in range(9)]):
            return await analyze_long_game(
                client, "gpt-5-unavailable", {"positions": []}, {}, {}, [], "as of",
                activity.append, checkpoint, lambda *_: None, str,
            )

    async def test_fallback_completes_batches_and_reuses_checkpoints_on_resume(self):
        requests, activity, checkpoint = [], [], {}

        async def create(**request):
            requests.append(request)
            await asyncio.sleep(0)
            if request["model"] == "gpt-5-unavailable":
                raise ModelUnavailable()
            self.assertEqual(request["model"], "gpt-4.1-mini")
            self.assertNotIn("reasoning", request)
            return SimpleNamespace(output_text="Analysis text.", status="completed")

        analysis, missing = await self.analyze(create, activity, checkpoint)
        self.assertEqual(missing, 0)
        self.assertIn("## Rationale", analysis)
        self.assertEqual(sum("Continuing with" in line for line in activity), 1)
        self.assertLessEqual(sum(r["model"] == "gpt-5-unavailable" for r in requests), 4)
        self.assertEqual(sum(r["model"] == "gpt-4.1-mini" for r in requests), 12)
        requests.clear()
        self.assertEqual(await self.analyze(create, activity, checkpoint), (analysis, 0))
        self.assertTrue(all(r["model"] == "gpt-5-unavailable" for r in requests))

    async def test_two_unavailable_models_fail_without_shortened_batch_retries(self):
        requests, activity = [], []

        async def create(**request):
            requests.append(request)
            raise ModelUnavailable()

        with self.assertRaises(ModelUnavailable):
            await self.analyze(create, activity, {})
        self.assertEqual([r["model"] for r in requests], ["gpt-5-unavailable", "gpt-4.1-mini"])
        self.assertFalse(any("shorter excerpts" in line for line in activity))
