from datetime import date, datetime, timezone
import unittest
import asyncio
import os
import tempfile
from contextlib import closing
from unittest.mock import patch, AsyncMock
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

    def test_metrics(self):
        self.assertEqual(application_metrics.provider_for("api.govinfo.gov"),"GovInfo")
        self.assertEqual(application_metrics.estimate_cost("GovInfo","Unspecified",None,None,None,"HTTP"),0)
        self.assertEqual(application_metrics.provider_for("api.govinfo.gov.evil.test"),"Other external")

if __name__=="__main__":
    unittest.main()
