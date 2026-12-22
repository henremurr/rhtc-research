import sqlite3
import unittest

from app.options.residual_assignments import audit, remove


class ResidualAssignmentsTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE symbols (symbol TEXT, account TEXT, quantity REAL, lt_call TEXT, lt_expy TEXT,
          lt_qty INTEGER, lt_premium REAL, additional_calls_json TEXT DEFAULT '[]');
        CREATE UNIQUE INDEX unique_symbol_account ON symbols(symbol,COALESCE(account,''));
        CREATE TABLE app_state(key TEXT PRIMARY KEY,value TEXT);
        INSERT INTO symbols(symbol,account,quantity) VALUES
          ('AAA','Account A',NULL),('AAA','Account B',100),('BBB','Account A',0),
          ('BBB',NULL,NULL),('CCC','Account A',-1),('DDD','Account A',5),('CASH','Account A',0),
          ('EEE','Account A',NULL),('FFF','Account A',0),('GGG',NULL,NULL);
        UPDATE symbols SET lt_call='100' WHERE symbol='EEE';
        INSERT INTO app_state VALUES ('pinned_call:FFF','{"account":"Account A"}');
        """)
        self.addCleanup(self.db.close)

    def test_audit_and_safe_cleanup(self):
        rows = {r["symbol"]:r for r in audit(self.db)}
        self.assertEqual(set(rows), {"AAA","BBB","CCC","EEE","FFF"})
        self.assertEqual(rows["AAA"]["reason"],"Blank quantity")
        self.assertEqual(rows["BBB"]["reason"],"Zero shares")
        for ticker in ("CCC","EEE","FFF","DDD","CASH"):
            self.assertIsNone(remove(self.db,ticker,"Account A"))
        self.assertIsNone(remove(self.db,"AAA","Account B"))
        self.assertTrue(remove(self.db,"AAA","Account A")["ticker_preserved"])
        self.assertTrue(remove(self.db,"BBB","Account A")["removed"])
        self.assertEqual(self.db.execute("SELECT account,quantity FROM symbols WHERE symbol='AAA' ORDER BY account").fetchall()[1]["quantity"],100)
        self.assertEqual(self.db.execute("SELECT count(*) FROM symbols WHERE symbol='BBB'").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM app_state WHERE key LIKE 'removed_residual_assignment:%'").fetchone()[0],2)
        self.assertEqual({r["symbol"] for r in audit(self.db)},{"CCC","EEE","FFF"})

    def test_updated_quantity_blocks_removal(self):
        self.db.execute("UPDATE symbols SET quantity=12 WHERE symbol='AAA' AND account='Account A'")
        self.assertIsNone(remove(self.db,"AAA","Account A"))
