"""UTC admission ledger. No network I/O inside a write transaction."""

import calendar
import contextvars
import hashlib
import json
import logging
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator
from app import application_metrics as metrics

scheduled = contextvars.ContextVar("scheduled", default=False)
automatic = contextvars.ContextVar("automatic", default=False)
priority = contextvars.ContextVar("priority", default=False)
retry = contextvars.ContextVar("fallback", default=0)
log = logging.getLogger(__name__)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    normal: float = Field(2, gt=0)
    daily: float = Field(3, gt=0)
    monthly: float = Field(90, gt=0)
    automatic: bool = True
    ttl_minutes: int = Field(60, ge=0, le=1440)
    batch: int = Field(8, ge=0, le=100)
    search_usd: float = Field(0.01, gt=0)
    unknown_usd: float = Field(0.10, gt=0)
    limits: dict[str, int] = {"*": 100, "News Fact Check": 36}
    override_until: int = Field(0, ge=0)

    @model_validator(mode="after")
    def validate_limits(self):
        if (
            self.normal > self.daily
            or "*" not in self.limits
            or any(
                not re.fullmatch(r"[\w ./&*()-]{1,100}", k) or not 0 <= v <= 100000
                for k, v in self.limits.items()
            )
        ):
            raise ValueError("Check thresholds and module limits")
        return self


@contextmanager
def ledger(write=False):
    root = metrics.data_dir()
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "api_costs.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS billing(stamp REAL,day TEXT,provider TEXT,usd REAL);
        CREATE TABLE IF NOT EXISTS policy(stamp REAL,settings TEXT);
        CREATE TABLE IF NOT EXISTS calls(
        stamp REAL,provider TEXT,model TEXT,module TEXT,origin TEXT,digest TEXT,state TEXT,
        reserved REAL,usd REAL,estimated REAL,billed REAL,searches INTEGER,prevented INTEGER,
        retries INTEGER,ms REAL,status INTEGER,input INTEGER,output INTEGER,cached INTEGER,reasoning INTEGER);
        CREATE INDEX IF NOT EXISTS cost_time ON calls(stamp);
        CREATE INDEX IF NOT EXISTS cost_key ON calls(digest,state);
        CREATE TABLE IF NOT EXISTS research(digest TEXT PRIMARY KEY,stamp REAL,result BLOB,usd REAL,searches INTEGER);
        """)
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def policy(db=None):
    if db is None:
        with ledger() as conn:
            return policy(conn)
    row = db.execute(
        "SELECT settings FROM policy ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    return Policy.model_validate_json(row[0]) if row else Policy()


def save(p):
    with ledger(True) as db:
        previous = policy(db)
        db.execute(
            "INSERT INTO policy VALUES (?,?)", (time.time(), p.model_dump_json())
        )
        if p.ttl_minutes != previous.ttl_minutes:
            db.execute("DELETE FROM research")


def price(provider, model, inp, out, cached, searches, p):
    value = metrics.estimate_cost(provider, model, inp, out, cached, "")
    if value is None:
        if provider == "Perplexity" and model.startswith("Search"):
            return 0.001 if model == "Search Fast" else 0.005
        return None
    return value + (p.search_usd * searches if provider == "OpenAI" else 0)


def reserve(request, provider, module):
    now = time.time()
    today = int(now) // 86400 * 86400
    month = today - (datetime.fromtimestamp(now, timezone.utc).day - 1) * 86400
    paid = provider in metrics.AI
    data = json.loads(request.content) if paid else {}
    model = str(data.get("model", "Unspecified"))
    if not re.fullmatch(r"[\w.:-]{1,100}", model):
        model = "Unspecified"
    search = provider == "Perplexity" and request.url.path.endswith("/search")
    if search:
        model = "Search Fast" if data.get("search_type") == "fast" else "Search"
    web = any(t.get("type", "").startswith("web_search") for t in data.get("tools", []))
    cap = int(data.get("max_tool_calls") or 8) if web else int(provider == "Perplexity")
    digest = (
        hashlib.sha256(
            json.dumps(
                [str(request.url), request.headers.get("authorization"), data],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if paid
        else ""
    )
    auto = scheduled.get() or automatic.get()
    origin = "scheduled" if scheduled.get() else "automatic" if auto else "manual"
    retries = (
        retry.get()
        + int(request.headers.get("x-rhtc-retry", "0"))
        + int(request.headers.get("x-stainless-retry-count", "0"))
    )
    with ledger(True) as db:
        p = policy(db)
        estimate = price(
            provider,
            model,
            len(request.content) if paid else None,
            data.get("max_output_tokens") or data.get("max_tokens") or 8192
            if paid
            else None,
            0,
            cap,
            p,
        )
        hold = (
            estimate
            if estimate is not None
            else p.unknown_usd + p.search_usd * cap
            if paid
            else 0
        )
        state = "pending"
        result = None
        avoided = 0
        reusable = search or module in {
            "Ticker News",
            "News Topic Suggestions",
            "News Fact Check",
            "Funded Backlog",
            "Company Description",
        }
        if paid:
            db.execute(
                "DELETE FROM research WHERE stamp<=?", (now - p.ttl_minutes * 60,)
            )
            db.execute(
                "UPDATE calls SET state='uncertain' WHERE state='pending' AND stamp<?",
                (now - 900,),
            )
            hit = (
                db.execute(
                    "SELECT * FROM research WHERE digest=?", (digest,)
                ).fetchone()
                if reusable
                else None
            )
            if hit:
                state, result, avoided, cap = (
                    "cache",
                    hit["result"],
                    hit["usd"],
                    hit["searches"],
                )
            elif db.execute(
                "SELECT 1 FROM calls WHERE digest=? AND state='pending'", (digest,)
            ).fetchone():
                state = "duplicate"
                result = "An identical request is already in progress."
            elif not (not auto and p.override_until > now):
                monthly, daily, count = db.execute(
                    """SELECT total(usd),total(iif(stamp>=?,usd,0)),
                  total(iif(stamp>=? AND module=?,searches,0)) FROM calls WHERE stamp>=?""",
                    (today, today, module, month),
                ).fetchone()
                ceiling = p.normal if auto and not priority.get() else p.daily
                limit = p.limits.get(module, p.limits["*"])
                if auto and not p.automatic:
                    result = "Automatic research is disabled."
                elif monthly + hold > p.monthly:
                    result = f"Monthly budget of ${p.monthly:.2f} cannot cover this request. Resets on the first at 00:00 UTC."
                elif daily + hold > ceiling:
                    result = f"Daily budget of ${ceiling:.2f} cannot cover this request. Resets at 00:00 UTC."
                elif cap and count + cap > limit:
                    result = (f"{module} daily search limit. {count:g} of {limit} used or reserved, "
                              f"{cap} needed for this request. Resets at 00:00 UTC.")
                if result:
                    state = "deferred"
        pending = state == "pending"
        ident = db.execute(
            """INSERT INTO calls(stamp,provider,model,module,origin,digest,state,reserved,usd,
            searches,prevented,retries) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                now,
                provider,
                model,
                module,
                origin,
                digest,
                state,
                hold if pending else avoided,
                hold if pending else 0,
                cap if pending else 0,
                0 if pending else cap,
                retries,
            ),
        ).lastrowid
        return ident, state, result, p, reusable, digest, cap, hold, model


def finish(ticket, provider, response, elapsed):
    ident, _, _, p, reusable, digest, cap, hold, model = ticket
    status = response.status_code if response is not None else 0
    ok = 200 <= status < 300
    data = {}
    if (
        ok
        and provider in metrics.AI
        and "json" in response.headers.get("content-type", "")
    ):
        try:
            data = response.json()
        except ValueError:
            pass
    if not isinstance(data, dict):
        data = {}
    inp, out, cached, reasoning, billed = metrics.usage_fields(data)
    searches = cap
    if provider == "OpenAI" and isinstance(data.get("output"), list):
        searches = sum(item.get("type") == "web_search_call" for item in data["output"])
    estimate = price(provider, model, inp, out, cached, searches, p)
    state = "ok" if ok else "failed"
    usd = billed if billed is not None else estimate if estimate is not None else hold
    if 400 <= status < 500:
        usd = searches = 0
        estimate = None
    elif not ok:
        state = "uncertain"
        usd = hold
    with ledger(True) as db:
        db.execute(
            """UPDATE calls SET state=?,usd=?,estimated=?,billed=?,searches=?,ms=?,status=?,
            input=?,output=?,cached=?,reasoning=? WHERE rowid=?""",
            (
                state,
                usd,
                estimate if ok else None,
                billed,
                searches,
                elapsed,
                status,
                inp,
                out,
                cached,
                reasoning,
                ident,
            ),
        )
        if (
            ok
            and reusable
            and p.ttl_minutes
            and (
                data.get("results")
                or data.get("status") == "completed"
                and data.get("output")
            )
            and len(response.content) < 2000000
        ):
            for key in (
                "instructions",
                "metadata",
                "input",
                "user",
                "prompt",
                "prompt_cache_key",
            ):
                data.pop(key, None)
            db.execute(
                "INSERT OR REPLACE INTO research VALUES(?,?,?,?,?)",
                (digest, time.time(), json.dumps(data).encode(), usd, searches),
            )


def local_response(ticket, request):
    if ticket[1] == "cache":
        return httpx.Response(
            200,
            content=ticket[2],
            headers={"content-type": "application/json"},
            request=request,
        )
    return httpx.Response(
        409 if ticket[1] == "duplicate" else 403,
        json={
            "error": {
                "message": "Research deferred by API Cost Management",
                "code": "budget_deferred",
                "reason": ticket[2],
            }
        },
        headers={"x-should-retry": "false"},
        request=request,
    )


def report():
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    year = month.replace(month=1)
    with ledger() as db:
        p = policy(db)
        starts = {
            "Today": today.timestamp(),
            "Week": today.timestamp() - today.weekday() * 86400,
            "Month": month.timestamp(),
            "Year": year.timestamp(),
        }
        totals = {
            name: db.execute(
                "SELECT total(usd) FROM calls WHERE stamp>=?", (stamp,)
            ).fetchone()[0]
            for name, stamp in starts.items()
        }
        fields = """total(usd) usd,total(billed) billed,count(billed) reported,
            sum(state IN ('pending','ok','failed','uncertain')) requests,
            sum(state='ok' AND estimated IS NULL AND billed IS NULL) unpriced,
            sum(state='cache') hits,sum(state='duplicate') duplicates,sum(state='deferred') deferred,
            total(searches) searches,total(prevented) prevented,total(input) input,total(output) output,
            total(cached) cached,total(reasoning) reasoning,total(retries) retries,
            total(iif(state='cache',reserved,0)) avoided,total(iif(state IN ('pending','uncertain'),usd,0)) held"""

        def grouped(keys, start):
            return [
                dict(r)
                for r in db.execute(
                    f"SELECT {keys},{fields} FROM calls WHERE stamp>=? GROUP BY {keys} ORDER BY usd DESC",
                    (start,),
                )
            ]

        rows = grouped("provider,model,module,origin", starts["Month"])
        days = grouped("date(stamp,'unixepoch'),provider", starts["Today"] - 89 * 86400)
        for row in days:
            row["day"] = row.pop("date(stamp,'unixepoch')")
        audit = [
            dict(r)
            for r in db.execute(
                "SELECT datetime(stamp,'unixepoch') changed,settings FROM policy ORDER BY rowid DESC LIMIT 20"
            )
        ]
        invoices = [
            dict(row)
            for row in db.execute("""SELECT day,provider,usd FROM billing
         WHERE rowid IN (SELECT max(rowid) FROM billing GROUP BY day,provider) ORDER BY day DESC LIMIT 180""")
        ]
        status = (
            "Paused at budget"
            if totals["Today"] >= p.daily or totals["Month"] >= p.monthly
            else "Restricted"
            if totals["Today"] >= p.normal
            else "Normal"
        )
        elapsed = max(1 / 24, (now - month).total_seconds() / 86400)
        return dict(
            invoices=invoices,
            policy=p.model_dump(),
            totals=totals,
            rows=rows,
            days=days,
            audit=audit,
            status=status,
            forecast=totals["Month"]
            * calendar.monthrange(now.year, now.month)[1]
            / elapsed,
        )


def hourly_summary():
    """Emit only numerical provider aggregates for post-deployment review."""
    today = int(time.time()) // 86400 * 86400
    with ledger() as db:
        rows = db.execute(
            """
        SELECT date(stamp,'unixepoch') day, provider, round(total(usd),6) ledger_usd,
         total(billed) reported_usd,count(billed) reports,
         sum(state IN ('ok','failed','pending','uncertain')) requests,
         sum(state='ok') successes, sum(state='uncertain') uncertain,
         total(input) input,total(output) output,total(cached) cached,total(reasoning) reasoning,
         total(iif(state='ok',searches,0)) searches,sum(state='deferred') deferred,
         sum(state='cache') hits, sum(state='duplicate') duplicates,
         sum(module='News Fact Check' AND state='ok') checks
        FROM calls WHERE stamp>=? AND provider IN ('OpenAI','Perplexity')
        GROUP BY day,provider""",
            (today - 7 * 86400,),
        ).fetchall()
        log.warning(
            "RHTC_COST_WINDOW %s",
            json.dumps([dict(row) for row in rows], separators=(",", ":")),
        )
