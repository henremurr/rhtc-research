"""Prediction infrastructure health: no paid inference or writes to research reports."""
import asyncio
import json
import os
import shutil
import sys
import time
import logging
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import httpx
from app.options import prediction_markets as pm
from app.application_metrics import save_prediction_audit, workflow as metric_workflow

log = logging.getLogger(__name__)
refresh_event = asyncio.Event()

def request_refresh():
    refresh_event.set()

def check(name, state, detail):
    return {"name":name,"state":state,"detail":str(detail)}

def age_hours(stamp):
    try:
        return (datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds()/3600
    except (ValueError,TypeError):
        return None

def save(result):
    with closing(pm.connect()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS prediction_health (stamp TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO prediction_health VALUES (?,?)",(result["checked_at"],json.dumps(result)))
        db.execute("DELETE FROM prediction_health WHERE stamp NOT IN (SELECT stamp FROM prediction_health ORDER BY stamp DESC LIMIT 168)")

def live_progress():
    from app.options import kalshi_ingestion as ki
    result={}
    for name, module, table in (("Polymarket",pm,"scan_checkpoint"),("Kalshi",ki,"checkpoint")):
        try:
            with closing(module.connect()) as db:
                cp=db.execute("SELECT stamp,pages FROM "+table+" WHERE id=1").fetchone()
                scan=db.execute("SELECT stamp,count FROM scans ORDER BY stamp DESC LIMIT 1").fetchone()
                status=module.read_status()
                result[name]={"state":status.get("state"),"pages":cp["pages"] if cp else status.get("pages"),
                    "scan_started":cp["stamp"] if cp else None,"last_completed":scan["stamp"] if scan else None,
                    "completed_count":scan["count"] if scan else None,"updated_at":status.get("updated_at"),
                    "error":status.get("error"),"running":module.lock.locked()}
        except Exception:
            result[name]={"state":"unavailable"}
    return result


def storage_metrics():
    from app.options.api import watchlist_db_path
    base=watchlist_db_path().parent
    from app.options import kalshi_ingestion, prediction_storage
    result, cleanup = {}, {}
    for name, file, connect in (
        ("Polymarket", "rhtc_prediction_markets.sqlite3", pm.connect),
        ("Kalshi", "rhtc_kalshi.sqlite3", kalshi_ingestion.connect),
    ):
        path = base / file
        result[name] = sum(p.stat().st_size for p in (path, Path(str(path)+"-wal"), Path(str(path)+"-shm")) if p.exists()) / 1048576
        if path.exists():
            with closing(connect()) as db:
                cleanup[name] = prediction_storage.cleanup_metrics(db)
                if name == "Polymarket":
                    cleanup[name]["low_relevance_reviews"] = db.execute("""
                        SELECT COUNT(*) FROM market_research
                        WHERE json_extract(payload, '$.relevance') = 0
                    """).fetchone()[0]
    disk = shutil.disk_usage(base)
    return {"database_mib": result, "cleanup": cleanup,
            "free_mib": disk.free / 1048576, "used_pct": 100 * (1 - disk.free / disk.total)}


_benchmark = None

def catalog_benchmark():
    # Bounded read-only sample; run at audit cadence, not UI polling cadence.
    from app.options.api import watchlist_db_path
    import sqlite3
    result={}
    for name,file in (("Polymarket","rhtc_prediction_markets.sqlite3"),("Kalshi","rhtc_kalshi.sqlite3")):
        path=watchlist_db_path().with_name(file)
        if not path.exists():
            result[name]={"status":"pending"}
            continue
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            scan=db.execute("SELECT stamp,count FROM scans ORDER BY stamp DESC LIMIT 1").fetchone()
            if not scan:
                result[name]={"status":"pending"}
                continue
            start=time.perf_counter()
            rows=db.execute("SELECT id,payload FROM snapshots WHERE stamp=? ORDER BY id LIMIT 100",(scan[0],)).fetchall()
            elapsed=(time.perf_counter()-start)*1000
            result[name]={"status":"sampled","completed_count":scan[1],"sample_rows":len(rows),
                "page_read_ms":round(elapsed,2),"sample_payload_bytes":sum(len(r[1].encode()) for r in rows)}
    return {"scope":"100-row indexed storage read per provider; excludes full catalog filtering, hydration and HTTP latency",
        "checked_at":datetime.now(timezone.utc).isoformat(),"providers":result}


def latest_health():
    try:
        with closing(pm.connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS prediction_health (stamp TEXT PRIMARY KEY,payload TEXT NOT NULL)")
            row=db.execute("SELECT payload FROM prediction_health ORDER BY stamp DESC LIMIT 1").fetchone()
        result=json.loads(row[0]) if row else {"state":"pending","checks":[]}
        age=age_hours(result.get("checked_at"))
        result["stale"]=age is None or age>2
        result["ingestion"]=live_progress()
        result["storage"]=storage_metrics()
        result["efficiency"]=pm.research_efficiency()
        result["benchmark"]={**(_benchmark or result.get("benchmark") or {}),"interactive_latency":pm.catalog_latency()}
        kalshi=result["ingestion"].get("Kalshi",{})
        completed=kalshi.get("last_completed")
        completed_at=kalshi.get("updated_at") if kalshi.get("state")=="completed" else None
        result["kalshi_audit_after_completion"]=(bool(result.get("checked_at") and completed_at and result["checked_at"]>=completed_at) if completed and completed_at else None)
        return result
    except Exception:
        log.exception("Prediction health read failed")
        return {"state":"unavailable","checks":[]}

def storage_checks():
    from app.options.api import watchlist_db_path
    checks=[]
    path=watchlist_db_path().with_name("rhtc_prediction_markets.sqlite3")
    with closing(pm.connect()) as db:
        scan=db.execute("SELECT stamp,count FROM scans ORDER BY stamp DESC LIMIT 1").fetchone()
        actual=db.execute("SELECT COUNT(*) FROM snapshots WHERE stamp=?",(scan["stamp"],)).fetchone()[0] if scan else 0
        reviewed=db.execute("SELECT COUNT(DISTINCT id) FROM market_research").fetchone()[0]
        checkpoint=db.execute("SELECT * FROM scan_checkpoint WHERE id=1").fetchone()
        # Validate the published snapshot count without scanning the entire database.
        checks.append(check("Completed snapshot integrity","pass" if scan and actual==scan["count"] else "fail" if scan else "pending",f"{actual} persisted markets" if scan else "No completed scan"))
        age=age_hours(scan["stamp"]) if scan else None
        checks.append(check("Completed snapshot freshness","pass" if age is not None and age<=12 else "warn" if scan else "pending",f"{age:.1f} hours since scan start" if age is not None else "Awaiting complete scan"))
        checks.append(check("Checkpoint recovery","pass" if checkpoint else "info",f"Saved cursor after {checkpoint['pages']} pages; recovery not crash-tested" if checkpoint else "No pending checkpoint"))
    status=pm.read_status()
    state=status.get("state")
    checks.append(check("Discovery worker","fail" if state=="failed" else "warn" if state=="interrupted" else "pass" if state=="completed" or state=="running" and pm.lock.locked() else "pending",f"{state}; {status.get('discovered',0)} retrieved; {status.get('error','')}"))
    rs=pm.read_research_status()
    state=rs.get("state")
    latency=pm.catalog_latency()
    checks.append(check("Catalog responsiveness","pending" if not latency["samples"] else "warn" if latency["p95_ms"]>2000 or latency["errors"] else "pass",f"{latency['samples']} requests; p95 {latency['p95_ms']} ms; errors {latency['errors']}"))
    checks.append(check("Semantic worker","fail" if state=="failed" else "warn" if state in ("disabled","paused","budget limited","retrying","cycle completed with retries") else "pass" if reviewed and state in ("running","cycle completed","up to date") else "pending",f"{state}; {reviewed} distinct cached market IDs (all snapshots); {rs.get('reason','')}"))
    usage=pm.daily_usage()
    limits = []
    if usage["requests"] >= usage["request_limit"]:
        limits.append("daily request limit reached")
    if usage["input_tokens"] + usage["output_tokens"] >= usage["token_limit"]:
        limits.append("daily token threshold reached")
    checks.append(check("Semantic research capacity", "warn" if limits else "pass",
        f"{usage['requests']}/{usage['request_limit']} requests; {usage['input_tokens']+usage['output_tokens']}/{usage['token_limit']} recorded tokens; " + ("; ".join(limits) if limits else "budget available") + "; resets midnight UTC"))
    checks.append(check("AI usage accounting","warn" if usage["unresolved_usage"] else "pass",f"{usage['requests']}/{usage['request_limit']} requests; {usage['input_tokens']+usage['output_tokens']}/{usage['token_limit']} recorded tokens; {usage['in_flight']} in progress; {usage['rejected']} rejected; {usage['failed_unknown']} unresolved new requests; {usage['legacy_unknown']} unresolved historical requests"))
    disk=shutil.disk_usage(path.parent)
    db_bytes=sum(p.stat().st_size for p in (path,Path(str(path)+"-wal"),Path(str(path)+"-shm")) if p.exists())
    used=1-disk.free/disk.total
    checks.append(check("Persistent volume headroom","fail" if used>=.85 else "warn" if used>=.70 else "pass",f"Filesystem {used:.1%} used; prediction database and sidecars {db_bytes/1048576:.1f} MiB; filesystem free {disk.free/1048576:.1f} MiB"))
    return checks

def kalshi_storage_checks():
    from app.options import kalshi_ingestion as ki
    with closing(ki.connect()) as db:
        scan=db.execute("SELECT stamp,count FROM scans ORDER BY stamp DESC LIMIT 1").fetchone()
        actual=db.execute("SELECT COUNT(*) FROM snapshots WHERE stamp=?",(scan["stamp"],)).fetchone()[0] if scan else 0
    age=age_hours(scan["stamp"]) if scan else None
    status=ki.read_status()
    state=status.get("state")
    return [
        check("Kalshi completed snapshot integrity","pass" if scan and actual==scan["count"] else "fail" if scan else "pending",f"{actual} persisted markets"),
        check("Kalshi snapshot freshness","pass" if age is not None and 0<=age<=12 else "warn" if scan else "pending",f"{age:.1f} hours since scan start" if age is not None else "Awaiting complete scan"),
        check("Kalshi discovery worker","fail" if state=="failed" else "warn" if state=="interrupted" or state=="running" and not ki.lock.locked() else "pass" if state=="completed" or state=="running" else "pending",f"{state}; {status.get('error','')}"),
    ]

async def kalshi_provider_check():
    from app.options import kalshi_provider as kp
    async with httpx.AsyncClient(timeout=20) as client:
        first,cursor=await kp.fetch_page(client)
        if not first:
            raise ValueError("Kalshi returned no markets")
        row=kp.normalize(first[0])
        if cursor:
            second,_=await kp.fetch_page(client,cursor)
            if not second or not {m["ticker"] for m in first}.isdisjoint({m["ticker"] for m in second}):
                raise ValueError("Kalshi pagination overlaps or empty")
        return check("Kalshi live provider → normalization","pass",f"Normalized {row['id']}; pagination checked when cursor present")

async def provider_check():
    async with httpx.AsyncClient(timeout=20) as client:
        first,cursor=await pm.fetch_page(client,None)
        if not first or not cursor:
            raise ValueError("Provider returned no first page or cursor")
        second,_=await pm.fetch_page(client,cursor)
        if not second or not {str(m["id"]) for m in first}.isdisjoint({str(m["id"]) for m in second}):
            raise ValueError("Second page missing or overlaps first page")
        row=pm.normalize(first[0])
        return check("Live provider → normalization","pass",f"Two distinct pages retrieved; normalized market ID {row['id']}")

def synthetic_check():
    row=pm.normalize({"id":"audit-fixture","question":"Will $TEST expand AI chip supply?","outcomes":["Yes","No"],"outcomePrices":["0.6","0.4"]})
    response=SimpleNamespace(status="completed",output_text=json.dumps({"items":[{"id":"audit-fixture","relevance":8,"topics":["AI/I"],"tickers":["TEST"]}]}))
    records=pm.validated_batch_items(response,[row])
    if len(records)!=1 or "json" not in pm.semantic_input([row]).lower():
        raise ValueError("Semantic contract mismatch")
    row["research"]=json.loads(records[0][2])
    mapped=pm.map_portfolio([row],[{"symbol":"TEST","peak":"AI/I","account":"Synthetic","quantity":100}])[0]
    if mapped["watchlist_matches"]!=["TEST"] or not mapped["holdings"] or mapped["probabilities"].get("Yes")!=.6:
        raise ValueError("Synthetic portfolio mapping mismatch")
    return check("Synthetic pipeline → portfolio mapping","pass","Normalization, JSON request/response contract, explicit portfolio mapping; no live AI request or production report written")

def integration_checks():
    # Inspect actual deployed functions; do not confuse wiring with model execution.
    import inspect
    from app.options import api, news, long_game, forward_intelligence
    checks=[]
    for label,fn,markers in [
        ("News Summary",news._build_news_summary,["research_context","prediction_context"]),
        ("The Long Game",api.generate_long_game_analysis,["research_context","prediction_market_evidence"]),
        ("Stock Analysis",api.analyze_stock,["ticker_context","prediction"]),
        ("Buffett Model",api.buffett_screen,["ticker_context","prediction_market_context"]),
        ("CEO Risk",api.assess_ceo_risk,["ticker_context","prediction_market_context"]),
        ("Covered Call Analysis",api.analyze_call_contract,["ticker_context","expiry"]),
    ]:
        source=inspect.getsource(fn)
        checks.append(check(label+" wiring","pass" if all(m in source for m in markers) else "fail","Deployed source inspected; live model inference not exercised"))
    context=pm.research_context()
    checks.append(check("Completed evidence → report context","pass" if context.get("selected") and not context.get("stale") else "pending",f"{len(context.get('selected',[]))} selected records; {context.get('status','stale' if context.get('stale') else 'available')}"))
    return checks

_execution_cache = None
_execution_checked = 0.0

async def execution_checks():
    """Run isolated fixture workflows at startup and at most hourly thereafter."""
    global _execution_cache, _execution_checked
    if _execution_cache is not None and time.monotonic()-_execution_checked<3600:
        return _execution_cache
    # Only explicitly selected environment values are inherited: no production
    # API keys, database paths or credentials enter the fixture process.
    env={k:os.environ[k] for k in ("PATH","LANG","LC_ALL","PYTHONPATH","SYSTEMROOT") if k in os.environ}
    proc=await asyncio.create_subprocess_exec(sys.executable,"-m","app.options.prediction_execution_audit",
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,env=env)
    try:
        stdout,stderr=await asyncio.wait_for(proc.communicate(),timeout=60)
        rows=json.loads(stdout.decode().strip())
        if not isinstance(rows,list) or len(rows)!=7 or not all(isinstance(x,dict) and x.get("state") in ("pass","fail") and isinstance(x.get("name"),str) and isinstance(x.get("detail"),str) for x in rows):
            raise ValueError("Invalid execution audit response")
        if len({x["name"] for x in rows})!=7 or (proc.returncode==0)!=all(x["state"]=="pass" for x in rows):
            raise ValueError("Execution audit exit code or result mismatch")
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        rows=[check("Analytical execution fixture","fail","Fixture subprocess exceeded 60 seconds")]
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
            await proc.communicate()
        raise
    except Exception as exc:
        rows=[check("Analytical execution fixture","fail",type(exc).__name__)]
        log.warning("Execution fixture failed (%s)",type(exc).__name__)
    _execution_cache=rows
    _execution_checked=time.monotonic()
    return rows

def kalshi_reconciliation_checks():
    from app.options.kalshi_reconciliation import reconcile
    result=reconcile()
    if result["status"]=="waiting for full scan":
        return [check("Kalshi full catalog reconciliation","pending",result["status"])]
    return [check("Kalshi full catalog reconciliation","pass" if result["status"]=="ok" else "fail",json.dumps(result)),
            check("Kalshi shadow synchronization","info" if os.getenv("RHTC_KALSHI_SHADOW_SYNC","0")!="1" else "pass" if result["metadata_watermark"] is not None else "pending",
                  "Shadow feeds enabled; no automatic snapshot replacement" if os.getenv("RHTC_KALSHI_SHADOW_SYNC","0")=="1" else "Disabled pending live compatibility validation")]


@metric_workflow("Infrastructure Audit")
async def run_health():
    global _benchmark
    checks=[]
    try:
        _benchmark=await asyncio.to_thread(catalog_benchmark)
    except Exception as exc:
        _benchmark={"status":"unavailable","reason":type(exc).__name__}
    for name,fn in [("Storage and worker checks",storage_checks),("Kalshi storage and worker checks",kalshi_storage_checks),("Kalshi reconciliation",kalshi_reconciliation_checks),("Synthetic integration",synthetic_check),("Model integrations",integration_checks)]:
        try:
            value=await asyncio.to_thread(fn)
            checks.extend(value if isinstance(value,list) else [value])
        except Exception as exc:
            checks.append(check(name,"fail",type(exc).__name__))
            log.exception("Prediction health check failed: %s",name)
    try:
        checks.extend(await execution_checks())
    except Exception as exc:
        checks.append(check("Analytical execution fixture","fail",type(exc).__name__))
    try:
        checks.append(await provider_check())
    except Exception as exc:
        checks.append(check("Live provider → normalization","fail",type(exc).__name__))
    try:
        checks.append(await kalshi_provider_check())
    except Exception as exc:
        checks.append(check("Kalshi live provider → normalization","fail",type(exc).__name__))
    state="fail" if any(c["state"]=="fail" for c in checks) else "warn" if any(c["state"] in ("warn","pending") for c in checks) else "pass"
    result={"checked_at":datetime.now(timezone.utc).isoformat(),"state":state,"checks":checks,"benchmark":_benchmark,"scope":"Live provider, stored data, deployed wiring and isolated analytical execution fixtures; no paid model inference."}
    await asyncio.to_thread(save,result)
    log.warning("Prediction infrastructure health: %s (%d checks)",state,len(checks))
    log.warning("Prediction catalog sample: %s",json.dumps(_benchmark))
    storage, efficiency, ingestion = await asyncio.to_thread(lambda: (storage_metrics(), pm.research_efficiency(), live_progress()))
    log.warning("Prediction storage metrics: %s",json.dumps(storage))
    log.warning("Prediction research efficiency: %s",json.dumps(efficiency))
    log.warning("Prediction ingestion at audit: %s",json.dumps(ingestion))
    await asyncio.to_thread(save_prediction_audit, result, storage, efficiency, ingestion, pm._usage_limits())
    for c in checks:
        if c["state"] in ("fail","warn","pending"):
            log.warning("Prediction health %s: %s — %s",c["state"],c["name"],c["detail"])
    return result

async def scheduler():
    while True:
        refresh_event.clear()
        try:
            await run_health()
        except Exception:
            log.exception("Prediction infrastructure health cycle failed")
        try:
            await asyncio.wait_for(refresh_event.wait(),timeout=3600)
            await asyncio.sleep(10)  # coalesce recovery notifications
        except asyncio.TimeoutError:
            pass
