"""Prospective, auditable strategic research indicators. No prices, trades or paid APIs."""
from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
import logging

from fastapi import APIRouter, HTTPException, Query

from . import cross_source, govinfo, usaspending

router=APIRouter(prefix="/strategic-signals",tags=["government intelligence"])
VERSION="award-followup-v1"
HORIZON=30
REPORTING_LAG=14
MAX_WAIT=30
SCAN_TIME="06:30"
log=logging.getLogger(__name__)


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS strategic_signal_cohorts(
        day TEXT PRIMARY KEY, captured_at TEXT NOT NULL, version TEXT NOT NULL,
        features TEXT NOT NULL, evaluated_at TEXT, evaluation TEXT)""")
    c.commit()


def fingerprints(c):
    if not cross_source.table(c,"usaspending_aliases"):
        return {}
    exact,_,_=usaspending.recipients(c)
    return usaspending.recipient_fingerprints(exact)


def classify(row):
    f=row["signal_inputs"]
    flags=[]
    hypothesis=bool(f["positive_actions"] and f["policy_30d"])
    if hypothesis:flags.append("Federal award follow-up hypothesis")
    if f["positive_actions"]:flags.append("Positive federal obligation activity")
    if f["negative_actions"]:flags.append("Deobligation review")
    if f["policy_7d"]:flags.append("Recent directly attributed policy / lobbying attention")
    if f["sec_7d"]:flags.append("Recent SEC filing — review contents")
    if row["excluded_awards"]:flags.append("Uncertain award identities excluded")
    return {**row,"flags":flags,"hypothesis":hypothesis,"persistence_baseline":bool(f["positive_actions"])}


def cohorts(c):
    if not cross_source.table(c,"strategic_signal_cohorts"):return []
    result=[]
    for r in c.execute("SELECT day,captured_at,version,features,evaluated_at,evaluation FROM strategic_signal_cohorts ORDER BY day DESC LIMIT 24"):
        features=json.loads(r[3])
        day=date.fromisoformat(r[0])
        result.append(dict(day=r[0],captured_at=r[1],version=r[2],horizon_end=(day+timedelta(days=HORIZON)).isoformat(),
                earliest_evaluation=(day+timedelta(days=HORIZON+REPORTING_LAG)).isoformat(),eligible=len(features["tickers"]),
                flagged=sum(x["flag"] for x in features["tickers"].values()),capture_coverage=features["coverage"],
                evaluated_at=r[4],evaluation=json.loads(r[5]) if r[5] else None))
    return result


def snapshot(c,stamp):
    """Persist contemporaneous flags only; never backfill earlier cohorts."""
    today=stamp.date()
    row=c.execute("SELECT MAX(day) FROM strategic_signal_cohorts").fetchone()
    if row[0] and date.fromisoformat(row[0])+timedelta(days=HORIZON)>today:
        return False
    mapped=fingerprints(c)
    if not mapped:return False
    evidence=cross_source.view(c,today,days=30,signal_inputs=True)
    coverage=evidence["coverage"]
    # An absent or capped feature source is not interpreted as negative evidence.
    if any(not coverage[k]["available"] or coverage[k]["bounded"] or coverage[k]["enabled"] is False
           or not coverage[k]["last_scan"] or not str(coverage[k]["last_scan"].get("status","")).startswith(("completed","partial","bounded"))
           for k in ("awards","govinfo","lobbying")):
        return False
    tickers={}
    for raw in evidence["matrix"]:
        t=raw["ticker"]
        if t not in mapped:continue
        r=classify(raw)
        tickers[t]={"flag":r["hypothesis"],"baseline":r["persistence_baseline"],"mapping":mapped[t]}
    if not tickers:return False
    payload={"tickers":tickers,"coverage":coverage}
    c.execute("INSERT INTO strategic_signal_cohorts(day,captured_at,version,features) VALUES(?,?,?,?)",
              (today.isoformat(),stamp.isoformat(),VERSION,json.dumps(payload,sort_keys=True)))
    return True


def full_scan(c,day,due,today):
    if not cross_source.table(c,"usaspending_runs"):return None
    # Require a documented completed, unbounded scan started after the reporting lag,
    # with a lookback covering the entire outcome window and recorded mappings.
    first=(day+timedelta(days=1)).isoformat()
    for r in c.execute("""SELECT started,finished,result FROM usaspending_runs WHERE trigger!='test'
            AND finished IS NOT NULL AND substr(started,1,10) BETWEEN ? AND ? AND substr(finished,1,10)<=?
            ORDER BY started DESC LIMIT 100""",(due.isoformat(),min(today,due+timedelta(days=MAX_WAIT)).isoformat(),today.isoformat())):
        d=cross_source.metadata(r[2])
        if (d.get("status")=="completed" and isinstance(d.get("batches_total"),int) and d["batches_total"]>0
            and d.get("batches")==d["batches_total"] and d.get("bounded_batches")==0 and not d.get("errors")
            and d.get("window_start","9999")<=first and d.get("recipient_fingerprints")):
            return d
    return None


def metrics(rows,key):
    tp=fp=tn=fn=0
    for r in rows:
        if r[key] and r["outcome"]:tp+=1
        elif r[key]:fp+=1
        elif r["outcome"]:fn+=1
        else:tn+=1
    return dict(tp=tp,fp=fp,tn=tn,fn=fn,
        precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None)


def evaluate(c,stamp):
    today=stamp.date()
    pending=c.execute("SELECT day,version,features FROM strategic_signal_cohorts WHERE evaluated_at IS NULL ORDER BY day").fetchall()
    changed=0
    for row in pending:
        day=date.fromisoformat(row[0]);end=day+timedelta(days=HORIZON);due=end+timedelta(days=REPORTING_LAG)
        if today<due:continue
        payload=json.loads(row[2]);captured=payload["tickers"]
        scan=full_scan(c,day,due,today) if row[1]==VERSION else None
        if not scan and today<due+timedelta(days=MAX_WAIT):continue
        current=fingerprints(c)
        exact=usaspending.recipients(c)[0] if current else {}
        eligible={t:x for t,x in captured.items() if scan and current.get(t)==x["mapping"]==scan["recipient_fingerprints"].get(t)}
        outcomes=set();ambiguous=set()
        if eligible and cross_source.table(c,"usaspending_actions"):
            # Only observed post-capture dated actions; deleted, conflicted and uncertain actions
            # cannot establish a negative outcome. Censor affected tickers instead.
            for raw,conflict,deleted in c.execute("""SELECT a.metadata,a.conflicted,
                    EXISTS(SELECT 1 FROM permanently_deleted_news p WHERE p.url=a.url) OR NOT EXISTS(SELECT 1 FROM news_items n WHERE n.url=a.url)
                    FROM usaspending_actions a WHERE a.action_date>? AND a.action_date<=?""",(day.isoformat(),end.isoformat())):
                d=cross_source.metadata(raw);t=d.get("ticker")
                if t not in eligible or d.get("category") not in {"contracts","grants"}:continue
                if exact.get(usaspending.name_key(d.get("recipient","")))!=t:
                    ambiguous.add(t);continue
                if conflict or deleted or d.get("identity_uncertain"):
                    ambiguous.add(t);continue
                try:
                    value=Decimal(d["transaction_amount"])
                    if not value.is_finite():ambiguous.add(t)
                    elif value>0:outcomes.add(t)
                except (InvalidOperation,ValueError,TypeError,KeyError):ambiguous.add(t)
        else:
            eligible={}
        rows=[{**x,"outcome":t in outcomes} for t,x in eligible.items() if t not in ambiguous]
        result={"status":"evaluated" if rows else "not evaluable","evaluated":len(rows),"excluded":len(captured)-len(rows),
                "observed_positive":sum(x["outcome"] for x in rows),"hypothesis":metrics(rows,"flag"),
                "persistence":metrics(rows,"baseline"),"base_rate":sum(x["outcome"] for x in rows)/len(rows) if rows else None}
        if not scan:result["reason"]="No documented full unbounded matching scan after reporting lag."
        elif not rows:result["reason"]="No unchanged mappings with unambiguous observed coverage."
        c.execute("UPDATE strategic_signal_cohorts SET evaluated_at=?,evaluation=? WHERE day=?",
                  (stamp.isoformat(),json.dumps(result),row[0]))
        changed+=1
    return changed


def maintain(stamp=None):
    from .news import connect_db
    stamp=stamp or govinfo.now()
    with closing(connect_db()) as c:
        schema(c)
        c.execute("BEGIN IMMEDIATE")
        evaluated=evaluate(c,stamp)
        captured=snapshot(c,stamp)
        c.commit()
        return {"captured":captured,"evaluated":evaluated,"api_cost_usd":0}


@router.get("")
def status(peak:str=Query("",max_length=20),held:bool=False):
    if peak and peak not in cross_source.PEAKS:raise HTTPException(422,"Choose a Three Peaks classification.")
    with govinfo.read_connection() as c:
        c.execute("BEGIN")
        d=cross_source.view(c,govinfo.now().date(),days=30,peak=peak,held=held,signal_inputs=True)
        mapped=fingerprints(c)
        rows=[{**classify(r),"mapped":r["ticker"] in mapped} for r in d["matrix"]]
        rows.sort(key=lambda r:(not r["held"],not bool(r["signal_inputs"]["negative_actions"]),not r["hypothesis"],r["ticker"]))
        history=cohorts(c)
    return {"as_of":d["as_of"],"cutoff":d["cutoff"],"rows":rows,"coverage":d["coverage"],"sources":d["sources"],
            "cohorts":history,"version":VERSION,"horizon":HORIZON,"reporting_lag":REPORTING_LAG,"schedule_pt":SCAN_TIME,
            "api_cost_usd":0}


@router.post("/maintain")
def run_now():
    return maintain()


async def scheduler():
    last=None
    while True:
        try:
            stamp=govinfo.now()
            if stamp.strftime("%H:%M")>=SCAN_TIME and last!=stamp.date():
                await asyncio.to_thread(maintain,stamp)
                last=stamp.date()
        except Exception:
            log.exception("Strategic signal maintenance failed")
        await asyncio.sleep(300)
