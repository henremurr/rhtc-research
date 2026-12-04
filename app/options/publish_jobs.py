"""Durable claim and result storage for external publishing operations."""
import hashlib
import json

from fastapi import HTTPException

from app.options.security_state import security_store


def publish_digest(*fields: str) -> str:
    normalized = [field.replace("\r\n", "\n").replace("\r", "\n") for field in fields]
    content = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


def prepare_jobs(db):
    db.execute("""CREATE TABLE IF NOT EXISTS publish_job (
        digest TEXT PRIMARY KEY, result TEXT
    )""")


def claim_publish_job(digest: str) -> dict | None:
    with security_store() as db:
        prepare_jobs(db)
        if db.execute("INSERT OR IGNORE INTO publish_job VALUES (?, NULL)", (digest,)).rowcount:
            return None
        result = db.execute("SELECT result FROM publish_job WHERE digest=?", (digest,)).fetchone()[0]
        if result is None:
            raise HTTPException(409, "A matching publication is in progress or its result is unknown. Check the provider before retrying.")
        return json.loads(result)


def release_publish_job(digest: str) -> None:
    with security_store() as db:
        db.execute("DELETE FROM publish_job WHERE digest=? AND result IS NULL", (digest,))


def finish_publish_job(digest: str, result: dict) -> None:
    with security_store() as db:
        db.execute("UPDATE publish_job SET result=? WHERE digest=?", (json.dumps(result), digest))
