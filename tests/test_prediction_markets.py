import asyncio
import unittest
import httpx
from app.options.prediction_markets import discover, normalize

class PredictionMarketTests(unittest.TestCase):
    def test_manual_refresh_reuses_running_and_queued_provider_scans(self):
        from unittest.mock import patch
        from app.options import kalshi_ingestion, prediction_markets as pm

        async def exercise():
            started = asyncio.Event()
            release = asyncio.Event()

            async def refresh_kalshi():
                async with kalshi_ingestion.lock:
                    started.set()
                    await release.wait()

            with patch.object(pm, "lock", asyncio.Lock()), patch.object(pm, "manual_scans", set()), patch.object(
                kalshi_ingestion, "lock", asyncio.Lock()
            ), patch.object(kalshi_ingestion, "refresh", side_effect=refresh_kalshi) as refresh:
                async with pm.lock:
                    running = await pm.refresh_markets("polymarket")
                    self.assertEqual(running, {"status": "running", "providers": [],
                                               "running_providers": ["polymarket"]})
                    mixed = await pm.refresh_markets("all")
                    self.assertEqual(mixed["providers"], ["kalshi"])
                    self.assertEqual(mixed["running_providers"], ["polymarket"])
                    repeated = await pm.refresh_markets("all")
                    self.assertEqual(repeated["status"], "running")
                    self.assertEqual(repeated["running_providers"], ["polymarket", "kalshi"])
                    await started.wait()
                    release.set()
                    await asyncio.sleep(0)
                    refresh.assert_awaited_once()
                    self.assertEqual(pm.manual_scans, set())

        asyncio.run(exercise())

    def test_semantic_research_retries_model_404_with_a_budgeted_fallback(self):
        import json
        from contextlib import ExitStack
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock, patch

        from openai import NotFoundError
        from app.options import prediction_markets as pm

        old_model = "gpt-5-mini"
        fallback_model = "gpt-5.4-mini"
        market = {"id": "1", "title": "Will the reactor receive approval?",
                  "description": "An agency announcement settles the market.", "review_aliases": []}
        rejected = NotFoundError(
            "Unavailable", response=httpx.Response(404, request=httpx.Request("POST", "https://api.openai.com/v1/responses")),
            body={"code": "model_not_found"},
        )
        completed = SimpleNamespace(status="completed", output_text=json.dumps({"items": [{"id": "1", "relevance": 6}]}))
        create = AsyncMock(side_effect=[rejected, completed, completed])
        client = AsyncMock()
        client.__aenter__.return_value.responses.create = create
        reserve = Mock(side_effect=["primary-request", "fallback-request", "next-cycle-request"])
        failure = Mock()
        saved = Mock(side_effect=lambda records, *args: records)

        with ExitStack() as stack:
            stack.enter_context(patch.dict("os.environ", {
                "OPENAI_API_KEY": "test", "RHTC_PREDICTION_AI_BATCHES": "2",
                "RHTC_PREDICTION_RESEARCH_MODEL": old_model,
                "RHTC_PREDICTION_RESEARCH_FALLBACK_MODEL": fallback_model,
            }))
            stack.enter_context(patch("openai.AsyncOpenAI", return_value=client))
            stack.enter_context(patch("app.options.api.read_watchlist", return_value=[]))
            stack.enter_context(patch("app.options.kalshi_ingestion.add_history"))
            stack.enter_context(patch("app.options.prediction_health.request_refresh"))
            stack.enter_context(patch.object(pm.prediction_exclusions, "predicate", return_value=lambda _: False))
            overrides = {
                "_research_fallback_for": None, "daily_usage": Mock(return_value={
                    "requests": 0, "request_limit": 10, "input_tokens": 0, "output_tokens": 0, "token_limit": 10000,
                }),
                "bounded_research_candidates": Mock(return_value=({"stamp": "test"}, [market])),
                "attach_research": Mock(return_value=[market]),
                "review_candidates": Mock(return_value=([market], {})), "save_screening": Mock(),
                "add_history": Mock(), "prioritize_pending": Mock(return_value=[market]),
                "research_status": Mock(), "reserve_request": reserve, "record_request_failure": failure,
                "record_usage": Mock(), "save_research_batch": saved, "mark_research_saved": Mock(),
            }
            for name, value in overrides.items():
                stack.enter_context(patch.object(pm, name, value))
            stack.enter_context(patch.object(pm.asyncio, "sleep", new_callable=AsyncMock))
            asyncio.run(pm.enrich_pending())
            asyncio.run(pm.enrich_pending())

        calls = [call.kwargs for call in create.await_args_list]
        self.assertEqual([call["model"] for call in calls], [old_model, fallback_model, fallback_model])
        self.assertEqual(calls[0]["input"], calls[1]["input"])
        self.assertEqual(calls[0]["reasoning"], {"effort": "low"})
        self.assertEqual(calls[1]["reasoning"], {"effort": "low"})
        self.assertEqual(reserve.call_count, 3)
        failure.assert_called_once_with("primary-request", rejected)
        self.assertEqual(saved.call_count, 2)

    def test_review_screening_keeps_distinct_deadlines_and_skips_sports(self):
        from app.options import prediction_markets as pm

        market = normalize({
            "id": "poly", "question": "Will the nuclear reactor receive approval?",
            "description": "Settled based on the published agency decision.",
            "endDate": "2027-01-01T00:00:00Z",
            "outcomes": ["Yes", "No"], "outcomePrices": ["0.6", "0.4"],
        })
        market["research"] = None
        alias = {**market, "id": "kalshi:copy", "provider": "kalshi",
                 "end_date": "2026-12-31T16:00:00-08:00"}
        other_deadline = {**alias, "id": "kalshi:later", "end_date": "2027-02-01T00:00:00Z"}
        sports = {**market, "id": "sports", "title": "Will the NBA game go to overtime?"}
        pending, counts = pm.review_candidates(
            [market, alias, other_deadline, sports], set(), set(),
        )
        self.assertEqual([row["id"] for row in pending], ["poly", "kalshi:later"])
        self.assertEqual(pending[0]["review_aliases"], [(alias["id"], pm.fingerprint(alias))])
        self.assertEqual(counts, {"received": 4, "duplicates": 1, "reused": 0,
                                  "filtered": 1, "eligible": 2})


    def test_direct_scope_rejects_incidental_words_and_preserves_portfolio_links(self):
        from app.options import prediction_markets as pm

        self.assertEqual(pm.direct_peaks("Strait of Hormuz traffic returns to normal?"), ["EFM/I"])
        self.assertEqual(pm.direct_peaks("Will China invade Taiwan?"), ["DS/I"])
        self.assertEqual(pm.direct_peaks("Wisconsin manufacturing employment above 462,500?"), [])
        self.assertEqual(pm.direct_peaks("Time Person of the Year amid turmoil?"), [])
        self.assertEqual(pm.normalize({"id": "1", "question": "Person of the Year",
                                       "description": "Mention of oil and nuclear reactors"})["topics"], [])
        self.assertTrue(pm.in_research_scope("Will SpaceX be the largest company by market cap?", {"SPCX"}))
        self.assertFalse(pm.in_research_scope("Will SpaceX be the largest company by market cap?", {"MU"}))
        self.assertTrue(pm.in_research_scope("Will ($MU) close above its target?", {"MU"}))

    def test_normalization(self):
        row = normalize({"id": "1", "question": "Nuclear power for AI data centers",
                         "outcomes": '["Yes","No"]', "outcomePrices": '["0.7","0.3"]'})
        self.assertEqual(row["probabilities"]["Yes"], .7)
        self.assertIn("AI/I", row["topics"])
        self.assertIn("EFM/I", row["topics"])
        self.assertEqual(row["quality"], "limited")

    def test_search_requires_contract_text_instead_of_thematic_exposure(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm

        rows = [
            {"id": "1", "question": "Warriors vs. Trail Blazers", "description": "Basketball game"},
            {"id": "2", "question": "Will Oklo file a nuclear reactor application?"},
            {"id": "3", "question": "New reactor licensing", "description": "Resolves based on a filing by Oklo Inc."},
            {"id": "4", "question": "Different company", "description": "A company named Roklo"},
        ]
        for row in rows:
            row.update(active=True, closed=False, volume24hr=250_000)
        with tempfile.TemporaryDirectory() as folder, \
             patch("app.options.api.watchlist_db_path", return_value=Path(folder) / "watch.sqlite3"), \
             patch("app.options.api.read_watchlist", return_value=[]):
            checkpoint = pm.persist_page(pm.begin_checkpoint(), rows, None)
            pm.finish_checkpoint(checkpoint)
            with pm.connect() as db:
                # Exercise a legacy inline row alongside current compact snapshots.
                row = pm.normalize(rows[2])
                row["thematic_exposure"] = ["OKLO"]
                db.execute("UPDATE snapshots SET payload=? WHERE id=?", (json.dumps(row), row["id"]))
            result = pm.markets(q="  $oklo  ", offset=0, limit=1, sort="volume")
            next_page = pm.markets(q="oklo", offset=1, limit=1, sort="volume")
            self.assertEqual(result["count"], 2)
            self.assertEqual([row["id"] for row in result["markets"]], ["2"])
            self.assertEqual([row["id"] for row in next_page["markets"]], ["3"])
            self.assertEqual(pm.markets(q="absent", offset=0, limit=10)["markets"], [])

    def test_ingestion_deduplicates_exact_contracts_across_pages_before_heat_map(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm

        base = {"question": "Will the nuclear reactor receive approval?",
                "description": "Settled based on the published agency decision.",
                "endDate": "2027-01-01T00:00:00Z", "outcomes": ["Yes", "No"],
                "outcomePrices": ["0.6", "0.4"], "active": True, "closed": False, "volume24hr": 250_000}
        rows = [{**base, "id": "low", "volume24hr": 250_010},
                {**base, "id": "high", "volume24hr": 250_040},
                {**base, "id": "later", "endDate": "2027-02-01T00:00:00Z", "volume24hr": 250_020}]
        rows.extend({**base, "id": str(i), "question": f"Will nuclear reactor {i} receive approval?"}
                    for i in range(501))
        with tempfile.TemporaryDirectory() as folder, \
             patch("app.options.api.watchlist_db_path", return_value=Path(folder) / "watch.sqlite3"), \
             patch("app.options.api.read_watchlist", return_value=[]):
            checkpoint = pm.persist_page(pm.begin_checkpoint(), rows[:1], "next")
            pm.finish_checkpoint(pm.persist_page(checkpoint, rows[1:], None))
            scan, stored = pm.latest()
            self.assertEqual(scan["count"], 503)
            self.assertNotIn("low", {row["id"] for row in stored})
            result = pm.heat_map_markets(provider="polymarket")
            self.assertEqual(result["duplicates_removed"], 0)
            self.assertEqual(len(result["tiles"]), 503)
            labels = {row[1]: label for row, label in zip(result["tiles"], result["labels"])}
            self.assertEqual(labels["high"]["title"], base["question"])
            self.assertEqual(labels["later"]["end"], "2027-02-01T00:00:00Z")
            tiles = {row[1]: row[2:] for row in result["tiles"]}
            self.assertEqual(tiles["high"], (0.6, 250_040.0))
            self.assertEqual(tiles["later"], (0.6, 250_020.0))
            self.assertNotIn("low", tiles)
            self.assertEqual(pm.heat_map_contract(id="high", provider="polymarket")["id"], "high")
            with pm.connect() as db:
                db.execute("DELETE FROM snapshots WHERE id='high'")
                db.execute("DELETE FROM market_catalog WHERE id='later'")
            self.assertEqual(pm.heat_map_contract(id="0", provider="polymarket")["id"], "0")
            with pm.connect() as db:
                db.execute("UPDATE scans SET count=count-1")
            tiles = pm.heat_map_markets(provider="polymarket")["tiles"]
            self.assertNotIn("high", {row[1] for row in tiles})

    def test_heat_map_groups_numeric_thresholds_across_settlements(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm

        rows = []
        for mid, price, deadline, volume in [
            ("high", "3.4950", "2027-01-01", 250),
            ("low", "3.4850", "2027-01-01", 175),
            ("later", "3.4800", "2027-02-01", 150),
        ]:
            rows.append({"id": mid, "question": f"Will average **gas prices** be above ${price}?",
                         "description": f"Resolves Yes when observed national gas prices are above ${price}.",
                         "endDate": deadline, "outcomes": ["Yes", "No"],
                         "outcomePrices": ["0.6", "0.4"], "volume24hr": 250_000 + volume,
                         "active": True, "closed": False})
        with tempfile.TemporaryDirectory() as folder, \
             patch("app.options.api.watchlist_db_path", return_value=Path(folder) / "watch.sqlite3"), \
             patch("app.options.api.read_watchlist", return_value=[]):
            pm.finish_checkpoint(pm.persist_page(pm.begin_checkpoint(), rows, None))
            result = pm.heat_map_markets(provider="polymarket")
            self.assertEqual(result["duplicates_removed"], 2)
            _, stored = pm.latest()
            self.assertEqual(len(stored), 3)
            self.assertEqual(len({row["research_family"] for row in stored}), 1)
            tiles = {row[1]: row for row in result["tiles"]}
            self.assertEqual(set(tiles), {"high"})
            self.assertEqual(tiles["high"][4][1][4], "2027-02-01")
            self.assertEqual(tiles["high"][4][0][:3],
                             ["Will average gas prices be above $3.4850?", .6, 250_175.0])
            deduplicated = pm._markets_uncached(offset=0, limit=10, deduplicate=True)
            self.assertEqual(deduplicated["count"], 1)

    def test_heat_map_http_queues_cold_work_and_reads_completed_result(self):
        from unittest.mock import patch
        from app.options import prediction_markets as pm

        response = {"tiles": [["polymarket", "one", 0.6, 40]], "duplicates_removed": 0}
        with patch.object(pm, "_page_key", return_value="heat-test"), \
             patch.object(pm, "_page_read", return_value=None) as read, \
             patch.object(pm, "_queue_page") as queue, \
             patch.object(pm, "_prepare_heat_map") as prepare:
            self.assertTrue(pm.heat_map_markets(request=object())["heat_pending"])
            queue.assert_called_once_with("heat-test", ("All", "All", "all"), pm._refresh_heat_map)
            prepare.assert_not_called()
            read.return_value = (pm.time.time(), response)
            self.assertEqual(pm.heat_map_markets(request=object()), response)

    def test_all_pages_and_unclassified(self):
        async def run():
            def handler(request):
                cursor = request.url.params.get("after_cursor")
                self.assertEqual(request.url.params["active"], "true")
                self.assertEqual(request.url.params["closed"], "false")
                self.assertNotIn("offset", request.url.params)
                if cursor is None:
                    return httpx.Response(200,json={"markets":[{"id":"1","question":"Unfamiliar subject","active":True,"closed":False}],"next_cursor":"next"})
                self.assertEqual(cursor,"next")
                return httpx.Response(200,json={"markets":[{"id":"2","question":"Unfamiliar subject","active":True,"closed":False}]})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                rows = await discover(client)
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0]["topics"],[])
        asyncio.run(run())

    def test_repeated_page_fails(self):
        async def run():
            def handler(request):
                return httpx.Response(200,json={"markets":[{"id":"1","active":True,"closed":False}],"next_cursor":"repeat"})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                with self.assertRaises(ValueError):
                    await discover(client)
        asyncio.run(run())

    def test_portfolio_mapping_is_account_specific(self):
        from app.options.prediction_markets import map_portfolio, validate_research
        row = normalize({"id":"1","question":"Oklo nuclear reactor approval"})
        row["research"] = validate_research({"tickers":["OKLO","NEW"],"topics":["EFM/I"],"relevance":9})
        watchlist = [{"symbol":"OKLO","account":"Cash","quantity":100,"peak":"EFM/I"},
                     {"symbol":"OKLO","account":"Margin","quantity":0,"peak":"EFM/I"},
                     {"symbol":"SMR","account":"Cash","quantity":100,"peak":"EFM/I"}]
        mapped = map_portfolio([row],watchlist)[0]
        self.assertEqual(mapped["watchlist_matches"],["OKLO"])
        self.assertEqual(mapped["outside_candidates"],["NEW"])
        self.assertEqual([h["account"] for h in mapped["holdings"]],["Cash"])
        self.assertIn("SMR",mapped["thematic_exposure"])

    def test_relevance_is_bounded(self):
        from app.options.prediction_markets import validate_research
        self.assertEqual(validate_research({"relevance":20})["relevance"],10)
        self.assertEqual(validate_research({"relevance":-4})["relevance"],0)

    def test_checkpoint_resume_and_publish(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        with tempfile.TemporaryDirectory() as folder:
            with patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"):
                cp=pm.begin_checkpoint()
                page=[{"id":"1","question":"AI chips","active":True,"closed":False,"volume24hr":250_000},
                      {"id":"2","question":"Closed","active":True,"closed":True}]
                cp=pm.persist_page(cp,page,"next")
                self.assertEqual(pm.checkpoint(),cp)
                self.assertEqual(pm.latest(),(None,[]))
                scan,rows=pm.latest(True)
                self.assertTrue(scan["partial"])
                self.assertEqual([r["id"] for r in rows],["1"])
                with self.assertRaises(ValueError):
                    pm.persist_page(cp,page,"next")
                self.assertEqual(pm.checkpoint(),cp)
                cp=pm.persist_page(cp,[{"id":"3","question":"Nuclear reactor approval","active":True,"closed":False,"volume24hr":250_000}],None)
                self.assertEqual(pm.finish_checkpoint(cp),2)
                self.assertIsNone(pm.checkpoint())
                scan,rows=pm.latest()
                self.assertEqual(scan["count"],2)
                self.assertEqual({r["id"] for r in rows},{"1","3"})

    def test_ingestion_rejects_subthreshold_and_missing_daily_volume(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm

        with tempfile.TemporaryDirectory() as folder, patch(
            "app.options.api.watchlist_db_path", return_value=Path(folder) / "watch.sqlite3"
        ), patch("app.options.api.read_watchlist", return_value=[]):
            base = {"question": "Will the nuclear reactor be approved?", "active": True, "closed": False}
            page = [dict(base, id="eligible", volume24hr=30_000),
                    dict(base, id="low", volume24hr=29_999.99),
                    dict(base, id="missing"),
                    dict(base, id="rediscovered", volume24hr=45_000,
                         question="Will an AI model top the benchmark?")]
            self.assertEqual(pm.finish_checkpoint(pm.persist_page(pm.begin_checkpoint(), page, None)), 2)
            self.assertEqual({row["id"] for row in pm.latest()[1]}, {"eligible", "rediscovered"})
            self.assertEqual(pm.finish_checkpoint(pm.persist_page(pm.begin_checkpoint(), page[1:3], None)), 0)
            self.assertEqual(pm.latest()[1], [])

    def test_daily_request_cap(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        with tempfile.TemporaryDirectory() as folder:
            with patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"), patch.dict("os.environ",{"RHTC_PREDICTION_DAILY_REQUESTS":"1","RHTC_PREDICTION_DAILY_TOKENS":"1000"}):
                self.assertIsNotNone(pm.reserve_request())
                self.assertIsNone(pm.reserve_request())
                self.assertEqual(pm.daily_usage()["unknown_usage"],1)

    def test_json_mode_input_and_response_validation(self):
        from types import SimpleNamespace
        import json
        from app.options import prediction_markets as pm
        self.assertIn("json",pm.semantic_input([{"id":"1"}]).lower())
        batch=[pm.normalize({"id":"1","question":"AI chips"}),pm.normalize({"id":"2","question":"Grid"})]
        result=SimpleNamespace(status="completed",output_text=json.dumps({"items":[{"id":"1","relevance":8},{"id":"1","relevance":2},{"id":"other","relevance":9},{"id":"2"}]}))
        records=pm.validated_batch_items(result,batch)
        self.assertEqual(len(records),1)
        self.assertEqual(records[0][0],"1")
        self.assertEqual(json.loads(records[0][2])["relevance"],8)
        with self.assertRaises(ValueError):
            pm.validated_batch_items(SimpleNamespace(status="incomplete",output_text="{}"),batch)
        with self.assertRaises(ValueError):
            pm.validated_batch_items(SimpleNamespace(status="completed",output_text='{"items":[]}'),batch)

    def test_compact_snapshot_preserves_legacy_and_versioned_rules(self):
        import json
        from app.options import prediction_markets as pm
        original=pm.normalize({"id":"1","question":"AI chips","description":"Original rules","outcomes":["Yes","No"],"outcomePrices":["0.6","0.4"]})
        key,meta,payload=pm.compact_snapshot(original)
        changed={**original,"probabilities":{"Yes":0.8,"No":0.2}}
        key2,meta2,payload2=pm.compact_snapshot(changed)
        self.assertEqual(key,key2)
        self.assertEqual(meta,meta2)
        self.assertNotIn("description",json.loads(payload))
        self.assertEqual(pm.hydrate_snapshot(payload,{key:meta}),original)
        self.assertEqual(pm.hydrate_snapshot(payload2,{key:meta}),changed)
        self.assertEqual(pm.hydrate_snapshot(json.dumps(original),{}),original)
        revised={**changed,"description":"Revised rules"}
        key3,meta3,payload3=pm.compact_snapshot(revised)
        self.assertNotEqual(key,key3)
        self.assertEqual(pm.hydrate_snapshot(payload3,{key3:meta3}),revised)
        with self.assertRaises(ValueError):
            pm.hydrate_snapshot(payload,{})

    def test_request_ledger_settlement(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.options import prediction_markets as pm
        with tempfile.TemporaryDirectory() as folder:
            with patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"), patch.dict("os.environ",{"RHTC_PREDICTION_DAILY_REQUESTS":"10","RHTC_PREDICTION_DAILY_TOKENS":"1000"}):
                request=pm.reserve_request()
                self.assertEqual(pm.daily_usage()["in_flight"],1)
                self.assertEqual(pm.daily_usage()["unresolved_usage"],0)
                result=SimpleNamespace(usage=SimpleNamespace(input_tokens=25,output_tokens=10))
                self.assertTrue(pm.record_usage(request,result))
                self.assertFalse(pm.record_usage(request,result))
                self.assertEqual(pm.daily_usage()["input_tokens"],25)
                rejected=pm.reserve_request()
                pm.record_request_failure(rejected,SimpleNamespace(status_code=400))
                self.assertEqual(pm.daily_usage()["rejected"],1)
                self.assertEqual(pm.daily_usage()["unresolved_usage"],0)
                interrupted=pm.reserve_request()
                pm.recover_request_ledger()
                self.assertEqual(pm.daily_usage()["in_flight"],0)
                self.assertEqual(pm.daily_usage()["unresolved_usage"],1)

    def test_research_batch_size_and_priority(self):
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        with patch.dict("os.environ", {"RHTC_PREDICTION_BATCH_SIZE": "16"}):
            self.assertEqual(pm.research_batch_size(),16)
        with patch.dict("os.environ", {"RHTC_PREDICTION_BATCH_SIZE": "999"}):
            self.assertEqual(pm.research_batch_size(),20)
        def row(mid, provider="polymarket", title="Event", topics=(), movement=0):
            return dict(id=mid, provider=provider, title=title, description="",
                        topics=list(topics), quality="limited", liquidity=0,
                        changes_pp={"1":{"Yes":movement}})
        rows=[row("macro",topics=["Macro"]),row("held","kalshi","Will OKLO report?"),
              row("static",topics=["AI/I"]),row("moving","kalshi",topics=["AI/I"],movement=12)]
        ordered=pm.prioritize_pending(rows,{"OKLO"},16)
        self.assertEqual([r["id"] for r in ordered],["held","moving","static","macro"])

    def test_provider_balance_and_exploration(self):
        from app.options import prediction_markets as pm
        rows=[dict(id=str(i),provider="polymarket" if i<20 else "kalshi",
                   title="Event",description="",topics=["AI/I"],quality="limited",
                   liquidity=0) for i in range(40)]
        rows.extend(dict(id="extra"+str(i),title="Other event",description="",topics=[],
                         quality="limited",liquidity=0) for i in range(10))
        ordered=pm.prioritize_pending(rows,set(),2)
        self.assertEqual(len({r["id"] for r in ordered}),50)
        self.assertNotEqual(ordered[0]["provider"],ordered[1]["provider"])
        self.assertTrue(all(not r["topics"] for r in ordered[8:10]))

    def test_research_efficiency_measured_batches(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from contextlib import closing
        from app.options import prediction_markets as pm
        with tempfile.TemporaryDirectory() as folder, patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"), patch.dict("os.environ",{"RHTC_PREDICTION_DAILY_REQUESTS":"100","RHTC_PREDICTION_DAILY_TOKENS":"1000000"}):
            first=pm.reserve_request()
            pm.settle_request(first,"known",1000,500)
            second=pm.reserve_request()
            pm.settle_request(second,"unknown")
            third=pm.reserve_request()
            pm.settle_request(third,"known",100,100)
            with closing(pm.connect()) as db, db:
                db.executemany("INSERT INTO prediction_batch_metrics VALUES (?,?,?)",[(first,16,15),(second,16,10)])
            metrics=pm.research_efficiency()
            self.assertEqual(metrics["requests"],2)
            self.assertEqual(metrics["all_requests"],3)
            self.assertEqual(metrics["saved"],25)
            self.assertEqual(metrics["reviews_per_successful_request"],12.5)
            self.assertEqual(metrics["tokens_per_metered_review"],100)
            self.assertEqual(metrics["completion_pct"],78.12)

    def test_page_cache_persistence_and_portfolio_isolation(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        args=("All","All","",0,50,False,"relevance","all")
        with tempfile.TemporaryDirectory() as folder, patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"), patch("app.options.api.read_watchlist",return_value=[]) as watch:
            key=pm._page_key(args)
            result={"scan":{"stamp":"fixture"},"markets":[{"id":"fixture"}],"count":1}
            pm._page_write(key,result)
            self.assertEqual(pm._page_read(key)[1],result)
            with patch.object(pm,"_markets_uncached",side_effect=AssertionError("unexpected refresh")):
                self.assertTrue(pm._cached_catalog(args)["cached_result"])
            watch.return_value=[{"symbol":"OKLO","quantity":100}]
            self.assertNotEqual(pm._page_key(args),key)
            self.assertIsNone(pm._page_read(pm._page_key(args)))

    def test_duplicate_request_queues_expensive_work(self):
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        args=("All","All","",0,50,True,"relevance","all")
        with patch.object(pm,"_page_key",return_value="fixture"), patch.object(pm,"_page_read",return_value=None), patch.object(pm,"_queue_page") as queue, patch.object(pm,"_markets_uncached",side_effect=AssertionError("blocking request")):
            self.assertTrue(pm._cached_catalog(args)["dedup_pending"])
            queue.assert_called_once_with("fixture",args)

    def test_semantic_progress_invalidates_cached_page(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        args=("All","All","",0,50,False,"relevance","all")
        with tempfile.TemporaryDirectory() as folder, patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"), patch("app.options.api.read_watchlist",return_value=[]):
            key=pm._page_key(args)
            pm._page_write(key,{"scan":{"stamp":"fixture"},"markets":[],"count":0})
            pm.mark_research_saved()
            self.assertIsNotNone(pm.last_research_saved())
            with patch.object(pm,"_queue_page") as queue:
                self.assertTrue(pm._cached_catalog(args)["cache_refreshing"])
                queue.assert_called_once_with(key,args)

    def test_bounded_research_excludes_reviewed_and_noise(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from contextlib import closing
        from app.options import prediction_markets as pm
        with tempfile.TemporaryDirectory() as folder, patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"):
            records=[{"id":"held","question":"Will $OKLO obtain nuclear approval?"},{"id":"reviewed","question":"Will nuclear power expand?"},{"id":"noise","question":"Will NBA use AI?"},{"id":"macro","question":"Will inflation rise?"}]
            cp=pm.persist_page(pm.begin_checkpoint(),[dict(x,active=True,closed=False,volume24hr=250_000) for x in records],None)
            pm.finish_checkpoint(cp)
            with closing(pm.connect()) as db,db:
                row=pm.normalize(records[1])
                db.execute("INSERT INTO market_research VALUES (?,?,?)",(row["id"],pm.fingerprint(row),"{}"))
            scan,rows=pm.bounded_research_candidates("polymarket",[{"symbol":"OKLO"}],{"OKLO"})
            self.assertEqual([r["id"] for r in rows],["held"])

    def test_sports_fixture_noise_and_research_title(self):
        from app.options import prediction_markets as pm
        self.assertTrue(pm.is_research_noise("Will SK Slavia Praha vs. FC Baník Ostrava end in a draw?"))
        self.assertTrue(pm.is_research_noise("Will Erzurumspor FK win on 2026-11-29?"))
        self.assertTrue(pm.is_research_noise("Will the NBA game go to overtime?"))
        self.assertFalse(pm.is_research_noise("Will Oklo obtain nuclear approval?"))
        self.assertFalse(pm.is_research_noise("Will the Federal Reserve cut interest rates?"))

    def test_catalog_filters_sports_before_pagination_and_search(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.options import prediction_markets as pm
        with tempfile.TemporaryDirectory() as folder, patch("app.options.api.watchlist_db_path",return_value=Path(folder)/"watch.sqlite3"), patch("app.options.api.read_watchlist",return_value=[]):
            records=[{"id":"sport","question":"Will FC Test win on 2026-11-29?","description":"AI infrastructure sponsor"},{"id":"research","question":"Will nuclear power expand?"},{"id":"other","question":"Will a contestant wear a hat?"}]
            cp=pm.persist_page(pm.begin_checkpoint(),[dict(x,active=True,closed=False,volume24hr=250_000) for x in records],None)
            pm.finish_checkpoint(cp)
            result=pm.markets(offset=0,limit=1)
            self.assertEqual(result["count"],1)
            self.assertEqual([row["id"] for row in result["markets"]],["research"])
            self.assertEqual(pm.markets(q="FC Test",offset=0,limit=1)["count"],0)

    def test_college_basketball_admissions_is_noise(self):
        from app.options import prediction_markets as pm
        self.assertTrue(pm.is_research_noise("ACC basketball school with the lowest admissions rate in Fall 2026: Boston College"))
        self.assertFalse(pm.is_research_noise("Will nuclear power expand?"))


def test_saved_briefing_ranks_and_groups():
    from app.options import prediction_markets as pm
    def market(mid, title, score, symbols):
        return dict(id=mid, provider="kalshi", title=title, description="Published result",
                    end_date="2030-02-01", quality="unknown", liquidity=1, probabilities={"Yes": .4},
                    research=dict(relevance=score, tickers=symbols))
    rows = [market("1", "Other event", 10, []), market("2", "Possible event", 8, ["NVDA"]),
            market("3", "Will $NVDA rise?", 6, ["NVDA"]), market("4", "Will $NVDA rise?", 5, [])]
    events = pm.build_briefing(rows, [dict(symbol="NVDA", quantity=100)], {})["events"]
    assert [r["id"] for r in events] == ["3", "2", "1"]
    assert events[0]["related"] == 1 and events[0]["direct"] == ["NVDA"]
    assert events[1]["possible"] == ["NVDA"] and not events[1]["direct"]
