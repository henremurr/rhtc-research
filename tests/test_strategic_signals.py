import json
from datetime import date, datetime, timedelta, timezone
import unittest
from app.options import strategic_signals as signals, cross_source, usaspending
import test_cross_source


class StrategicSignalTests(unittest.TestCase):
    story=test_cross_source.CrossSourceTests.story
    gov=test_cross_source.CrossSourceTests.gov
    lda=test_cross_source.CrossSourceTests.lda
    award=test_cross_source.CrossSourceTests.award
    edgar=test_cross_source.CrossSourceTests.edgar
    tearDown=test_cross_source.CrossSourceTests.tearDown
    def setUp(self):
        test_cross_source.CrossSourceTests.setUp(self)
        self.stamp=datetime(2026,12,27,14,tzinfo=timezone.utc)
        self.c.executescript("""
            CREATE TABLE govinfo_runs(started,trigger,result);
            CREATE TABLE lobbying_runs(started,trigger,result);
            CREATE TABLE usaspending_runs(started,finished,trigger,result);
            INSERT INTO govinfo_runs VALUES('2026-12-26','scheduled','{"status":"completed"}');
            INSERT INTO lobbying_runs VALUES('2026-12-26','scheduled','{"status":"completed"}');
            INSERT INTO usaspending_runs VALUES('2026-12-26','2026-12-26','scheduled','{"status":"completed"}');
        """)
        signals.schema(self.c)

    def full(self,stamp,**overrides):
        mapping=signals.fingerprints(self.c)
        d=dict(status="completed",batches_total=3,batches=3,bounded_batches=0,errors=[],
               window_start=self.today.isoformat(),recipient_fingerprints=mapping)
        d.update(overrides)
        self.c.execute("INSERT INTO usaspending_runs VALUES(?,?,?,?)",(stamp.isoformat(),stamp.isoformat(),"scheduled",json.dumps(d)))

    def future_award(self,n,day,amount,conflict=False,recipient="Example Aerospace Inc",ticker="XYZ"):
        url=f"https://usaspending.gov/award/CONT_AWD_{n}?rhtc_action={n}"
        d=dict(url=url,official_url=f"https://www.usaspending.gov/award/CONT_AWD_{n}",ticker=ticker,category="contracts",
               recipient=recipient,action_date=day.isoformat(),description="Satellite procurement",mod=str(n),
               transaction_amount=str(amount),identity_uncertain=False)
        self.story(d,"usaspending_actions",(int(conflict),day.isoformat()))

    def test_prospective_capture_and_metrics(self):
        self.gov(excerpt="Example Aerospace Inc is mentioned.")
        self.award(1,100)
        self.award(2,-10)
        self.edgar()
        rows=cross_source.view(self.c,self.today,days=30,signal_inputs=True)["matrix"]
        flag=signals.classify(next(r for r in rows if r["ticker"]=="XYZ"))
        self.assertTrue(flag["hypothesis"])
        self.assertIn("Deobligation review",flag["flags"])
        self.assertTrue(signals.snapshot(self.c,self.stamp))
        self.assertFalse(signals.snapshot(self.c,self.stamp+timedelta(days=1)))
        self.assertEqual(signals.cohorts(self.c)[0]["flagged"],1)
        self.future_award(3,self.today+timedelta(days=2),200)
        self.future_award(4,self.today+timedelta(days=31),200,recipient="Example Energy Corp",ticker="ABC")
        due=self.stamp+timedelta(days=44)
        self.full(due)
        self.assertEqual(signals.evaluate(self.c,due-timedelta(days=1)),0)
        self.assertEqual(signals.evaluate(self.c,due),1)
        e=signals.cohorts(self.c)[0]["evaluation"]
        self.assertEqual(e["hypothesis"]["tp"],1)
        self.assertEqual(e["hypothesis"]["tn"],1)
        self.assertEqual(e["evaluated"],2)
        self.assertEqual(e["base_rate"],0.5)
        self.assertEqual(signals.evaluate(self.c,due+timedelta(days=1)),0)

    def test_censor_incomplete_scan_and_ambiguous_action(self):
        self.award(1,100);self.lda()
        signals.snapshot(self.c,self.stamp)
        due=self.stamp+timedelta(days=44)
        self.full(due,bounded_batches=1)
        self.assertEqual(signals.evaluate(self.c,due),0)
        self.future_award(3,self.today+timedelta(days=2),200,conflict=True)
        self.full(due+timedelta(days=1))
        self.assertEqual(signals.evaluate(self.c,due+timedelta(days=1)),1)
        e=signals.cohorts(self.c)[0]["evaluation"]
        self.assertEqual(e["excluded"],1)
        self.assertEqual(e["hypothesis"]["fp"],0)
        self.assertEqual(e["evaluated"],1)

    def test_mapping_change_and_no_full_scan_expiry(self):
        signals.snapshot(self.c,self.stamp)
        self.c.execute("INSERT INTO usaspending_aliases VALUES('XYZ','Verified Subsidiary Inc')")
        due=self.stamp+timedelta(days=44)
        self.full(due)
        signals.evaluate(self.c,due)
        self.assertEqual(signals.cohorts(self.c)[0]["evaluation"]["excluded"],1)
        self.c.execute("DELETE FROM strategic_signal_cohorts")
        signals.snapshot(self.c,self.stamp)
        self.c.execute("DELETE FROM usaspending_runs WHERE started>='2027'")
        self.assertEqual(signals.evaluate(self.c,due+timedelta(days=30)),1)
        self.assertEqual(signals.cohorts(self.c)[0]["evaluation"]["status"],"not evaluable")

    def test_no_cohort_with_missing_source_and_no_future_leakage(self):
        self.c.execute("DELETE FROM lobbying_runs")
        self.assertFalse(signals.snapshot(self.c,self.stamp))
        self.c.execute("INSERT INTO lobbying_runs VALUES(?,?,?)",("2026-12-26","scheduled",json.dumps({"status":"completed"})))
        self.future_award(9,self.today+timedelta(days=1),200)
        self.assertTrue(signals.snapshot(self.c,self.stamp))
        self.assertEqual(signals.cohorts(self.c)[0]["flagged"],0)
