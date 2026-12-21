import asyncio
import json
import os
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.options import news
from app import costs


class NewsTopicIngestionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{"RHTC_DATA_DIR":tmp.name,"OPENAI_API_KEY":"test"})
        env.start()
        self.addCleanup(env.stop)

    def insert(self,slug,title,snippet="",relevance=5,topic="",override=""):
        url="https://example.com/"+slug
        with closing(news.connect_db()) as db,db:
            db.execute("""INSERT INTO news_items(url,title,source,published_at,snippet,peak,first_seen_at,last_seen_at,
            topic,topic_override,relevance_score) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (url,title,"Example","2026-12-20",snippet,"EFM/I","2026-12-20","2026-12-20",topic,override,relevance))
        return url

    def row(self,url):
        with closing(news.connect_db()) as db:
            return news.topic_rows(db,[url])[0]

    def classify(self,urls):
        with closing(news.connect_db()) as db,db:
            return news.assign_ingested_topics(db,urls)

    def test_ingestion_topics_and_overrides(self):
        urls=[
            self.insert("oil","OPEC raises oil production forecast"),
            self.insert("nuclear","Small modular reactor gets regulatory approval"),
            self.insert("chips","DRAM manufacturing expands"),
            self.insert("aviation","Aerospace manufacturer signs aircraft order"),
            self.insert("manual","Oil prices rise",topic="Custom topic",override="Custom topic"),
        ]
        self.assertEqual(self.classify(urls),4)
        self.assertEqual([self.row(u)["topic"] for u in urls],
                         ["Oil & Gas","Nuclear Energy","Semiconductors & Memory","Aerospace","Custom topic"])
        self.assertEqual(self.classify(urls),0)
        with patch.object(news,"semantic_topic_batch",new_callable=AsyncMock) as batch:
            result=asyncio.run(news.classify_other_batch(urls,automatic=True))
            self.assertEqual(result["updated"],0)
            batch.assert_not_awaited()
        self.assertEqual(self.row(urls[-1])["topic_override"],"Custom topic")

    def test_bounded_semantic_batch_and_deduplication(self):
        urls=[self.insert(str(i),f"Project milestone number {i}") for i in range(22)]
        low=self.insert("low","A local celebration",relevance=0)
        self.classify(urls+[low])
        async def response(rows,labels,automatic):
            self.assertTrue(automatic)
            self.assertLessEqual(len(rows),20)
            self.assertIn("Oil & Gas",labels)
            return {i:"Other topics" if i==0 else "Oil & Gas" for i in range(len(rows))}
        with patch.object(news,"semantic_topic_batch",side_effect=response) as batch:
            result=asyncio.run(news.classify_other_batch(urls+[low],automatic=True))
            self.assertEqual((result["updated"],result["unchanged"],result["deferred"]),(19,1,2))
            result=asyncio.run(news.classify_other_batch(urls+[low],automatic=True))
            self.assertEqual(result["updated"],1)
            self.assertEqual(len(batch.await_args.args[0]),2)
            result=asyncio.run(news.classify_other_batch(urls+[low],automatic=True))
            self.assertEqual(batch.await_count,2)
        self.assertEqual(self.row(low)["topic"],"Other topics")
        # A material text change permits a new bounded attempt.
        remaining=[u for u in urls if self.row(u)["topic"]=="Other topics"][0]
        with closing(news.connect_db()) as db,db:
            db.execute("UPDATE news_items SET snippet='A new milestone is described' WHERE url=?",(remaining,))
        self.classify([remaining])
        with patch.object(news,"semantic_topic_batch",return_value={0:"Nuclear Energy"}):
            self.assertEqual(asyncio.run(news.classify_other_batch([remaining],automatic=True))["updated"],1)

    def test_budget_deferral_and_concurrent_manual_edit(self):
        url=self.insert("pending","An unexplained milestone")
        self.classify([url])
        with patch.object(news,"semantic_topic_batch",return_value=None):
            r=asyncio.run(news.classify_other_batch([url],automatic=True))
        self.assertEqual(r["deferred"],1)
        self.assertFalse(self.row(url)["topic_ai_hash"])
        async def edit(rows,labels,automatic):
            await news.update_news_topic(news.NewsTopicInput(url=url,topic="Manual choice"))
            return {0:"Oil & Gas"}
        with patch.object(news,"semantic_topic_batch",side_effect=edit):
            self.assertEqual(asyncio.run(news.classify_other_batch([url],automatic=True))["updated"],0)
        self.assertEqual(self.row(url)["topic"],"Manual choice")

    def test_single_request_no_search_and_guard(self):
        rows=[{"title":"Unknown","snippet":"context","story_content":""}]
        create=AsyncMock(return_value=SimpleNamespace(output_text=json.dumps({"items":[{"id":0,"topic":"Oil & Gas"}]})))
        with patch("openai.AsyncOpenAI") as client:
            client.return_value.__aenter__.return_value.responses.create=create
            result=asyncio.run(news.semantic_topic_batch(rows,["Oil & Gas","Other topics"],automatic=True))
        self.assertEqual(result,{0:"Oil & Gas"})
        self.assertEqual(create.await_count,1)
        self.assertNotIn("tools",create.await_args.kwargs)
        self.assertFalse(costs.automatic.get())

    def test_pasted_story_classified_at_save(self):
        with patch.object(news,"news_watchlist_symbols",return_value=set()):
            result=asyncio.run(news.add_news_content(news.NewsContentInput(
                title="Oil prices rise after OPEC meeting",content="Oil producers discussed output at the meeting.",
                url="https://example.com/paste")))
        self.assertEqual(self.row(result["item"]["url"])["topic"],"Oil & Gas")
