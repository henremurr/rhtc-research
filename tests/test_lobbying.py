import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from app.options import lobbying, news
from app import application_metrics

STAMP = datetime(2026,12,27,14,tzinfo=timezone.utc)
RAW = {
    "filing_uuid":"d04aa888-345b-4625-94b8-1b2fa30e28fa",
    "dt_posted":"2026-12-26T09:00:00-05:00",
    "filing_type_display":"Quarterly report",
    "filing_year":2026,"filing_period_display":"Fourth quarter",
    "client":{"name":"Example Nuclear Corporation","address":"not retained"},
    "registrant":{"name":"Example Lobbying"},
    "lobbying_activities":[{"description":"Advanced nuclear reactor licensing and semiconductor export controls",
                            "lobbyists":[{"name":"not retained"}]}],
    "expenses":"25000.00","income":None,
}

class TestLobbying(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p=patch.dict(os.environ,{"RHTC_DATA_DIR":self.tmp.name})
        p.start();self.addCleanup(p.stop)
        p=patch.object(lobbying,"now",return_value=STAMP)
        p.start();self.addCleanup(p.stop)

    def normalize(self,raw=RAW):
        return lobbying.normalize(raw,STAMP.date()-timedelta(days=2),STAMP)

    def test_normalize(self):
        record=self.normalize()
        self.assertEqual(record["peak"],"Cross-Peak")
        self.assertEqual(record["expenses"],"$25,000")
        self.assertNotIn("not retained",str(record))
        self.assertIn("does not prove",lobbying.evidence(record))
        self.assertIsNone(self.normalize({**RAW,"filing_uuid":"../../bad"}))
        self.assertIsNone(self.normalize({**RAW,"dt_posted":"2026-11-01T00:00:00Z"}))
        self.assertIsNone(self.normalize({**RAW,"lobbying_activities":[{"description":"Local park funding"}]}))

    def test_storage_dedup_revision_override_and_deletion(self):
        d=self.normalize()
        with closing(lobbying.db()) as c:
            self.assertEqual(lobbying.store(c,[d],STAMP.isoformat()),(1,0,0))
            self.assertEqual(lobbying.store(c,[d],STAMP.isoformat()),(0,0,1))
            c.execute("UPDATE news_items SET topic='Manual',topic_override='Manual',relevance_override=5 WHERE url=?",(d["url"],))
            self.assertEqual(lobbying.store(c,[{**d,"expenses":"$30,000"}],STAMP.isoformat()),(0,1,0))
            row=c.execute("SELECT topic,relevance_score FROM news_items WHERE url=?",(d["url"],)).fetchone()
            self.assertEqual(tuple(row),("Manual",5))
            c.execute("INSERT INTO permanently_deleted_news VALUES(?)",(d["url"],))
            c.execute("DELETE FROM news_items WHERE url=?",(d["url"],))
            self.assertEqual(lobbying.store(c,[d],STAMP.isoformat()),(0,0,0))
            c.commit()
        self.assertEqual(lobbying.status()["total"],0)

    def test_budget_and_rate_limit(self):
        lobbying.configure(lobbying.Config(daily_limit=1))
        async def exercise():
            run_id=lobbying.claim("manual")
            def respond(request):
                self.assertEqual(request.url.host,"lda.gov")
                self.assertEqual(request.url.params["page_size"],"25")
                return httpx.Response(429)
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                with self.assertRaises(lobbying.RateLimit):
                    await lobbying.fetch_page(client,run_id,STAMP.date(),1)
                with self.assertRaises(lobbying.Limit):
                    await lobbying.fetch_page(client,run_id,STAMP.date(),2)
        asyncio.run(exercise())
        self.assertEqual(lobbying.status()["used_today_utc"],1)

    def test_paging_and_source_registry(self):
        with patch.object(lobbying,"fetch_page",new=AsyncMock(side_effect=[
            {"results":[RAW],"count":2,"next":"https://untrusted.example"},
            {"results":[RAW],"count":2,"next":None}])) as fetch, patch.object(lobbying.asyncio,"sleep",new=AsyncMock()):
            result=asyncio.run(lobbying.run())
        self.assertEqual((result["retrieved"],result["added"],result["duplicates"]),(2,1,1))
        self.assertEqual(fetch.await_count,2)
        row=next(s for s in news.news_sources()["sources"] if s["domain"]=="lda.gov")
        self.assertEqual(row["periods"]["1"]["api_cost"],0.0)
        self.assertEqual(application_metrics.provider_for("lda.gov"),"Federal Lobbying")
        self.assertEqual(application_metrics.estimate_cost("Federal Lobbying",None,None,None,None,None),0.0)

    def test_disable(self):
        with closing(lobbying.db()) as c:
            c.execute("UPDATE news_source_settings SET enabled=0 WHERE domain='lda.gov'")
            c.commit()
        self.assertIsNone(lobbying.claim("manual"))
        self.assertIsNone(lobbying.claim("scheduled"))

if __name__=="__main__":
    unittest.main()
