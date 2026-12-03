"""Persistent, atomic request limits and dashboard session revocations."""
from contextlib import closing, contextmanager
import hashlib
import os
from pathlib import Path
import sqlite3
import time


@contextmanager
def security_store():
    directory = Path(os.getenv("RHTC_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "dashboard-security.sqlite3", timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS rate_limit (bucket TEXT PRIMARY KEY, count INTEGER, expires INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS revoked_session (digest TEXT PRIMARY KEY, expires INTEGER)")
        yield db


def charge_limit(bucket: str, cost: int, capacity: int, window: int) -> bool:
    if cost > capacity:
        return False
    now = int(time.time())
    with security_store() as db:
        db.execute("DELETE FROM rate_limit WHERE expires <= ?", (now,))
        return db.execute(
            """INSERT INTO rate_limit VALUES (?, ?, ?)
               ON CONFLICT(bucket) DO UPDATE SET count = count + excluded.count
               WHERE count + excluded.count <= ?""",
            (bucket, cost, now + window, capacity),
        ).rowcount == 1


def session_revoked(token: str) -> bool:
    digest = hashlib.sha256(token.encode()).hexdigest()
    with security_store() as db:
        return db.execute(
            "SELECT 1 FROM revoked_session WHERE digest = ? AND expires > ?",
            (digest, int(time.time())),
        ).fetchone() is not None


def revoke_session(token: str, expires: int) -> None:
    digest = hashlib.sha256(token.encode()).hexdigest()
    with security_store() as db:
        db.execute("DELETE FROM revoked_session WHERE expires <= ?", (int(time.time()),))
        db.execute("INSERT OR REPLACE INTO revoked_session VALUES (?, ?)", (digest, expires))
