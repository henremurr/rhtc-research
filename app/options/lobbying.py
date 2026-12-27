"""Official federal lobbying filings, bounded and locally classified; no paid AI."""
from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import os
import time
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, Field
from app.application_metrics import workflow

router = APIRouter(prefix="/lobbying", tags=["government intelligence"])
BASE = "https://lda.gov/api/v1/filings/"
DOMAIN = "lda.gov"
PAGE_SIZE = 25
MAX_REQUESTS = 30
LOCK = asyncio.Lock()
TASK = None
log = logging.getLogger(__name__)


class Config(BaseModel):
    enabled: bool = True
    time_pt: str = Field(default="05:30", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    daily_limit: int = Field(default=20, ge=1, le=MAX_REQUESTS)


def now():
    from .news import now_pacific
    return now_pacific()


def db():
    from .news import connect_db
    c = connect_db()
    c.execute("""CREATE TABLE IF NOT EXISTS lobbying_filings(
        url TEXT PRIMARY KEY, digest TEXT NOT NULL, metadata TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS lobbying_runs(
        id TEXT PRIMARY KEY, day TEXT NOT NULL, started TEXT NOT NULL,
        trigger TEXT NOT NULL, finished TEXT, result TEXT NOT NULL DEFAULT '{}')""")
    c.execute("""CREATE TABLE IF NOT EXISTS lobbying_requests(
        day TEXT NOT NULL, run_id TEXT NOT NULL, stamp TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS lobbying_request_day ON lobbying_requests(day)")
    c.commit()
    return c


def config(c):
    row = c.execute("SELECT value FROM news_meta WHERE key='lobbying_config'").fetchone()
    return Config.model_validate_json(row[0]) if row else Config()


def enabled(c):
    return bool(c.execute("SELECT enabled FROM news_source_settings WHERE domain=?", (DOMAIN,)).fetchone()[0])


def used(c, stamp):
    return c.execute("SELECT COUNT(*) FROM lobbying_requests WHERE day=?",
                     (stamp.astimezone(timezone.utc).date().isoformat(),)).fetchone()[0]


def text(value, limit=500):
    from .govinfo import clean
    return clean(value, limit)


def amount(value):
    try:
        d = Decimal(str(value))
        if d.is_finite() and 0 <= d <= Decimal("1000000000000"):
            return f"${d:,.0f}"
    except (InvalidOperation, ValueError):
        pass
    return ""


def normalize(raw, cutoff, stamp):
    """Keep only issue-level evidence and organization names, not donor or lobbyist PII."""
    from .govinfo import subject_peaks
    if not isinstance(raw, dict):
        return None
    try:
        ident = str(UUID(str(raw.get("filing_uuid"))))
        posted = datetime.fromisoformat(str(raw.get("dt_posted")).replace("Z", "+00:00"))
        if posted.tzinfo is None or posted > stamp or posted.date() < cutoff:
            return None
    except (ValueError, TypeError):
        return None
    client = raw.get("client")
    registrant = raw.get("registrant")
    if not isinstance(client, dict) or not isinstance(registrant, dict):
        return None
    name = text(client.get("name"))
    firm = text(registrant.get("name"))
    if not name:
        return None
    activities = raw.get("lobbying_activities")
    if not isinstance(activities, list):
        return None
    relevant = []
    peaks = set()
    for activity in activities[:100]:
        if not isinstance(activity, dict):
            continue
        description = text(activity.get("description"), 3000)
        subjects = subject_peaks(description)
        if subjects:
            relevant.append(description)
            peaks.update(subjects)
    if not relevant:
        return None
    period = text(raw.get("filing_period_display") or raw.get("filing_period"), 100)
    year = str(raw.get("filing_year", ""))[:4]
    if not year.isdigit():
        year = ""
    filing_type = text(raw.get("filing_type_display") or raw.get("filing_type"), 100)
    return {
        "url": f"https://lda.gov/filings/public/filing/{ident}/print",
        "id": ident, "client": name, "registrant": firm, "posted": posted.isoformat(),
        "title": f"Corporate lobbying disclosure: {name} — {filing_type or 'LDA filing'}",
        "period": " ".join(filter(None, [year, period])), "filing_type": filing_type,
        "peak": next(iter(peaks)) if len(peaks) == 1 else "Cross-Peak",
        "issues": " | ".join(dict.fromkeys(relevant))[:2200],
        "expenses": amount(raw.get("expenses")), "income": amount(raw.get("income")),
    }


def evidence(d):
    monetary = []
    if d["expenses"]:
        monetary.append("Registrant-reported expenses: " + d["expenses"])
    if d["income"]:
        monetary.append("Registrant-reported income: " + d["income"])
    return ("Official LDA disclosure submitted by filer; not independently verified. "
            f"Client: {d['client']}; registrant: {d['registrant']}; reporting period: {d['period']}. "
            + (". ".join(monetary) + ". " if monetary else "")
            + "Amounts apply to the filing, not each issue; amendments must not be summed as new spending. "
            + "Lobbying does not prove a policy outcome or government contract. Specific issues: " + d["issues"])[:3000]


def store(c, records, stamp):
    from . import news
    from .govinfo import watchlist_symbols
    matcher = news.news_ticker_matcher(watchlist_symbols(c), [
        dict(r) for r in c.execute("SELECT symbol,company,domain FROM watchlist_newsrooms")])
    added = revised = duplicates = 0
    for d in records:
        url = d["url"]
        if c.execute("SELECT 1 FROM permanently_deleted_news WHERE url=?", (url,)).fetchone():
            continue
        digest = hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()
        old = c.execute("SELECT digest FROM lobbying_filings WHERE url=?", (url,)).fetchone()
        exists = c.execute("SELECT 1 FROM news_items WHERE url=?", (url,)).fetchone()
        if old and exists and old[0] == digest:
            duplicates += 1
            continue
        snippet = evidence(d)
        tickers = matcher({"title":d["client"], "snippet":""}, "")
        score = 4 if tickers else 3
        c.execute("""INSERT INTO news_items(url,title,source,published_at,snippet,peak,
            first_seen_at,last_seen_at,topic,relevance_score)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
            title=excluded.title,published_at=excluded.published_at,snippet=excluded.snippet,
            peak=excluded.peak,last_seen_at=excluded.last_seen_at,
            relevance_score=COALESCE(news_items.relevance_override,excluded.relevance_score),
            topic=CASE WHEN news_items.topic_override<>'' THEN news_items.topic ELSE excluded.topic END""",
            (url,d["title"],DOMAIN,d["posted"],snippet,d["peak"],stamp,stamp,"Corporate Lobbying",score))
        c.execute("""INSERT INTO lobbying_filings VALUES(?,?,?) ON CONFLICT(url) DO UPDATE
            SET digest=excluded.digest,metadata=excluded.metadata""",(url,digest,json.dumps(d)))
        added += int(not exists)
        revised += int(bool(exists))
    return added,revised,duplicates


def claim(trigger):
    stamp = now()
    with closing(db()) as c:
        c.execute("BEGIN IMMEDIATE")
        settings = config(c)
        if not enabled(c) or used(c,stamp) >= settings.daily_limit:
            return None
        if trigger == "scheduled" and (
            not settings.enabled or stamp.strftime("%H:%M") < settings.time_pt
            or c.execute("SELECT 1 FROM lobbying_runs WHERE day=? AND trigger='scheduled'",
                         (stamp.date().isoformat(),)).fetchone()):
            return None
        if c.execute("SELECT 1 FROM lobbying_runs WHERE finished IS NULL AND started>?",
                     ((stamp-timedelta(minutes=30)).isoformat(),)).fetchone():
            return None
        # Do not repeatedly hit a throttled provider on the same UTC day.
        if c.execute("""SELECT 1 FROM lobbying_runs WHERE json_extract(result,'$.status')='rate limited'
            AND julianday(finished)>julianday(?)""",((stamp-timedelta(hours=1)).isoformat(),)).fetchone():
            return None
        run_id = uuid4().hex
        c.execute("UPDATE lobbying_runs SET finished=?,result='{\"status\":\"interrupted\"}' WHERE finished IS NULL",
                  (stamp.isoformat(),))
        c.execute("INSERT INTO lobbying_runs(id,day,started,trigger) VALUES(?,?,?,?)",
                  (run_id,stamp.date().isoformat(),stamp.isoformat(),trigger))
        c.commit()
        return run_id


class Limit(Exception):
    pass


class RateLimit(Exception):
    pass


async def fetch_page(client, run_id, cutoff, page):
    from .news import source_event
    stamp = now()
    with closing(db()) as c:
        c.execute("BEGIN IMMEDIATE")
        if not enabled(c) or used(c,stamp) >= config(c).daily_limit:
            raise Limit()
        c.execute("INSERT INTO lobbying_requests VALUES(?,?,?)",
                  (stamp.astimezone(timezone.utc).date().isoformat(),run_id,stamp.isoformat()))
        c.commit()
    start = time.monotonic()
    ok = False
    try:
        # Never follow provider-supplied next URLs or redirects; key stays on lda.gov.
        r = await client.get(BASE, params={"filing_dt_posted_after":cutoff.isoformat(),
                                          "ordering":"-dt_posted","page_size":PAGE_SIZE,"page":page})
        if r.status_code == 429:
            raise RateLimit()
        r.raise_for_status()
        data = r.json()
        if not isinstance(data,dict) or not isinstance(data.get("results"),list):
            raise ValueError("Unexpected API response")
        ok = True
        return data
    finally:
        with closing(db()) as c:
            source_event(c,DOMAIN,attempts=1,successes=int(ok),failures=int(not ok),
                         elapsed_ms=int((time.monotonic()-start)*1000))
            c.commit()


@workflow("Federal Lobbying Intelligence")
async def run(trigger="manual"):
    from .news import source_event
    from .govinfo import watchlist_symbols
    from . import news
    if LOCK.locked():
        return {"status":"already running"}
    async with LOCK:
        run_id = claim(trigger)
        if not run_id:
            return {"status":"not due, disabled, running, rate limited or daily limit reached"}
        stamp = now()
        # Rolling overlap catches late postings; no claim of exhaustive coverage.
        cutoff = stamp.date()-timedelta(days=2)
        result = dict(status="completed",retrieved=0,matched=0,added=0,revised=0,
                      duplicates=0,pages=0,available=None,api_cost_usd=0,window_start=cutoff.isoformat())
        try:
            key = os.getenv("LDA_API_KEY","").strip()
            headers = {"Authorization":"Token "+key} if key else {}
            async with httpx.AsyncClient(headers=headers,timeout=15,follow_redirects=False,trust_env=False) as client:
                for page in range(1,MAX_REQUESTS+1):
                    data = await fetch_page(client,run_id,cutoff,page)
                    rows = data["results"][:PAGE_SIZE]
                    result["pages"] += 1
                    result["retrieved"] += len(rows)
                    if type(data.get("count")) is int:
                        result["available"] = data["count"]
                    if trigger == "test":
                        break
                    matched = [d for raw in rows if (d:=normalize(raw,cutoff,stamp))]
                    result["matched"] += len(matched)
                    with closing(db()) as c:
                        c.execute("BEGIN IMMEDIATE")
                        matcher = news.news_ticker_matcher(watchlist_symbols(c), [
                            dict(r) for r in c.execute("SELECT symbol,company,domain FROM watchlist_newsrooms")])
                        high = sum(bool(matcher({"title":d["client"],"snippet":""},"")) for d in matched)
                        a,r,dup = store(c,matched,stamp.isoformat())
                        source_event(c,DOMAIN,retrieved=len(rows),high=high,
                                     irrelevant=len(rows)-len(matched),duplicates=dup)
                        c.commit()
                    result["added"]+=a
                    result["revised"]+=r
                    result["duplicates"]+=dup
                    if not data.get("next"):
                        break
                    # Anonymous provider throttling: at most 10 requests/minute.
                    await asyncio.sleep(6 if not key else 1)
                else:
                    result["status"]="bounded; more records may be available"
        except Limit:
            result["status"]="bounded; daily request limit reached or source disabled"
        except RateLimit:
            result["status"]="rate limited"
        except (httpx.HTTPError, ValueError) as exc:
            result["status"]="request failed"
            result["error"]=f"HTTP {exc.response.status_code}" if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__
        except Exception as exc:
            log.error("Lobbying scan failed (%s)", type(exc).__name__)
            result["status"]="failed"
            result["error"]=type(exc).__name__
        finally:
            with closing(db()) as c:
                c.execute("UPDATE lobbying_runs SET finished=?,result=? WHERE id=?",
                          (now().isoformat(),json.dumps(result),run_id))
                c.commit()
        return result


@router.get("/status")
def status():
    stamp=now()
    with closing(db()) as c:
        histories=[{**dict(r),"result":json.loads(r["result"])} for r in c.execute(
            "SELECT * FROM lobbying_runs ORDER BY started DESC LIMIT 10")]
        records=[json.loads(r[0]) for r in c.execute("""SELECT metadata FROM lobbying_filings
            JOIN news_items USING(url) ORDER BY published_at DESC LIMIT 20""")]
        return dict(config=config(c).model_dump(),source_enabled=enabled(c),
                    authenticated=bool(os.getenv("LDA_API_KEY")),used_today_utc=used(c,stamp),
                    running=LOCK.locked() or any(not r["finished"] and
                    r["started"]>(stamp-timedelta(minutes=30)).isoformat() for r in histories)
                    or bool(TASK and not TASK.done()),history=histories,records=records,
                    total=c.execute("SELECT COUNT(*) FROM lobbying_filings JOIN news_items USING(url)").fetchone()[0])


@router.put("/config")
def configure(data: Config):
    with closing(db()) as c:
        c.execute("INSERT OR REPLACE INTO news_meta(key,value) VALUES('lobbying_config',?)",
                  (data.model_dump_json(),))
        c.commit()
    return status()


@router.post("/run")
async def start():
    global TASK
    current=status()
    if current["running"]:
        return {"status":"already running"}
    if not current["source_enabled"] or current["used_today_utc"]>=current["config"]["daily_limit"]:
        return {"status":"disabled or daily limit reached"}
    TASK=asyncio.create_task(run())
    return {"status":"started"}


@router.post("/test")
async def test():
    return await run("test")


async def scheduler():
    while True:
        try:
            await run("scheduled")
        except Exception:
            log.error("Lobbying scheduler error")
        await asyncio.sleep(60)
