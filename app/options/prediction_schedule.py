"""Persistent read-only market discovery scheduling, separate from trading orders."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Literal
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter()
DEFAULT_VOLUME = 30_000
NO_CACHE = {"Cache-Control":"private, no-store"}

class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    polymarket_enabled: bool = True
    kalshi_enabled: bool = True
    polymarket_hours: int = Field(default=10,ge=1,le=48)
    kalshi_hours: int = Field(default=10,ge=1,le=48)
    research_enabled: bool = True
    research_minutes: int = Field(default=15,ge=15,le=1440)
    minimum_volume: int = Field(default=DEFAULT_VOLUME,ge=1,le=100_000_000)

def connect():
    from app.options.api import watchlist_db_path
    db=sqlite3.connect(watchlist_db_path().with_name("prediction_schedule.sqlite3"),timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY CHECK(id=1),payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS runs(name TEXT PRIMARY KEY,attempted TEXT NOT NULL)")
    return db

def settings(db=None):
    if db is None:
        with closing(connect()) as conn:
            return settings(conn)
    row=db.execute("SELECT payload FROM policy WHERE id=1").fetchone()
    return Schedule.model_validate_json(row[0]) if row else Schedule()

def save(policy):
    with closing(connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO policy VALUES(1,?)",(policy.model_dump_json(),))

def scan_enabled(provider,policy=None):
    policy=policy or settings()
    return getattr(policy,provider+"_enabled")

def interval(provider,policy=None):
    policy=policy or settings()
    return timedelta(hours=getattr(policy,provider+"_hours"))

def last_attempt(name,db=None):
    if db is None:
        with closing(connect()) as conn:
            return last_attempt(name,conn)
    row=db.execute("SELECT attempted FROM runs WHERE name=?",(name,)).fetchone()
    return datetime.fromisoformat(row[0]) if row else None

def claim_research(manual=False, now=None):
    """Persist last attempt across restarts, including no-op/budget-deferred cycles."""
    now=now or datetime.now(timezone.utc)
    with closing(connect()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        p=settings(db)
        last=last_attempt("research",db)
        if not manual and (not p.research_enabled or last and now-last<timedelta(minutes=p.research_minutes)):
            return False
        db.execute("INSERT OR REPLACE INTO runs VALUES('research',?)",(now.isoformat(),))
        return True

def next_time(last,period,enabled,pending=False):
    if not enabled:
        return None
    now=datetime.now(timezone.utc)
    return max(now,last+period if last and not pending else now).isoformat()

def info():
    from app.options import prediction_markets as pm, kalshi_ingestion as ki, prediction_storage as ps
    p=settings()
    providers={}
    for name,module,checkpoint_table in [("polymarket",pm,"scan_checkpoint"),("kalshi",ki,"checkpoint")]:
        with closing(module.connect()) as db:
            row=db.execute("SELECT stamp,count FROM scans ORDER BY stamp DESC LIMIT 1").fetchone()
            cp=db.execute(f"SELECT stamp,pages,retrieved FROM {checkpoint_table} WHERE id=1").fetchone()
            active_floor=ps.recorded_scan_floor(db,row["stamp"]) if row else None
            pending_floor=ps.recorded_scan_floor(db,cp["stamp"]) if cp else None
        last=datetime.fromisoformat(row["stamp"]) if row else None
        running=module.lock.locked() or name in pm.manual_scans
        providers[name]={"last_scan":row["stamp"] if row else None,"count":row["count"] if row else None,
            "checkpoint":dict(cp) if cp else None,
            "last_volume":active_floor,"pending_volume":pending_floor,
            "running":running,"next_due":next_time(last,interval(name,p),scan_enabled(name,p),bool(cp)),
            "status":module.read_status()}
    last=last_attempt("research")
    return {"checked_at":datetime.now(timezone.utc).isoformat(),"policy":p.model_dump(),"providers":providers,"research":{"running":pm.enrichment_lock.locked() or pm.manual_research_running,
        "last_attempt":last.isoformat() if last else None,"next_due":next_time(last,timedelta(minutes=p.research_minutes),p.research_enabled),
        "status":pm.read_research_status(),"usage":pm.daily_usage()}}

@router.get("/prediction-market-scheduler",include_in_schema=False)
def page():
    return FileResponse(Path(__file__).parent/"templates"/"prediction_schedule.html",headers=NO_CACHE)

@router.get("/api/prediction-schedule")
def get_schedule():
    return JSONResponse(info(),headers=NO_CACHE)

@router.put("/api/prediction-schedule")
def update_schedule(policy:Schedule,x_rhtc_action:str=Header("")):
    if x_rhtc_action!="prediction-schedule":
        raise HTTPException(400,"Use the scheduler control interface.")
    save(policy)
    return get_schedule()
