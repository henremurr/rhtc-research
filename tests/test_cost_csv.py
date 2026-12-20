import os
import tempfile
import unittest
from datetime import date,datetime,timezone,timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import cost_csv,costs
from app.options.tax_expenses import ledger_summary
from main import app


def stamp(day):
    return int(datetime.combine(day,datetime.min.time(),timezone.utc).timestamp())


def export(day,values,kind="activity"):
    s=stamp(day)
    if kind=="activity":
        return "start_time,end_time,input_tokens,output_tokens,input_cached_tokens,num_model_requests,project_id\n"+f"{s},{s+86400},{values},project-a\n"
    return "start_time,end_time,amount_value,amount_currency,project_id\n"+f"{s},{s+86400},{values},project-a\n"


class CostCSVTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        e=patch.dict(os.environ,{"RHTC_DATA_DIR":t.name,"RHTC_PASSKEY_MODE":"required"})
        e.start();self.addCleanup(e.stop)
        self.today=datetime.now(timezone.utc).date()
        self.day=self.today-timedelta(days=1)
        self.activity=export(self.day,"100.0,20,40,3")
        self.bill=export(self.day,"1.23,usd","cost")

    def test_preview_commit_duplicate_and_tax_reuse(self):
        files=[self.activity,self.bill,self.activity]
        p=cost_csv.preview_or_save(files)
        self.assertEqual((p["new"],p["duplicate_files"],p["tokens"],p["billed_usd"]),(2,1,120,1.23))
        self.assertEqual(costs.report()["invoices"],[])
        cost_csv.preview_or_save(files,True,p["token"])
        repeat=cost_csv.preview_or_save(files)
        self.assertEqual((repeat["new"],repeat["unchanged"]),(0,2))
        cost_csv.preview_or_save(files,True,repeat["token"])
        with costs.ledger() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM billing").fetchone()[0],1)
        self.assertEqual(ledger_summary(self.day.year)["reconciled"][0]["reconciled_usd"],1.23)
        summary=cost_csv.summary(self.day)["ranges"]
        self.assertEqual(summary[0]["activity"]["inputs"],100)
        self.assertEqual(summary[0]["activity"]["cached"],40)
        self.assertEqual(summary[1]["actual"]["OpenAI"]["days"],1)

    def test_overlap_replace_and_preview_stale(self):
        changed=export(self.day,"2.00,usd","cost")
        with self.assertRaises(ValueError):
            cost_csv.preview_or_save([self.bill,changed])
        p=cost_csv.preview_or_save([self.bill])
        cost_csv.preview_or_save([self.bill],True,p["token"])
        with self.assertRaises(ValueError):
            cost_csv.preview_or_save([self.bill],True,p["token"])
        new=cost_csv.preview_or_save([changed])
        self.assertEqual(new["replace"],1)
        cost_csv.preview_or_save([changed],True,new["token"])
        self.assertEqual(costs.report()["invoices"][0]["usd"],2)

    def test_today_blank_invalid(self):
        today=export(self.today,"100,20,0,1")
        p=cost_csv.preview_or_save([self.bill,today])
        self.assertEqual(p["skipped_open_rows"],1)
        blank=export(self.day,",,,")
        self.assertEqual(cost_csv.preview_or_save([blank])["tokens"],0)
        for file in [export(self.day,"10,20,40,1"),export(self.day,"1,eur","cost"),export(self.day,"NaN,usd","cost"),"foo,bar\n1,2"]:
            with self.assertRaises(ValueError):
                cost_csv.preview_or_save([file])

    def test_protected_preview_and_commit(self):
        client=TestClient(app,base_url="https://dashboard.rhtc2025.com")
        url="/options/api/costs/import"
        data={"files":[self.activity,self.bill]}
        self.assertEqual(client.post(url,json=data).status_code,401)
        with patch("app.options.api.dashboard_authenticated",return_value=True):
            self.assertEqual(client.post(url,json=data).status_code,400)
            h={"X-RHTC-Action":"update-costs"}
            p=client.post(url,json=data,headers=h)
            self.assertEqual(p.status_code,200,p.text)
            response=client.post(url,json={**data,"confirm":True,"token":p.json()["token"]},headers=h)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(client.get("/options/api/costs/periods").status_code,200)
            self.assertEqual(client.get("/options/api/costs/periods?end="+self.today.isoformat()).status_code,422)
