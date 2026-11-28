import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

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
                db.execute("INSERT INTO scans VALUES ('legacy')")
                for stamp in ("prior", "current"):
                    prediction_storage.publish_rolling_scan(db, stamp)
                    db.execute("INSERT INTO scans VALUES (?)", (stamp,))
                for table in ("snapshots", "market_catalog"):
                    db.executemany(f"INSERT INTO {table} VALUES (?,?)", [
                        ("legacy", "1"), ("prior", "1"), ("prior", "2"),
                        ("current", "1"), ("in-progress", "1"),
                    ])
                self.assertEqual(db.execute("SELECT stamp FROM scans ORDER BY stamp").fetchall(),
                                 [("current",), ("legacy",)])

            self.assertEqual(prediction_storage.reclaim_rolling_pages(connect, 1, 1), 1)
            self.assertEqual(prediction_storage.reclaim_rolling_pages(connect, 1, 10), 1)
            with closing(connect()) as db:
                expected = [("current",), ("in-progress",), ("legacy",)]
                for table in ("snapshots", "market_catalog"):
                    self.assertEqual(db.execute(f"SELECT stamp FROM {table} ORDER BY stamp").fetchall(), expected)
                self.assertEqual(db.execute("SELECT stamp FROM rolling_prediction_scans").fetchall(),
                                 [("current",)])
