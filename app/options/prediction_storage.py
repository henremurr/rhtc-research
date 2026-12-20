"""Retire superseded prediction catalogs without accumulating full snapshots."""
from contextlib import closing
import logging
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA_VERSION = 20261220
MIN_DAILY_CONTRACTS = 30_000
_schema_guard = threading.Lock()
_schema_locks = {}

def connect_initialized(path, initialize):
    """Only one initializer per physical database; return no connection before migration commits."""
    key = str(Path(path).resolve())
    with _schema_guard:
        gate = _schema_locks.setdefault(key, threading.Lock())
    with gate:
        for attempt in range(5):
            db = sqlite3.connect(key, timeout=15)
            db.row_factory = sqlite3.Row
            try:
                if db.execute('PRAGMA user_version').fetchone()[0] < SCHEMA_VERSION:
                    initialize(db)
                return db
            except sqlite3.OperationalError as exc:
                db.close()
                if not any(x in str(exc).lower() for x in ('locked','busy')) or attempt == 4:
                    raise
                time.sleep(min(2, .2 * 2**attempt))
            except BaseException:
                db.close()
                raise

from datetime import datetime, timedelta, timezone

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


def queue_expired_scans(db):
    """Respect the existing retention policy and always keep the last complete catalog."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=35)).isoformat()
    db.execute("""
        INSERT OR IGNORE INTO rolling_prediction_scans(stamp, retired)
        SELECT stamp, 1 FROM scans WHERE stamp < ? AND stamp <> (SELECT MAX(stamp) FROM scans)
    """, (cutoff,))
    db.execute("DELETE FROM scans WHERE stamp IN (SELECT stamp FROM rolling_prediction_scans WHERE retired=1)")


def reclaim_rolling_pages(connect, batch_size=250, batches=20):
    """Recycle SQLite pages in bounded transactions, resuming after a restart."""
    removed = 0
    indexes = 0
    with closing(connect()) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            queue_expired_scans(db)
        for _ in range(batches):
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT stamp FROM rolling_prediction_scans WHERE retired=1 ORDER BY stamp LIMIT 1"
                ).fetchone()
                if row is None:
                    stale_index = db.execute("""
                        SELECT stamp FROM scans
                        WHERE stamp < (SELECT MAX(stamp) FROM scans)
                        AND (EXISTS (SELECT 1 FROM market_catalog WHERE market_catalog.stamp=scans.stamp)
                             OR EXISTS (SELECT 1 FROM market_catalog_state WHERE market_catalog_state.stamp=scans.stamp))
                        ORDER BY stamp LIMIT 1
                    """).fetchone()
                    if stale_index is None:
                        break
                    indexes += remove_catalog_batch(db, stale_index[0], batch_size)
                    continue
                stamp = row[0]
                deleted = db.execute(
                    """DELETE FROM snapshots WHERE stamp=? AND id IN (
                        SELECT id FROM snapshots WHERE stamp=? ORDER BY id LIMIT ?
                    )""", (stamp, stamp, batch_size),
                ).rowcount
                removed += deleted
                if deleted:
                    continue
                index_deleted = remove_catalog_batch(db, stamp, batch_size)
                indexes += index_deleted
                if not index_deleted:
                    db.execute("DELETE FROM rolling_prediction_scans WHERE stamp=?", (stamp,))
        if removed or indexes:
            with db:
                db.execute("INSERT INTO prediction_cleanup_stats VALUES (1,?,?,?) "
                           "ON CONFLICT(id) DO UPDATE SET snapshots=snapshots+excluded.snapshots, "
                           "indexes=indexes+excluded.indexes, last_run=excluded.last_run",
                           (removed, indexes, datetime.now(timezone.utc).isoformat()))
    return removed


def remove_catalog_batch(db, stamp, batch_size):
    deleted = db.execute("""
        DELETE FROM market_catalog WHERE stamp=? AND id IN (
            SELECT id FROM market_catalog WHERE stamp=? ORDER BY id LIMIT ?
        )
    """, (stamp, stamp, batch_size)).rowcount
    if not deleted:
        db.execute("DELETE FROM market_catalog_state WHERE stamp=?", (stamp,))
    return deleted


CLEANUP_STATS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS prediction_cleanup_stats (
        id INTEGER PRIMARY KEY CHECK(id=1),
        snapshots INTEGER NOT NULL,
        indexes INTEGER NOT NULL,
        last_run TEXT NOT NULL
    )
"""


def cleanup_metrics(db):
    row = db.execute("SELECT snapshots,indexes,last_run FROM prediction_cleanup_stats WHERE id=1").fetchone()
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    pages = db.execute("PRAGMA freelist_count").fetchone()[0]
    return {
        "snapshots_removed": row[0] if row else 0,
        "index_rows_removed": row[1] if row else 0,
        "last_cleanup": row[2] if row else None,
        "reusable_mib": pages * page_size / 1048576,
    }


def meets_volume_floor(row, minimum=None):
    if minimum is None:
        from app.options.prediction_schedule import settings
        minimum=settings().minimum_volume
    volume = row.get("volume24h")
    return volume is not None and volume >= minimum


def recorded_scan_floor(db, stamp):
    # Legacy completed and interrupted scans retain their original threshold.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_volume_policy'").fetchone():
        return MIN_DAILY_CONTRACTS
    row=db.execute("SELECT minimum FROM scan_volume_policy WHERE stamp=?",(stamp,)).fetchone()
    return row[0] if row else MIN_DAILY_CONTRACTS


def pin_scan_floor(db, stamp, new=False):
    db.execute("CREATE TABLE IF NOT EXISTS scan_volume_policy(stamp TEXT PRIMARY KEY,minimum INTEGER NOT NULL)")
    if new:
        from app.options.prediction_schedule import settings
        db.execute("INSERT OR IGNORE INTO scan_volume_policy VALUES(?,?)",(stamp,settings().minimum_volume))
    return recorded_scan_floor(db,stamp)


def remove_low_volume_snapshots(db):
    """Purge ineligible market records and repair their scan counts atomically."""
    db.execute("""CREATE TEMP TABLE low_volume_snapshots (
        stamp TEXT NOT NULL, id TEXT NOT NULL, PRIMARY KEY(stamp,id)) WITHOUT ROWID""")
    db.execute("""INSERT INTO low_volume_snapshots
        SELECT stamp,id FROM snapshots
        WHERE COALESCE(CAST(json_extract(payload,'$.volume24h') AS REAL),0) < ?""",
        (MIN_DAILY_CONTRACTS,))
    db.execute("DELETE FROM market_catalog WHERE (stamp,id) IN (SELECT stamp,id FROM low_volume_snapshots)")
    removed = db.execute("DELETE FROM snapshots WHERE (stamp,id) IN (SELECT stamp,id FROM low_volume_snapshots)").rowcount
    counts = db.execute("SELECT COUNT(*),stamp FROM low_volume_snapshots GROUP BY stamp").fetchall()
    db.executemany("UPDATE scans SET count=MAX(0,count-?) WHERE stamp=?", counts)
    db.execute("DROP TABLE low_volume_snapshots")
    optional = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('ingestion_contract_keys','quote_observations','quote_current')"
    )}
    if "ingestion_contract_keys" in optional:
        db.execute("DELETE FROM ingestion_contract_keys WHERE volume < ?", (MIN_DAILY_CONTRACTS,))
    for table in ("quote_observations", "quote_current"):
        if table in optional:
            db.execute(f"""DELETE FROM {table}
                WHERE COALESCE(CAST(json_extract(payload,'$.volume24h') AS REAL),0) < ?""", (MIN_DAILY_CONTRACTS,))
    return removed


def restart_volume_scan(db):
    """Queue discovery from page one while the last completed catalog stays live."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    kalshi = "checkpoint" in tables
    checkpoint, cursors = ("checkpoint", "cursors") if kalshi else ("scan_checkpoint", "scan_cursors")
    if checkpoint not in tables:
        return
    previous = db.execute(f"SELECT stamp FROM {checkpoint} WHERE id=1").fetchone()
    if not previous and not db.execute("SELECT 1 FROM scans LIMIT 1").fetchone():
        return
    if previous:
        stamp = previous[0]
        db.execute("INSERT OR IGNORE INTO rolling_prediction_scans(stamp,retired) VALUES (?,1)", (stamp,))
        db.execute(f"DELETE FROM {cursors} WHERE stamp=?", (stamp,))
        db.execute(f"DELETE FROM {checkpoint} WHERE id=1")
        for table in ("ingestion_contract_keys", "scan_settings"):
            if table in tables:
                db.execute(f"DELETE FROM {table} WHERE stamp=?", (stamp,))
    stamp = datetime.now(timezone.utc).isoformat()
    db.execute(f"""INSERT INTO {checkpoint}(id,stamp,cursor,pages,retrieved,exhausted)
        VALUES (1,?,NULL,0,0,0)""", (stamp,))
    if kalshi:
        db.execute("INSERT INTO scan_settings VALUES (?,1000)", (stamp,))


def ensure_sort_schema(db):
    """Add nullable projection columns without rewriting historical snapshots."""
    db.execute("BEGIN IMMEDIATE")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            db.commit()
            return
        columns = {row[1] for row in db.execute("PRAGMA table_info(market_catalog)")}
        for name in ("prob_yes", "prob_no", "volume_sort", "liquidity_sort"):
            if name not in columns:
                db.execute(f"ALTER TABLE market_catalog ADD COLUMN {name} REAL")
        if "sort_ready" not in columns:
            db.execute("ALTER TABLE market_catalog ADD COLUMN sort_ready INTEGER NOT NULL DEFAULT 0")
        # Partial indexes cover only populated projection rows.
        for column in ("prob_yes", "prob_no", "volume_sort", "liquidity_sort"):
            db.execute(f"CREATE INDEX IF NOT EXISTS catalog_sort_{column} ON market_catalog(stamp,{column} DESC,id) WHERE sort_ready=1")
        db.execute("CREATE INDEX IF NOT EXISTS catalog_sort_pending ON market_catalog(stamp,id) WHERE sort_ready=0")
        if "research_noise" not in columns:
            db.execute("ALTER TABLE market_catalog ADD COLUMN research_noise INTEGER")
        if "research_focus" not in columns:
            db.execute("ALTER TABLE market_catalog ADD COLUMN research_focus INTEGER")
        db.execute("CREATE INDEX IF NOT EXISTS catalog_focus_rank ON market_catalog(stamp,research_focus,quality DESC,liquidity DESC,id) WHERE research_noise=0")
        db.execute("CREATE INDEX IF NOT EXISTS catalog_classification_pending ON market_catalog(stamp,id) WHERE research_noise IS NULL")
        if version < 20261202:
            db.execute("UPDATE market_catalog SET research_noise=NULL,research_focus=NULL WHERE research_noise=0")
        checkpoint_columns = {row[1] for row in db.execute("PRAGMA table_info(checkpoint)")}
        if checkpoint_columns and "retrieved" not in checkpoint_columns:
            db.execute("ALTER TABLE checkpoint ADD COLUMN retrieved INTEGER NOT NULL DEFAULT 0")
        removed = remove_low_volume_snapshots(db) if version < 20261219 else 0
        if 0 < version < 20261220:
            restart_volume_scan(db)
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.commit()
        if version < 20261219:
            logging.getLogger("uvicorn.error").info("Prediction volume cleanup removed %d snapshots from %s",
                                                   removed, Path(db.execute("PRAGMA database_list").fetchone()[2]).name)
    except Exception:
        db.rollback()
        raise


def backfill_sort_columns(db, stamp, batch_size):
    """Called inside the catalog writer transaction; bounded and restartable."""
    rows = db.execute("""
        SELECT c.id, s.payload FROM market_catalog c
        JOIN snapshots s ON s.stamp=c.stamp AND s.id=c.id
        WHERE c.stamp=? AND c.sort_ready=0 ORDER BY c.id LIMIT ?
    """, (stamp, batch_size)).fetchall()
    import json
    updates = []
    for mid, payload in rows:
        row = json.loads(payload)
        updates.append((*sort_values(row), stamp, mid))
    db.executemany("""
        UPDATE market_catalog SET prob_yes=?,prob_no=?,volume_sort=?,liquidity_sort=?,sort_ready=1
        WHERE stamp=? AND id=?
    """, updates)
    return not rows


def sort_values(row):
    probabilities = row.get("probabilities") or {}
    def probability(label):
        return max((v for k,v in probabilities.items() if k.lower()==label and v is not None), default=None)
    return probability("yes"), probability("no"), row.get("volume24h"), row.get("liquidity")


def backfill_research_classification(db, stamp, classify, batch_size=500):
    """Bounded, resumable update of projection only; snapshots remain immutable."""
    import json
    rows=db.execute("""
        SELECT id,search_text,topics,tickers FROM market_catalog
        WHERE stamp=? AND research_noise IS NULL ORDER BY id LIMIT ?
    """,(stamp,batch_size)).fetchall()
    values=[]
    for mid,title,topics,tickers in rows:
        noise=int(classify(title))
        focus=int(not noise and bool(json.loads(topics) or json.loads(tickers)))
        values.append((noise,focus,stamp,mid))
    db.executemany("UPDATE market_catalog SET research_noise=?,research_focus=? WHERE stamp=? AND id=?",values)
    return len(rows)
