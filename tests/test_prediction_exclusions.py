import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.options import prediction_exclusions as ex
from app.options import prediction_markets as pm
from app.options import kalshi_ingestion as ki

class PredictionExclusionTests(unittest.TestCase):
    def test_directional_threshold(self):
        seed=ex.words("Russia x Ukraine ceasefire agreement by March 31, 2027?")
        self.assertTrue(ex.matches(seed,"RUSSIA x Ukraine ceasefire agreement by March 31, 2027!"))
        self.assertTrue(ex.matches(seed,"Russia x Ukraine ceasefire agreement by March 31, 2028?"))
        self.assertFalse(ex.matches(seed,"Federal Reserve interest rate decision"))
        self.assertFalse(ex.matches(frozenset(),"the"))

    def test_purge_and_future_ingestion(self):
        with tempfile.TemporaryDirectory() as tmp, patch("app.options.api.watchlist_db_path",return_value=Path(tmp)/"watch.sqlite3"):
            title="Russia Ukraine ceasefire agreement March 31 2027"
            cp=pm.begin_checkpoint()
            page=[{"id":"bad","question":title,"description":"Terms","active":True,"closed":False,"volume24hr":250_000},
                  {"id":"good","question":"Nuclear power licensing decision","description":"Terms","active":True,"closed":False,"volume24hr":250_000}]
            cp=pm.persist_page(cp,page,None)
            self.assertEqual(pm.finish_checkpoint(cp),2)
            kcp=ki.begin()
            kp=[{"ticker":"BAD","title":title,"market_type":"binary","status":"active","volume_24h_fp":"250000"},{"ticker":"GOOD","title":"Nuclear reactor licensing","market_type":"binary","status":"active","volume_24h_fp":"250000"}]
            kcp=ki.persist(kcp,kp,None)
            self.assertEqual(ki.finish(kcp),2)
            rule=ex.add_rule(title)
            self.assertEqual(rule,ex.add_rule(title))
            for _ in range(10):
                ex.purge_tick(batch_size=1)
            self.assertTrue(ex.state(rule)["complete"])
            for opener in (pm.connect,ki.connect):
                with closing(opener()) as db:
                    self.assertEqual(db.execute("SELECT count FROM scans").fetchone()[0],1)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],1)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM market_catalog").fetchone()[0],1)
            cp=pm.persist_page(pm.begin_checkpoint(),page,None)
            self.assertEqual(pm.finish_checkpoint(cp),1)
            kcp=ki.persist(ki.begin(),kp,None)
            self.assertEqual(ki.finish(kcp),1)
