import asyncio
from contextlib import closing
from datetime import datetime,timedelta,timezone
import os
import tempfile
import unittest
from unittest.mock import AsyncMock,patch
import httpx

from app.options import usaspending as u,news
from app import application_metrics

STAMP=datetime(2026,12,27,14,tzinfo=timezone.utc)
RAW={"generated_internal_id":"CONT_AWD_ABC123_9700__","Award ID":"ABC123","Mod":"P0002",
     "Recipient Name":"EXAMPLE NUCLEAR, LLC","Action Date":"2026-12-21","Transaction Amount":"-125.50",
     "Awarding Agency":"Department of Energy","Award Type":"DEFINITIVE CONTRACT",
     "Action Type":"Funding modification","Transaction Description":"Reactor components"}
LOAN={**RAW,"generated_internal_id":"ASST_NON_AB123_8900","Loan Value":"10000000","Subsidy Cost":"12345",
      "Award Type":"Direct Loan","Transaction Amount":"12345"}

class TestUSAspending(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        p=patch.dict(os.environ,{"RHTC_DATA_DIR":self.tmp.name});p.start();self.addCleanup(p.stop)
        p=patch.object(u,"now",return_value=STAMP);p.start();self.addCleanup(p.stop)
        with closing(u.db()) as c:
            c.execute("CREATE TABLE symbols(symbol TEXT,peak TEXT)")
            c.executemany("INSERT INTO symbols VALUES(?,?)",[("NUKE","EFM/I"),("DEF","DS/I"),("CASH","Other"),("NONE","AI/I")])
            c.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",("NUKE","Example Nuclear Corporation","","","",0))
            c.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",("DEF","Example Defense Inc","","","",0))
            c.commit()
    def normalize(self,raw=RAW,family="contracts"):
        with closing(u.db()) as c:
            exact,peaks,_=u.recipients(c)
        return u.normalize(raw,family,exact,peaks,STAMP.date()-timedelta(days=120),STAMP.date())

    def test_recipient_attribution(self):
        d=self.normalize()
        self.assertEqual(d["ticker"],"NUKE")
        self.assertEqual(d["transaction_amount"],"-125.50")
        self.assertEqual(d["peak"],"EFM/I")
        self.assertIn("deobligation",u.evidence(d))
        self.assertIsNone(self.normalize({**RAW,"Recipient Name":"Example Nuclear Supplier LLC"}))
        self.assertIsNone(self.normalize({**RAW,"generated_internal_id":"../../malicious"}))
        self.assertIsNone(self.normalize({**RAW,"generated_internal_id":"CONT_IDV_CEILING"}))
        self.assertIsNone(self.normalize({**RAW,"Action Date":"2027-01-01"}))
        u.add_alias(u.Alias(ticker="DEF",recipient="Verified Aerospace Components LLC"))
        self.assertEqual(self.normalize({**RAW,"Recipient Name":"Verified Aerospace Components Inc"})["ticker"],"DEF")
        self.assertIn("NONE",u.status()["unmapped_tickers"])

    def test_store_revision_totals_delete_and_ticker(self):
        d=self.normalize();loan=self.normalize(LOAN,"loans")
        positive=self.normalize({**RAW,"Mod":"P0003","Transaction Amount":"1000"})
        with closing(u.db()) as c:
            self.assertEqual(u.store(c,[d,loan,positive],STAMP.isoformat(),{}),(3,0,0,0))
            self.assertEqual(u.store(c,[d],STAMP.isoformat(),{}),(0,0,1,0))
            revised=self.normalize({**RAW,"Transaction Amount":"-100"})
            self.assertEqual(u.store(c,[revised],STAMP.isoformat(),{}),(0,1,0,0))
            row=dict(c.execute("SELECT * FROM news_items WHERE url=?",(d["url"],)).fetchone())
            self.assertEqual(row["published_at"],"")
            self.assertEqual(news.news_ticker_matcher({"NUKE","DEF"},[])(row,"usaspending.gov"),["NUKE"])
            c.execute("UPDATE news_items SET topic='Manual',topic_override='Manual',relevance_override=5 WHERE url=?",(d["url"],))
            u.store(c,[d],STAMP.isoformat(),{})
            self.assertEqual(tuple(c.execute("SELECT topic,relevance_score FROM news_items WHERE url=?",(d["url"],)).fetchone()),("Manual",5))
            c.commit()
        totals={x["category"]:x for x in u.status()["totals"]}
        self.assertEqual(totals["contracts"]["net_obligation"],"874.50")
        self.assertIsNone(totals["loans"]["net_obligation"])
        with closing(u.db()) as c:
            c.execute("INSERT INTO permanently_deleted_news VALUES(?)",(d["url"],))
            c.execute("DELETE FROM news_items WHERE url=?",(d["url"],))
            self.assertEqual(u.store(c,[d],STAMP.isoformat(),{}),(0,0,0,0))
            c.commit()
        self.assertEqual(next(x for x in u.status()["totals"] if x["category"]=="contracts")["net_obligation"],"1000.00")

    def test_conflict_and_missing_identity_excluded(self):
        d=self.normalize();other=self.normalize({**RAW,"Transaction Amount":"200"})
        blank=self.normalize({**RAW,"Mod":None})
        with closing(u.db()) as c:
            seen={}
            u.store(c,[d,other,blank],STAMP.isoformat(),seen)
            c.commit()
        totals=u.status()["totals"][0]
        self.assertEqual(totals["excluded"],2)
        self.assertIsNone(totals["net_obligation"])

    def test_scan_rotation_and_family_isolation(self):
        with patch.object(u,"request",new=AsyncMock(side_effect=[
            {"results":[RAW],"page_metadata":{"hasNext":False}},
            {"results":[],"page_metadata":{"hasNext":False}},
            {"results":[LOAN],"page_metadata":{"hasNext":False}},
        ])) as request,patch.object(u.asyncio,"sleep",new=AsyncMock()):
            r=asyncio.run(u.run())
        self.assertEqual(r["status"],"completed")
        self.assertEqual(r["added"],2)
        self.assertEqual(request.await_count,3)
        for ix,family in enumerate(u.CODES):
            body=request.await_args_list[ix].args[2]
            self.assertEqual(body["filters"]["award_type_codes"],u.CODES[family])
            self.assertEqual(body["sort"],"Action Date")
        self.assertEqual(application_metrics.provider_for("api.usaspending.gov"),"USAspending")
        self.assertEqual(application_metrics.estimate_cost("USAspending",None,None,None,None,None),0.0)

    def test_persisted_cap_and_rate_limit(self):
        u.configure(u.Config(daily_limit=1))
        async def exercise():
            ident,_=u.claim("manual")
            def respond(req):
                self.assertEqual(req.url.host,"api.usaspending.gov")
                self.assertEqual(req.method,"POST")
                return httpx.Response(429)
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                with self.assertRaises(u.RateLimit):
                    await u.request(client,ident,{})
                with self.assertRaises(u.Limit):
                    await u.request(client,ident,{})
        asyncio.run(exercise())
        self.assertEqual(u.status()["used_today_utc"],1)

if __name__=="__main__":unittest.main()
