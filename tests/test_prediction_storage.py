import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.options import prediction_storage


class PredictionStorageTests(unittest.TestCase):
    def test_retires_only_superseded_rolling_data_and_resumes_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.sqlite3"

            def connect():
                return sqlite3.connect(path)

            with closing(connect()) as db, db:
                db.executescript("""
                    CREATE TABLE scans(stamp TEXT PRIMARY KEY);
                    CREATE TABLE snapshots(stamp TEXT, id TEXT, PRIMARY KEY(stamp,id));
                    CREATE TABLE market_catalog(stamp TEXT, id TEXT, PRIMARY KEY(stamp,id));
                    CREATE TABLE market_catalog_state(stamp TEXT PRIMARY KEY);
                """)
                db.execute(prediction_storage.ROLLING_SCHEMA)
                db.execute(prediction_storage.CLEANUP_STATS_SCHEMA)
                db.executemany("INSERT INTO scans VALUES (?)", [("2026-11-26",), ("2000-01-01",)])
                for stamp in ("2026-11-27", "2026-11-28"):
                    prediction_storage.publish_rolling_scan(db, stamp)
                    db.execute("INSERT INTO scans VALUES (?)", (stamp,))
                for table in ("snapshots", "market_catalog"):
                    db.executemany(f"INSERT INTO {table} VALUES (?,?)", [
                        ("2026-11-26", "1"), ("2026-11-27", "1"), ("2026-11-27", "2"),
                        ("2026-11-28", "1"), ("in-progress", "1"), ("2000-01-01", "1"),
                    ])
                self.assertEqual(db.execute("SELECT stamp FROM scans ORDER BY stamp").fetchall(),
                                 [("2000-01-01",), ("2026-11-26",), ("2026-11-28",)])

            with patch.object(prediction_storage, "datetime", wraps=prediction_storage.datetime) as clock:
                clock.now.return_value = prediction_storage.datetime.fromisoformat("2026-11-28T15:00:00+00:00")
                self.assertEqual(prediction_storage.reclaim_rolling_pages(connect, 1, 1), 1)
                self.assertEqual(prediction_storage.reclaim_rolling_pages(connect, 1, 10), 2)
            with closing(connect()) as db:
                expected = [("2026-11-28",), ("in-progress",), ("2026-11-26",)]
                self.assertEqual(db.execute("SELECT stamp FROM snapshots ORDER BY stamp").fetchall(), sorted(expected))
                self.assertEqual(db.execute("SELECT stamp FROM market_catalog ORDER BY stamp").fetchall(), [("2026-11-28",), ("in-progress",)])
                self.assertEqual(db.execute("SELECT stamp FROM rolling_prediction_scans").fetchall(),
                                 [("2026-11-28",)])
                self.assertEqual(prediction_storage.cleanup_metrics(db)["snapshots_removed"], 3)

    def test_sort_projection_migration_is_idempotent_and_preserves_payload(self):
        import json
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE market_catalog(stamp TEXT,id TEXT,search_text TEXT DEFAULT '',topics TEXT DEFAULT '[]',tickers TEXT DEFAULT '[]',quality INTEGER DEFAULT 0,liquidity REAL DEFAULT 0,PRIMARY KEY(stamp,id));
                CREATE TABLE snapshots(stamp TEXT,id TEXT,payload TEXT,PRIMARY KEY(stamp,id));
                CREATE TABLE scans(stamp TEXT PRIMARY KEY,count INTEGER);
            """)
            payload=json.dumps({"probabilities":{"YES":.7,"No":.3},"volume24h":250_000,"liquidity":0})
            with db:
                db.execute("INSERT INTO market_catalog(stamp,id) VALUES ('s','a')")
                db.execute("INSERT INTO snapshots VALUES ('s','a',?)",(payload,))
            prediction_storage.ensure_sort_schema(db)
            prediction_storage.ensure_sort_schema(db)
            with db:
                self.assertFalse(prediction_storage.backfill_sort_columns(db,"s",1))
                self.assertTrue(prediction_storage.backfill_sort_columns(db,"s",1))
            self.assertEqual(db.execute("SELECT prob_yes,prob_no,volume_sort,liquidity_sort,sort_ready FROM market_catalog").fetchone(),(.7,.3,250_000,0,1))
            self.assertEqual(db.execute("SELECT payload FROM snapshots").fetchone()[0],payload)

    def test_volume_migration_purges_legacy_snapshots_and_repairs_scan_counts(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE snapshots(stamp TEXT,id TEXT,payload TEXT,PRIMARY KEY(stamp,id));
                CREATE TABLE market_catalog(stamp TEXT,id TEXT,PRIMARY KEY(stamp,id));
                CREATE TABLE scans(stamp TEXT PRIMARY KEY,count INTEGER);
                CREATE TABLE quote_current(id TEXT PRIMARY KEY,payload TEXT);
                INSERT INTO snapshots VALUES
                    ('scan','low','{"volume24h":29999.99}'),
                    ('scan','boundary','{"volume24h":30000}'),
                    ('scan','missing','{}'),
                    ('pending','low','{"volume24h":29999.98}');
                INSERT INTO market_catalog SELECT stamp,id FROM snapshots;
                INSERT INTO scans VALUES ('scan',3);
                INSERT INTO quote_current VALUES ('low','{"volume24h":5}'), ('boundary','{"volume24h":30000}');
            """)
            with db:
                self.assertEqual(prediction_storage.remove_low_volume_snapshots(db), 3)
                self.assertEqual(prediction_storage.remove_low_volume_snapshots(db), 0)
            for table in ("snapshots", "market_catalog", "quote_current"):
                self.assertEqual(db.execute(f"SELECT id FROM {table}").fetchall(), [("boundary",)])
            self.assertEqual(db.execute("SELECT count FROM scans").fetchone()[0], 1)

    def test_floor_upgrade_restarts_both_providers_without_unpublishing_results(self):
        from app.options import kalshi_ingestion, prediction_markets

        with tempfile.TemporaryDirectory() as directory, patch(
            "app.options.api.watchlist_db_path", return_value=Path(directory) / "watch.sqlite3"
        ):
            for connect, begin, checkpoint, cursors in (
                (prediction_markets.connect, prediction_markets.begin_checkpoint, "scan_checkpoint", "scan_cursors"),
                (kalshi_ingestion.connect, kalshi_ingestion.begin, "checkpoint", "cursors"),
            ):
                old = begin()["stamp"]
                with closing(connect()) as db, db:
                    db.execute("INSERT INTO scans VALUES ('published',1)")
                    db.execute(f"UPDATE {checkpoint} SET cursor='old-cursor',pages=12 WHERE id=1")
                    db.execute(f"INSERT INTO {cursors} VALUES (?,'old-cursor')", (old,))
                    db.execute("PRAGMA user_version=20261219")
                restarted = begin()
                self.assertNotEqual(restarted["stamp"], old)
                self.assertIsNone(restarted["cursor"])
                self.assertEqual(restarted["pages"], 0)
                self.assertEqual(begin(), restarted)
                with closing(connect()) as db:
                    self.assertEqual(db.execute("SELECT stamp,count FROM scans").fetchone()[:], ("published", 1))
                    self.assertEqual(db.execute("SELECT retired FROM rolling_prediction_scans WHERE stamp=?", (old,)).fetchone()[0], 1)
                    self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {cursors}").fetchone()[0], 0)

    def test_research_projection_is_bounded_and_indexed_at_production_scale(self):
        import time
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE market_catalog(stamp TEXT,id TEXT,search_text TEXT,topics TEXT,tickers TEXT,quality INTEGER,liquidity REAL,PRIMARY KEY(stamp,id))")
            db.execute("CREATE TABLE snapshots(stamp TEXT,id TEXT,payload TEXT,PRIMARY KEY(stamp,id))")
            db.execute("CREATE TABLE scans(stamp TEXT PRIMARY KEY,count INTEGER)")
            prediction_storage.ensure_sort_schema(db)
            with db:
                db.executemany("INSERT INTO market_catalog(stamp,id,search_text,topics,tickers,quality,liquidity,research_noise,research_focus) VALUES (?,?,?,?,?,?,?,?,?)",(
                    ("s",str(i),"sport" if i%10 else "nuclear","[]" if i%10 else '["EFM/I"]',"[]",i%2,float(i),int(bool(i%10)),int(not i%10))
                    for i in range(333332)))
                db.execute("INSERT INTO market_catalog(stamp,id,search_text,topics,tickers,quality,liquidity) VALUES ('s','legacy','sport','[]','[]',0,0)")
            with db:
                self.assertEqual(prediction_storage.backfill_research_classification(db,"s",lambda title:title=="sport",1),1)
                self.assertEqual(prediction_storage.backfill_research_classification(db,"s",lambda title:title=="sport",1),0)
            sql="SELECT id FROM market_catalog WHERE stamp=? AND research_noise=0 AND research_focus=1 ORDER BY quality DESC,liquidity DESC,id LIMIT 50"
            plan=" ".join(str(row) for row in db.execute("EXPLAIN QUERY PLAN "+sql,("s",)))
            self.assertIn("catalog_focus_rank",plan)
            start=time.perf_counter()
            rows=db.execute(sql,("s",)).fetchall()
            elapsed=time.perf_counter()-start
            self.assertEqual(len(rows),50)
            self.assertTrue(all(int(row[0])%10==0 for row in rows))
            self.assertLess(elapsed,2.0)
            print(f"333332-contract indexed focus projection: {elapsed*1000:.2f} ms (synthetic storage-only)")


    def test_schema_initialization_serializes_concurrent_workers(self):
        import threading
        import time
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "concurrent.sqlite3"
            calls = []
            barrier = threading.Barrier(8)
            def initialize(db):
                calls.append(1)
                time.sleep(.05)
                db.execute("CREATE TABLE fixture (id INTEGER)")
                db.execute(f"PRAGMA user_version={prediction_storage.SCHEMA_VERSION}")
                db.commit()
            def worker(_):
                barrier.wait(timeout=5)
                with closing(prediction_storage.connect_initialized(path, initialize)) as db:
                    return db.execute("SELECT COUNT(*) FROM fixture").fetchone()[0]
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(list(pool.map(worker, range(8))), [0]*8)
            self.assertEqual(len(calls),1)

    def test_schema_lock_retry_closes_failed_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "retry.sqlite3"
            attempts=[]
            def initialize(db):
                attempts.append(db)
                if len(attempts)==1:
                    raise sqlite3.OperationalError("database is locked")
                db.execute("CREATE TABLE fixture (id INTEGER)")
                db.execute(f"PRAGMA user_version={prediction_storage.SCHEMA_VERSION}")
                db.commit()
            with patch.object(prediction_storage.time,"sleep"):
                with closing(prediction_storage.connect_initialized(path,initialize)) as db:
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],prediction_storage.SCHEMA_VERSION)
            self.assertEqual(len(attempts),2)
            with self.assertRaises(sqlite3.ProgrammingError):
                attempts[0].execute("SELECT 1")
