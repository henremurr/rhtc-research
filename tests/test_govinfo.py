from datetime import date, datetime, timezone
import unittest
import asyncio
import os
import tempfile
from contextlib import closing
from unittest.mock import patch, AsyncMock, MagicMock
from types import SimpleNamespace
from fastapi import HTTPException
from app.options import govinfo
from app import application_metrics

class TestGovInfo(unittest.TestCase):
    def test_config(self):
        self.assertEqual(govinfo.Config().daily_limit,30)
        self.assertEqual(govinfo.Config().time_pt,"05:00")
        with self.assertRaises(ValueError):
            govinfo.Config(daily_limit=31)
        for code in govinfo.COLLECTIONS:
            query=govinfo.search_payload(code,date(2026,12,1))
            self.assertIn("lastModified:range(2026-12-01T00:00:00Z,)",query["query"])
            self.assertEqual(query["sorts"][0]["field"],"lastModified")
            self.assertEqual(query["pageSize"],"500")
    def test_document_version_and_relevance(self):
        raw={"packageId":"BILLS-119hr7273eh","collectionCode":"BILLS","title":"NASA Authorization Act","dateIssued":"2026-12-01","lastModified":"2026-12-19T00:00:00Z"}
        d=govinfo.normalize(raw,date(2026,12,22),date(2026,12,15))
        self.assertEqual(d["peak"],"DS/I")
        self.assertIn("Passed House",d["stage"])
        self.assertIn("does not establish a contract award",govinfo.evidence(d))
        self.assertIsNone(govinfo.normalize({**raw,"packageId":"../../bad"},date(2026,12,22),date(2026,12,15)))
        self.assertIsNone(govinfo.normalize({**raw,"title":"Local bridge naming"},date(2026,12,22),date(2026,12,15)))
    def test_fr_dates_and_stage(self):
        raw={"packageId":"FR-2026-12-01","granuleId":"2026-12345","collectionCode":"FR","title":"Advanced nuclear reactor licensing","dateIssued":"2026-12-01","lastModified":"2026-12-19T00:00:00Z"}
        d=govinfo.normalize(raw,date(2026,12,22),date(2026,12,15))
        govinfo.enrich_text(d,"<p>ACTION: Final rule.</p><p>DATES: This rule is effective January 15, 2027.</p><p>Advanced nuclear reactor licensing.</p>")
        self.assertEqual(d["stage"],"Final rule")
        self.assertEqual(d["dates"],[{"date":"2027-01-15","label":"Effective date"}])
        self.assertIsNone(govinfo.normalize({**raw,"granuleId":""},date(2026,12,22),date(2026,12,15)))
    def test_persisted_dedup_and_official_record_protection(self):
        from app.options import news
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp}):
            from app.options.api import connect_watchlist_db
            with closing(connect_watchlist_db()) as watchlist:
                self.assertTrue(watchlist.execute("SELECT 1 FROM symbols LIMIT 1").fetchone())
            raw={"packageId":"BILLS-119hr7273eh","collectionCode":"BILLS","title":"NASA Authorization Act","dateIssued":"2026-12-01","lastModified":"2026-12-19T00:00:00Z"}
            d=govinfo.normalize(raw,date(2026,12,22),date(2026,12,15))
            with closing(govinfo.db()) as c:
                c.execute("BEGIN IMMEDIATE")
                self.assertEqual(govinfo.store_documents(c,[d],"2026-12-22T05:00:00-08:00"),(1,0))
                self.assertEqual(govinfo.store_documents(c,[d],"2026-12-22T05:00:00-08:00"),(0,1))
                c.commit()
            news.remove_duplicate_news(lambda *args: None)
            with closing(govinfo.db()) as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM news_items WHERE source='govinfo.gov'").fetchone()[0],1)

    def test_collection_saved_even_if_later_processing_fails(self):
        from app.options.api import connect_watchlist_db
        stamp=datetime(2026,12,22,13,0,tzinfo=timezone.utc)
        record={"packageId":"BILLS-119hr7273eh","collectionCode":"BILLS","title":"NASA Authorization Act","dateIssued":"2026-12-01","lastModified":"2026-12-19T00:00:00Z"}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp,"GOVINFO_API_KEY":"fixture"}), patch.object(govinfo,"now",return_value=stamp):
            with closing(connect_watchlist_db()):
                pass
            govinfo.configure(govinfo.Config(collections=["BILLS","FR"]))
            with patch.object(govinfo,"request",new=AsyncMock(side_effect=[{"results":[record]}, RuntimeError("fixture")])):
                result=asyncio.run(govinfo.run())
            self.assertEqual(result["status"],"failed")
            self.assertEqual(result["added"],1)
            self.assertEqual(result["error"],"search FR: RuntimeError")
            self.assertEqual(govinfo.status()["total"],1)

    def test_larger_page_retains_relevant_records_beyond_100(self):
        stamp=datetime(2026,12,22,13,0,tzinfo=timezone.utc)
        record={"packageId":"BILLS-119hr7273eh","collectionCode":"BILLS","title":"NASA Authorization Act","dateIssued":"2026-12-01","lastModified":"2026-12-19T00:00:00Z"}
        rows=[None]*499+[record,{**record,"packageId":"BILLS-119hr7274eh"}]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp,"GOVINFO_API_KEY":"fixture"}), patch.object(govinfo,"now",return_value=stamp):
            govinfo.configure(govinfo.Config(collections=["BILLS"]))
            with closing(govinfo.db()) as c:
                c.execute("INSERT INTO govinfo_runs(id,started,day,trigger,finished,result) VALUES(?,?,?,?,?,?)",("old",stamp.isoformat(),"2026-12-21","manual",stamp.isoformat(),'{"status":"completed"}'))
                c.commit()
            with patch.object(govinfo,"request",new=AsyncMock(side_effect=[{"results":rows,"count":800},govinfo.RequestLimit()])) as request:
                result=asyncio.run(govinfo.run())
            self.assertEqual(request.call_args_list[0].args[4]["pageSize"],"500")
            self.assertIn("2026-09-23",request.call_args_list[0].args[4]["query"])
            self.assertEqual(result["collections"]["BILLS"],{"retrieved":501,"limit":500,"available":800,"bounded":True,"relevant":1,"duplicates":0,"added":1})
            self.assertEqual(govinfo.status()["total"],1)
            self.assertEqual(result["record_limit"],500)
            with patch.object(govinfo,"request",new=AsyncMock(return_value={"results":[],"count":0})) as followup:
                asyncio.run(govinfo.run())
            self.assertIn("2026-12-15",followup.call_args_list[0].args[4]["query"])

    def test_override_is_explicit_bounded_and_counted(self):
        import httpx
        stamp=datetime(2026,12,22,13,0,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp,"GOVINFO_API_KEY":"fixture"}), patch.object(govinfo,"now",return_value=stamp):
            govinfo.configure(govinfo.Config(daily_limit=1))
            normal,_=govinfo.claim("manual")
            client=AsyncMock()
            client.request.return_value=httpx.Response(200,json={"results":[]},request=httpx.Request("GET","https://api.govinfo.gov/collections"))
            asyncio.run(govinfo.request(client,normal,"GET","/collections"))
            with self.assertRaises(govinfo.RequestLimit):
                asyncio.run(govinfo.request(client,normal,"GET","/collections"))
            with closing(govinfo.db()) as c:
                c.execute("UPDATE govinfo_runs SET finished=? WHERE id=?",(stamp.isoformat(),normal))
                c.commit()
            self.assertIsNone(govinfo.claim("manual"))
            self.assertIsNone(govinfo.claim("scheduled"))
            override,_=govinfo.claim("manual_override")
            self.assertIsNone(govinfo.claim("manual_override"))
            for _ in range(govinfo.OVERRIDE_LIMIT):
                asyncio.run(govinfo.request(client,override,"GET","/collections"))
            with self.assertRaises(govinfo.RequestLimit):
                asyncio.run(govinfo.request(client,override,"GET","/collections"))
            self.assertEqual(govinfo.status()["used_today_utc"],1+govinfo.OVERRIDE_LIMIT)
            self.assertEqual(govinfo.status()["config"]["daily_limit"],1)
            with closing(govinfo.db()) as c:
                c.execute("UPDATE govinfo_runs SET finished=? WHERE id=?",(stamp.isoformat(),override))
                c.execute("UPDATE news_source_settings SET enabled=0 WHERE domain='govinfo.gov'")
                c.commit()
            self.assertIsNone(govinfo.claim("manual_override"))

    def test_provider_throttle_stops_override(self):
        import httpx
        stamp=datetime(2026,12,22,13,0,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp,"GOVINFO_API_KEY":"fixture"}), patch.object(govinfo,"now",return_value=stamp):
            govinfo.configure(govinfo.Config())
            response=httpx.Response(429,request=httpx.Request("POST","https://api.govinfo.gov/search"))
            with patch.object(httpx.AsyncClient,"request",new=AsyncMock(return_value=response)) as request:
                result=asyncio.run(govinfo.run("manual_override"))
            self.assertEqual(result["status"],"provider rate limited (HTTP 429)")
            self.assertEqual(result["requests"],1)
            self.assertEqual(request.await_count,1)

    def test_metrics(self):
        self.assertEqual(application_metrics.provider_for("api.govinfo.gov"),"GovInfo")
        self.assertEqual(application_metrics.estimate_cost("GovInfo","Unspecified",None,None,None,"HTTP"),0)
        self.assertEqual(application_metrics.provider_for("api.govinfo.gov.evil.test"),"Other external")


    def test_document_actions_cache_save_revision_and_manual_analysis(self):
        stamp=datetime(2026,12,22,13,0,tzinfo=timezone.utc)
        raw={"packageId":"BILLS-119hr7273eh","collectionCode":"BILLS","title":"NASA Authorization Act","dateIssued":"2026-12-01","lastModified":"2026-12-19T00:00:00Z"}
        d=govinfo.normalize(raw,date(2026,12,22),date(2026,12,15))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp}), patch.object(govinfo,"TEXT_CACHE",govinfo.OrderedDict()):
            from app.options.api import connect_watchlist_db
            with closing(connect_watchlist_db()):
                pass
            with closing(govinfo.db()) as c:
                govinfo.store_documents(c,[d],stamp.isoformat())
                c.commit()
            def action(name):
                return asyncio.run(govinfo.document_action(govinfo.DocumentAction(url=d["url"],action=name)))
            with patch.object(govinfo,"fetch_document_text",new=AsyncMock(return_value="Full official text")) as fetch, patch.object(govinfo,"generate_document_brief",new=AsyncMock(return_value={"briefing":"## Key points\\n- Positive","partial":False,"analysis_version":govinfo.ANALYSIS_VERSION,"estimated_cost_usd":0.01})) as analyze:
                self.assertEqual(action("view")["text"],"Full official text")
                self.assertFalse(action("view")["saved"])
                self.assertTrue(action("save")["saved"])
                self.assertEqual(fetch.await_count,1)
                self.assertEqual(analyze.await_count,0)
                self.assertEqual(govinfo.analyzed()["analyzed_urls"],[])
                govinfo.TEXT_CACHE.clear()
                self.assertTrue(action("view")["saved"])
                self.assertEqual(fetch.await_count,1)
                with closing(govinfo.db()) as c:
                    c.execute("INSERT INTO govinfo_briefings VALUES(?,?,?,?)",(d["url"],d["modified"],"old",'{"partial":true,"briefing":"old"}'))
                    c.commit()
                self.assertEqual(govinfo.analyzed()["analyzed_urls"],[])
                self.assertFalse(action("analyze")["cached"])
                self.assertTrue(action("analyze")["cached"])
                self.assertEqual(analyze.await_count,1)
                self.assertEqual(govinfo.analyzed()["analyzed_urls"],[d["url"]])
                self.assertEqual(govinfo.status()["analyzed_urls"],[d["url"]])
                with closing(govinfo.db()) as c:
                    c.execute("UPDATE govinfo_documents SET modified=?,metadata=? WHERE url=?",("new",__import__("json").dumps({**d,"modified":"new"}),d["url"]))
                    c.commit()
                self.assertEqual(govinfo.analyzed()["analyzed_urls"],[])
                self.assertFalse(action("view")["saved"])
                self.assertEqual(fetch.await_count,2)
                self.assertFalse(action("analyze")["cached"])
                self.assertEqual(analyze.await_count,2)
                self.assertEqual(govinfo.analyzed()["analyzed_urls"],[d["url"]])

    def test_document_analysis_uses_shared_model_fallback_and_no_search(self):
        from app import model_fallbacks
        doc={"title":"NASA Authorization Act","stage":"Passed House"}
        class ProviderError(Exception):
            def __init__(self,status,code):
                self.status_code=status
                self.code=code
        response=SimpleNamespace(output_text="## Key points\n- [positive] Test\n## Takeaway\n- [neutral] Monitor",usage=None)
        request=AsyncMock(side_effect=[ProviderError(404,"model_not_found"),response])
        client=MagicMock()
        client.responses.create=request
        client.__aenter__=AsyncMock(return_value=client)
        client.__aexit__=AsyncMock(return_value=False)
        with patch.dict(os.environ,{"OPENAI_API_KEY":"fixture","OPENAI_ANALYSIS_MODEL":"fixture-unavailable","OPENAI_TEXT_FALLBACK_MODEL":"fixture-fallback"}), patch.object(application_metrics,"_enabled",False), patch("openai.AsyncOpenAI",return_value=client):
            result=asyncio.run(govinfo.generate_document_brief(doc,"Official text",[{"ticker":"RKLB","held":True}]))
            self.assertIn("Test",result["briefing"])
            self.assertEqual(request.await_count,2)
            self.assertEqual([call.kwargs["model"] for call in request.await_args_list],["fixture-unavailable","fixture-fallback"])
            for call in request.await_args_list:
                self.assertNotIn("reasoning",call.kwargs)
                self.assertNotIn("tools",call.kwargs)
                self.assertFalse(call.kwargs["store"])
            request.reset_mock(side_effect=True)
            request.side_effect=ProviderError(409,"budget_deferred")
            with self.assertRaises(HTTPException) as duplicate:
                asyncio.run(govinfo.generate_sec_brief(doc,"Official text",[]))
            self.assertEqual(duplicate.exception.headers["X-Research-Deferred"],"duplicate")
            request.reset_mock(side_effect=True)
            request.side_effect=ProviderError(403,"budget_deferred")
            request.side_effect.body={"reason":"Daily budget reached."}
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(govinfo.generate_document_brief(doc,"Official text",[]))
            self.assertEqual(caught.exception.status_code,403)
            self.assertIn("API Cost Management",caught.exception.detail)
            self.assertIn("Daily budget reached.",caught.exception.detail)
            self.assertEqual(request.await_count,1)

    def test_full_document_sections_and_economic_prompt(self):
        import json
        content="Beginning provision\n"+"Middle exception\n"*20+"Final provision"
        portfolio=[{"ticker":"NVDA","held":True},{"ticker":"AMD","held":False}]
        doc={"title":"Export controls","stage":"Enrolled bill"}
        response=SimpleNamespace(output_text="## Economic transmission\n- [neutral] Test",usage=None,status="completed")
        request=AsyncMock(return_value=response)
        client=MagicMock()
        client.__aenter__=AsyncMock(return_value=client)
        client.__aexit__=AsyncMock(return_value=False)
        with patch.object(govinfo,"ANALYSIS_CHARS",100), patch.dict(os.environ,{"OPENAI_API_KEY":"fixture"}), patch("openai.AsyncOpenAI",return_value=client), patch("app.model_fallbacks.response_with_fallback",new=request), patch("app.options.news.news_summary_response_cost",return_value=0.01):
            result=asyncio.run(govinfo.generate_document_brief(doc,content,portfolio))
        inputs=[json.loads(call.kwargs["input"]) for call in request.await_args_list]
        self.assertEqual("".join(item["official_text"] for item in inputs[:-1]),content)
        self.assertEqual(len(inputs[-1]["evidence_from_all_sections"]),result["sections_reviewed"])
        self.assertEqual(inputs[-1]["portfolio"],portfolio)
        self.assertEqual(result["reviewed_characters"],len(content))
        self.assertAlmostEqual(result["estimated_cost_usd"],len(inputs)*0.01)
        self.assertFalse(result["partial"])
        self.assertIn("profitability",request.await_args_list[-1].kwargs["instructions"])
        self.assertIn("why lawmakers",request.await_args_list[-1].kwargs["instructions"])

    def test_document_analysis_retries_only_token_ceiling_and_counts_cost(self):
        doc={"title":"Test bill","stage":"Introduced"}
        incomplete=SimpleNamespace(output_text="Truncated",status="incomplete",
                                   incomplete_details=SimpleNamespace(reason="max_output_tokens"))
        complete=SimpleNamespace(output_text="## Takeaway\n- [neutral] Complete",status="completed")
        request=AsyncMock(side_effect=[incomplete,complete])
        client=MagicMock()
        client.__aenter__=AsyncMock(return_value=client)
        client.__aexit__=AsyncMock(return_value=False)
        with patch.dict(os.environ,{"OPENAI_API_KEY":"fixture"}), patch("openai.AsyncOpenAI",return_value=client), patch("app.model_fallbacks.response_with_fallback",new=request), patch("app.options.news.news_summary_response_cost",return_value=0.02):
            result=asyncio.run(govinfo.generate_document_brief(doc,"Full official text",[]))
            self.assertEqual(result["briefing"],complete.output_text)
            self.assertAlmostEqual(result["estimated_cost_usd"],0.04)
            first,second=request.await_args_list
            self.assertEqual(first.kwargs["input"],second.kwargs["input"])
            self.assertEqual(second.kwargs["max_output_tokens"],2*first.kwargs["max_output_tokens"])
            self.assertEqual(first.kwargs["reasoning"],{"effort":"low"})
            request.reset_mock(side_effect=True)
            request.side_effect=[incomplete,incomplete]
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(govinfo.generate_document_brief(doc,"Full official text",[]))
            self.assertIn("one retry",caught.exception.detail)
            self.assertEqual(request.await_count,2)
            request.reset_mock(side_effect=True)
            request.side_effect=[SimpleNamespace(output_text="",status="incomplete",
                                  incomplete_details={"reason":"content_filter"})]
            with self.assertRaises(HTTPException):
                asyncio.run(govinfo.generate_document_brief(doc,"Full official text",[]))
            self.assertEqual(request.await_count,1)

    def test_invalid_prompt_has_specific_error_without_retry(self):
        class Rejected(Exception):
            status_code=400
            code="invalid_prompt"
        client=MagicMock()
        client.__aenter__=AsyncMock(return_value=client)
        client.__aexit__=AsyncMock(return_value=False)
        request=AsyncMock(side_effect=Rejected())
        with patch.dict(os.environ,{"OPENAI_API_KEY":"fixture"}), patch("openai.AsyncOpenAI",return_value=client), patch("app.model_fallbacks.response_with_fallback",new=request):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(govinfo.generate_sec_executive_brief({"title":"Test","stage":"Stored evidence"},"Evidence",[]))
        self.assertIn("invalid_prompt",caught.exception.detail)
        self.assertEqual(request.await_count,1)

    def test_official_text_parser(self):
        text=govinfo.official_text("<html><head><title>hidden</title></head><body><pre>SEC. 1. Test &amp; data.\\nSEC. 2. End.</pre><script>bad()</script></body></html>")
        self.assertEqual(text,"SEC. 1. Test & data.\\nSEC. 2. End.")

    def test_dashboard_govinfo_reads_inside_existing_write_transaction(self):
        stamp=datetime(2026,12,22,13,0,tzinfo=timezone.utc)
        raw={"packageId":"BILLS-119hr7273eh","collectionCode":"BILLS","title":"NASA Authorization Act","dateIssued":"2026-12-20","lastModified":"2026-12-21T00:00:00Z"}
        d=govinfo.normalize(raw,date(2026,12,22),date(2026,12,15))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RHTC_DATA_DIR":tmp,"GOVINFO_API_KEY":"fixture"}):
            from app.options.api import connect_watchlist_db
            with closing(connect_watchlist_db()):
                pass
            with closing(govinfo.db()) as c:
                govinfo.store_documents(c,[d],stamp.isoformat())
                c.commit()
                c.execute("BEGIN IMMEDIATE")
                with patch.object(govinfo,"db",side_effect=AssertionError("Dashboard must not open a second writer")):
                    self.assertEqual(len(govinfo.calendar_records(stamp.date(),c)),1)
                    self.assertEqual(govinfo.calendar_health(c)["count"],1)
                    govinfo.holding_reviews([{"ticker":"NASA","shares":100}],stamp.date(),c)
                    self.assertEqual(len(govinfo.calendar_records(stamp.date())),1)
                    govinfo.holding_reviews([{"ticker":"NASA","shares":100}],stamp.date())
                self.assertTrue(c.in_transaction)
                c.rollback()

if __name__=="__main__":
    unittest.main()
