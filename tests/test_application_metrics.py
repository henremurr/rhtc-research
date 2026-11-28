import asyncio
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from contextlib import closing
import httpx
from app import application_metrics as m


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"RHTC_DATA_DIR":self.tmp.name,"RHTC_METRICS_RATES_JSON":"{}"})
        self.env.start()
        self.enabled = m._enabled
        m._enabled = True

    def tearDown(self):
        m.flush()
        m._enabled = self.enabled
        self.env.stop()
        self.tmp.cleanup()

    def test_usage_and_cost(self):
        self.assertEqual(m.usage_fields({"usage":{"input_tokens":100,"output_tokens":20,"input_tokens_details":{"cached_tokens":30},"output_tokens_details":{"reasoning_tokens":5}}}), (100,20,30,5,None))
        self.assertEqual(m.usage_fields({"usage":{"prompt_tokens":4,"completion_tokens":5,"cost":{"total_cost":.02}}}), (4,5,None,None,.02))
        self.assertEqual(m.usage_fields({}), (None,)*5)
        self.assertIsNone(m.estimate_cost("OpenAI","unknown",10,10,0,"Responses"))

    def test_default_search_rates_distinguish_fast_and_standard_without_tokens(self):
        with patch.dict(os.environ):
            del os.environ["RHTC_METRICS_RATES_JSON"]
            for search_type in ("fast", "standard"):
                request = httpx.Request("POST", "https://api.perplexity.ai/search",
                                        json={"query": "semiconductors", "search_type": search_type})
                response = httpx.Response(200, json={"results": []})
                m._observe(request, response, 200, time.perf_counter())
            m.flush()
            models = {row["model"]: row for row in m.aggregate("all")["models"]}
            self.assertEqual(models["Search Fast"]["estimated_usd"], .001)
            self.assertEqual(models["Search"]["estimated_usd"], .005)
            self.assertEqual(models["Search"]["token_unknown"], 0)

    def test_attribution_persistence_and_unknowns(self):
        m.record("OpenAI","Stock Analysis","test-model","Responses",200,150,(100,20,0,0,None))
        m.record("OpenAI","Covered Call Analysis","test-model","Responses",429,250)
        m.record("Perplexity","News Summary","sonar","Chat",200,180,(10,20,None,None,.03))
        m.flush()
        report=m.aggregate("all")
        self.assertEqual(len(report["models"]),3)
        o=next(r for r in report["providers"] if r["provider"]=="OpenAI")
        self.assertEqual((o["requests"],o["rate_limited"],o["input_tokens"],o["token_unknown"],o["cost_unknown"]),(2,1,100,1,2))
        p=next(r for r in report["providers"] if r["provider"]=="Perplexity")
        self.assertAlmostEqual(p["reported_usd"],.03)
        self.assertEqual(p["reported_count"],1)
        self.assertIsNotNone(report["collection_started"])
        self.assertEqual(len(m.aggregate("all")["models"]),3)

    def test_configured_price_and_no_double_charge(self):
        with patch.dict(os.environ,{"RHTC_METRICS_RATES_JSON":'{"OpenAI":{"test":{"input_per_million":2,"output_per_million":4,"cached_input_per_million":1}}}'}):
            m.record("OpenAI","Test","test","Responses",200,10,(1000,1000,500,0,None))
            m.record("OpenAI","Test","test","Responses",200,10,(1000,1000,500,0,.10))
            m.flush()
        x=m.aggregate("all")["providers"][0]
        self.assertAlmostEqual(x["estimated_usd"],.0055)
        self.assertAlmostEqual(x["reported_usd"],.1)
        self.assertEqual((x["estimated_count"],x["reported_count"]),(1,1))

    def test_period_and_empty(self):
        now=int(datetime(2026,11,28,20,tzinfo=timezone.utc).timestamp())
        expected=int(datetime(2026,11,1,7,tzinfo=timezone.utc).timestamp())
        self.assertEqual(m.start_of("monthly",now),expected)
        self.assertEqual(m.start_of("all",now),0)
        self.assertEqual(m.aggregate("annual",now)["providers"],[])
        for period in m.PERIODS:
            self.assertEqual(m.aggregate(period,now)["period"],period)
        with self.assertRaises(ValueError):
            m.aggregate("invalid",now)

    def test_provider_and_no_secrets(self):
        self.assertEqual(m.provider_for("sandbox.tradier.com"),"Tradier")
        self.assertEqual(m.provider_for("api.openai.com.evil.test"),"Other external")
        self.assertEqual(m.provider_for("api.elections.kalshi.com"),"Kalshi")
        async def exercise():
            @m.workflow("Stock Analysis")
            async def run():
                async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={"usage":{"input_tokens":9,"output_tokens":3},"secret":"DO_NOT_STORE"}))) as client:
                    return await client.post("https://api.openai.com/v1/responses?token=DO_NOT_STORE",json={"model":"test","input":"DO_NOT_STORE"})
            m.install_http_observers()
            return await run()
        self.assertEqual(asyncio.run(exercise()).status_code,200)
        m.flush()
        r=m.aggregate("all")["models"][0]
        self.assertEqual((r["workflow"],r["model"],r["input_tokens"]),("Stock Analysis","test",9))
        with closing(m.connect()) as db:
            self.assertNotIn("DO_NOT_STORE","\n".join(db.iterdump()))

    def test_resources_and_audit(self):
        m.sample_resources()
        m.save_prediction_audit({"checked_at":datetime.now(timezone.utc).isoformat(),"state":"pass","checks":[]},{"used_pct":10},{"all_requests":2},{"Kalshi":{"state":"completed","completed_count":5,"error":"DO_NOT_STORE"}},(100,1000000))
        r=m.aggregate("all")
        self.assertIsNotNone(r["resource"])
        self.assertEqual(r["prediction"]["ingestion"]["Kalshi"]["completed_count"],5)
        self.assertNotIn("error",r["prediction"]["ingestion"]["Kalshi"])
        self.assertEqual(len(r["audit_history"]),1)

if __name__=="__main__":
    unittest.main()
