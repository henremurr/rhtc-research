import sqlite3
import unittest
from fastapi import HTTPException
from app.options.trading_import import tax_lot_rows, register
from app.options.open_lot_safeguards import guarded_open_lots, delete_guarded_lots
from app.options.trade_pdf import weekly_income_rows, weekly_income_totals
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader


class OpenLotSafeguards(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE trading_transactions(account TEXT, trade_date TEXT, action TEXT, symbol TEXT, description TEXT, quantity TEXT, amount TEXT, fingerprint TEXT, occurrence INTEGER, UNIQUE(account,fingerprint,occurrence))")
        for account, day, action, symbol, qty, amount, fp in [
            ("A","2025-01-02","Buy","ABC",100,-2000,"purchase"),
            ("A","2025-01-02","Buy","ABC",10,-300,"grouped"),
            ("A","2025-01-09","Sell","ABC",40,1000,"sale"),
            ("A","2025-02-03","Buy","XYZ",10,-100,"unclosed"),
            ("A","2025-12-01","Buy","DEF",20,-200,"later"),
            ("A","2026-02-02","Sell","DEF",20,300,"later-sale"),
            ("A","2026-03-01","Buy","QRS",5,-50,"safe1"),
            ("A","2026-03-01","Buy","QRS",7,-84,"safe2"),
            ("B","2025-02-03","Buy","XYZ",10,-100,"unclosed"),
        ]:
            self.db.execute("INSERT INTO trading_transactions VALUES (?,?,?,?,?,?,?,?,?)",(account,day,action,symbol,"",str(qty),str(amount),fp,0))
        self.db.commit()

    def row(self,ticker,account="A",year=0):
        return next(r for r in guarded_open_lots(self.db,account,year,tax_lot_rows) if r["ticker"]==ticker)

    def delete(self,ids,account="A",year=0):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return delete_guarded_lots(self.db,account,year,ids,tax_lot_rows)

    def reject(self,ids,account="A",year=0):
        before=self.db.execute("SELECT * FROM trading_transactions ORDER BY rowid").fetchall()
        with self.assertRaises(HTTPException) as ctx:
            self.delete(ids,account,year)
        self.assertEqual(ctx.exception.status_code,409)
        self.assertEqual(before,self.db.execute("SELECT * FROM trading_transactions ORDER BY rowid").fetchall())

    def test_partial_group(self):
        row=self.row("ABC")
        self.assertFalse(row["deletable"])
        self.assertEqual(row["quantity"],"70")
        self.reject([row["delete_id"]])

    def test_mixed_atomic(self):
        self.reject([self.row("ABC")["delete_id"],self.row("QRS")["delete_id"]])

    def test_historical(self):
        for symbol in ("DEF","XYZ"):
            row=self.row(symbol,year=2025)
            self.assertFalse(row["deletable"])
            self.reject([row["delete_id"]],year=2025)

    def test_account_isolation(self):
        a=self.row("XYZ")
        b=self.row("XYZ",account="B")
        self.assertNotEqual(a["delete_id"],b["delete_id"])
        self.reject([a["delete_id"]],account="B")
        self.assertEqual(self.delete([a["delete_id"]]),1)
        self.assertEqual(self.row("XYZ",account="B")["quantity"],"10")

    def test_reports_unchanged(self):
        def snapshot():
            return (tax_lot_rows(self.db,"A",0),[
                (rows,weekly_income_totals(rows))
                for y in (2025,2026) for g in ("weekly","monthly","quarterly")
                for rows in [weekly_income_rows(tax_lot_rows(self.db,"A",y),y,include_details=True,grouping=g,drill_down=True)]])
        before=snapshot()
        row=self.row("QRS",year=2026)
        self.assertTrue(row["deletable"])
        self.assertEqual(self.delete([row["delete_id"]],year=2026),2)
        self.assertEqual(snapshot(),before)

    def test_stale(self):
        row=self.row("QRS")
        self.db.execute("INSERT INTO trading_transactions VALUES ('A','2026-04-01','Sell','QRS','','1','20','new-sale',0)")
        self.db.commit()
        self.reject([row["delete_id"]])

    def test_partial_option(self):
        self.db.executemany("INSERT INTO trading_transactions VALUES (?,?,?,?,?,?,?,?,?)",[
            ("A","2026-03-01","Sell","-OPT261218C100","Call","3","300","option-open",0),
            ("A","2026-03-02","Buy","-OPT261218C100","Call","1","50","option-close",0)])
        self.db.commit()
        row=self.row("OPT")
        self.assertFalse(row["deletable"])
        self.reject([row["delete_id"]])


class CashAnnualReport(unittest.TestCase):
    def test_annual_totals_and_pdf_detail_toggle(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cash.sqlite"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE trading_transactions(account TEXT, trade_date TEXT, action TEXT, symbol TEXT, description TEXT, amount TEXT, fingerprint TEXT, occurrence INTEGER, cash_note TEXT)")
                db.executemany("INSERT INTO trading_transactions VALUES (?,?,?,?,?,?,?,?,?)", [
                    ("A", "2025-12-31", "Dividend received", "ABC", "DETAIL ONLY ALPHA", "12.34", "one", 0, "Review"),
                    ("A", "2026-01-01", "Margin interest", "", "DETAIL ONLY BETA", "-2.34", "two", 0, ""),
                    ("B", "2026-12-31", "Dividend received", "XYZ", "DETAIL ONLY GAMMA", "20.00", "three", 0, "Review"),
                    ("C", "2026-12-31", "Dividend received", "XYZ", "EXCLUDED ACCOUNT", "99.99", "four", 0, ""),
                ])
            app = FastAPI()
            register(app, lambda: path)
            client = TestClient(app)
            params = [("accounts", "A"), ("accounts", "B"), ("year", "0")]
            for grouping in ("weekly", "monthly", "quarterly", "annual"):
                response = client.get("/api/cash-activity-report", params=params + [("grouping", grouping)])
                self.assertEqual(response.status_code, 200)
                periods = response.json()["activity_periods"]
                self.assertEqual(sum(p["count"] for p in periods), 3)
                self.assertEqual(sum(Decimal(p["subtotal"]) for p in periods), Decimal("30.00"))
                if grouping == "annual":
                    self.assertEqual([(p["label"], p["subtotal"]) for p in periods], [
                        ("2025", "12.34"), ("2026", "17.66"),
                    ])
            annual = params + [("grouping", "annual")]
            detailed = client.get("/api/cash-activity-report/pdf", params=annual)
            compact = client.get("/api/cash-activity-report/pdf", params=annual + [("show_details", "false")])
            self.assertEqual(detailed.status_code, 200)
            self.assertEqual(compact.status_code, 200)
            def pdf_text(response):
                pages = PdfReader(BytesIO(response.content)).pages
                return len(pages), "\n".join(page.extract_text() for page in pages)
            full_pages, full = pdf_text(detailed)
            compact_pages, summary = pdf_text(compact)
            self.assertLess(compact_pages, full_pages)
            self.assertIn("Annual Cash Transaction Detail", full)
            self.assertIn("DETAIL ONLY ALPHA", full)
            self.assertNotIn("DETAIL ONLY ALPHA", summary)
            self.assertNotIn("Annual Cash Transaction Detail", summary)
            for value in ("Cash Flow Summary", "Activity Type Summary", "$30.00"):
                self.assertIn(value, summary)
                self.assertIn(value, full)
            self.assertNotIn("EXCLUDED ACCOUNT", full)
            filtered = client.get("/api/cash-activity-report", params=annual + [("note_query", "Review")]).json()
            self.assertEqual(sum(p["count"] for p in filtered["activity_periods"]), 2)
            self.assertEqual(sum(Decimal(p["subtotal"]) for p in filtered["activity_periods"]), Decimal("32.34"))


class CashDuplicateReview(unittest.TestCase):
    def test_overlapping_fidelity_formats_are_flagged_without_collapsing_real_occurrences(self):
        from app.options.trading_import import HEADERS, import_history
        import csv
        from io import StringIO
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cash.sqlite"
            row = ["05/15/2026", "NORMAL DISTR PARTIAL", "", "Cash distribution", "Cash",
                   "", "", "", "", "", "-32300", "10000", "05/15/2026"]
            def export(embedded=False):
                buffer = StringIO()
                writer = csv.writer(buffer)
                writer.writerow(HEADERS + (["Account Number"] if embedded else []))
                for _ in range(2):
                    writer.writerow(row + (["A"] if embedded else []))
                return buffer.getvalue().encode()
            self.assertEqual(import_history(path, "A", export())["added"], 2)
            self.assertEqual(import_history(path, "A", export())["added"], 0)
            self.assertEqual(import_history(path, "A", export(True), "Fidelity IRA")["added"], 2)
            self.assertEqual(import_history(path, "B", export())["added"], 2)
            app = FastAPI()
            register(app, lambda: path)
            client = TestClient(app)
            params = {"account": "A", "year": 2026, "grouping": "annual"}
            response = client.get("/api/cash-activity-report", params=params)
            self.assertEqual(response.status_code, 200)
            report = response.json()
            self.assertEqual(report["activity_periods"][0]["count"], 4)
            self.assertEqual(Decimal(report["activity_periods"][0]["subtotal"]), Decimal("-129200"))
            self.assertEqual(len(report["duplicate_candidates"]), 1)
            candidate = report["duplicate_candidates"][0]
            self.assertTrue(candidate["multiple_formats"])
            self.assertEqual(candidate["account"], "A")
            self.assertEqual(len(candidate["entries"]), 4)
            self.assertEqual({(e["format"], e["occurrence"]) for e in candidate["entries"]},
                             {("Fidelity", 1), ("Fidelity", 2), ("Fidelity IRA", 1), ("Fidelity IRA", 2)})
            pdf = client.get("/api/cash-activity-report/pdf", params={**params, "show_details": "false"})
            self.assertEqual(pdf.status_code, 200)
            self.assertIn("Review required: 1 possible duplicate groups", PdfReader(BytesIO(pdf.content)).pages[0].extract_text())
            standalone = client.get("/api/cash-activity-report", params={**params, "account": "B"}).json()
            self.assertEqual(len(standalone["duplicate_candidates"]), 1)
            self.assertFalse(standalone["duplicate_candidates"][0]["multiple_formats"])
            self.assertEqual(standalone["activity_periods"][0]["count"], 2)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM trading_transactions").fetchone()[0], 6)
