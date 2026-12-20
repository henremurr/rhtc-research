"""Import OpenAI daily UTC export buckets, independently of the admission ledger.

Only numeric aggregates are stored; never persist provider identifiers or raw files.
"""
import csv
import hashlib
import io
import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from app import costs

ACTIVITY = ("input_tokens", "output_tokens", "input_cached_tokens", "num_model_requests")
BILL = ("amount_value", "amount_currency")
MAX_BYTES = 5_000_000


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS imported_activity(
        day TEXT PRIMARY KEY, inputs INTEGER NOT NULL, outputs INTEGER NOT NULL,
        cached INTEGER NOT NULL, requests INTEGER NOT NULL, imported REAL NOT NULL)""")


def number(value, integer=False):
    try:
        n = Decimal(value or "0")
        if not n.is_finite() or n < 0 or n > 10**15 or (integer and n != n.to_integral_value()):
            raise ValueError()
        return int(n) if integer else n
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError("Invalid numeric quantity in export.") from None


def bucket(row):
    try:
        start, end = int(row["start_time"]), int(row["end_time"])
        d = datetime.fromtimestamp(start, timezone.utc)
        if start % 86400 or end-start != 86400:
            raise ValueError()
        return d.date()
    except (ValueError, OverflowError, OSError, KeyError):
        raise ValueError("Expected daily UTC export buckets (not hourly or monthly).") from None


def parse(files, today=None):
    today = today or datetime.now(timezone.utc).date()
    if not files or len(files)>16 or sum(len(f.encode("utf-8")) for f in files)>MAX_BYTES:
        raise ValueError("Choose up to 16 CSV files totaling no more than 5 MB.")
    merged = {"activity": {}, "cost": {}}
    seen = set()
    duplicates = skipped = 0
    details = []
    for raw in files:
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if digest in seen:
            duplicates += 1
            continue
        seen.add(digest)
        local = {}
        r = csv.DictReader(io.StringIO(raw.lstrip("\ufeff"), newline=""), strict=True)
        try:
            fields = r.fieldnames or []
        except csv.Error:
            raise ValueError("Malformed CSV header.") from None
        if len(set(fields)) != len(fields) or not {"start_time","end_time"} <= set(fields):
            raise ValueError("Unrecognized OpenAI CSV headers.")
        if set(ACTIVITY) <= set(fields):
            kind = "activity"
        elif set(BILL) <= set(fields):
            kind = "cost"
        else:
            raise ValueError("Expected OpenAI completions Activity or Cost CSV.")
        projects = set()
        seen_rows = set()
        try:
            for i,row in enumerate(r):
                if i >= 100000 or None in row or any(v is None for v in row.values()):
                    raise ValueError("Invalid CSV row or too many rows.")
                row_key=tuple(row.values())
                if row_key in seen_rows:
                    raise ValueError("Duplicate row within a CSV. Re-export the original file.")
                seen_rows.add(row_key)
                day = bucket(row)
                if day > today:
                    raise ValueError("Export contains a future UTC day.")
                if row.get("project_id"):
                    projects.add(row["project_id"])
                if day == today:
                    skipped += 1
                    continue
                key=day.isoformat()
                if kind=="activity":
                    vals=tuple(number(row[k],True) for k in ACTIVITY)
                    if vals[2]>vals[0]:
                        raise ValueError("Cached input exceeds total input.")
                    prev=local.get(key,(0,0,0,0))
                    local[key]=tuple(a+b for a,b in zip(prev,vals))
                    if any(x>10**15 for x in local[key]):
                        raise ValueError("Daily tokens or requests out of range.")
                else:
                    amount=number(row["amount_value"])
                    currency=row["amount_currency"].lower().strip()
                    if currency!="usd" and (currency or amount):
                        raise ValueError("Only USD cost exports are supported.")
                    local[key]=local.get(key,Decimal(0))+amount
                    if local[key]>10**12:
                        raise ValueError("Daily cost out of range.")
        except csv.Error:
            raise ValueError("Malformed CSV file.") from None
        for key,value in local.items():
            if key in merged[kind] and merged[kind][key]!=value:
                raise ValueError("Overlapping exports disagree on "+key+". Import the desired complete export separately.")
            merged[kind][key]=value
        details.append({"kind":kind,"days":len(local),"start":min(local,default=None),"end":max(local,default=None),"projects":len(projects)})
    if not any(merged.values()):
        raise ValueError("No completed UTC days found.")
    return merged, {"files":details,"duplicate_files":duplicates,"skipped_open_rows":skipped}


def latest_bill(db, day):
    row=db.execute("SELECT usd FROM billing WHERE day=? AND provider='OpenAI' ORDER BY rowid DESC LIMIT 1",(day,)).fetchone()
    return float(row[0]) if row else None


def preview_or_save(files, confirmed=False, token=None, today=None):
    data, meta=parse(files,today)
    with costs.ledger(confirmed) as db:
        init(db)
        changes=[]
        existing=[]
        for kind,days in data.items():
            for day,val in sorted(days.items()):
                if kind=="cost":
                    val=float(val)
                    prior=latest_bill(db,day)
                else:
                    row=db.execute("SELECT inputs,outputs,cached,requests FROM imported_activity WHERE day=?",(day,)).fetchone()
                    prior=tuple(row) if row else None
                state="unchanged" if prior==val else "new" if prior is None else "replace"
                changes.append((kind,day,val,state))
                existing.append((kind,day,prior))
        version=hashlib.sha256(json.dumps([changes,existing],sort_keys=True).encode()).hexdigest()
        counts={key:sum(c[3]==key for c in changes) for key in ("new","replace","unchanged")}
        if confirmed:
            if token!=version:
                raise ValueError("Preview is stale. Preview the files again before importing.")
            for kind,day,value,state in changes:
                if state=="unchanged":continue
                if kind=="cost":
                    db.execute("INSERT INTO billing VALUES (?,?,?,?)",(time.time(),day,"OpenAI",value))
                else:
                    db.execute("INSERT OR REPLACE INTO imported_activity VALUES(?,?,?,?,?,?)",(day,*value,time.time()))
        return {**meta,**counts,"token":version,"activity_days":len(data["activity"]),"cost_days":len(data["cost"]),
            "tokens":sum(v[0]+v[1] for v in data["activity"].values()),
            "billed_usd":float(sum(data["cost"].values(),Decimal(0))),"saved":confirmed}


def summary(end=None):
    today=datetime.now(timezone.utc).date()
    end=end or today-timedelta(days=1)
    if end>=today:
        raise ValueError("Select a completed UTC day.")
    with costs.ledger() as db:
        init(db)
        ranges=[]
        for days in (1,7,14,30):
            start=end-timedelta(days=days-1)
            a,b=start.isoformat(),end.isoformat()
            activity=db.execute("""SELECT count(*),sum(inputs),sum(outputs),sum(cached),sum(requests)
                FROM imported_activity WHERE day BETWEEN ? AND ?""",(a,b)).fetchone()
            actual={r["provider"]:dict(r) for r in db.execute("""SELECT provider,count(*) days,sum(usd) usd
                FROM billing WHERE day BETWEEN ? AND ? AND rowid IN
                (SELECT max(rowid) FROM billing WHERE day BETWEEN ? AND ? GROUP BY day,provider) GROUP BY provider""",(a,b,a,b))}
            lower=datetime.combine(start,datetime.min.time(),timezone.utc).timestamp()
            upper=lower+days*86400
            local={r["provider"]:dict(r) for r in db.execute("""SELECT provider,count(*) records,
                count(input) token_records,sum(input) inputs,sum(output) outputs,sum(cached) cached,
                sum(state IN ('pending','ok','failed','uncertain')) requests,sum(searches) searches,sum(usd) estimated
                FROM calls WHERE stamp>=? AND stamp<? AND provider IN ('OpenAI','Perplexity') GROUP BY provider""",(lower,upper))}
            ranges.append({"days":days,"start":a,"end":b,"activity":{"days":activity[0],"inputs":activity[1],
                "outputs":activity[2],"cached":activity[3],"requests":activity[4]},"actual":actual,"local":local})
        activity_coverage=dict(db.execute("SELECT min(day) start,max(day) end,count(*) days,max(imported) updated FROM imported_activity").fetchone())
        cost_coverage=dict(db.execute("""SELECT min(day) start,max(day) end,count(DISTINCT day) days,max(stamp) updated
            FROM billing WHERE provider='OpenAI'""").fetchone())
    return {"end":end.isoformat(),"ranges":ranges,"activity_coverage":activity_coverage,"cost_coverage":cost_coverage}
