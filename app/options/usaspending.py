"""Bounded official prime-award intelligence, with recipient-attributed action evidence."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import re
import time
import unicodedata
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.application_metrics import workflow

router=APIRouter(prefix="/usaspending",tags=["government intelligence"])
DOMAIN="usaspending.gov"
BASE="https://api.usaspending.gov/api/v2/search/spending_by_transaction/"
CODES={"contracts":["A","B","C","D"],"grants":["02","03","04","05"],"loans":["07","08"]}
FIELDS=["generated_internal_id","Award ID","Mod","Recipient Name","Action Date","Transaction Amount","Awarding Agency",
        "Awarding Sub Agency","Award Type","Action Type","Transaction Description"]
PAGE_SIZE=100
BATCH_SIZE=8
MAX_PAGES=2
MAX_REQUESTS=90
LOCK=asyncio.Lock()
TASK=None
log=logging.getLogger(__name__)
PEAKS={"AI/I","EFM/I","DS/I"}
ID=re.compile(r"^[A-Za-z0-9_-]{1,350}$")
SYMBOL=re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")
SUFFIX={"INC","INCORPORATED","CORP","CORPORATION","CO","COMPANY","LLC","LTD","LIMITED","PLC","LP","LLP"}
COMMON={"AI","ARM","ALL","CASH","NET","ON","NOW","OPEN","PATH","PL","USA","AMERICA","UNITED","GLOBAL","ENERGY","POWER","INC","CORP"}


class Config(BaseModel):
    enabled:bool=True
    time_pt:str=Field(default="05:45",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    daily_limit:int=Field(default=60,ge=1,le=MAX_REQUESTS)
    lookback_days:int=Field(default=120,ge=7,le=120)


class Alias(BaseModel):
    ticker:str=Field(min_length=1,max_length=10)
    recipient:str=Field(min_length=3,max_length=200)


def now():
    from .news import now_pacific
    return now_pacific()


def db():
    from .news import connect_db
    c=connect_db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS usaspending_actions(
      url TEXT PRIMARY KEY, award_key TEXT NOT NULL, ticker TEXT NOT NULL,
      category TEXT NOT NULL, action_date TEXT NOT NULL, digest TEXT NOT NULL,
      metadata TEXT NOT NULL, conflicted INTEGER NOT NULL DEFAULT 0, checked_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS usaspending_action_date ON usaspending_actions(action_date,ticker);
    CREATE TABLE IF NOT EXISTS usaspending_aliases(
      ticker TEXT NOT NULL, recipient TEXT NOT NULL, normalized TEXT NOT NULL,
      PRIMARY KEY(ticker,normalized));
    CREATE TABLE IF NOT EXISTS usaspending_runs(
      id TEXT PRIMARY KEY, day TEXT NOT NULL, started TEXT NOT NULL, trigger TEXT NOT NULL,
      finished TEXT, result TEXT NOT NULL DEFAULT '{}');
    CREATE TABLE IF NOT EXISTS usaspending_requests(day TEXT NOT NULL,run_id TEXT NOT NULL,stamp TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS usaspending_request_day ON usaspending_requests(day);
    """)
    return c


def config(c):
    row=c.execute("SELECT value FROM news_meta WHERE key='usaspending_config'").fetchone()
    return Config.model_validate_json(row[0]) if row else Config()


def enabled(c):
    return bool(c.execute("SELECT enabled FROM news_source_settings WHERE domain=?",(DOMAIN,)).fetchone()[0])


def used(c,stamp):
    return c.execute("SELECT COUNT(*) FROM usaspending_requests WHERE day=?",
                     (stamp.astimezone(timezone.utc).date().isoformat(),)).fetchone()[0]


def clean(value,limit=400):
    from .govinfo import clean as sanitize
    return sanitize(value,limit)


def name_key(value):
    # Exact legal-name comparison after punctuation and legal suffix normalization.
    folded=unicodedata.normalize("NFKD",str(value)).upper()
    folded=re.sub(r"\bL\.L\.C\.?\b","LLC",folded)
    words=re.findall(r"[A-Z0-9]+",folded)
    # Treat common dotted legal suffixes and ampersands consistently.
    while words and words[-1] in SUFFIX:
        words.pop()
    return " ".join(words)


def usable_name(name,ticker):
    key=name_key(name)
    return bool(len(key)>=3 and key not in COMMON and key!=ticker and not key.isdigit())


def table_exists(c,name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def recipients(c):
    """Use local universe, newsroom and cached SEC issuer names; explicit manual aliases."""
    if not table_exists(c,"symbols"):
        return {},{},[]
    peaks=defaultdict(set)
    for row in c.execute("SELECT symbol,peak FROM symbols"):
        ticker=str(row[0]).upper()
        if SYMBOL.fullmatch(ticker) and row[1] in PEAKS:
            peaks[ticker].add(row[1])
    names=defaultdict(set)
    def add(ticker,recipient,manual=False):
        value=clean(recipient,200)
        if ticker in peaks and (usable_name(value,ticker) or
            (manual and len(name_key(value))>=3 and name_key(value) not in COMMON)):
            names[name_key(value)].add(ticker)
    for row in c.execute("SELECT symbol,company FROM watchlist_newsrooms"):
        add(str(row[0]).upper(),row[1])
    if table_exists(c,"edgar_filings"):
        for row in c.execute("""SELECT ticker,json_extract(metadata,'$.company') FROM (SELECT ticker,metadata,
                            ROW_NUMBER() OVER(PARTITION BY ticker ORDER BY filed DESC,rowid DESC) AS rn
                            FROM edgar_filings WHERE json_valid(metadata)) WHERE rn=1"""):
            add(str(row[0]).upper(),row[1])
    for row in c.execute("SELECT ticker,recipient FROM usaspending_aliases"):
        add(row[0],row[1],True)
    exact={key:next(iter(tickers)) for key,tickers in names.items() if len(tickers)==1}
    mapped=set(exact.values())
    return exact,{t:next(iter(p)) if len(p)==1 else "Cross-Peak" for t,p in peaks.items()},sorted(set(peaks)-mapped)


def recipient_fingerprints(exact):
    """Fingerprint per-ticker mappings for prospective local outcome validation."""
    names=defaultdict(list)
    for name,ticker in exact.items():
        names[ticker].append(name)
    return {ticker:hashlib.sha256(json.dumps(sorted(values),separators=(",",":")).encode()).hexdigest()
            for ticker,values in names.items()}


def plan(exact):
    # Interleave award families per recipient batch; rotate cursor when budget is exhausted.
    names=sorted(exact)
    return [(family,names[i:i+BATCH_SIZE]) for i in range(0,len(names),BATCH_SIZE) for family in CODES]


def payload(family,names,cutoff,today,page):
    fields=FIELDS+(["Loan Value","Subsidy Cost"] if family=="loans" else [])
    return {"filters":{"award_type_codes":CODES[family],"recipient_search_text":names,
                       "time_period":[{"start_date":cutoff.isoformat(),"end_date":today.isoformat()}]},
            "fields":fields,"limit":PAGE_SIZE,"page":page,"sort":"Action Date","order":"desc"}


def money(value):
    if value is None or value=="":
        return None
    try:
        d=Decimal(str(value))
        if d.is_finite() and abs(d)<=Decimal("1000000000000"):
            return format(d.quantize(Decimal(".01")),"f")
    except (InvalidOperation,ValueError):
        pass
    return None


def formatted(value):
    return "not reported" if value is None else f"${Decimal(value):,.2f}"


def normalize(raw,family,exact,peaks,cutoff,today):
    if not isinstance(raw,dict):
        return None
    recipient=clean(raw.get("Recipient Name"),200)
    ticker=exact.get(name_key(recipient))
    if not ticker:
        return None
    award=raw.get("generated_internal_id")
    if not isinstance(award,str) or not ID.fullmatch(award):
        return None
    # Reject mismatched families and indefinite-delivery vehicle ceiling records.
    if not award.startswith("CONT_AWD_" if family=="contracts" else "ASST_NON_"):
        return None
    try:
        action=date.fromisoformat(str(raw.get("Action Date")))
    except (ValueError,TypeError):
        return None
    if not cutoff<=action<=today:
        return None
    mod=clean(str(raw["Mod"]),100) if raw.get("Mod") is not None else ""
    action_type=clean(raw.get("Action Type"),100)
    # Search endpoint exposes award ID + modification + action date, not transaction ID.
    # Multiple different actions sharing this key are treated as ambiguous, not added.
    key=hashlib.sha256(json.dumps([family,award,mod,action.isoformat()]).encode()).hexdigest()[:32]
    official=f"https://www.usaspending.gov/award/{award}"
    # Retain unique per-action news identity while pointing to the official award.
    url=f"https://usaspending.gov/award/{award}?rhtc_action={key}"
    amount=money(raw.get("Transaction Amount"))
    loan=money(raw.get("Loan Value")) if family=="loans" else None
    subsidy=money(raw.get("Subsidy Cost")) if family=="loans" else None
    if amount is None and loan is None and subsidy is None:
        return None
    return dict(url=url,official_url=official,award_key=award,ticker=ticker,recipient=recipient,
                category=family,peak=peaks[ticker],action_date=action.isoformat(),mod=mod,
                action_type=action_type,award_id=clean(raw.get("Award ID"),150),
                award_type=clean(raw.get("Award Type"),100),agency=clean(raw.get("Awarding Agency"),200),
                subagency=clean(raw.get("Awarding Sub Agency"),200),description=clean(raw.get("Transaction Description"),1500),
                transaction_amount=amount,loan_value=loan,subsidy_cost=subsidy,
                # Lack of a modification identifier means totals cannot be confidently deduplicated.
                identity_uncertain=not bool(mod))


def topic(d):
    return {"contracts":"Government Contracts","grants":"Government Grants","loans":"Government Loans"}[d["category"]]


def headline(d):
    return f"Federal {d['category'].removesuffix('s')} action — ${d['ticker']} · {d['recipient']}"


def evidence(d,conflict=False):
    if d["category"]=="loans":
        amount=f"Reported loan value: {formatted(d['loan_value'])}; subsidy cost: {formatted(d['subsidy_cost'])}. Loan amounts are not contract/grant obligations."
    else:
        amount=f"Reported federal action obligation: {formatted(d['transaction_amount'])} (signed; negative is a deobligation, not a new award)."
    ambiguity=" Action identity is uncertain or conflicting; excluded from totals." if conflict or d["identity_uncertain"] else ""
    return (f"USAspending prime award action; action date {d['action_date']}, not publication date. "
            f"Recipient: {d['recipient']} (${d['ticker']}, local exact name match). Award ID: {d['award_id']}; "
            f"modification: {d['mod'] or 'not reported'}; action type: {d['action_type'] or 'not reported'}. "
            f"Award type: {d['award_type']}; agency: {d['agency']} / {d['subagency']}. {amount} "
            "Not an award ceiling, cash received, company revenue, or evidence of future obligations."
            +ambiguity+" Description: "+d["description"])[:3000]


def fingerprint(d):
    return hashlib.sha256(json.dumps(d,sort_keys=True).encode()).hexdigest()


def store(c,records,stamp,seen):
    added=revised=dups=conflicts=0
    for d in records:
        url=d["url"]
        if c.execute("SELECT 1 FROM permanently_deleted_news WHERE url=?",(url,)).fetchone():
            continue
        digest=fingerprint(d)
        old=c.execute("SELECT digest,conflicted,ticker FROM usaspending_actions WHERE url=?",(url,)).fetchone()
        exists=c.execute("SELECT 1 FROM news_items WHERE url=?",(url,)).fetchone()
        collision=(url in seen and seen[url]!=digest) or bool(old and old["ticker"]!=d["ticker"])
        seen[url]=digest
        conflict=bool(collision or (old and old["conflicted"]))
        if collision:
            conflicts+=1
        if old and exists and old["digest"]==digest and bool(old["conflicted"])==conflict:
            dups+=1
            continue
        c.execute("""INSERT INTO usaspending_actions VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(url) DO UPDATE SET ticker=excluded.ticker,category=excluded.category,
            action_date=excluded.action_date,digest=excluded.digest,metadata=excluded.metadata,
            conflicted=excluded.conflicted,checked_at=excluded.checked_at""",
            (url,d["award_key"],d["ticker"],d["category"],d["action_date"],digest,json.dumps(d),int(conflict),stamp))
        # No known publication timestamp: use first_seen fallback in News Feed, never invent one.
        c.execute("""INSERT INTO news_items(url,title,source,published_at,snippet,peak,first_seen_at,last_seen_at,topic,relevance_score)
            VALUES(?,?,?,'',?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
            title=excluded.title,snippet=excluded.snippet,peak=excluded.peak,last_seen_at=excluded.last_seen_at,
            topic=CASE WHEN news_items.topic_override<>'' THEN news_items.topic ELSE excluded.topic END,
            relevance_score=COALESCE(news_items.relevance_override,excluded.relevance_score)""",
            (url,headline(d),DOMAIN,evidence(d,conflict),d["peak"],stamp,stamp,topic(d),
             3 if conflict or d["identity_uncertain"] else 4))
        added+=int(not exists);revised+=int(bool(exists))
    return added,revised,dups,conflicts


def claim(trigger):
    stamp=now()
    with closing(db()) as c:
        c.execute("BEGIN IMMEDIATE")
        cfg=config(c)
        if not enabled(c) or used(c,stamp)>=cfg.daily_limit:
            return None
        if trigger=="scheduled" and (not cfg.enabled or stamp.strftime("%H:%M")<cfg.time_pt or
            c.execute("SELECT 1 FROM usaspending_runs WHERE day=? AND trigger='scheduled'",(stamp.date().isoformat(),)).fetchone()):
            return None
        if c.execute("SELECT 1 FROM usaspending_runs WHERE finished IS NULL AND julianday(started)>julianday(?)",
                     ((stamp-timedelta(minutes=60)).isoformat(),)).fetchone():
            return None
        if c.execute("""SELECT 1 FROM usaspending_runs WHERE json_extract(result,'$.status')='rate limited'
            AND julianday(finished)>julianday(?)""",((stamp-timedelta(hours=1)).isoformat(),)).fetchone():
            return None
        ident=uuid4().hex
        c.execute("UPDATE usaspending_runs SET finished=?,result=? WHERE finished IS NULL",
                  (stamp.isoformat(),'{"status":"interrupted"}'))
        c.execute("INSERT INTO usaspending_runs(id,day,started,trigger) VALUES(?,?,?,?)",
                  (ident,stamp.date().isoformat(),stamp.isoformat(),trigger))
        c.commit()
        return ident,cfg


class Limit(Exception): pass
class RateLimit(Exception): pass


async def request(client,run_id,body):
    from .news import source_event
    stamp=now()
    with closing(db()) as c:
        c.execute("BEGIN IMMEDIATE")
        if not enabled(c) or used(c,stamp)>=config(c).daily_limit or c.execute(
            "SELECT COUNT(*) FROM usaspending_requests WHERE run_id=?",(run_id,)).fetchone()[0]>=config(c).daily_limit:
            raise Limit()
        c.execute("INSERT INTO usaspending_requests VALUES(?,?,?)",
                  (stamp.astimezone(timezone.utc).date().isoformat(),run_id,stamp.isoformat()))
        c.commit()
    start=time.monotonic();ok=False
    try:
        response=await client.post(BASE,json=body)
        if response.status_code==429:raise RateLimit()
        response.raise_for_status()
        data=response.json()
        if not isinstance(data,dict) or not isinstance(data.get("results"),list) or not isinstance(data.get("page_metadata"),dict):
            raise ValueError("Invalid USAspending response")
        ok=True
        return data
    finally:
        with closing(db()) as c:
            source_event(c,DOMAIN,attempts=1,successes=int(ok),failures=int(not ok),
                         elapsed_ms=int((time.monotonic()-start)*1000))
            c.commit()


@workflow("USAspending Government Award Intelligence")
async def run(trigger="manual"):
    from .news import source_event
    if LOCK.locked():return {"status":"already running"}
    async with LOCK:
        claimed=claim(trigger)
        if not claimed:return {"status":"not due, disabled, running, rate limited or daily limit reached"}
        ident,cfg=claimed
        stamp=now();today=stamp.date();cutoff=today-timedelta(days=cfg.lookback_days-1)
        result=dict(status="completed",retrieved=0,matched=0,added=0,revised=0,duplicates=0,
                    conflicts=0,requests=0,batches=0,batches_total=0,bounded_batches=0,
                    window_start=cutoff.isoformat(),api_cost_usd=0,errors=[])
        seen={}
        try:
            with closing(db()) as c:
                exact,peaks,missing=recipients(c)
                jobs=plan(exact)
                row=c.execute("SELECT value FROM news_meta WHERE key='usaspending_cursor'").fetchone()
                cursor=int(row[0]) if row else 0
            result.update(mapped_tickers=len(set(exact.values())),unmapped_tickers=missing,batches_total=len(jobs),
                          recipient_fingerprints=recipient_fingerprints(exact))
            if not jobs and trigger!="test":
                result["status"]="no eligible recipient names mapped"
                return result
            cursor=cursor%len(jobs) if jobs else 0
            async with httpx.AsyncClient(timeout=20,follow_redirects=False,trust_env=False) as client:
                if trigger=="test":
                    # Test each family independently, without storing records.
                    for family in CODES:
                        data=await request(client,ident,payload(family,jobs[0][1] if jobs else ["LOCKHEED MARTIN"],cutoff,today,1))
                        result["retrieved"]+=len(data["results"])
                        result["batches"]+=1
                        await asyncio.sleep(1)
                else:
                    consecutive_failures=0
                    for step in range(len(jobs)):
                        idx=(cursor+step)%len(jobs)
                        family,names=jobs[idx]
                        has_next=False
                        try:
                            for page in range(1,MAX_PAGES+1):
                                data=await request(client,ident,payload(family,names,cutoff,today,page))
                                rows=data["results"][:PAGE_SIZE]
                                matched=[d for raw in rows if (d:=normalize(raw,family,exact,peaks,cutoff,today))]
                                with closing(db()) as c:
                                    c.execute("BEGIN IMMEDIATE")
                                    a,r,d,k=store(c,matched,stamp.isoformat(),seen)
                                    source_event(c,DOMAIN,retrieved=len(rows),high=sum(not x["identity_uncertain"] for x in matched),
                                                 irrelevant=len(rows)-len(matched),duplicates=d)
                                    c.commit()
                                result["retrieved"]+=len(rows);result["matched"]+=len(matched)
                                result["added"]+=a;result["revised"]+=r;result["duplicates"]+=d;result["conflicts"]+=k
                                has_next=data["page_metadata"].get("hasNext") is True
                                await asyncio.sleep(1)
                                if not has_next:break
                            consecutive_failures=0
                        except (httpx.HTTPError,ValueError) as exc:
                            result["errors"].append(f"{family}: HTTP {exc.response.status_code}" if isinstance(exc,httpx.HTTPStatusError) else f"{family}: {type(exc).__name__}")
                            result["status"]="partial"
                            consecutive_failures+=1
                        if has_next:
                            result["bounded_batches"]+=1
                        result["batches"]+=1
                        # Advance after each attempted batch, so busy companies cannot starve others.
                        with closing(db()) as c:
                            c.execute("INSERT OR REPLACE INTO news_meta(key,value) VALUES('usaspending_cursor',?)",(str((idx+1)%len(jobs)),))
                            c.commit()
                        if consecutive_failures>=3:
                            result["status"]="partial; stopped after three consecutive failed batches"
                            break
                    if result["bounded_batches"] and result["status"]=="completed":
                        result["status"]="bounded; additional pages available"
        except Limit:
            result["status"]="bounded; daily limit reached or source disabled"
        except RateLimit:
            result["status"]="rate limited"
        except (httpx.HTTPError,ValueError) as exc:
            result["status"]="request failed"
            result["errors"].append(f"HTTP {exc.response.status_code}" if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__)
        except Exception as exc:
            log.error("USAspending scan failed (%s)",type(exc).__name__)
            result["status"]="failed";result["errors"].append(type(exc).__name__)
        finally:
            with closing(db()) as c:
                result["requests"]=c.execute("SELECT COUNT(*) FROM usaspending_requests WHERE run_id=?",(ident,)).fetchone()[0]
                c.execute("UPDATE usaspending_runs SET finished=?,result=? WHERE id=?",(now().isoformat(),json.dumps(result),ident))
                c.commit()
        return result


def rollup(c,cutoff,current,exact):
    """Observed, deduplicated and signed amounts, separate by award family; no loan aggregation."""
    summary={}
    for row in c.execute("""SELECT a.metadata,a.conflicted FROM usaspending_actions a JOIN news_items n USING(url)
                           WHERE a.action_date>=? ORDER BY a.action_date DESC""",(cutoff.isoformat(),)):
        d=json.loads(row[0])
        if d["ticker"] not in current or exact.get(name_key(d["recipient"]))!=d["ticker"]:continue
        key=(d["ticker"],d["category"])
        x=summary.setdefault(key,dict(ticker=d["ticker"],category=d["category"],actions=0,excluded=0,net_obligation=Decimal(0),included=0))
        x["actions"]+=1
        if row[1] or d["identity_uncertain"] or d["category"]=="loans" or d["transaction_amount"] is None:
            x["excluded"]+=1;continue
        x["net_obligation"]+=Decimal(d["transaction_amount"]);x["included"]+=1
    return [{**x,"net_obligation":format(x["net_obligation"],"f") if x["included"] else None}
            for _,x in sorted(summary.items())]


@router.get("/status")
def status():
    stamp=now()
    with closing(db()) as c:
        cfg=config(c);exact,peaks,missing=recipients(c)
        histories=[{**dict(r),"result":json.loads(r["result"])} for r in c.execute("SELECT * FROM usaspending_runs ORDER BY started DESC LIMIT 10")]
        records=[{**json.loads(r[0]),"conflicted":bool(r[1])} for r in c.execute("""SELECT a.metadata,a.conflicted FROM usaspending_actions a JOIN news_items n USING(url)
                 ORDER BY a.checked_at DESC,a.action_date DESC LIMIT 30""")]
        return dict(config=cfg.model_dump(),source_enabled=enabled(c),used_today_utc=used(c,stamp),
                    running=LOCK.locked() or bool(TASK and not TASK.done()) or any(not r["finished"] and
                    r["started"]>(stamp-timedelta(minutes=60)).isoformat() for r in histories),
                    history=histories,records=records,totals=rollup(c,stamp.date()-timedelta(days=cfg.lookback_days-1),peaks,exact),
                    totals_30d=rollup(c,stamp.date()-timedelta(days=29),peaks,exact),
                    mapped_tickers=len(set(exact.values())),unmapped_tickers=missing,
                    universe_tickers=sorted(peaks),aliases=[dict(r) for r in c.execute("SELECT ticker,recipient FROM usaspending_aliases ORDER BY ticker,recipient")],
                    total=c.execute("SELECT COUNT(*) FROM usaspending_actions JOIN news_items USING(url)").fetchone()[0])


@router.put("/config")
def configure(data:Config):
    with closing(db()) as c:
        c.execute("INSERT OR REPLACE INTO news_meta(key,value) VALUES('usaspending_config',?)",(data.model_dump_json(),))
        c.commit()
    return status()


@router.post("/aliases")
def add_alias(data:Alias):
    ticker=data.ticker.strip().upper();recipient=clean(data.recipient,200);key=name_key(recipient)
    with closing(db()) as c:
        c.execute("BEGIN IMMEDIATE")
        exact,peaks,_=recipients(c)
        if ticker not in peaks or not usable_name(recipient,ticker) or (key in exact and exact[key]!=ticker):
            raise HTTPException(422,"Choose a current Three Peaks ticker and a distinct, verified legal recipient name.")
        if c.execute("SELECT COUNT(*) FROM usaspending_aliases").fetchone()[0]>=300:
            raise HTTPException(422,"Manual alias limit reached.")
        c.execute("INSERT OR REPLACE INTO usaspending_aliases VALUES(?,?,?)",(ticker,recipient,key))
        c.commit()
    return status()


@router.delete("/aliases")
def delete_alias(data:Alias):
    with closing(db()) as c:
        c.execute("DELETE FROM usaspending_aliases WHERE ticker=? AND normalized=?",
                  (data.ticker.upper(),name_key(data.recipient)))
        c.commit()
    return status()


@router.post("/run")
async def start():
    global TASK
    current=status()
    if current["running"]:return {"status":"already running"}
    if not current["source_enabled"] or current["used_today_utc"]>=current["config"]["daily_limit"]:
        return {"status":"disabled or daily limit reached"}
    TASK=asyncio.create_task(run())
    return {"status":"started"}


@router.post("/test")
async def test():
    return await run("test")


async def scheduler():
    while True:
        try:await run("scheduled")
        except Exception:log.error("USAspending scheduler error")
        await asyncio.sleep(60)
