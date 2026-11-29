"""Persistent user-defined prediction exclusions and resumable, scoped purge."""
import json
import re
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing
from functools import lru_cache

# Coordinates ingestion and exclusion publication within the single production replica.
write_gate=threading.RLock()
STOP=frozenset("a an the will would could should is are was were be been being of to in on at by for and or with from as this that it".split())

@lru_cache(maxsize=8192)
def words(title):
    tokens=re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",title or "").casefold(),re.UNICODE)
    return frozenset(t for t in tokens if t not in STOP)

def matches(seed,title):
    # Directional overlap: at least 80% of the selected title's distinct
    # meaningful words. Preserve dates, names and numeric terms.
    return bool(seed) and 5*len(seed & words(title))>=4*len(seed)

def connect():
    from app.options.api import watchlist_db_path
    db=sqlite3.connect(watchlist_db_path().with_name("prediction_exclusions.sqlite3"),timeout=3)
    db.execute("CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY,title TEXT NOT NULL,tokens TEXT NOT NULL UNIQUE,created REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS purge(rule_id INTEGER NOT NULL,provider TEXT NOT NULL,last_rowid INTEGER NOT NULL DEFAULT 0,removed INTEGER NOT NULL DEFAULT 0,complete INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(rule_id,provider))")
    return db

def rules():
    with closing(connect()) as db:
        return [(rid,frozenset(json.loads(tokens))) for rid,tokens in db.execute("SELECT id,tokens FROM rules ORDER BY id")]

def predicate(active=None):
    seeds=[seed for _,seed in (rules() if active is None else active)]
    return lambda title:any(matches(seed,title) for seed in seeds)

def add_rule(title):
    seed=words(title)
    if not seed or len(title)>4000:
        raise ValueError("Title must contain meaningful words and be at most 4000 characters")
    tokens=json.dumps(sorted(seed),ensure_ascii=False)
    with write_gate, closing(connect()) as db,db:
        db.execute("INSERT OR IGNORE INTO rules(title,tokens,created) VALUES (?,?,?)",(title,tokens,time.time()))
        rid=db.execute("SELECT id FROM rules WHERE tokens=?",(tokens,)).fetchone()[0]
        db.executemany("INSERT OR IGNORE INTO purge(rule_id,provider) VALUES (?,?)",[(rid,p) for p in ("polymarket","kalshi")])
    return rid

def state(rule_id):
    with closing(connect()) as db:
        jobs=[dict(zip(("provider","removed","complete"),row)) for row in db.execute("SELECT provider,removed,complete FROM purge WHERE rule_id=? ORDER BY provider",(rule_id,))]
    return {"rule_id":rule_id,"jobs":jobs,"complete":bool(jobs) and all(x["complete"] for x in jobs)}

def purge_tick(batch_size=1000):
    """Process all pending rules for one provider in a shared bounded pass."""
    from app.options import prediction_markets as pm,kalshi_ingestion as ki
    with closing(connect()) as ledger:
        provider_row=ledger.execute("SELECT provider FROM purge WHERE complete=0 ORDER BY last_rowid,provider LIMIT 1").fetchone()
        if not provider_row:
            return False
        provider=provider_row[0]
        jobs=ledger.execute("""SELECT p.rule_id,p.last_rowid,r.tokens FROM purge p
            JOIN rules r ON r.id=p.rule_id WHERE p.complete=0 AND p.provider=? ORDER BY p.rule_id""",(provider,)).fetchall()
    last=min(j[1] for j in jobs)
    seeds=[(rid,cursor,frozenset(json.loads(tokens))) for rid,cursor,tokens in jobs]
    opener,hydrate=(pm.connect,pm.hydrate_many) if provider=="polymarket" else (ki.connect,ki.hydrate_many)
    credited={rid:0 for rid,_,_ in seeds}
    with write_gate,closing(opener()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        records=db.execute("SELECT rowid AS rid,stamp,id,payload FROM snapshots WHERE rowid>? ORDER BY rowid LIMIT ?",(last,batch_size)).fetchall()
        hydrated=hydrate(db,[r["payload"] for r in records])
        doomed=[]
        for r,m in zip(records,hydrated):
            matching=[rid for rid,cursor,seed in seeds if r["rid"]>cursor and matches(seed,m.get("title",""))]
            if matching:
                doomed.append((r["stamp"],r["id"],pm.fingerprint(m)))
                credited[matching[0]]+=1
        if doomed:
            if provider=="polymarket":
                db.executemany("DELETE FROM market_research WHERE id=? AND fingerprint=?",[(mid,fp) for _,mid,fp in doomed])
            else:
                with closing(pm.connect()) as research,research:
                    research.executemany("DELETE FROM market_research WHERE id=? AND fingerprint=?",[(mid,fp) for _,mid,fp in doomed])
            counts={}
            for stamp,mid,_ in doomed:
                db.execute("DELETE FROM market_catalog WHERE stamp=? AND id=?",(stamp,mid))
                deleted=db.execute("DELETE FROM snapshots WHERE stamp=? AND id=?",(stamp,mid)).rowcount
                counts[stamp]=counts.get(stamp,0)+deleted
            for stamp,count in counts.items():
                db.execute("UPDATE scans SET count=MAX(0,count-?) WHERE stamp=?",(count,stamp))
    end=records[-1]["rid"] if records else last
    with closing(connect()) as ledger,ledger:
        ledger.executemany("UPDATE purge SET last_rowid=MAX(last_rowid,?),removed=removed+?,complete=? WHERE rule_id=? AND provider=?",
            [(end,credited[rid],int(not records),rid,provider) for rid,_,_ in seeds])
    return True
