import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.options import api


class BreakoutResearchTest(unittest.IsolatedAsyncioTestCase):
    async def test_saved_summary_and_refresh(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, RHTC_DATA_DIR=root, OPENAI_API_KEY="test"):
            query = api.BreakoutResearch(symbol="NVDA", day="2026-10-08", interval="daily",
                                         direction="bullish", close=225, stop=227)
            answer = SimpleNamespace(output_text="An earnings release coincided with the decline.")
            with patch.object(api, 'request_analysis_with_web_search', return_value=answer) as search, \
                    patch.object(api, 'analysis_web_citations', return_value=[dict(title="Source",url="https://example.org")]):
                first = await api.research_breakout(query)
                self.assertIn("2026-10-08",search.call_args.args[2])
                cached = await api.research_breakout(query)
                self.assertTrue(cached["cached"])
                self.assertEqual(cached["summary"],first["summary"])
                self.assertEqual(search.await_count,1)
                query.refresh = True
                search.side_effect = RuntimeError()
                fallback = await api.research_breakout(query)
                self.assertEqual(fallback["summary"],answer.output_text)
                self.assertEqual(search.await_count,2)

    def test_dated_news_and_filing(self):
        from app.options import govinfo
        import sqlite3
        from contextlib import nullcontext
        from datetime import date
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE news_items(published_at,first_seen_at,title,snippet,source,url);
            INSERT INTO news_items VALUES('2026-10-08','','NVDA event','','Wire',''),
              ('2026-10-09','','NVDA later','','Wire',''),('2026-10-08','','OTHER event','','Wire','');
            CREATE TABLE edgar_filings(ticker,filed,form,accession);
            INSERT INTO edgar_filings VALUES('NVDA','2026-10-07','8-K','abc');
            CREATE TABLE edgar_briefs(accession,result);
        """)
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, RHTC_DATA_DIR=root), \
                patch.object(govinfo,'read_connection',return_value=nullcontext(db)):
            records,gaps = api.breakout_evidence('NVDA',date(2026,10,8),date(2026,10,8))
            self.assertEqual(gaps,[])
            self.assertEqual([r["title"] for r in records],["NVDA event","8-K · abc"])
