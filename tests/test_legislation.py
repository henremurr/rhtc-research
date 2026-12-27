import json
import sqlite3
import unittest
from datetime import date

from app.options import legislation, govinfo


class LegislativeIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.executescript("""
            CREATE TABLE govinfo_documents(url TEXT PRIMARY KEY,metadata TEXT);
            CREATE TABLE news_items(url TEXT PRIMARY KEY,published_at TEXT);
            CREATE TABLE permanently_deleted_news(url TEXT PRIMARY KEY);
            CREATE TABLE govinfo_legislative_follow(measure_id TEXT PRIMARY KEY,followed_at TEXT);
        """)
        self.today = date(2026, 12, 27)

    def tearDown(self):
        self.c.close()

    def add(self, package, day, collection="BILLS", title="NASA authorization and defense appropriations", granule="", dates=None):
        url = "https://www.govinfo.gov/app/details/" + package + ("/" + granule if granule else "")
        doc = dict(package=package, granule=granule, collection=collection, url=url, title=title,
                   stage=govinfo.document_stage(collection,package,title), published_at=day,
                   modified=day+"T00:00:00Z", peak="DS/I", excerpt="Company mentions OKLO",
                   dates=dates or [])
        self.c.execute("INSERT INTO govinfo_documents VALUES(?,?)",(url,json.dumps(doc)))
        self.c.execute("INSERT INTO news_items VALUES(?,?)",(url,day))
        return doc

    def view(self, **kwargs):
        return legislation.load_view(self.c,self.today,lambda row,domain:["OKLO"] if "OKLO" in row["snippet"] else [],**kwargs)

    def test_group_by_exact_bill_identity_and_keep_versions(self):
        self.add("BILLS-119hr7273ih","2026-11-01")
        self.add("BILLS-119hr7273eh","2026-12-15")
        self.add("BILLS-119hr7273enr","2026-12-15")
        self.add("BILLS-118hr7273eh","2026-12-16")
        self.add("BILLS-119s7273is","2026-12-16")
        self.add("PLAW-119publ4","2026-12-17",collection="PLAW")
        d=self.view()
        self.assertEqual(d["total"],4)
        house=next(g for g in d["measures"] if g["id"]=="bill:119:hr:7273")
        self.assertEqual(house["version_count"],3)
        self.assertEqual(len(house["latest_stages"]),2)
        self.assertIn("Enrolled bill (not proof of enactment)",house["latest_stages"])
        self.assertIn("Passed House version",house["latest_stages"])
        self.assertEqual(house["congress_url"],"https://www.congress.gov/bill/119th-congress/house-bill/7273")
        law=next(g for g in d["measures"] if g["id"]=="law:119:4")
        self.assertIn("Enacted public law",law["latest_stages"][0])
        self.assertEqual(law["version_count"],1)

    def test_filter_follow_and_deleted_evidence(self):
        self.add("BILLS-119hr7273ih","2026-06-01")
        new=self.add("BILLS-119hr7273eh","2026-12-15")
        rule=self.add("FR-2026-12-19","2026-12-19","FR","Missile defense licensing",granule="2026-12345",
                      dates=[{"date":"2027-01-15","label":"Effective date"}])
        self.assertTrue(legislation.set_followed(self.c,"bill:119:hr:7273",True,"now"))
        self.assertFalse(legislation.set_followed(self.c,"bill:119:hr:999999",True,"now"))
        d=self.view(days=30,followed=True,ticker="OKLO",focus="Appropriations / budget",q="HR 7273",stage="Passed House version")
        self.assertEqual(d["total"],1)
        self.assertEqual(d["measures"][0]["version_count"],2)
        self.assertEqual(d["followed_count"],1)
        self.assertEqual(self.view(kind="Regulatory publication")["measures"][0]["versions"][0]["dates"],rule["dates"])
        self.c.execute("INSERT INTO permanently_deleted_news VALUES(?)",(new["url"],))
        self.assertEqual(self.view(days=30,followed=True)["total"],0)
        self.assertEqual(self.view(days=0,followed=True)["total"],1)
        self.assertTrue(legislation.set_followed(self.c,"bill:119:hr:7273",False,"now"))
        self.assertEqual(self.view(days=0,followed=True)["total"],0)

    def test_private_law_is_not_public_law_and_resolutions_distinct(self):
        d=self.add("PLAW-119pvtl-2","2026-12-18","PLAW")
        self.assertNotIn("Enacted public law",d["stage"])
        self.add("BILLS-121hjres30ih","2026-12-18")
        self.add("BILLS-121hres30ih","2026-12-18")
        found=self.view()["measures"]
        self.assertEqual(len(found),3)
        self.assertTrue(any("121st-congress/house-joint-resolution" in g["congress_url"] for g in found))
        self.assertTrue(any(g["id"].startswith("document:") for g in found))

    def test_paginated_groups_and_prioritized_following(self):
        for n in range(1,32):
            self.add(f"BILLS-119hr{n}ih","2026-12-15")
        legislation.set_followed(self.c,"bill:119:hr:1",True,"now")
        p1=self.view(page=1);p2=self.view(page=2)
        self.assertEqual(p1["total"],31)
        self.assertEqual(len(p1["measures"]),30)
        self.assertEqual(p1["measures"][0]["id"],"bill:119:hr:1")
        self.assertEqual(len(p2["measures"]),1)
        self.assertNotIn(p2["measures"][0]["id"],{g["id"] for g in p1["measures"]})
