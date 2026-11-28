"""Retire superseded prediction catalogs without accumulating full snapshots."""
from contextlib import closing
from datetime import timedelta

# Leave time for discovery before analytical consumers reject 12-hour-old data.
FULL_REFRESH_INTERVAL = timedelta(hours=10)

ROLLING_SCHEMA = """
    CREATE TABLE IF NOT EXISTS rolling_prediction_scans (
        stamp TEXT PRIMARY KEY,
        retired INTEGER NOT NULL DEFAULT 0
    )
"""


def publish_rolling_scan(db, stamp):
    """Switch visibility in the same transaction that publishes the completed scan."""
    db.execute("DELETE FROM scans WHERE stamp IN (SELECT stamp FROM rolling_prediction_scans)")
    db.execute("UPDATE rolling_prediction_scans SET retired=1 WHERE retired=0")
    db.execute("INSERT INTO rolling_prediction_scans(stamp) VALUES (?)", (stamp,))


def reclaim_rolling_pages(connect, batch_size=1000, batches=500):
    """Recycle SQLite pages in bounded transactions, resuming after a restart."""
    removed = 0
    with closing(connect()) as db:
        for _ in range(batches):
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT stamp FROM rolling_prediction_scans WHERE retired=1 ORDER BY stamp LIMIT 1"
                ).fetchone()
                if row is None:
                    break
                stamp = row[0]
                deleted = db.execute(
                    """DELETE FROM snapshots WHERE stamp=? AND id IN (
                        SELECT id FROM snapshots WHERE stamp=? ORDER BY id LIMIT ?
                    )""", (stamp, stamp, batch_size),
                ).rowcount
                removed += deleted
                if deleted:
                    continue
                index_deleted = db.execute(
                    """DELETE FROM market_catalog WHERE stamp=? AND id IN (
                        SELECT id FROM market_catalog WHERE stamp=? ORDER BY id LIMIT ?
                    )""", (stamp, stamp, batch_size),
                ).rowcount
                if not index_deleted:
                    db.execute("DELETE FROM market_catalog_state WHERE stamp=?", (stamp,))
                    db.execute("DELETE FROM rolling_prediction_scans WHERE stamp=?", (stamp,))
    return removed
