"""Private, deterministic CPA-review support. Never determines tax eligibility."""
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean, median
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from app.options.account_policy import account_name
from app.options.trading_import import tax_lot_rows, transaction_type, trade_kind, cash_activity_type
from app import costs

router = APIRouter()
CATEGORIES = ("Margin interest", "Line-of-credit interest", "OpenAI", "Other AI providers",
              "Railway hosting", "Financial data", "Software development", "Other operating expense")
NO_CACHE = {"Cache-Control": "private, no-store"}
IRA_PATTERN = re.compile(r"\b(IRA|ROTH|RETIREMENT|401\s*\(?K)\b", re.I)


def db_path():
    from app.options.api import watchlist_db_path
    return watchlist_db_path()


def cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def assessment(db, year):
    end = min(date(year, 12, 31), date.today()).isoformat()
    start = f"{year}-01-01"
    counts = Counter()
    months = Counter()
    days = set()
    lots = []
    margin = []
    included = 0
    excluded = 0
    margin_keys = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='trading_transactions' AND type='table'").fetchone():
        columns={row[1] for row in db.execute("PRAGMA table_info(trading_transactions)")}
        for (account,) in db.execute("SELECT DISTINCT account FROM trading_transactions"):
            # Never guess tax status from broker name or expose raw IDs.
            alias = account_name(account)
            rows = db.execute("SELECT trade_date,action,symbol,description,quantity,amount,account_type FROM trading_transactions WHERE account=? AND trade_date BETWEEN ? AND ?", (account,start,end)).fetchall()
            mixed = "broker" in columns and db.execute("SELECT count(DISTINCT broker) FROM trading_transactions WHERE account=?",(account,)).fetchone()[0] > 1
            if mixed or alias != "Fidelity Brokerage" or any(IRA_PATTERN.search(str(row[6] or "")) for row in rows):
                excluded += len(rows)
                continue
            included += len(rows)
            for stamp, action, symbol, description, qty, amount, _ in rows:
                kind = transaction_type(action)
                if symbol and qty not in (None,"",0) and str(symbol).upper() != "FCASH" and kind in ("Buys","Sells"):
                    counts["executed"] += 1
                    if amount is not None:
                        counts["gross_trade_cents"] += abs(cents(amount))
                    days.add(stamp)
                    months[stamp[:7]] += 1
                    if trade_kind(action or "",symbol,description) == "call_write":
                        counts["call_writes"] += 1
                        try:
                            counts["call_contracts"] += abs(Decimal(str(qty)))
                        except ArithmeticError:
                            pass
                elif kind in ("Assignments","Expirations","Exercises"):
                    counts["option_events"] += 1
                if cash_activity_type(action,symbol,description,amount) == "Margin interest" and amount is not None:
                    value = -cents(amount)
                    margin.append({"date":stamp,"amount_cents":value,"account":"Fidelity Brokerage"})
                    margin_keys.add((stamp, value))
            lots.extend(lot for lot in tax_lot_rows(db,account,year) if start <= lot["sold"] <= end and lot.get("ticker") != "FCASH")
    durations = [(date.fromisoformat(lot["sold"])-date.fromisoformat(lot["acquired"])).days for lot in lots]
    gains = [cents(lot["gain"]) for lot in lots if lot.get("gain") is not None]
    short = sum(lot["term"] == "short" for lot in lots)
    continuity = {f"{year}-{m:02}":months[f"{year}-{m:02}"] for m in range(1,13) if f"{year}-{m:02}" <= end[:7]}
    return dict(year=year,through=end,included_rows=included,excluded_rows=excluded,executed=counts["executed"],
        gross_trade_cents=counts["gross_trade_cents"],distinct_days=len(days),first_trade=min(days) if days else None,last_trade=max(days) if days else None,
        months=continuity,active_months=sum(v>0 for v in continuity.values()),average_days=round(mean(durations),2) if durations else None,
        median_days=median(durations) if durations else None,short_lots=short,long_lots=len(lots)-short,
        call_writes=counts["call_writes"],call_contracts=str(counts["call_contracts"]),option_events=counts["option_events"],
        realized_gain_cents=sum(v for v in gains if v>0),realized_loss_cents=sum(v for v in gains if v<0),
        realized_net_cents=sum(gains),unknown_gain_lots=len(lots)-len(gains),margin=margin), margin_keys


class Expense(BaseModel):
    date: date
    category: Literal["Margin interest","Line-of-credit interest","OpenAI","Other AI providers","Railway hosting","Financial data","Software development","Other operating expense"]
    vendor: str = Field(min_length=1,max_length=120)
    amount: Decimal = Field(gt=0,le=10000000,decimal_places=2)
    investment_pct: Decimal | None = Field(default=None,ge=0,le=100,decimal_places=2)
    status: Literal["actual","estimate"] = "actual"
    reference: str = Field(default="",max_length=250)
    notes: str = Field(default="",max_length=1000)


class ImportExpenses(BaseModel):
    csv: str = Field(min_length=1,max_length=250000)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS tax_expenses (
        id TEXT PRIMARY KEY, day TEXT NOT NULL, category TEXT NOT NULL, vendor TEXT NOT NULL,
        cents INTEGER NOT NULL, investment_bps INTEGER, status TEXT NOT NULL,
        reference TEXT NOT NULL, notes TEXT NOT NULL, created TEXT NOT NULL)""")


def insert(db, expense):
    if expense.date > date.today() and expense.status == "actual":
        raise ValueError("Actual expenses cannot be future dated.")
    if expense.status == "actual" and not expense.reference.strip():
        raise ValueError("Actual expenses require a supporting statement or invoice reference.")
    if not expense.vendor.strip():
        raise ValueError("Vendor is required.")
    values = (expense.date.isoformat(),expense.category,expense.vendor.strip(),cents(expense.amount),
              None if expense.investment_pct is None else cents(expense.investment_pct),
              expense.status,expense.reference.strip(),expense.notes.strip())
    # Same date/category/vendor/amount/reference irrespective of estimate vs actual.
    key = hashlib.sha256(json.dumps([values[0],values[1],values[2].casefold(),values[3],values[6].casefold()]).encode()).hexdigest()
    existing = db.execute("SELECT status FROM tax_expenses WHERE id=?", (key,)).fetchone()
    if existing:
        if existing[0] == "estimate" and expense.status == "actual":
            db.execute("UPDATE tax_expenses SET investment_bps=?,status=?,notes=? WHERE id=?", (values[4],values[5],values[7],key))
            return 1
        return 0
    if expense.category == "Margin interest":
        _, keys = assessment(db, expense.date.year)
        if (values[0],values[3]) in keys:
            raise ValueError("Matched imported brokerage margin interest; do not enter twice.")
    db.execute("INSERT INTO tax_expenses VALUES (?,?,?,?,?,?,?,?,?,?)", (key,*values,datetime.now(timezone.utc).isoformat()))
    return 1


def parse_csv(raw):
    reader = csv.DictReader(io.StringIO(raw.lstrip("\ufeff")))
    required = {"date","category","vendor","amount"}
    allowed = required | {"investment_pct","status","reference","notes"}
    if not reader.fieldnames or not required.issubset(reader.fieldnames) or not set(reader.fieldnames)<=allowed or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("CSV needs date,category,vendor,amount; optional investment_pct,status,reference,notes.")
    results=[]
    for row in reader:
        if len(results)>=1000 or None in row or any(v is None for v in row.values()):
            raise ValueError("Invalid CSV or over 1,000 rows.")
        results.append(Expense.model_validate({k:v for k,v in row.items() if v != ""}))
    if not results:
        raise ValueError("No CSV records.")
    return results


def ledger_summary(year):
    # Independent comparison only; never added to the expense register totals.
    with costs.ledger() as db:
        start=datetime(year,1,1,tzinfo=timezone.utc).timestamp()
        end=datetime(year+1,1,1,tzinfo=timezone.utc).timestamp()
        rows=[dict(r) for r in db.execute("""SELECT provider,total(estimated) estimated_usd,
            total(billed) reported_usd,count(billed) reported_count,
            sum(state IN ('pending','uncertain')) unsettled,
            sum(state='ok' AND estimated IS NULL AND billed IS NULL) unpriced
            FROM calls WHERE stamp>=? AND stamp<? GROUP BY provider""",(start,end))]
        bills=[dict(r) for r in db.execute("""SELECT provider,total(usd) reconciled_usd,count(*) days
            FROM billing WHERE day>=? AND day<? AND rowid IN
            (SELECT max(rowid) FROM billing GROUP BY day,provider) GROUP BY provider""",
            (f"{year}-01-01",f"{year+1}-01-01"))]
    return {"usage":rows,"reconciled":bills}


@router.get("/tax-expenses",include_in_schema=False)
def page():
    return FileResponse(Path(__file__).parent/"templates"/"tax_expenses.html", headers=NO_CACHE)


@router.get("/api/tax-expenses")
def detail(year: int=Query(default=2026,ge=2000,le=2099)):
    with closing(sqlite3.connect(db_path(),timeout=15)) as db:
        db.row_factory=sqlite3.Row
        report,keys=assessment(db,year)
        init(db)
        rows=[dict(row) for row in db.execute("SELECT * FROM tax_expenses WHERE day LIKE ? ORDER BY day DESC,id",(f"{year}-%",))]
        for row in rows:
            row["duplicate_import"] = row["category"]=="Margin interest" and (row["day"],row["cents"]) in keys
    return JSONResponse({"assessment":report,"expenses":rows,"ledger":ledger_summary(year)},headers=NO_CACHE)


def write(expenses, action):
    if action != "tax-expenses":
        raise HTTPException(400,"Use the expense register to make changes.")
    try:
        with closing(sqlite3.connect(db_path(),timeout=15)) as db, db:
            init(db)
            db.execute("BEGIN IMMEDIATE")
            added=sum(insert(db,value) for value in expenses)
        return JSONResponse({"saved":added,"duplicates":len(expenses)-added},headers=NO_CACHE)
    except ValueError as exc:
        raise HTTPException(422,"Expense validation failed; check dates, references and duplicates.") from exc


@router.post("/api/tax-expenses")
def add(expense: Expense,x_rhtc_action: str=Header("")):
    return write([expense],x_rhtc_action)


@router.post("/api/tax-expenses/import")
def import_expenses(payload: ImportExpenses,x_rhtc_action: str=Header("")):
    if x_rhtc_action != "tax-expenses":
        raise HTTPException(400,"Use the expense register to make changes.")
    try:
        rows=parse_csv(payload.csv)
    except (ValueError,csv.Error) as exc:
        raise HTTPException(422,"Invalid expense CSV; verify columns, values and references.") from exc
    return write(rows,x_rhtc_action)


@router.delete("/api/tax-expenses/{expense_id}")
def delete(expense_id: str,x_rhtc_action: str=Header("")):
    if x_rhtc_action != "tax-expenses" or not re.fullmatch(r"[0-9a-f]{64}",expense_id):
        raise HTTPException(400,"Confirm the expense removal in the register.")
    with closing(sqlite3.connect(db_path(),timeout=15)) as db, db:
        init(db)
        db.execute("DELETE FROM tax_expenses WHERE id=?",(expense_id,))
    return JSONResponse({"removed":True},headers=NO_CACHE)
