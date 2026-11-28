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
