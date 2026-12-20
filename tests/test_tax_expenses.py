import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.options import tax_expenses as tax
from main import app

class TaxExpensesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{"RHTC_DATA_DIR":tmp.name,"RHTC_ACCOUNT_ALIASES":'{"private-broker":"Fidelity Brokerage","private-ira":"Fidelity IRA"}',"RHTC_PASSKEY_MODE":"required"})
        env.start()
        self.addCleanup(env.stop)
        with sqlite3.connect(tax.db_path()) as db:
            db.execute("""CREATE TABLE trading_transactions(account TEXT, fingerprint TEXT, occurrence INTEGER, trade_date TEXT, action TEXT,symbol TEXT,description TEXT,account_type TEXT,quantity NUMERIC,amount NUMERIC,broker TEXT)""")
            rows=[
                ("private-broker","a",1,"2025-12-01","YOU BOUGHT","ABC","ABC","Margin",10,-100,"Fidelity"),
                ("private-broker","b",1,"2026-01-02","YOU SOLD","ABC","ABC","Margin",10,150,"Fidelity"),
                ("private-broker","c",1,"2026-02-02","SELL TO OPEN","-ABC260320C10","CALL","Margin",1,45,"Fidelity"),
                ("private-broker","d",1,"2026-03-20","EXPIRED","-ABC260320C10","CALL","Margin",1,0,"Fidelity"),
                ("private-broker","e",1,"2026-04-01","MARGIN INTEREST",None,None,"Margin",None,-25,"Fidelity"),
                ("private-ira","f",1,"2026-02-02","YOU BOUGHT","ABC","ABC","Cash",10,-100,"Fidelity IRA"),
                ("unmapped","g",1,"2026-02-03","YOU BOUGHT","ABC","ABC","Cash",10,-100,"Fidelity"),
            ]
            db.executemany("INSERT INTO trading_transactions VALUES (?,?,?,?,?,?,?,?,?,?,?)",rows)
        self.client=TestClient(app,base_url="https://dashboard.rhtc2025.com")
        self.headers={"X-RHTC-Action":"tax-expenses"}
        self.expense={"date":"2026-01-02","vendor":"Railway","category":"Railway hosting","amount":"12.34","reference":"invoice-1"}

    def test_assessment_and_auth(self):
        self.assertEqual(self.client.get("/options/api/tax-expenses").status_code,401)
        self.assertEqual(self.client.post("/options/api/tax-expenses",json=self.expense,headers=self.headers).status_code,401)
        with patch("app.options.api.dashboard_authenticated",return_value=True):
            response=self.client.get("/options/api/tax-expenses?year=2026")
            self.assertEqual(response.status_code,200,response.text)
            self.assertNotIn("private-broker",response.text)
            a=response.json()["assessment"]
            self.assertEqual(a["executed"],2)
            self.assertEqual(a["distinct_days"],2)
            self.assertEqual(a["call_writes"],1)
            self.assertEqual(a["excluded_rows"],2)
            self.assertEqual(a["realized_net_cents"],9500)
            self.assertEqual(a["margin"][0]["amount_cents"],2500)
            self.assertEqual(a["short_lots"],2)
            self.assertEqual(response.headers["Cache-Control"],"private, no-store")
            self.assertEqual(self.client.get("/options/tax-expenses").status_code,200)

    def test_register_duplicate_and_validation(self):
        with patch("app.options.api.dashboard_authenticated",return_value=True):
            url="/options/api/tax-expenses"
            self.assertEqual(self.client.post(url,json=self.expense).status_code,400)
            self.assertEqual(self.client.post(url,json=self.expense,headers=self.headers).json()["saved"],1)
            self.assertEqual(self.client.post(url,json=self.expense,headers=self.headers).json()["duplicates"],1)
            margin={**self.expense,"date":"2026-04-01","category":"Margin interest","amount":"25"}
            self.assertEqual(self.client.post(url,json=margin,headers=self.headers).status_code,422)
            self.assertEqual(self.client.post(url,json={**self.expense,"reference":""},headers=self.headers).status_code,422)
            self.assertEqual(self.client.post(url,json={**self.expense,"investment_pct":101},headers=self.headers).status_code,422)
            rows=self.client.get(url+"?year=2026").json()["expenses"]
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["cents"],1234)
            self.assertEqual(self.client.delete(url+"/"+rows[0]["id"],headers=self.headers).status_code,200)
            self.assertEqual(self.client.get(url+"?year=2026").json()["expenses"],[])

    def test_csv_and_ledger(self):
        from app import costs
        with costs.ledger(True) as db:
            db.execute("INSERT INTO billing VALUES (?,?,?,?)",(1,"2026-01-02","OpenAI",12.34))
            db.execute("INSERT INTO billing VALUES (?,?,?,?)",(2,"2026-01-02","OpenAI",15))
        with patch("app.options.api.dashboard_authenticated",return_value=True):
            url="/options/api/tax-expenses/import"
            csv="date,category,vendor,amount,reference\n2026-01-02,OpenAI,OpenAI,15,bill-1\n2026-01-03,OpenAI,OpenAI,20,"
            self.assertEqual(self.client.post(url,json={"csv":csv},headers=self.headers).status_code,422)
            self.assertEqual(self.client.get("/options/api/tax-expenses").json()["expenses"],[])
            self.assertEqual(self.client.post(url,json={"csv":csv.rsplit("\n",1)[0]},headers=self.headers).json()["saved"],1)
            detail=self.client.get("/options/api/tax-expenses").json()
            self.assertEqual(detail["ledger"]["reconciled"][0]["reconciled_usd"],15)
            self.assertEqual(len(detail["expenses"]),1)
