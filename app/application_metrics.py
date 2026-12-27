"""Bounded, append-only operational telemetry; independent of prediction AI budgets.

Only numeric usage/status and fixed labels are persisted. No prompts, URLs, keys,
account IDs, responses or transaction records are stored.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import json
import logging
import math
import os
import queue
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)
BUCKET = 300
PERIODS = ("current", "24h", "7d", "30d", "monthly", "quarterly", "annual", "all")
PROVIDERS = ("OpenAI", "Perplexity", "Tradier", "Finnhub", "Polymarket", "Kalshi",
             "Google / YouTube", "X", "GovInfo", "SEC EDGAR", "Federal Lobbying", "USAspending", "Other external")
AI = {"OpenAI", "Perplexity"}
_scope = contextvars.ContextVar("rhtc_metrics_workflow", default="Unclassified / background")
_events = queue.Queue(maxsize=20000)
_enabled = False
_installed = False
_dropped = 0
_drop_lock = threading.Lock()
_last_cpu = None
_last_resource = None
MAX_JSON = 4_000_000


def data_dir():
    return Path(os.getenv("RHTC_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data")))


def db_path():
    return data_dir() / "rhtc_application_metrics.sqlite3"


def connect():
    data_dir().mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path(), timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS metric_events (
      bucket INTEGER NOT NULL, provider TEXT NOT NULL, workflow TEXT NOT NULL,
      model TEXT NOT NULL, operation TEXT NOT NULL, requests INTEGER NOT NULL,
      errors INTEGER NOT NULL, rate_limited INTEGER NOT NULL, cancelled INTEGER NOT NULL,
      latency_sum REAL NOT NULL, latency_max REAL NOT NULL,
      input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
      cached_tokens INTEGER NOT NULL, reasoning_tokens INTEGER NOT NULL,
      token_known INTEGER NOT NULL, token_unknown INTEGER NOT NULL,
      reported_usd REAL NOT NULL, estimated_usd REAL NOT NULL,
      reported_count INTEGER NOT NULL, estimated_count INTEGER NOT NULL, cost_unknown INTEGER NOT NULL,
      fast INTEGER NOT NULL, medium INTEGER NOT NULL, slow INTEGER NOT NULL, very_slow INTEGER NOT NULL,
      PRIMARY KEY(bucket,provider,workflow,model,operation)
    );
    CREATE TABLE IF NOT EXISTS metric_resources (
      stamp INTEGER PRIMARY KEY, cpu_cores REAL, cpu_limit REAL, memory_gb REAL,
      memory_limit_gb REAL, disk_used_gb REAL, disk_total_gb REAL,
      disk_free_mib REAL, rx_bytes INTEGER, tx_bytes INTEGER,
      hosting_estimated_usd REAL, database_sizes TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS metric_audits (
      stamp INTEGER PRIMARY KEY, payload TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS metric_collector (
      key TEXT PRIMARY KEY, value INTEGER NOT NULL
    );
    """)
    return db


def workflow(label):
    """Fixed RHTC operation label; preserves FastAPI's inspected signature."""
    def decorate(fn):
        @functools.wraps(fn)
        async def wrapped(*args, **kwargs):
            token = _scope.set(label)
            try:
                return await fn(*args, **kwargs)
            finally:
                _scope.reset(token)
        # Resolve postponed annotations in the original module, not this wrapper.
        wrapped.__signature__ = inspect.signature(fn, eval_str=True)
        return wrapped
    return decorate


def provider_for(host):
    host = (host or "").lower().rstrip(".")
    groups = {
        "OpenAI": ("api.openai.com",),
        "Perplexity": ("api.perplexity.ai",),
        "Tradier": ("tradier.com",),
        "GovInfo": ("api.govinfo.gov",),
        "SEC EDGAR": ("sec.gov",),
        "Federal Lobbying": ("lda.gov",),
        "USAspending": ("api.usaspending.gov",),
        "Finnhub": ("finnhub.io",),
        "Polymarket": ("polymarket.com",),
        "Kalshi": ("kalshi.com", "kalshi.co"),
        "Google / YouTube": ("googleapis.com", "accounts.google.com", "youtube.com"),
        "X": ("api.x.com", "api.twitter.com"),
    }
    for name, domains in groups.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    return "Other external"


def numeric(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def token_count(value):
    return value if type(value) is int and 0 <= value <= 10**10 else None


def usage_fields(payload):
    u = payload.get("usage")
    if not isinstance(u, dict):
        return None, None, None, None, None
    inp = token_count(u.get("input_tokens", u.get("prompt_tokens")))
    out = token_count(u.get("output_tokens", u.get("completion_tokens")))
    a = u.get("input_tokens_details") or u.get("prompt_tokens_details") or {}
    b = u.get("output_tokens_details") or u.get("completion_tokens_details") or {}
    cached = token_count(a.get("cached_tokens")) if isinstance(a, dict) else None
    reasoning = token_count(b.get("reasoning_tokens")) if isinstance(b, dict) else None
    if reasoning is None:
        reasoning = token_count(u.get("reasoning_tokens"))
    if cached is not None and inp is not None and cached > inp:
        cached = None
    cost = u.get("cost")
    if isinstance(cost, dict) and cost.get("currency", "USD") == "USD":
        cost = numeric(cost.get("total_cost"))
    else:
        cost = None
    return inp, out, cached, reasoning, cost


# Public list rates. An operator-supplied table takes precedence.
GPT_5_MINI_RATE = {"input_per_million": .25, "cached_input_per_million": .025,
                  "output_per_million": 2}
DEFAULT_RATES = {
    "OpenAI": {
        "gpt-4.1-mini": {"input_per_million": .4, "cached_input_per_million": .1, "output_per_million": 1.6},
        "gpt-5.4-mini": {"input_per_million": .75, "cached_input_per_million": .075, "output_per_million": 4.5},
        "gpt-5-mini": GPT_5_MINI_RATE, "gpt-5-mini-2025-08-07": GPT_5_MINI_RATE},
    "Perplexity": {
        "Search": {"request_only": True, "per_request": .005},
        "Search Fast": {"request_only": True, "per_request": .001},
    },
    "Railway": {
        "cpu_core_hour": 20 / 730, "memory_gb_hour": 10 / 730,
        "storage_gb_hour": .15 / 730, "egress_gb": .05,
    },
}


def rate_table():
    raw = os.getenv("RHTC_METRICS_RATES_JSON")
    if raw is None:
        return DEFAULT_RATES
    try:
        table = json.loads(raw)
        return table if isinstance(table, dict) else {}
    except (ValueError, TypeError):
        return {}


def estimate_cost(provider, model, inp, out, cached, operation):
    if provider in {"GovInfo","SEC EDGAR","Federal Lobbying","USAspending"} or (provider == "OpenAI" and operation == "Models"):
        return 0.0
    rates = rate_table().get(provider, {})
    if not isinstance(rates, dict):
        return None
    rate = rates.get(model)
    if not isinstance(rate, dict):
        return None
    fee = numeric(rate.get("per_request"))
    # Search/TTS and non-token APIs require explicit request rates, not token guesses.
    if inp is None or out is None:
        return fee if rate.get("request_only") is True else None
    ir = numeric(rate.get("input_per_million"))
    orate = numeric(rate.get("output_per_million"))
    cr = numeric(rate.get("cached_input_per_million"))
    if ir is None or orate is None or (cached and cr is None):
        return None
    c = cached or 0
    return ((inp-c)*ir + c*(cr if cr is not None else ir) + out*orate)/1_000_000 + (fee or 0)


def enqueue(event):
    global _dropped
    if not _enabled:
        return
    try:
        _events.put_nowait(event)
    except queue.Full:
        with _drop_lock:
            _dropped += 1


def record(provider, work, model, operation, status, elapsed_ms, usage=None):
    inp, out, cached, reasoning, actual = usage or (None, None, None, None, None)
    known = inp is not None and out is not None
    # Do not charge rejected requests without provider cost evidence.
    estimated = estimate_cost(provider, model, inp, out, cached, operation) if 200 <= status < 300 and actual is None else None
    e = max(0, elapsed_ms)
    row = (int(time.time())//BUCKET*BUCKET, provider, work, model, operation, 1,
           int(status >= 400 or status == 0), int(status == 429), int(status == 499),
           e, e, inp or 0, out or 0, cached or 0, reasoning or 0,
           int(known), int(provider in AI and operation != "Search" and not known),
           actual or 0, estimated or 0, int(actual is not None),
           int(estimated is not None), int(provider != "Application" and actual is None and estimated is None),
           int(e<1000), int(1000<=e<3000), int(3000<=e<10000), int(e>=10000))
    enqueue(row)


def _observe(request, response, status, start):
    # Observational only. Never consume streams or store any request/response body.
    try:
        provider = provider_for(request.url.host)
        model = "Unspecified"
        operation = "HTTP"
        usage = None
        if provider in AI:
            path = request.url.path
            operation = ("Models" if provider == "OpenAI" and request.method == "GET" and path == "/v1/models" else
                         "Responses" if path.endswith("/responses") else
                         "Chat" if path.endswith("/completions") or path.endswith("/sonar") else
                         "Search" if path.endswith("/search") else
                         "Speech" if path.endswith("/speech") else "Other")
            try:
                body = request.content
                if len(body) <= MAX_JSON:
                    data = json.loads(body)
                    candidate = data.get("model")
                    if provider == "Perplexity" and operation == "Search":
                        candidate = "Search Fast" if data.get("search_type") == "fast" else "Search"
                    if isinstance(candidate, str) and len(candidate) <= 100 and (candidate == "Search Fast" or all(c.isalnum() or c in "-._:" for c in candidate)):
                        model = candidate
            except Exception:
                pass
            if model == "Unspecified" and operation in ("Search","Speech"):
                model = operation
            if response is not None and "json" in response.headers.get("content-type","").lower():
                try:
                    body = response.content
                    if len(body) <= MAX_JSON:
                        data = json.loads(body)
                        if isinstance(data, dict):
                            usage = usage_fields(data)
                except Exception:
                    pass
        if provider == "OpenAI" and (status >= 400 or status == 0):
            from app.model_diagnostics import record_http_error
            code = None
            request_id = None
            if response is not None:
                request_id = response.headers.get("x-request-id")
                try:
                    if len(response.content) <= MAX_JSON:
                        error = response.json().get("error", {})
                        if isinstance(error, dict):
                            code = error.get("code")
                except Exception:
                    pass
            record_http_error(_scope.get(), model, status, code, request_id)
        if operation == "Models":
            # Metadata-only requests do not consume tokens or paid AI budget.
            usage = (0, 0, 0, 0, None)
        record(provider, _scope.get(), model, operation, status, (time.perf_counter()-start)*1000, usage)
    except Exception:
        log.debug("Metrics observation failed", exc_info=True)


def install_http_observers():
    """Install once per process; observe the existing HTTPX clients, including SDK clients."""
    global _installed
    if _installed:
        return
    original_async, original_sync = httpx.AsyncClient.send, httpx.Client.send

    @functools.wraps(original_async)
    async def async_send(self, request, *args, **kwargs):
        if not _enabled:
            return await original_async(self, request, *args, **kwargs)
        from app import costs
        provider = provider_for(request.url.host)
        ticket = None
        free_catalog = provider == "OpenAI" and request.method == "GET" and request.url.path == "/v1/models"
        if not free_catalog and provider in AI | {"Finnhub", "Tradier", "GovInfo", "SEC EDGAR"}:
            try:
                ticket = await asyncio.to_thread(costs.reserve, request, provider, _scope.get())
            except Exception:
                log.error("API cost admission unavailable for %s", provider)
                if provider in AI:
                    return httpx.Response(503, request=request, headers={"x-should-retry":"false"},
                                          json={"error":{"message":"Cost ledger unavailable"}})
            if ticket and ticket[1] != "pending":
                return costs.local_response(ticket, request)
        start = time.perf_counter()
        response = None
        status = 0
        try:
            response = await original_async(self, request, *args, **kwargs)
            status = response.status_code
            return response
        except asyncio.CancelledError:
            status = 499
            raise
        finally:
            _observe(request, response, status, start)
            if ticket:
                try:
                    await asyncio.to_thread(costs.finish, ticket, provider, response, (time.perf_counter()-start)*1000)
                except Exception:
                    log.error("API settlement unavailable for %s, retaining reservation", provider)

    @functools.wraps(original_sync)
    def sync_send(self, request, *args, **kwargs):
        if not _enabled:
            return original_sync(self, request, *args, **kwargs)
        start = time.perf_counter()
        response = None
        status = 0
        try:
            response = original_sync(self, request, *args, **kwargs)
            status = response.status_code
            return response
        finally:
            _observe(request, response, status, start)

    httpx.AsyncClient.send = async_send
    httpx.Client.send = sync_send
    _installed = True


class RequestMetricsMiddleware:
    """Measure application-side response completion (not Railway proxy latency)."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not _enabled:
            return await self.app(scope, receive, send)
        path = scope.get("path","")
        if "/static/" in path or "application-metrics" in path:
            return await self.app(scope, receive, send)
        start = time.perf_counter()
        status = 0
        completed = False

        async def observed(message):
            nonlocal status, completed
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                completed = True

        try:
            await self.app(scope, receive, observed)
        except asyncio.CancelledError:
            status = 499
            raise
        except Exception:
            status = 500
            raise
        finally:
            route = getattr(scope.get("route"),"path",None)
            label = route if isinstance(route,str) and len(route)<160 else "Unmatched route"
            try:
                record("Application", "HTTP", "—", label, status if completed or status >=400 else 499, (time.perf_counter()-start)*1000)
            except Exception:
                log.debug("Application metrics observation failed", exc_info=True)


def flush():
    global _dropped
    rows = []
    while len(rows)<20000:
        try:
            rows.append(_events.get_nowait())
        except queue.Empty:
            break
    with _drop_lock:
        lost = _dropped
        _dropped = 0
    if not rows and not lost:
        return
    columns = ("requests","errors","rate_limited","cancelled","latency_sum","latency_max",
               "input_tokens","output_tokens","cached_tokens","reasoning_tokens","token_known",
               "token_unknown","reported_usd","estimated_usd","reported_count","estimated_count",
               "cost_unknown","fast","medium","slow","very_slow")
    update = ",".join(f"{c}=MAX(metric_events.{c},excluded.{c})" if c=="latency_max"
                      else f"{c}=metric_events.{c}+excluded.{c}" for c in columns)
    try:
        with closing(connect()) as db, db:
            db.executemany("INSERT INTO metric_events VALUES ("+",".join("?"*26)+") ON CONFLICT(bucket,provider,workflow,model,operation) DO UPDATE SET "+update, rows)
            if lost:
                db.execute("INSERT INTO metric_collector VALUES ('dropped_events',?) ON CONFLICT(key) DO UPDATE SET value=value+excluded.value",(lost,))
    except Exception:
        # Fail open; restore bounded queue, explicitly count overflow, never fail user requests.
        with _drop_lock:
            _dropped += lost
        for row in rows:
            try:
                _events.put_nowait(row)
            except queue.Full:
                with _drop_lock:
                    _dropped += 1
        log.warning("Metrics flush unavailable", exc_info=True)


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except (OSError, ValueError):
        return ""


def integer_file(path):
    try:
        return int(read_text(path))
    except ValueError:
        return None


def sample_resources(now=None):
    """Linux container/cgroup measurements, not Railway invoice or proxy telemetry."""
    global _last_cpu, _last_resource
    now = int(time.time() if now is None else now)
    root = Path("/sys/fs/cgroup")
    cpu = None
    cpu_limit = None
    try:
        fields = dict(line.split() for line in read_text(root/"cpu.stat").splitlines())
        usage = int(fields["usage_usec"])/1_000_000
        stamp = time.monotonic()
        if _last_cpu and usage >= _last_cpu[1] and stamp > _last_cpu[0]:
            cpu = (usage-_last_cpu[1])/(stamp-_last_cpu[0])
        _last_cpu = (stamp,usage)
        quota, period = read_text(root/"cpu.max").split()
        if quota != "max":
            cpu_limit = int(quota)/int(period)
    except (ValueError, KeyError, ZeroDivisionError):
        pass
    mem = integer_file(root/"memory.current")
    mem_limit = integer_file(root/"memory.max")
    disk = shutil.disk_usage(data_dir())
    rx = tx = None
    try:
        interfaces = [line.split(":",1) for line in read_text("/proc/net/dev").splitlines()[2:] if ":" in line]
        counters = [v.split() for name,v in interfaces if name.strip()!="lo"]
        if counters:
            rx = sum(int(v[0]) for v in counters)
            tx = sum(int(v[8]) for v in counters)
    except (ValueError,IndexError):
        rx = tx = None
    files = {}
    for p in data_dir().glob("*.sqlite3"):
        try:
            files[p.name] = sum(f.stat().st_size for f in (p, Path(str(p)+"-wal"), Path(str(p)+"-shm")) if f.exists())/1048576
        except OSError:
            continue
    mg = mem/1e9 if mem is not None else None
    ml = mem_limit/1e9 if mem_limit is not None else None
    used = disk.used/1e9
    hosting = None
    rates = rate_table().get("Railway",{})
    if isinstance(rates,dict) and _last_resource:
        previous, previous_tx = _last_resource
        hours = (now-previous)/3600
        cr, mr, dr = [numeric(rates.get(k)) for k in ("cpu_core_hour","memory_gb_hour","storage_gb_hour")]
        nr = numeric(rates.get("egress_gb"))
        if 0 < hours <= 2 * BUCKET / 3600:
            parts = [hours * value * rate for value, rate in ((cpu, cr), (mg, mr), (used, dr))
                     if value is not None and rate is not None]
            if nr is not None and tx is not None and previous_tx is not None and tx >= previous_tx:
                parts.append((tx - previous_tx) / 1e9 * nr)
            hosting = sum(parts) if parts else None
    _last_resource = (now,tx)
    with closing(connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO metric_resources VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (now,cpu,cpu_limit,mg,ml,used,disk.total/1e9,disk.free/1048576,rx,tx,hosting,json.dumps(files)))


def save_prediction_audit(result, storage, efficiency, ingestion, limits):
    """Persist existing audit observations; no extra provider requests or budget mutations."""
    if not _enabled:
        return
    # Only selected numeric/status fields; no error text, prompts, or payloads.
    payload = {"state":result.get("state"),"check_count":len(result.get("checks",[])),
               "checks":{state:sum(c.get("state")==state for c in result.get("checks",[]))
                         for state in ("pass","warn","fail","pending","info")},
               "storage":storage,"efficiency":efficiency,"limits":{"requests":limits[0],"tokens":limits[1]},
               "ingestion":{name:{k:v for k,v in row.items() if k in
                   ("state","pages","last_completed","completed_count","updated_at","running")}
                   for name,row in ingestion.items()},
               "benchmark":result.get("benchmark")}
    try:
        with closing(connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO metric_audits VALUES (?,?)",
                       (int(datetime.fromisoformat(result["checked_at"]).timestamp()),json.dumps(payload)))
    except Exception:
        log.warning("Metrics audit snapshot unavailable",exc_info=True)


async def collector():
    global _enabled
    _enabled = True
    install_http_observers()
    last = 0
    last_cost_hour = None
    try:
        while True:
            try:
                await asyncio.to_thread(flush)
                now = int(time.time())
                if now // 3600 != last_cost_hour:
                    from app import costs
                    await asyncio.to_thread(costs.hourly_summary)
                    last_cost_hour = now // 3600
                if now-last>=BUCKET:
                    await asyncio.to_thread(sample_resources,now)
                    last = now
            except Exception:
                log.warning("Metrics collector cycle unavailable",exc_info=True)
            await asyncio.sleep(10)
    finally:
        _enabled = False
        await asyncio.to_thread(flush)


def start_of(period, now):
    if period not in PERIODS:
        raise ValueError("Invalid period")
    if period == "all":
        return 0
    if period in ("current","24h","7d","30d"):
        seconds = {"current":900,"24h":86400,"7d":604800,"30d":2592000}[period]
        return int((now-seconds)//BUCKET*BUCKET)
    local = datetime.fromtimestamp(now,ZoneInfo("America/Los_Angeles"))
    month = local.month if period=="monthly" else ((local.month-1)//3*3+1 if period=="quarterly" else 1)
    return int(local.replace(month=month,day=1,hour=0,minute=0,second=0,microsecond=0).timestamp())


def aggregate(period, now=None):
    now = int(time.time() if now is None else now)
    start = start_of(period,now)
    with closing(connect()) as db:
        earliest = db.execute("""SELECT MIN(t) FROM (SELECT MIN(bucket) t FROM metric_events
            UNION ALL SELECT MIN(stamp) FROM metric_resources UNION ALL SELECT MIN(stamp) FROM metric_audits)""").fetchone()[0]
        actual_start = max(start, earliest or now)
        step = max(BUCKET, math.ceil(max(1,now-actual_start)/120/BUCKET)*BUCKET)
        fields = """SUM(requests) requests,SUM(errors) errors,SUM(rate_limited) rate_limited,
            SUM(cancelled) cancelled,SUM(latency_sum)/NULLIF(SUM(requests),0) avg_ms,
            MAX(latency_max) max_ms,SUM(input_tokens) input_tokens,SUM(output_tokens) output_tokens,
            SUM(cached_tokens) cached_tokens,SUM(reasoning_tokens) reasoning_tokens,
            SUM(token_known) token_known,SUM(token_unknown) token_unknown,
            SUM(reported_usd) reported_usd,SUM(estimated_usd) estimated_usd,
            SUM(reported_count) reported_count,SUM(estimated_count) estimated_count,SUM(cost_unknown) cost_unknown,
            SUM(fast) fast,SUM(medium) medium,SUM(slow) slow,SUM(very_slow) very_slow"""
        def grouped(keys, where="1=1"):
            return [dict(r) for r in db.execute(f"SELECT {keys},{fields} FROM metric_events WHERE bucket>=? AND bucket<=? AND {where} GROUP BY {keys} ORDER BY requests DESC",(start,now))]
        providers = grouped("provider","provider!='Application'")
        models = grouped("provider,workflow,model,operation","provider!='Application'")
        routes = grouped("operation","provider='Application'")
        latest = db.execute("SELECT * FROM metric_resources WHERE stamp<=? ORDER BY stamp DESC LIMIT 1",(now,)).fetchone()
        resource = dict(latest) if latest else None
        if resource:
            resource["database_sizes"] = json.loads(resource["database_sizes"])
        resource_summary = dict(db.execute("""SELECT COUNT(*) samples, AVG(cpu_cores) cpu_avg, MAX(cpu_cores) cpu_max,
            AVG(memory_gb) memory_avg,MAX(memory_gb) memory_max,MAX(disk_used_gb) disk_max,
            SUM(hosting_estimated_usd) hosting_estimated_usd,COUNT(hosting_estimated_usd) hosting_metered_samples
            FROM metric_resources WHERE stamp>=? AND stamp<=?""",(start,now)).fetchone())
        history = [dict(r) for r in db.execute("""SELECT (stamp/?)*? stamp,AVG(cpu_cores) cpu_cores,
            AVG(memory_gb) memory_gb,AVG(100*disk_used_gb/NULLIF(disk_total_gb,0)) storage_pct
            FROM metric_resources WHERE stamp>=? AND stamp<=? GROUP BY 1 ORDER BY 1""",(step,step,start,now))]
        traffic = [dict(r) for r in db.execute("""SELECT (bucket/?)*? stamp,provider,SUM(requests) requests,
            SUM(errors) errors,SUM(input_tokens+output_tokens) tokens,SUM(latency_sum)/NULLIF(SUM(requests),0) avg_ms,
            SUM(reported_usd) reported_usd,SUM(estimated_usd) estimated_usd,
            SUM(reported_count) reported_count,SUM(estimated_count) estimated_count,SUM(token_known) token_known
            FROM metric_events WHERE bucket>=? AND bucket<=? GROUP BY 1,2 ORDER BY 1""",(step,step,start,now))]
        audit = db.execute("SELECT stamp,payload FROM metric_audits WHERE stamp<=? ORDER BY stamp DESC LIMIT 1",(now,)).fetchone()
        audit_history = [{"stamp":r["stamp"], **json.loads(r["payload"])} for r in db.execute("""SELECT stamp,payload FROM metric_audits WHERE stamp IN (SELECT MAX(stamp) FROM metric_audits WHERE stamp>=? AND stamp<=? GROUP BY stamp/?) ORDER BY stamp""",(start,now,step))]
        dropped = db.execute("SELECT value FROM metric_collector WHERE key='dropped_events'").fetchone()
        return {"period":period,"start":start,"end":now,"collection_started":earliest,
                "bucket_seconds":BUCKET,"chart_bucket_seconds":step,"providers":providers,
                "models":models,"routes":routes,"resource":resource,"resource_summary":resource_summary,
                "resource_history":history,"traffic_history":traffic,"audit_history":audit_history,
                "prediction":dict(stamp=audit["stamp"],**json.loads(audit["payload"])) if audit else None,
                "dropped_events":dropped[0] if dropped else 0,"queue_depth":_events.qsize(),
                "provider_names":list(PROVIDERS),
                "scope":"RHTC-observed HTTPX calls and application-side latency; no provider account-wide billing or Railway proxy data. Current = rolling 15 minutes; calendar periods use Pacific time. Historical data begins at collection. Unknown usage/cost is not zero."}
