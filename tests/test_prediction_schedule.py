import os
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from contextlib import closing
from unittest.mock import patch
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.options import prediction_schedule as schedule, prediction_markets as pm, prediction_storage as storage, kalshi_ingestion as ki
from main import app


class PredictionScheduleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"RHTC_DATA_DIR": tmp.name, "RHTC_PASSKEY_MODE": "required"})
        env.start()
        self.addCleanup(env.stop)

    def test_persistence_and_bounds(self):
        self.assertEqual(schedule.settings().minimum_volume, 30000)
        policy = schedule.Schedule(polymarket_enabled=False, kalshi_hours=24, minimum_volume=50000)
        schedule.save(policy)
        self.assertEqual(schedule.settings(), policy)
        self.assertFalse(schedule.scan_enabled("polymarket"))
        self.assertTrue(schedule.scan_enabled("kalshi"))
        self.assertEqual(schedule.interval("kalshi"), timedelta(hours=24))
        for invalid in ({"minimum_volume": -1}, {"kalshi_hours": 0}, {"research_minutes": 1}, {"polymarket_enabled":"false"}, {"extra":1}):
            with self.assertRaises(ValidationError):
                schedule.Schedule(**invalid)

    def test_checkpoints_pin_volume_for_each_provider(self):
        schedule.save(schedule.Schedule(minimum_volume=45000))
        p, k = pm.begin_checkpoint(), ki.begin()
        snapshot = schedule.info()
        for name, cp in [("polymarket", p), ("kalshi", k)]:
            self.assertEqual(snapshot["providers"][name]["checkpoint"],
                             {key: cp[key] for key in ("stamp", "pages", "retrieved")})
        schedule.save(schedule.Schedule(minimum_volume=60000))
        self.assertEqual(pm.begin_checkpoint()["stamp"], p["stamp"])
        self.assertEqual(ki.begin()["stamp"], k["stamp"])
        for module, cp in [(pm,p),(ki,k)]:
            with closing(module.connect()) as db, db:
                self.assertEqual(storage.recorded_scan_floor(db, cp["stamp"]), 45000)
                self.assertEqual(storage.recorded_scan_floor(db, "legacy"), 30000)
                self.assertEqual(storage.pin_scan_floor(db, "next", new=True), 60000)
                self.assertTrue(storage.meets_volume_floor({"volume24h":45000}, 45000))
                self.assertFalse(storage.meets_volume_floor({"volume24h":44999}, 45000))

    def test_research_pause_and_manual_override(self):
        now = datetime.now(timezone.utc)
        schedule.save(schedule.Schedule(research_minutes=60))
        self.assertTrue(schedule.claim_research(now=now))
        self.assertFalse(schedule.claim_research(now=now+timedelta(minutes=59)))
        self.assertTrue(schedule.claim_research(now=now+timedelta(hours=1)))
        schedule.save(schedule.Schedule(research_enabled=False))
        self.assertFalse(schedule.claim_research(now=now+timedelta(hours=2)))
        self.assertTrue(schedule.claim_research(manual=True,now=now+timedelta(hours=2)))
        self.assertEqual(schedule.last_attempt("research"),now+timedelta(hours=2))

    def test_authenticated_routes_and_action_header(self):
        client=TestClient(app,base_url="https://dashboard.rhtc2025.com")
        url="/options/api/prediction-schedule"
        policy=schedule.Schedule(minimum_volume=40000).model_dump()
        self.assertEqual(client.get(url).status_code,401)
        self.assertEqual(client.put(url,json=policy).status_code,401)
        with patch("app.options.api.dashboard_authenticated",return_value=True):
            response=client.get(url)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.headers["Cache-Control"],"private, no-store")
            self.assertEqual(set(response.json()["providers"]),{"polymarket","kalshi"})
            self.assertEqual(client.put(url,json=policy).status_code,400)
            response=client.put(url,json=policy,headers={"X-RHTC-Action":"prediction-schedule"})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()["policy"]["minimum_volume"],40000)
            page=client.get("/options/prediction-market-scheduler")
            self.assertEqual(page.status_code,200)
            self.assertIn('id="return-previous" href="/options/prediction-markets"',page.text)
            self.assertIn('href="/options/">Return to dashboard</a>',page.text)
            self.assertEqual(client.post("/options/api/prediction-markets/research/run").status_code,400)
