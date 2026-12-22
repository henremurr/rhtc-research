"""CSV account history import for the authenticated options dashboard."""
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from .trade_pdf import build_cash_activity_report, build_federal_tax_guideline, build_report
from .account_policy import account_name, account_display, ACCOUNT_TYPES, account_status, import_status, status_label
from .open_lot_safeguards import deletion_id, guarded_open_lots, delete_guarded_lots
from .trade_pdf import INCOME_PERIOD_HEADINGS, build_tax_lot_report, build_open_tax_lot_report, weekly_income_rows, weekly_income_totals
from starlette.concurrency import run_in_threadpool

HEADERS = ["Run Date", "Action", "Symbol", "Description", "Type", "Price ($)", "Quantity",
           "Commission ($)", "Fees ($)", "Accrued Interest ($)", "Amount ($)", "Cash Balance ($)", "Settlement Date"]
COLUMNS = "trade_date,action,symbol,description,account_type,price,quantity,commission,fees,interest,amount,cash_balance,settlement_date"
LIMIT = 8 * 1024 * 1024


# Each list follows the database's canonical column order. None means the
# export does not supply that field. Combined Schwab fees stay in fees.
FORMATS = {
    "Fidelity": HEADERS,
    "Fidelity IRA": [None if name == "Cash Balance ($)" else name for name in HEADERS],
    "Schwab": ["Date", "Action", "Symbol", "Description", None, "Price", "Quantity",
               None, "Fees & Comm", None, "Amount", None, None],
    "Vanguard": ["Trade Date", "Transaction Type", "Symbol", "Investment Name", "Account Type",
                 "Share Price", "Shares", "Commissions", "Fees", "Accrued Interest",
                 "Net Amount", None, "Settlement Date"],
}


TRANSACTION_FIELDS = COLUMNS.split(",")
REQUIRED_FORMAT_FIELDS = {"trade_date", "action", "amount"}
DATE_FORMATS = {"MDY": "%m/%d/%Y", "DMY": "%d/%m/%Y", "ISO": "%Y-%m-%d"}
DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t"}


class CustomTransactionFormat(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    columns: dict[str, str]
    delimiter: Literal["comma", "semicolon", "tab"] = "comma"
    date_order: Literal["MDY", "DMY", "ISO"] = "MDY"
    decimal_style: Literal["dot", "comma"] = "dot"


def custom_format_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS trading_csv_formats (
        name_key TEXT PRIMARY KEY, name TEXT NOT NULL, configuration TEXT NOT NULL
    )""")


def custom_format(db, name):
    custom_format_table(db)
    row = db.execute("SELECT configuration FROM trading_csv_formats WHERE name_key=? AND name=?",
                     (name.casefold(), name)).fetchone()
    return CustomTransactionFormat.model_validate_json(row[0]) if row else None


def known_format(db, name):
    return name in FORMATS or custom_format(db, name) is not None


def csv_reader(payload, delimiter=","):
    return csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""), delimiter=delimiter, strict=True)


def preview_csv_columns(payload, delimiter, header_row):
    for index, row in enumerate(csv_reader(payload, DELIMITERS[delimiter]), 1):
        if index == header_row:
            headers = [cell.strip() for cell in row if cell.strip()]
            if not headers or len(headers) > 200 or len(headers) != len(set(headers)):
                raise ValueError("Choose a header row with 1–200 unique column names.")
            return headers
    raise ValueError("The selected header row was not found.")


async def read_csv_upload(request):
    if request.headers.get("content-type", "").split(";")[0] != "text/csv":
        raise HTTPException(415, "Select a CSV file.")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > LIMIT:
            raise HTTPException(413, "Choose a CSV under 8 MB.")
        payload.extend(chunk)
    return payload


def custom_csv_decimal(value, decimal_style):
    value = value.strip()
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    value = re.sub(r"^([+-]?)\$", r"\1", value)
    decimal, grouping = (".", ",") if decimal_style == "dot" else (",", ".")
    fraction, separator = re.escape(decimal), re.escape(grouping)
    if not re.fullmatch(rf"[+-]?(?:[0-9]+|[0-9]{{1,3}}(?:{separator}[0-9]{{3}})+)(?:{fraction}[0-9]+)?", value):
        raise ValueError("Invalid CSV number")
    return Decimal(value.replace(grouping, "").replace(decimal, "."))


def import_history(path, account, payload, broker="Fidelity"):
    date_format = DATE_FORMATS["MDY"]
    delimiter = ","
    definition = None
    mapping = FORMATS.get(broker)
    if mapping is None:
        with closing(sqlite3.connect(path, timeout=20)) as db:
            definition = custom_format(db, broker)
        if definition is None:
            raise ValueError("Choose a saved transaction file format.")
        mapping = [definition.columns.get(field) for field in TRANSACTION_FIELDS]
        date_format = DATE_FORMATS[definition.date_order]
        delimiter = DELIMITERS[definition.delimiter]
    embedded = broker == "Fidelity IRA"
    reader = csv_reader(payload, delimiter)
    for header in reader:
        header = [name.strip() for name in header]
        if all(name in header for name in mapping if name) and (not embedded or "Account Number" in header):
            break
    else:
        raise ValueError(f"The file does not contain the expected {broker} transaction-history columns. Check the selected format.")
    if broker not in FORMATS and any(header.count(name) != 1 for name in mapping if name):
        raise ValueError("A mapped heading appears more than once in the file.")
    positions = [header.index(name) if name else None for name in mapping]
    account_column = header.index("Account Number") if embedded else None
    counts = Counter()
    records = []
    for row in reader:
        if not row or (broker not in FORMATS and not any(cell.strip() for cell in row)) or (len(row) == 1 and not re.match(r"^\d", row[0])):
            continue
        if len(row) != len(header):
            raise ValueError(f"Unexpected column count at line {reader.line_num}.")
        target_account = account
        if embedded:
            source_account = row[account_column].strip().upper()
            if not re.fullmatch(r"[A-Z0-9_-]{1,40}", source_account):
                raise ValueError(f"Invalid account number at line {reader.line_num}.")
            if account and account != source_account:
                continue
            target_account = source_account
        row = [row[i].strip() if i is not None else "" for i in positions]
        try:
            trade_date = row[0]
            if broker == "Schwab":
                # Schwab appends "as of MM/DD/YYYY" to some cash activity dates.
                # The leading date is the transaction date used in the report.
                trade_date = re.split(r"\s+as\s+of\s+", trade_date, maxsplit=1, flags=re.I)[0].strip()
            if broker not in FORMATS and (not row[1] or not row[10]):
                raise ValueError()
            row[0] = datetime.strptime(trade_date, date_format).date().isoformat()
            if row[12]:
                row[12] = datetime.strptime(row[12], date_format).date().isoformat()
            for i in range(5, 11):
                if row[i]:
                    number = (custom_csv_decimal(row[i], definition.decimal_style) if definition else
                              Decimal(row[i].replace(",", "").replace("$", "").replace("(", "-").replace(")", "")))
                    if not number.is_finite():
                        raise ValueError()
                    row[i] = format(number.normalize(), "f")
        except (ValueError, InvalidOperation):
            message = "Invalid date or number" if broker in FORMATS else "Invalid date or number, or missing action or amount"
            raise ValueError(f"{message} at line {reader.line_num}.") from None
        # Balance and settlement status can change between exports. Occurrence
        # counts preserve separate identical fills in the same account history.
        key = hashlib.sha256(json.dumps(row[:11] if broker in ("Fidelity", "Fidelity IRA") else [broker, *row[:11]], ensure_ascii=False).encode()).hexdigest()
        if broker == "Fidelity IRA":
            key = "ira:" + key
        counts[target_account, key] += 1
        records.append((target_account, key, counts[target_account, key], *row, broker))
    if not records:
        raise ValueError("No transactions found for the selected account." if embedded and account else "No transactions found.")
    with closing(sqlite3.connect(path, timeout=20)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS trading_transactions (
            account TEXT NOT NULL, fingerprint TEXT NOT NULL, occurrence INTEGER NOT NULL,
            trade_date TEXT, action TEXT, symbol TEXT, description TEXT, account_type TEXT,
            price NUMERIC, quantity NUMERIC, commission NUMERIC, fees NUMERIC, interest NUMERIC,
            amount NUMERIC, cash_balance TEXT, settlement_date TEXT,
            PRIMARY KEY(account, fingerprint, occurrence))""")
        if "broker" not in {col[1] for col in db.execute("PRAGMA table_info(trading_transactions)")}:
            db.execute("ALTER TABLE trading_transactions ADD COLUMN broker TEXT NOT NULL DEFAULT 'Fidelity'")
        db.execute("CREATE INDEX IF NOT EXISTS trading_account_date ON trading_transactions(account, trade_date, symbol)")
        insert_sql = f"INSERT INTO trading_transactions(account,fingerprint,occurrence,{COLUMNS},broker)"
        placeholders = ",".join(["?"] * 17)
        original_count = len(records)
        if broker in ("Fidelity", "Fidelity IRA") and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cash_manual_archived_identity'"
        ).fetchone():
            # A confirmed duplicate must not reappear on overlapping imports.
            archived = {(a, f, o): only_processing for a, f, o, only_processing in db.execute(
                "SELECT account, fingerprint, occurrence, processing_only FROM cash_manual_archived_identity"
            )}
            def completed(record):
                if str(record[14]).strip().casefold() == "processing":
                    return False
                if record[15]:
                    return True
                try:
                    return custom_csv_decimal(str(record[14]), "dot").is_finite()
                except (ValueError, InvalidOperation):
                    return False
            records = [record for record in records
                       if (record[0], record[1].removeprefix("ira:"), record[2]) not in archived
                       or (archived[(record[0], record[1].removeprefix("ira:"), record[2])]
                           and completed(record))]
        before_insert = db.total_changes
        if broker in ("Fidelity", "Fidelity IRA"):
            # Both import formats hash the same economic fields. Match the
            # legacy prefix as well as the unprefixed fingerprint, per account
            # and occurrence. Do not rewrite existing transaction identities.
            identities = [(record[0], record[1].removeprefix("ira:"),
                           "ira:" + record[1].removeprefix("ira:"), record[2])
                          for record in records]
            db.executemany(
                f"{insert_sql} SELECT {placeholders} WHERE NOT EXISTS ("
                "SELECT 1 FROM trading_transactions WHERE account=? AND fingerprint IN (?,?) "
                "AND occurrence=? AND broker IN ('Fidelity','Fidelity IRA')) "
                "ON CONFLICT(account,fingerprint,occurrence) DO NOTHING",
                (record + identity for record, identity in zip(records, identities)),
            )
            inserted = db.total_changes - before_insert
            # An overlapping export may supply a previously missing balance
            # or settlement date. Fill only missing metadata, never change notes.
            db.executemany(
                "UPDATE trading_transactions SET cash_balance=COALESCE(NULLIF(cash_balance,''),?), "
                "settlement_date=COALESCE(NULLIF(settlement_date,''),?) "
                "WHERE account=? AND fingerprint IN (?,?) AND occurrence=? "
                "AND broker IN ('Fidelity','Fidelity IRA') "
                "AND ((COALESCE(cash_balance,'')='' AND ?<>'') OR "
                "(COALESCE(settlement_date,'')='' AND ?<>''))",
                ((record[14], record[15], *identity, record[14], record[15])
                 for record, identity in zip(records, identities)),
            )
        else:
            db.executemany(f"{insert_sql} VALUES ({placeholders}) ON CONFLICT(account,fingerprint,occurrence) DO NOTHING", records)
            inserted = db.total_changes - before_insert
        return {"added": inserted, "skipped": original_count - inserted}


def trade_kind(action, symbol, description):
    option = re.search(r"\d{6}([CP])\d", symbol or "", re.I)
    words = f"{action} {description or ''}"
    call = option[1].upper() == "C" if option else bool(re.search(r"\bCALL\b", words, re.I))
    bought = re.search(r"\b(buy|bought|purchase|purchased)\b", action, re.I)
    sold = re.search(r"\b(sell|sold|sale)\b", action, re.I)
    if call and bought:
        return "call_buy"
    if call and sold and re.search(r"\b(close|closing)\b", action, re.I):
        return "call_sell"
    if call and sold and re.search(r"\b(open|opening)\b", action, re.I):
        return "call_write"
    if not call and not option and not re.search(r"\b(call|put)\b", description or "", re.I):
        if bought or re.search(r"\breinvest\w*", action, re.I):
            return "stock_buy"
        if sold:
            return "stock_sell"


CASH_ACTIVITY_TYPES = (
    "Deposits", "Withdrawals", "Normal distributions", "Transfers in", "Transfers out",
    "Federal taxes withheld or paid", "Dividends", "Interest earned", "Margin interest",
    "Interest", "Bill payments", "Cash advances", "Fees", "Other activity",
)


def cash_activity_type(action, symbol, description, amount):
    action = (action or "").upper()
    description = (description or "").upper()
    if (trade_kind(action, symbol, description)
            or re.search(r"\b(BUY|BOUGHT|SELL|SOLD|PURCHASE|PURCHASED|SALE|REINVEST\w*|ASSIGN\w*|EXERCIS\w*|EXPIR\w*|SPLIT|MERGER|SPIN.?OFF|SYMBOL CHANGE|SECURITIES? (?:RECEIVED|DELIVERED)|SHARES? (?:RECEIVED|DELIVERED))\b", action)):
        return None
    details = f"{action} {description}"
    if re.search(r"\b(FEDERAL|FED|IRS)\b", details) and re.search(r"\b(TAX\w*|WITHH\w*)\b", details):
        return "Federal taxes withheld or paid"
    if re.search(r"\bNORMAL\s+DIST(?:R(?:IBUTIONS?)?)?\b", action):
        return "Normal distributions"
    if re.search(r"\bDIV(?:IDEND)?S?\b", action):
        return "Dividends"
    if re.search(r"\bMARGIN\s+INTEREST\b", action):
        return "Margin interest"
    if re.search(r"\b(INTEREST|INT)\b", action):
        if re.search(r"\bINTEREST\s+(EARNED|CREDITED|RECEIVED)\b", action) or (amount is not None and amount > 0):
            return "Interest earned"
        return "Interest"
    if re.search(r"\bBILL[ -]?PAY(?:MENTS?)?\b", action):
        return "Bill payments"
    if re.search(r"\bCASH[ -]+ADVANCES?\b", action):
        return "Cash advances"
    if re.search(r"\b(FEE|FEES|CHARGE|CHARGES)\b", action):
        return "Fees"
    if re.search(r"\b(TRANSFER\w*|JOURNAL\w*|XFER)\b", action):
        if symbol and not amount:
            return None
        if amount is not None and amount != 0:
            return "Transfers in" if amount > 0 else "Transfers out"
        if re.search(r"\b(IN|RECEIVED|FROM)\b", action):
            return "Transfers in"
        if re.search(r"\b(OUT|SENT|TO)\b", action):
            return "Transfers out"
    if re.search(r"\b(DEPOSIT\w*|CONTRIBUTION\w*|DIRECT CREDIT)\b", action):
        return "Deposits"
    if re.search(r"\b(WITHDRAW\w*|DIRECT DEBIT|CHECK PAID)\b", action):
        return "Withdrawals"
    if re.search(r"\b(ACH|EFT|WIRE)\b", action) and amount:
        return "Deposits" if amount > 0 else "Withdrawals"
    if amount is not None or not symbol:
        return "Other activity"
    return None


class CashTransactionKey(BaseModel):
    account: str
    fingerprint: str
    occurrence: int


class CashTransactionNote(CashTransactionKey):
    note: str = Field(max_length=30)


class CashTransactionBulkNote(BaseModel):
    transactions: list[CashTransactionKey] = Field(min_length=1)
    note: str = Field(max_length=30)


def cash_description(description, note):
    return " · ".join(value for value in (description, note) if value) if note else description


def cash_activity_groups(rows):
    groups = {kind: [] for kind in CASH_ACTIVITY_TYPES}
    totals = dict.fromkeys(CASH_ACTIVITY_TYPES, Decimal(0))
    for date, action, symbol, description, raw_amount, *identity in rows:
        amount = Decimal(str(raw_amount)) if raw_amount not in (None, "") else None
        kind = cash_activity_type(action, symbol, description, amount)
        if kind is None:
            continue
        entry = {"date": date, "action": action, "symbol": symbol, "description": description,
                 "amount": str(amount) if amount is not None else None}
        if identity:
            entry["account"] = account_display(identity[0])
        if len(identity) == 4:
            account, fingerprint, occurrence, note = identity
            entry.update(description=cash_description(description, note), original_description=description, note=note or "",
                         transaction={"account": account, "fingerprint": fingerprint, "occurrence": occurrence})
        groups[kind].append(entry)
        if amount is not None:
            totals[kind] += amount
    return [{"type": kind, "rows": items, "subtotal": str(totals[kind])}
            for kind, items in groups.items() if items]


def balance_supports_separate_occurrences(entries, amount):
    """Conservative evidence of separate movements, not proof or deletion."""
    if amount is None or not amount or len(entries) < 2:
        return False
    if (len({e["format"] for e in entries}) != 1
            or len({e["fingerprint"] for e in entries}) != 1):
        return False
    try:
        occurrences = sorted(int(e["occurrence"]) for e in entries)
        if occurrences != list(range(occurrences[0], occurrences[0] + len(entries))):
            return False
        balances = sorted(custom_csv_decimal(str(e["cash_balance"]), "dot") for e in entries)
        return all(after - before == abs(amount) for before, after in zip(balances, balances[1:]))
    except (ValueError, TypeError, InvalidOperation):
        return False


def cash_duplicate_candidates(rows, db=None):
    """Identify possible duplicate cash entries, without modifying counts or history."""
    buckets = {}
    for day, action, symbol, description, raw_amount, account, fingerprint, occurrence, note, broker, account_type, balance, settlement in rows:
        amount = Decimal(str(raw_amount)) if raw_amount not in (None, "") else None
        if cash_activity_type(action, symbol, description, amount) is None:
            continue
        # Keep accounts, signed amounts and descriptions distinct. Identical
        # fills or withdrawals may be genuine, even within one account.
        key = (account, day, action, symbol, description, amount)
        buckets.setdefault(key, []).append({
            "format": broker, "occurrence": occurrence,
            "fingerprint": fingerprint,
            "account_type": account_type, "cash_balance": balance,
            "settlement_date": settlement, "note": note or "",
        })
    result = []
    decisions = {}
    if db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cash_review_decisions'").fetchone():
        decisions = dict(db.execute("SELECT revision, decision FROM cash_review_decisions"))
    for (account, day, action, symbol, description, amount), entries in buckets.items():
        if len(entries) < 2:
            continue
        formats = {entry["format"] for entry in entries}
        entries.sort(key=lambda e: (e["fingerprint"] or "", e["occurrence"]))
        revision = hashlib.sha256(json.dumps([account, day, action, symbol, description, str(amount), entries],
                                            sort_keys=True, default=str).encode()).hexdigest()
        supported = balance_supports_separate_occurrences(entries, amount)
        # Manual archival is deliberately limited to an exact two-occurrence
        # Fidelity group without conflicting source metadata.
        manual = (not supported and len(entries) == 2 and len(formats) == 1
                  and formats.issubset({"Fidelity", "Fidelity IRA"})
                  and entries[0]["fingerprint"] == entries[1]["fingerprint"]
                  and bool(re.fullmatch(r"(?:ira:)?[0-9a-f]{64}", entries[0]["fingerprint"] or ""))
                  and entries[0]["occurrence"] == 1 and entries[1]["occurrence"] == 2
                  and all(not a or not b or a == b for a,b in
                          ((entries[0][key], entries[1][key]) for key in
                           ("account_type", "cash_balance", "settlement_date", "note"))))
        result.append({
            "revision": revision, "account_id": account,
            "decision": decisions.get(revision), "manual_reconcile": manual,
            "archive_processing": manual and all(str(e["cash_balance"]).strip().casefold() == "processing"
                                                 and not e["settlement_date"] for e in entries),
            "account": account_display(account), "date": day, "action": action,
            "symbol": symbol, "description": description,
            "amount": str(amount) if amount is not None else None,
            "multiple_formats": len(formats) > 1,
            "balance_supported": supported,
            "entries": entries,
        })
    return result


class CashReviewRequest(BaseModel):
    accounts: list[str] = Field(min_length=1, max_length=100)
    year: int = Field(ge=0, le=9999)
    revision: str = Field(min_length=64, max_length=64)
    decision: Literal["keep", "archive", "archive_processing", "defer"]


def cash_review_source(db, accounts, year, broker=""):
    columns = {column[1] for column in db.execute("PRAGMA table_info(trading_transactions)")}
    if not columns or not accounts:
        return []
    broker_column = "broker" if "broker" in columns else "'Fidelity'"
    filters = ["account IN (" + ",".join("?" for _ in accounts) + ")"]
    values = list(accounts)
    if broker:
        filters.append(f"{broker_column}=?")
        values.append(broker)
    if year:
        filters.append("substr(trade_date,1,4)=?")
        values.append(f"{year:04d}")
    note_column = "cash_note" if "cash_note" in columns else "NULL"
    audit_columns = ", ".join(name if name in columns else "NULL"
                              for name in ("account_type", "cash_balance", "settlement_date"))
    return db.execute(
        "SELECT trade_date, action, symbol, description, amount, account, "
        f"fingerprint, occurrence, {note_column}, {broker_column}, {audit_columns} FROM trading_transactions "
        f"WHERE {' AND '.join(filters)} ORDER BY trade_date, rowid", values
    ).fetchall()


def resolve_cash_review(db, accounts, year, revision, decision):
    groups = cash_duplicate_candidates(cash_review_source(db, accounts, year), db)
    group = next((g for g in groups if g["revision"] == revision), None)
    if group is None or group["balance_supported"]:
        raise HTTPException(409, "Group changed or is balance-supported. Reopen the report.")
    if group["multiple_formats"]:
        raise HTTPException(409, "Use the exact cross-format reconciliation or review conflicting source records.")
    if decision == "archive" and not group["manual_reconcile"]:
        raise HTTPException(409, "This group is not eligible for safe manual archival.")
    if decision == "archive_processing" and not group["archive_processing"]:
        raise HTTPException(409, "Only two matching processing entries without settlement dates can be archived together.")
    db.execute("""CREATE TABLE IF NOT EXISTS cash_review_decisions (
        revision TEXT PRIMARY KEY, decision TEXT NOT NULL,
        group_original TEXT NOT NULL, decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    if decision in ("archive", "archive_processing"):
        account = group["account_id"]
        colnames = [r[1] for r in db.execute("PRAGMA table_info(trading_transactions)")]
        originals = []
        for entry in group["entries"]:
            row = db.execute("SELECT * FROM trading_transactions WHERE account=? AND fingerprint=? AND occurrence=?",
                             (account, entry["fingerprint"], entry["occurrence"])).fetchone()
            if row is None:
                raise HTTPException(409, "Transaction changed. Reopen the report.")
            originals.append(dict(zip(colnames, row)))
        keep, duplicate = originals
        if any(keep.get(field) != duplicate.get(field) for field in COLUMNS.split(",")[:11]):
            raise HTTPException(409, "Economic fields differ; no records have been changed.")
        db.execute("""CREATE TABLE IF NOT EXISTS fidelity_duplicate_archive (
            id INTEGER PRIMARY KEY, archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            account TEXT NOT NULL, fingerprint TEXT NOT NULL, occurrence INTEGER NOT NULL,
            retained_original TEXT NOT NULL, duplicate_original TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS cash_manual_archived_identity (
            account TEXT NOT NULL, fingerprint TEXT NOT NULL, occurrence INTEGER NOT NULL,
            processing_only INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(account, fingerprint, occurrence)
        )""")
        if decision == "archive_processing":
            # These are obsolete provisional rows, not duplicates of one another.
            # Preserve both originals and suppress only Processing imports; a
            # later completed payment with the same fingerprint may be imported.
            for original in originals:
                db.execute("INSERT INTO fidelity_duplicate_archive(account,fingerprint,occurrence,retained_original,duplicate_original) VALUES (?,?,?,?,?)",
                           (account, original["fingerprint"], original["occurrence"],
                            json.dumps({"trade_date": original["trade_date"], "retained": False, "reason": "obsolete processing entry"}),
                            json.dumps(original, sort_keys=True, default=str)))
                db.execute("INSERT INTO cash_manual_archived_identity VALUES (?,?,?,1) ON CONFLICT DO NOTHING",
                           (account, original["fingerprint"].removeprefix("ira:"), original["occurrence"]))
                removed = db.execute("DELETE FROM trading_transactions WHERE account=? AND fingerprint=? AND occurrence=?",
                                     (account, original["fingerprint"], original["occurrence"]))
                if removed.rowcount != 1:
                    raise HTTPException(409, "Transaction changed; no reconciliation committed.")
        else:
            db.execute("INSERT INTO fidelity_duplicate_archive(account,fingerprint,occurrence,retained_original,duplicate_original) VALUES (?,?,?,?,?)",
                       (account, keep["fingerprint"], keep["occurrence"], json.dumps(keep, sort_keys=True, default=str),
                        json.dumps(duplicate, sort_keys=True, default=str)))
            db.execute("INSERT INTO cash_manual_archived_identity VALUES (?,?,?,0) ON CONFLICT(account,fingerprint,occurrence) DO UPDATE SET processing_only=0",
                       (account, duplicate["fingerprint"].removeprefix("ira:"), duplicate["occurrence"]))
            for field in ("cash_note", "cash_balance", "settlement_date"):
                if field in keep and not keep[field] and duplicate.get(field):
                    db.execute(f"UPDATE trading_transactions SET {field}=? WHERE account=? AND fingerprint=? AND occurrence=?",
                               (duplicate[field], account, keep["fingerprint"], keep["occurrence"]))
            removed = db.execute("DELETE FROM trading_transactions WHERE account=? AND fingerprint=? AND occurrence=?",
                                 (account, duplicate["fingerprint"], duplicate["occurrence"]))
            if removed.rowcount != 1:
                raise HTTPException(409, "Transaction changed; no reconciliation committed.")
    db.execute("""INSERT INTO cash_review_decisions(revision,decision,group_original) VALUES (?,?,?)
        ON CONFLICT(revision) DO UPDATE SET decision=excluded.decision, group_original=excluded.group_original,
        decided_at=CURRENT_TIMESTAMP""", (revision, decision, json.dumps(group, sort_keys=True, default=str)))
    return {"decision": decision, "archived": 2 if decision == "archive_processing" else int(decision == "archive")}


class FidelityReconciliationRequest(BaseModel):
    accounts: list[str] = Field(min_length=1, max_length=100)
    year: int = Field(ge=0, le=9999)
    revision: str = Field(min_length=64, max_length=64)


def fidelity_duplicate_plan(db, accounts, year):
    """Match only exact cross-format identities, never amount/date lookalikes."""
    columns = [r[1] for r in db.execute("PRAGMA table_info(trading_transactions)")]
    required = {"account", "fingerprint", "occurrence", "broker", *COLUMNS.split(",")}
    pairs, blocked = [], 0
    if accounts and required.issubset(columns):
        names = columns
        def qualified(alias, name):
            return alias + '."' + name.replace('"', '""') + '"'
        fields = ",".join(qualified("f", name) for name in names)
        ira_fields = ",".join(qualified("i", name) for name in names)
        placeholders = ",".join("?" for _ in accounts)
        query = (
            f"SELECT {fields},{ira_fields} FROM trading_transactions f "
            "JOIN trading_transactions i ON i.account=f.account AND i.occurrence=f.occurrence "
            "AND i.fingerprint='ira:' || f.fingerprint "
            "WHERE f.broker='Fidelity' AND i.broker='Fidelity IRA' "
            f"AND f.account IN ({placeholders}) AND length(f.fingerprint)=64 "
        )
        values = list(accounts)
        if year:
            query += "AND substr(f.trade_date,1,4)=? "
            values.append(f"{year:04d}")
        query += "ORDER BY f.account,f.fingerprint,f.occurrence"
        for row in db.execute(query, values):
            keep, duplicate = (dict(zip(names, row[:len(names)])), dict(zip(names, row[len(names):])))
            economic_fields = COLUMNS.split(",")[:11]
            if (not re.fullmatch(r"[0-9a-f]{64}", keep["fingerprint"])
                    or any(keep[name] != duplicate[name] for name in economic_fields)
                    or any(keep.get(name) and duplicate.get(name) and keep[name] != duplicate[name]
                           for name in ("cash_note", "cash_balance", "settlement_date"))):
                blocked += 1
                continue
            pairs.append((keep, duplicate))
    revision = hashlib.sha256(json.dumps([pairs, blocked], sort_keys=True, default=str).encode()).hexdigest()
    cash_count = sum(cash_activity_type(keep["action"], keep["symbol"], keep["description"],
                     Decimal(str(keep["amount"])) if keep["amount"] not in ("", None) else None) is not None
                     for keep, _ in pairs)
    archived = 0
    if accounts and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fidelity_duplicate_archive'").fetchone():
        placeholders = ",".join("?" for _ in accounts)
        query = f"SELECT count(*) FROM fidelity_duplicate_archive WHERE account IN ({placeholders})"
        values = list(accounts)
        if year:
            query += " AND substr(json_extract(retained_original,'$.trade_date'),1,4)=?"
            values.append(f"{year:04d}")
        archived = db.execute(query, values).fetchone()[0]
    return pairs, {"pairs": len(pairs), "cash_pairs": cash_count,
                   "other_pairs": len(pairs) - cash_count, "blocked": blocked,
                   "previously_archived": archived, "revision": revision}


def reconcile_fidelity_duplicates(db, accounts, year, revision):
    pairs, plan = fidelity_duplicate_plan(db, accounts, year)
    if plan["revision"] != revision:
        raise HTTPException(409, "Transactions changed. Reopen the report and review the updated reconciliation.")
    if not pairs:
        return {"archived": 0}
    db.execute("""CREATE TABLE IF NOT EXISTS fidelity_duplicate_archive (
        id INTEGER PRIMARY KEY, archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        account TEXT NOT NULL, fingerprint TEXT NOT NULL, occurrence INTEGER NOT NULL,
        retained_original TEXT NOT NULL, duplicate_original TEXT NOT NULL
    )""")
    for keep, duplicate in pairs:
        db.execute(
            "INSERT INTO fidelity_duplicate_archive(account,fingerprint,occurrence,retained_original,duplicate_original) VALUES (?,?,?,?,?)",
            (keep["account"], keep["fingerprint"], keep["occurrence"],
             json.dumps(keep, sort_keys=True, default=str), json.dumps(duplicate, sort_keys=True, default=str)),
        )
        key = (keep["account"], keep["fingerprint"], keep["occurrence"])
        for field in ("cash_note", "cash_balance", "settlement_date"):
            if field in keep and not keep[field] and duplicate.get(field):
                db.execute(f"UPDATE trading_transactions SET {field}=? WHERE account=? AND fingerprint=? AND occurrence=?",
                           (duplicate[field], *key))
        removed = db.execute(
            "DELETE FROM trading_transactions WHERE account=? AND fingerprint=? AND occurrence=? AND broker='Fidelity IRA'",
            (duplicate["account"], duplicate["fingerprint"], duplicate["occurrence"]),
        )
        if removed.rowcount != 1:
            raise HTTPException(409, "Duplicate changed. No reconciliation was committed.")
    return {"archived": len(pairs), "cash_pairs": plan["cash_pairs"], "other_pairs": plan["other_pairs"]}


def cash_activity_periods(rows, grouping):
    buckets = {}
    for row in rows:
        day = date.fromisoformat(row[0])
        if grouping == "weekly":
            period = min(52, (day - date(day.year, 1, 1)).days // 7 + 1)
            label = f"Week {period}"
        elif grouping == "monthly":
            period, label = day.month, day.strftime("%B")
        elif grouping == "annual":
            period, label = 1, ""
        else:
            period = (day.month - 1) // 3 + 1
            label = f"Q{period}"
        buckets.setdefault((day.year, period, label), []).append(row)
    result = []
    for (year, _, label), entries in sorted(buckets.items()):
        groups = cash_activity_groups(entries)
        if groups:
            result.append({
                "label": f"{label} {year}" if label else str(year),
                "groups": groups,
                "count": sum(len(group["rows"]) for group in groups),
                "subtotal": str(sum(Decimal(group["subtotal"]) for group in groups)),
            })
    return result


def order_same_day(entries):
    def action_order(entry):
        action = entry[1][1] or ""
        if re.search(r"\b(buy|bought|purchase|purchased|reinvest\w*)\b", action, re.I):
            return 0
        if re.search(r"\b(sell|sold|sale)\b", action, re.I):
            return 2
        return 1

    # Python's stable sort preserves the imported order among buys and sells.
    return sorted(entries, key=action_order)


def transaction_ticker(symbol):
    contract = re.match(r"^-?([A-Z.]+)\s*\d{6}[CP]", symbol or "", re.I)
    return contract[1] if contract else (symbol or "").split(" ")[0]


TRANSACTION_TYPES = {
    "Reinvestments": r"reinvest\w*",
    "Assignments": r"assigned|assignment",
    "Expirations": r"expired|expiration",
    "Exercises": r"exercise|exercised",
    "Buys": r"buy|bought|purchase|purchased",
    "Sells": r"sell|sold|sale",
}


def transaction_type(action):
    return next((name for name, pattern in TRANSACTION_TYPES.items()
                 if re.search(rf"\b(?:{pattern})\b", action or "", re.I)), None)


def listed_transaction_type(action, symbol):
    if not symbol and re.search(r"\b(card|debit|merchant|payment)\b", action or "", re.I):
        return None
    return transaction_type(action)


def trade_ticker_choices(db, account, year):
    if not account or not 0 <= year <= 9998:
        return []
    filters, params = [], []
    if account != "__all_income_accounts__":
        filters.append("account=?")
        params.append(account)
    if year:
        filters.append("trade_date >= ? AND trade_date < ?")
        params.extend((f"{year:04d}-01-01", f"{year + 1:04d}-01-01"))
    where = " WHERE " + " AND ".join(filters) if filters else ""
    rows = db.execute("SELECT DISTINCT symbol, action FROM trading_transactions" + where, params)
    return sorted({transaction_ticker(symbol) for symbol, action in rows if listed_transaction_type(action, symbol)} - {""}, key=str.casefold)


def trade_rows(db, account, year, summaries=None, row_ids=None, types=(), tickers=()):
    identity = ", fingerprint, occurrence" if row_ids is not None else ""
    rows = db.execute(f"""
        SELECT trade_date, action, symbol, description, quantity, price, amount{identity}
        FROM trading_transactions
        WHERE account=?
        ORDER BY trade_date, rowid
    """, (account,))
    groups = {}
    for day, action, symbol, description, quantity, price, amount, *key in rows:
        if not listed_transaction_type(action, symbol):
            continue
        ticker = transaction_ticker(symbol) or "Unspecified ticker"
        if tickers and ticker not in tickers:
            continue
        kind = trade_kind(action, symbol, description)
        if (re.search(r"\d{6}C\d", symbol or "", re.I) or re.search(r"\bCALL\b", description or "", re.I)) and re.search(r"\b(expired|expiration|assigned|assignment|exercise|exercised)\b", action, re.I):
            kind = "call_end"
        days = groups.setdefault(ticker, {})
        days.setdefault(day, []).append((kind,
                                        [day, action, symbol, quantity, price, amount], key))
    result = {}
    for ticker, days in sorted(groups.items()):
        entries = [entry for day_entries in days.values() for entry in order_same_day(day_entries)]
        visible = [(kind, row, key) for kind, row, key in entries if (not year or row[0][:4] == str(year))
                   and (not types or transaction_type(row[1]) in types)]
        if visible:
            result[ticker] = [row for _, row, _ in visible]
            if row_ids is not None:
                row_ids[ticker] = [key for _, _, key in visible]
            if summaries is not None:
                summaries[ticker] = position_summary([(kind, row) for kind, row, _ in entries if not year or row[0][:4] <= str(year)])
    return result


def position_summary(entries):
    shares = Decimal(0)
    contracts = Counter()
    seen = set()
    missing = set()
    for kind, row in entries:
        if kind is None:
            continue
        stock = kind.startswith("stock_")
        label = "Stock" if stock else "Calls"
        seen.add(label)
        if row[3] in (None, ""):
            missing.add(label)
            continue
        quantity = abs(Decimal(str(row[3])))
        if stock:
            shares += quantity if kind == "stock_buy" else -quantity
        else:
            series = (row[2] or "").strip().upper()
            if kind == "call_end":
                balance = contracts[series]
                closed = min(abs(balance), quantity)
                contracts[series] += closed if balance < 0 else -closed
            else:
                contracts[series] += quantity if kind == "call_buy" else -quantity

    lines = []
    for label, balance, unit in (("Stock", shares, "shares"), ("Calls", sum(map(abs, contracts.values())), "contracts")):
        if label not in seen:
            continue
        if label in missing:
            lines.append(f"{label}: unknown (missing quantity)")
        else:
            status = "OPEN" if balance else "CLOSED"
            lines.append(f"{label}: {balance:,f} {unit} | {status}")
    return lines


def tax_lot_ticker(symbol):
    """Return the underlying ticker for a share symbol or OCC option symbol."""
    value = (symbol or "").strip().upper().lstrip("-")
    contract = re.match(r"^([A-Z][A-Z0-9.\-]*)\s*\d{6}[CP]\d", value)
    return contract.group(1) if contract else re.split(r"\s+", value, maxsplit=1)[0]


def tax_lot_rows(db, account, year, open_only=False):
    """Match completed security lots FIFO and return Form 8949 columns."""
    rows = db.execute("""
        SELECT trade_date, action, symbol, description, quantity, amount, fingerprint, occurrence
        FROM trading_transactions WHERE account=?
        ORDER BY trade_date, rowid
    """, (account,))
    inventory = {}
    completed = []
    for day, action, symbol, description, quantity, amount, fingerprint, occurrence in rows:
        if open_only and year and day[:4] > str(year):
            break
        if not symbol or quantity in (None, ""):
            continue
        is_option = bool(re.search(r"\d{6}[CP]\d", f"{symbol} {description or ''}", re.I)
                         or re.search(r"\b(call|put)\b", description or "", re.I))
        security = symbol.strip().upper()
        is_call = bool(re.search(r"\d{6}C\d", f"{security} {description or ''}", re.I)
                       or re.search(r"\bcall\b", description or "", re.I))
        expired = bool(re.search(r"\b(expired|expiration)\b", action or "", re.I))
        assigned_call = bool(open_only and is_call and re.search(r"\b(assigned|assignment)\b", action or "", re.I))
        if not (expired or assigned_call) and not re.search(r"\b(buy|bought|sell|sold|sale|purchase|purchased|reinvest\w*)\b", action or "", re.I):
            continue
        try:
            qty = abs(Decimal(str(quantity)))
            cash = abs(Decimal(str(amount))) if amount not in (None, "") else None
        except InvalidOperation:
            continue
        if qty <= 0:
            continue
        bought = bool(re.search(r"\b(buy|bought|purchase|purchased|reinvest\w*)\b", action or "", re.I))
        lots = inventory.setdefault(security, [])
        if expired or assigned_call:
            remaining = qty
            for lot in list(lots):
                if assigned_call and lot["side"] != "short":
                    continue
                matched = min(remaining, lot["qty"])
                if matched <= 0:
                    continue
                if lot["side"] == "long":
                    basis = lot["value"] * matched / lot["qty"] if lot["value"] is not None else None
                    proceeds = Decimal(0)
                else:
                    proceeds = lot["value"] * matched / lot["qty"] if lot["value"] is not None else None
                    basis = Decimal(0)
                if not open_only and not assigned_call and (not year or day[:4] == str(year)):
                    completed.append({"description": f"{matched.normalize():f} {'contract' if lot['option'] else 'share'}{'s' if matched != 1 else ''} {security}",
                                      "contract_outcome": "expired" if lot["option"] else "",
                                      "ticker": tax_lot_ticker(security), "is_option": lot["option"] or security.startswith("-"), "acquired": lot["date"], "sold": day,
                                      "proceeds": str(proceeds.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if proceeds is not None else None,
                                      "basis": str(basis.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if basis is not None else None,
                                      "code": "", "adjustment": "",
                                      "gain": str((proceeds - basis).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if proceeds is not None and basis is not None else None,
                                      "term": holding_term(lot["date"], day)})
                lot["qty"] -= matched
                if lot["value"] is not None:
                    lot["value"] -= basis if lot["side"] == "long" else proceeds
                remaining -= matched
                if lot["qty"] == 0:
                    lots.remove(lot)
                if remaining == 0:
                    break
            continue
        remaining = qty
        close_side = "short" if bought else "long"
        while remaining > 0 and any(lot["side"] == close_side for lot in lots):
            lot = next(lot for lot in lots if lot["side"] == close_side)
            matched = min(remaining, lot["qty"])
            lot_value = lot["value"] * matched / lot["qty"] if lot["value"] is not None else None
            cash_piece = cash * matched / qty if cash is not None else None
            basis, proceeds = (lot_value, cash_piece) if lot["side"] == "long" else (cash_piece, lot_value)
            if not open_only and (not year or day[:4] == str(year)):
                completed.append({
                    "description": f"{matched.normalize():f} {'contract' if lot['option'] else 'share'}{'s' if matched != 1 else ''} {security}",
                    "contract_outcome": "assigned" if lot["option"] and re.search(r"\b(assigned|assignment)\b", action or "", re.I) else "",
                    "ticker": tax_lot_ticker(security), "is_option": lot["option"] or security.startswith("-"), "acquired": lot["date"], "sold": day,
                    "proceeds": str(proceeds.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if proceeds is not None else None,
                    "basis": str(basis.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if basis is not None else None,
                    "code": "", "adjustment": "",
                    "gain": str((proceeds - basis).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if proceeds is not None and basis is not None else None,
                    "term": holding_term(lot["date"], day),
                })
            lot["qty"] -= matched
            if lot["value"] is not None:
                lot["value"] -= lot_value
            remaining -= matched
            if lot["qty"] == 0:
                lots.remove(lot)
        if remaining > 0:
            opened_cash = cash * remaining / qty if cash is not None else None
            lots.append({"date": day, "qty": remaining, "value": opened_cash,
                         "side": "long" if bought else "short", "option": is_option, "call": is_call,
                         "source": (fingerprint, occurrence), "original_qty": qty})
    if open_only:
        as_of = f"{year}-12-31" if year else (day if 'day' in locals() else "")
        as_of_date = datetime.strptime(as_of, "%Y-%m-%d").date() if as_of else None
        grouped = {}
        for security, open_lots in inventory.items():
            ticker = tax_lot_ticker(security)
            if ticker == "FCASH":
                continue
            for lot in open_lots:
                # Calls whose OCC expiration date has passed are no longer open
                # positions, even when the broker omits a separate expiry row.
                expiration = re.search(r"(\d{6})C\d", security)
                if lot.get("call") and expiration and as_of_date:
                    try:
                        expiration_date = datetime.strptime("20" + expiration.group(1), "%Y%m%d").date()
                    except ValueError:
                        expiration_date = None
                    if expiration_date and expiration_date <= as_of_date:
                        continue
                # Keep different option contracts separate, but consolidate
                # same-security lots acquired on the same date.
                key = (ticker, lot["date"], security, lot["side"], lot["option"])
                group = grouped.setdefault(key, {"quantity": Decimal(0), "amount": Decimal(0), "known": True, "sources": [], "deletable": True})
                group["quantity"] += lot["qty"]
                group["sources"].append(lot["source"])
                group["deletable"] = group["deletable"] and lot["qty"] == lot["original_qty"]
                if lot["value"] is None:
                    group["known"] = False
                elif group["known"]:
                    group["amount"] += lot["value"]
        result = []
        for (ticker, acquired, security, side, is_option), group in grouped.items():
            qty = group["quantity"]
            value = group["amount"] if group["known"] else None
            display_value = -value if value is not None and not is_option and side == "long" else value
            amount_value = str(display_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if display_value is not None else None
            unit_value = str((display_value / (qty * 100 if is_option else qty)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)) if display_value is not None and qty else None
            result.append({"description": f"{format(qty.normalize(), ',f')} {'contract' if is_option else 'share'}{'s' if qty != 1 else ''} {security}",
                           "ticker": ticker, "side": side, "acquired": acquired,
                           "quantity": format(qty.normalize(), "f"), "amount": amount_value,
                           "unit_amount": unit_value, "amount_type": "Premium" if is_option else ("Cost" if side == "long" else "Proceeds"),
                           "term": holding_term(acquired, as_of) if as_of else "short",
                           "delete_id": deletion_id(account, group["sources"]),
                           "deletable": group["deletable"],
                           "_sources": group["sources"] })
        def open_lot_sort_key(row):
            description = row["description"]
            if " share" in description:
                return (row["ticker"], 0, row["acquired"], 0, Decimal(0), description)
            contract = re.search(r"(\\d{6})([CP])(\\d+(?:\\.\\d+)?)", description)
            if contract:
                return (row["ticker"], 1, contract.group(1), 0 if contract.group(2) == "C" else 1,
                        Decimal(contract.group(3)), description)
            return (row["ticker"], 1, "999999", 9, Decimal(0), description)
        return sorted(result, key=open_lot_sort_key)
    return sorted(completed, key=lambda row: (row["sold"], row["description"], row["acquired"]))


def holding_term(acquired, sold):
    """Classify a lot as long-term only after it has been held over one year."""
    acquired_date = datetime.strptime(acquired, "%Y-%m-%d").date()
    sold_date = datetime.strptime(sold, "%Y-%m-%d").date()
    try:
        one_year = acquired_date.replace(year=acquired_date.year + 1)
    except ValueError:  # February 29 acquisition in a non-leap year.
        one_year = acquired_date.replace(year=acquired_date.year + 1, day=28)
    return "long" if sold_date > one_year else "short"


def tax_lot_summary(lots):
    totals = {term: {"proceeds": Decimal(0), "basis": Decimal(0), "gain": Decimal(0), "count": 0}
              for term in ("short", "long")}
    for lot in lots:
        if lot.get("gain") in (None, ""):
            continue
        total = totals[lot["term"]]
        total["proceeds"] += Decimal(lot["proceeds"])
        total["basis"] += Decimal(lot["basis"])
        total["gain"] += Decimal(lot["gain"])
        total["count"] += 1
    return {term: {key: str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if key != "count" else value
                   for key, value in values.items()} for term, values in totals.items()}


def register(app, database_path):
    def report_status(db, account):
        if account == "__all_income_accounts__":
            return {"tax_status": "Mixed accounts", "funding_status": "Mixed funding"}
        if account_name(account) in ACCOUNT_TYPES:
            return account_status(account)
        if not account:
            return import_status(None)
        columns = {col[1] for col in db.execute("PRAGMA table_info(trading_transactions)")}
        if not columns:
            return import_status(None)
        broker_col = "broker" if "broker" in columns else "\'Fidelity\'"
        statuses = {status_label(import_status(row[0])) for row in db.execute(f"SELECT DISTINCT {broker_col} FROM trading_transactions WHERE account=?", (account,))}
        if len(statuses) == 1:
            tax, funding = next(iter(statuses)).split(" / ")
            return {"tax_status": tax, "funding_status": funding}
        return import_status(None)

    @app.get("/api/trade-report")
    def trade_report(account: str = "", year: int = 0, selection: bool = False, transaction_types: str = "", tickers: str = "", metadata_only: bool = False):
        types = set(transaction_types.split(",")) if transaction_types else set()
        if types - TRANSACTION_TYPES.keys():
            raise HTTPException(422, "Select valid transaction types.")
        selected_tickers = set(tickers.split(",")) if tickers else set()
        with closing(sqlite3.connect(database_path())) as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trading_transactions'").fetchone()
            if metadata_only:
                return {"tickers": trade_ticker_choices(db, account, year) if exists else []}
            if not exists:
                return {"periods": [], "groups": {}, "transaction_types": list(TRANSACTION_TYPES)}
            periods = db.execute("SELECT DISTINCT account, substr(trade_date,1,4) FROM trading_transactions ORDER BY account, 2 DESC").fetchall()
            groups, summaries, group_labels = {}, {}, {}
            all_accounts = account == "__all_income_accounts__"
            row_ids = {} if selection and not all_accounts else None
            if account and 0 <= year <= 9998:
                if all_accounts:
                    accounts = sorted({item[0] for item in periods}, key=lambda item: (account_display(item).casefold(), item))
                    for account_id in accounts:
                        account_key = hashlib.sha256(account_id.encode()).hexdigest()
                        account_summaries = {}
                        for ticker, rows in trade_rows(db, account_id, year, account_summaries, types=types, tickers=selected_tickers).items():
                            key = f"{account_key}:{ticker}"
                            groups[key] = rows
                            summaries[key] = account_summaries[ticker]
                            group_labels[key] = f"{account_display(account_id)} · {ticker}"
                else:
                    groups = trade_rows(db, account, year, summaries, row_ids, types, selected_tickers)
            return {"periods": periods, "account_labels": {p[0]: account_display(p[0]) for p in periods}, "groups": groups, "summaries": summaries, "group_labels": group_labels,
                    "transaction_types": list(TRANSACTION_TYPES), "account_status": report_status(db, account),
                    **({"row_ids": row_ids} if row_ids is not None else {})}

    def transaction_scope(db, account, ticker):
        if not account or not ticker or ticker == "Unspecified ticker":
            raise HTTPException(422, "Select one account and a named ticker.")
        columns = {col[1] for col in db.execute("PRAGMA table_info(trading_transactions)")}
        if not columns:
            return []
        if "broker" in columns and len(db.execute(
            "SELECT DISTINCT broker FROM trading_transactions WHERE account=? LIMIT 2", (account,)
        ).fetchall()) > 1:
            raise HTTPException(409, "This account ID is shared across brokerages. Use unique account IDs before removing transactions.")
        return [(fingerprint, occurrence) for fingerprint, occurrence, symbol in db.execute(
            "SELECT fingerprint, occurrence, symbol FROM trading_transactions WHERE account=? ORDER BY fingerprint, occurrence",
            (account,),
        ) if transaction_ticker(symbol) == ticker]

    def purge_snapshot(keys):
        return hashlib.sha256(json.dumps(keys).encode()).hexdigest()

    @app.get("/api/trade-report/purge-preview")
    def trade_purge_preview(account: str, ticker: str):
        with closing(sqlite3.connect(database_path())) as db, db:
            db.execute("BEGIN")
            keys = transaction_scope(db, account, ticker)
            return {"count": len(keys), "snapshot": purge_snapshot(keys)}

    @app.post("/api/trade-report/remove")
    def remove_transactions(request: Request, payload: dict):
        if request.headers.get("X-RHTC-Confirm") != "remove-transactions":
            raise HTTPException(400, "Confirm transaction removal first.")
        account, ticker = payload.get("account"), payload.get("ticker")
        operation = payload.get("operation")
        if not isinstance(account, str) or not isinstance(ticker, str) or operation not in ("delete", "purge"):
            raise HTTPException(422, "Select an account, ticker, and removal action.")
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            keys = transaction_scope(db, account, ticker)
            if operation == "purge":
                if not keys or payload.get("snapshot") != purge_snapshot(keys):
                    raise HTTPException(409, "Transactions changed. Review the purge again.")
            else:
                ids, year = payload.get("ids"), payload.get("year")
                if (not isinstance(ids, list) or not ids or type(year) is not int or not 0 <= year <= 9998
                        or any(not isinstance(key, list) or len(key) != 2 or not isinstance(key[0], str)
                               or type(key[1]) is not int for key in ids)):
                    raise HTTPException(422, "Select valid transactions from the report.")
                visible = {}
                if keys:
                    trade_rows(db, account, year, row_ids=visible)
                selected = {tuple(key) for key in ids}
                if not selected.issubset({tuple(key) for key in visible.get(ticker, [])}):
                    raise HTTPException(409, "The selection no longer matches this account, ticker and year. Refresh the report.")
                keys = selected
            db.executemany(
                "DELETE FROM trading_transactions WHERE account=? AND fingerprint=? AND occurrence=?",
                ((account, fingerprint, occurrence) for fingerprint, occurrence in keys),
            )
            return {"deleted": len(keys)}

    @app.get("/api/trade-report/pdf")
    def trade_pdf(account: str, year: int, download: bool = False, title: str = "", ticker: str = "", transaction_types: str = "", tickers: str = ""):
        report = trade_report(account, year, transaction_types=transaction_types, tickers=tickers)
        groups = report["groups"]
        if ticker:
            groups = {ticker: groups[ticker]} if ticker in groups else {}
        if not groups:
            raise HTTPException(404, "No trades match the selected filters.")
        disposition = "attachment" if download else "inline"
        filename = f"RHTC_Trade_Report_{year or 'All'}_{account}.pdf"
        return Response(build_report(account_display(account), year or "All years", groups, report["summaries"], title=title, account_classification=status_label(report["account_status"]), group_labels=report["group_labels"]), media_type="application/pdf",
                        headers={"Content-Disposition": f'{disposition}; filename="{filename}"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/api/tax-lot-report")
    def tax_lot_report(account: str = "", year: int = 0, ticker: str = "", weekly_income: bool = False, weekly_detail: bool = False, metadata_only: bool = False, grouping: str = "weekly", raw_lots: bool = False, accounts: Annotated[list[str] | None, Query()] = None):
        if accounts and (account or not weekly_income):
            raise HTTPException(422, "Select multiple accounts only for income reports, using the accounts filter.")
        with closing(sqlite3.connect(database_path())) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trading_transactions'").fetchone():
                return {"periods": [], "lots": [], "tickers": [], "summary": tax_lot_summary([])}
            periods = db.execute("SELECT DISTINCT account, substr(trade_date,1,4) FROM trading_transactions ORDER BY account, 2 DESC").fetchall()
            symbols = db.execute("SELECT DISTINCT symbol FROM trading_transactions WHERE account=? AND COALESCE(TRIM(symbol),'')<>''", (account,)).fetchall() if account else []
            tickers = sorted({value for (symbol,) in symbols if (value := tax_lot_ticker(symbol)) and re.fullmatch(r"[A-Z0-9./-]{1,16}", value)})
            if metadata_only:
                return {"periods": periods, "account_labels": {p[0]: account_display(p[0]) for p in periods}, "tickers": tickers}
            if accounts:
                if not set(accounts).issubset({p[0] for p in periods if p[0]}):
                    raise HTTPException(422, "Select valid income report accounts.")
                account_ids = sorted(set(accounts))
            elif account == "__all_income_accounts__":
                if not weekly_income:
                    raise HTTPException(422, "All accounts is available only for income reports.")
                account_ids = sorted({p[0] for p in periods if p[0]})
            else:
                account_ids = [account] if account else []
            lots = [lot for account_id in account_ids for lot in tax_lot_rows(db, account_id, year)] if 0 <= year <= 9998 else []
            status_account = account
            if accounts:
                status_account = account_ids[0] if len(account_ids) == 1 else "__all_income_accounts__"
            ticker = ticker.strip().upper()
            if ticker:
                if not re.fullmatch(r"[A-Z0-9.\-]{1,16}", ticker):
                    raise HTTPException(422, "Enter a valid ticker symbol.")
                lots = [lot for lot in lots if lot.get("ticker", "").upper() == ticker]
            if weekly_income and (account or accounts) and not raw_lots:
                if not 0 <= year <= 9998:
                    raise HTTPException(422, "Select a valid tax year or All.")
                if grouping not in INCOME_PERIOD_HEADINGS:
                    raise HTTPException(422, "Choose weekly, monthly, or quarterly.")
                rows = weekly_income_rows(
                    lots, year, include_details=weekly_detail, grouping=grouping, drill_down=weekly_detail,
                )
                row_key = "weeks" if grouping == "weekly" else "income_periods"
                return {"periods": periods, "account_labels": {p[0]: account_display(p[0]) for p in periods}, row_key: rows, "totals": weekly_income_totals(rows), "account_status": report_status(db, status_account)}
            return {"periods": periods, "account_labels": {p[0]: account_display(p[0]) for p in periods}, "lots": lots, "tickers": tickers, "summary": tax_lot_summary(lots), "account_status": report_status(db, status_account)}

    @app.get("/api/tax-lot-report/pdf")
    def tax_lot_pdf(account: str | None = None, *, year: int, ticker: str = "", weekly_income: bool = False, download: bool = False, weekly_detail: bool = False, title: str = "", grouping: str = "weekly", accounts: Annotated[list[str] | None, Query()] = None):
        if account is None and not accounts:
            raise HTTPException(422, "Select an account.")
        account = account or ""
        if weekly_income and not 0 <= year <= 9998:
            raise HTTPException(422, "Select a valid tax year or All.")
        if weekly_income and grouping not in INCOME_PERIOD_HEADINGS:
            raise HTTPException(422, "Choose weekly, monthly, or quarterly.")
        report = tax_lot_report(account, year, ticker, weekly_income=weekly_income, weekly_detail=weekly_detail, grouping=grouping, raw_lots=True, accounts=accounts)
        if not report["lots"]:
            raise HTTPException(404, "No completed tax lots for this account, ticker, and tax year.")
        disposition = "attachment" if download else "inline"
        ticker = ticker.strip().upper()
        account_label = account_display(account)
        if accounts:
            account_label = ", ".join(sorted({account_display(id) for id in accounts}, key=str.casefold))
        if weekly_income:
            account_suffix = "selected_accounts" if accounts else account
            filename = f"RHTC_{grouping.title()}_Income_{'Detail' if weekly_detail else 'Summary'}_Report_{year or 'All'}_{account_suffix}.pdf"
        else:
            ticker_suffix = f"_{ticker}" if ticker else ""
            filename = f"RHTC_Form_8949_{year or 'All'}{ticker_suffix}_{account}.pdf"
        return Response(build_tax_lot_report(account_label, year or "All years", report["lots"], ticker=ticker, weekly_income=weekly_income, weekly_detail=weekly_detail, title=title, account_classification=status_label(report["account_status"]), grouping=grouping), media_type="application/pdf",
                        headers={"Content-Disposition": f'{disposition}; filename="{filename}"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/api/federal-tax-guideline")
    def federal_tax_guideline(account: str = "", year: int = 0):
        if not account and not year:
            metadata = tax_lot_report(metadata_only=True)
            return {"periods": metadata["periods"], "account_labels": metadata.get("account_labels", {})}
        if not account or not 1 <= year <= 9998:
            raise HTTPException(422, "Select an account and one available tax year.")
        report = tax_lot_report(account, year)
        if (account, str(year)) not in report["periods"]:
            raise HTTPException(422, "Select an account and one available tax year.")
        status = report["account_status"]
        taxable = status["tax_status"] == "Taxable"
        retirement = status["tax_status"] == "Non-taxable"
        sections = [{"title": "Account and filing documents", "items": [
            "Use the broker’s final or corrected statements for the selected account and tax year.",
            "This guideline covers one account. Combine applicable amounts with your other accounts when preparing your federal return.",
        ]}]
        if taxable:
            sections.extend([
                {"title": "Reconcile closed trades", "items": [
                    f"{label}: {totals['count']} matched lots. Proceeds ${Decimal(totals['proceeds']):,.2f}, "
                    f"basis ${Decimal(totals['basis']):,.2f}, gain/loss ${Decimal(totals['gain']):,.2f}."
                    for label, totals in (("Short-term", report["summary"]["short"]),
                                          ("Long-term", report["summary"]["long"]))
                ] + [
                    "These are dashboard reconciliation totals for lots with calculated gain or loss. "
                    "Check them against Form 1099-B and the broker’s supplemental statement.",
                    "Confirm holding period, whether basis was reported to the IRS, wash-sale adjustments, "
                    "and the treatment of assigned, exercised, or expired options."
                ]},
                {"title": "Federal filing checklist", "items": [
                    "Use the selected year’s Form 8949 instructions to classify sales and determine whether any "
                    "transactions may be reported directly on Schedule D.",
                    "Carry the applicable Form 8949 totals to Schedule D. Review any capital-loss carryover separately.",
                    "Review Forms 1099-DIV and 1099-INT for income reported separately from sales. "
                    "Check whether Schedule B is required."
                ]},
            ])
        elif retirement:
            sections.append({"title": "Retirement account checklist", "items": [
                "Trades inside a tax-advantaged retirement account generally do not go on Form 8949 or Schedule D.",
                "If you received a distribution or completed a rollover or conversion, reconcile any Form 1099-R "
                "with the account records. Review Form 8606 if you have nondeductible IRA basis or a reportable conversion."
            ]})
        else:
            sections.append({"title": "Confirm account treatment", "items": [
                "Confirm whether the account is taxable or tax-advantaged and who files the return before using trading "
                "activity as a filing input. Use the broker’s annual statements to identify which forms apply."
            ]})
        if account_name(account) == "Fidelity IRA":
            sections.extend([
                {"title": "Fidelity IRA reconciliation notes", "items": [
                    f"Reconcile {year} IRA contributions and rollovers to Fidelity’s account records and Form 5498 "
                    "when available. Use the tax year designated for each contribution.",
                    "For withdrawals, rollovers, or conversions, compare the gross distribution, reported taxable "
                    "amount, withholding, and distribution code on any Form 1099-R with Fidelity’s records and "
                    "the receiving account’s confirmation, if applicable.",
                    "For a traditional IRA with nondeductible basis or a reportable conversion, review Form 8606 "
                    "and gather prior basis records and year-end values for all applicable traditional, SEP, and SIMPLE IRAs.",
                    "Use closed trades inside the IRA to reconcile account activity. Trades inside the IRA "
                    "generally do not go on Form 8949 or Schedule D.",
                ]},
                {"title": "Documents to gather", "items": [
                    f"Fidelity’s {year} IRA year-end statement and contribution, distribution, and transfer history.",
                    f"Any final or corrected {year} Forms 1099-R and 5498, plus rollover or conversion confirmations "
                    "from the sending and receiving accounts, as applicable.",
                    "Prior Forms 8606 and other records of nondeductible basis, if applicable.",
                    "When sharing documents for reconciliation, you can redact your Social Security number and full "
                    "account number. Keep transaction dates, amounts, and tax reporting boxes visible.",
                ]},
            ])
        if account_name(account) == "Fidelity Brokerage":
            totals = report["summary"].values()
            net = sum((Decimal(term["gain"]) for term in totals), Decimal(0))
            count = sum(term["count"] for term in totals)
            result = "gain" if net > 0 else "loss" if net < 0 else "gain or loss"
            sections.append({"title": "Fidelity Brokerage reconciliation notes", "items": [
                f"Dashboard starting point for {year}: net capital {result} of ${abs(net):,.2f} across "
                f"{count:,} matched lots with calculated gain or loss. Reconcile this amount against the broker’s records.",
                "Check holding periods, reported basis, wash-sale adjustments, and option treatment before drafting "
                "a Form 8949 and Schedule D worksheet. Reconcile dividends and interest and check whether Schedule B applies.",
            ]})
            sections.append({"title": "Documents to gather", "items": [
                f"Fidelity’s final or corrected {year} consolidated Form 1099, including Form 1099-B, supplemental "
                "lot details, and any Forms 1099-DIV and 1099-INT.",
                f"The dashboard’s {year} Form 8949 Tax Lots export. Use CSV if available, or the PDF.",
                f"For a return-wide worksheet, gather tax statements from other applicable accounts and your "
                f"{year - 1} capital-loss carryover worksheet, if available.",
                "When sharing documents for reconciliation, you can redact your Social Security number and full "
                "account number. Keep transaction dates, amounts, and tax reporting boxes visible.",
            ]})
        if account_name(account) == "Schwab PRCA":
            sections.extend([
                {"title": "Schwab PCRA reconciliation notes", "items": [
                    f"Reconcile {year} Schwab PCRA cash and positions to the Schwab year-end statement "
                    "and the employer plan recordkeeper’s statement.",
                    "Match transfers between the PCRA and the parent plan on both statements. "
                    "Check the recordkeeper’s records to distinguish internal transfers from distributions or rollovers.",
                    "For any distribution or rollover, reconcile the gross amount, taxable amount, federal withholding, "
                    "and distribution code on Form 1099-R against the plan records. Check receiving-account records for rollovers.",
                    "Use closed trades inside the PCRA to reconcile account activity. Trades inside a "
                    "tax-advantaged retirement plan generally do not go on Form 8949 or Schedule D.",
                ]},
                {"title": "Documents to gather", "items": [
                    f"Schwab’s {year} PCRA year-end statement and transaction history, including transfers and fees.",
                    f"The employer plan recordkeeper’s {year} statement and any distribution or rollover confirmations.",
                    f"Any final or corrected {year} Form 1099-R from the plan or its payer. For a rollover, "
                    "include the receiving plan confirmation or the receiving IRA’s Form 5498 if applicable and available.",
                    "When sharing documents for reconciliation, you can redact your Social Security number and full "
                    "account number. Keep transaction dates, amounts, and tax reporting boxes visible.",
                ]},
            ])
        sections.append({"title": "IRS references", "items": [
            f"Prior-year forms and instructions for {year}: https://www.irs.gov/prior-year-forms-and-instructions",
            *([
                "Form 8949: https://www.irs.gov/forms-pubs/about-form-8949",
                "Schedule D: https://www.irs.gov/forms-pubs/about-schedule-d-form-1040",
            ] if taxable else [
                "Form 1099-R: https://www.irs.gov/forms-pubs/about-form-1099-r",
                "Form 8606: https://www.irs.gov/forms-pubs/about-form-8606",
            ] if retirement else []),
        ]})
        return {"classification": status_label(status), "sections": sections}

    @app.get("/api/federal-tax-guideline/pdf")
    def federal_tax_guideline_pdf(account: str, year: int = Query(gt=0), download: bool = False):
        report = federal_tax_guideline(account, year)
        pdf = build_federal_tax_guideline(account_display(account), year, report)
        disposition = "attachment" if download else "inline"
        return Response(pdf, media_type="application/pdf", headers={
            "Content-Disposition": f'{disposition}; filename="RHTC_Federal_Tax_Filing_Guideline_{year}.pdf"',
            "Cache-Control": "private, no-store",
        })

    @app.get("/api/open-tax-lot-report")
    def open_tax_lot_report(account: str = "", year: int = 0):
        with closing(sqlite3.connect(database_path())) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trading_transactions'").fetchone():
                return {"periods": [], "lots": []}
            bounds = db.execute("SELECT account, MIN(substr(trade_date,1,4)), MAX(substr(trade_date,1,4)) FROM trading_transactions GROUP BY account ORDER BY account").fetchall()
            periods = [(account_id, str(period_year)) for account_id, first, last in bounds
                       for period_year in range(int(last), int(first) - 1, -1)]
            lots = guarded_open_lots(db, account, year, tax_lot_rows) if account and 0 <= year <= 9998 else []
            return {"periods": periods, "account_labels": {p[0]: account_display(p[0]) for p in periods}, "lots": [{k: v for k, v in lot.items() if k != "_sources"} for lot in lots], "account_status": report_status(db, account)}

    @app.post("/api/open-tax-lot-report/delete")
    def delete_open_tax_lots(payload: dict):
        account = payload.get("account")
        ids = payload.get("ids")
        if not isinstance(account, str) or not account or (type(payload.get("year")) is not int or not 0 <= payload["year"] <= 9998) or not isinstance(ids, list) or not ids or len(ids) > 1000 or any(not isinstance(i, str) or not re.fullmatch(r"[a-f0-9]{64}", i) for i in ids):
            raise HTTPException(422, "Select valid open lots from the report.")
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            deleted_count = delete_guarded_lots(db, account, payload["year"], ids, tax_lot_rows)
        return {"deleted_count": deleted_count}

    @app.get("/api/open-tax-lot-report/pdf")
    def open_tax_lot_pdf(account: str, year: int, download: bool = False, title: str = ""):
        report = open_tax_lot_report(account, year)
        if not report["lots"]:
            raise HTTPException(404, "No open tax lots for this account as of the selected year end.")
        disposition = "attachment" if download else "inline"
        filename = f"RHTC_Open_Tax_Lots_{year or 'Latest'}_{account}.pdf"
        return Response(build_open_tax_lot_report(account_display(account), year or "Latest available", report["lots"], title=title, account_classification=status_label(report["account_status"])), media_type="application/pdf",
                        headers={"Content-Disposition": f'{disposition}; filename="{filename}"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/api/cash-activity-report")
    def cash_activity_report(broker: str = "", account: str = "", year: int | None = None,
                             accounts: Annotated[list[str] | None, Query()] = None,
                             grouping: Literal["weekly", "monthly", "quarterly", "annual"] | None = None,
                             no_notes: bool = False, note_query: str = ""):
        selected = list(dict.fromkeys(accounts or ([account] if account else [])))
        if (accounts and year is None) or (year is not None and not 0 <= year <= 9999):
            raise HTTPException(422, "Choose a tax year.")
        with closing(sqlite3.connect(database_path(), timeout=20)) as db:
            if broker and not known_format(db, broker):
                raise HTTPException(422, "Choose an account type.")
            columns = {column[1] for column in db.execute("PRAGMA table_info(trading_transactions)")}
            if not columns:
                return {"accounts": [], "periods": [], "groups": [], "activity_periods": [], "duplicate_candidates": []}
            broker_column = "broker" if "broker" in columns else "'Fidelity'"
            legacy_accounts = db.execute(
                f"SELECT DISTINCT {broker_column}, account FROM trading_transactions ORDER BY 1, 2"
            ).fetchall()
            periods = db.execute(
                "SELECT DISTINCT account, CAST(substr(trade_date, 1, 4) AS INTEGER) "
                "FROM trading_transactions WHERE length(trade_date) >= 10 ORDER BY 1, 2 DESC"
            ).fetchall()
            groups = []
            activity_periods = []
            duplicate_candidates = []
            reconciliation = fidelity_duplicate_plan(db, selected, year)[1] if selected and not broker else None
            if selected:
                source_rows = cash_review_source(db, selected, year, broker)
                duplicate_candidates = cash_duplicate_candidates(source_rows, db)
                entries = [row[:9] for row in source_rows]
                query = note_query.strip().casefold()
                if no_notes:
                    entries = [entry for entry in entries if not (entry[-1] or "").strip()]
                elif query:
                    entries = [entry for entry in entries if query in (entry[-1] or "").casefold()]
                groups = cash_activity_groups(entries)
                if grouping:
                    activity_periods = cash_activity_periods(entries, grouping)
            return {"accounts": legacy_accounts, "periods": periods,
                    "account_labels": {account_id: account_display(account_id) for _, account_id in legacy_accounts},
                    "groups": groups, "activity_periods": activity_periods, "duplicate_candidates": duplicate_candidates,
                    "reconciliation": reconciliation, "account_status": import_status(broker, account)}

    @app.post("/api/cash-activity-report/reconcile-duplicates")
    def reconcile_duplicates(data: FidelityReconciliationRequest, request: Request):
        if request.headers.get("X-RHTC-Confirm") != "archive-fidelity-duplicates":
            raise HTTPException(400, "Confirm duplicate reconciliation first.")
        accounts = list(dict.fromkeys(data.accounts))
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return reconcile_fidelity_duplicates(db, accounts, data.year, data.revision)

    @app.post("/api/cash-activity-report/review-group")
    def review_cash_group(data: CashReviewRequest, request: Request):
        if request.headers.get("X-RHTC-Confirm") != "review-cash-group":
            raise HTTPException(400, "Confirm the review decision first.")
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return resolve_cash_review(db, list(dict.fromkeys(data.accounts)), data.year,
                                       data.revision, data.decision)

    def write_cash_transaction_notes(transactions, note):
        if any(ord(character) < 32 for character in note):
            raise HTTPException(422, "Enter a single-line note.")
        keys = dict.fromkeys((entry.account, entry.fingerprint, entry.occurrence) for entry in transactions)
        updated = []
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            columns = {column[1] for column in db.execute("PRAGMA table_info(trading_transactions)")}
            if not columns:
                raise HTTPException(404, "Cash transaction not found.")
            if "cash_note" not in columns:
                db.execute("ALTER TABLE trading_transactions ADD COLUMN cash_note TEXT")
            for key in keys:
                row = db.execute(
                    "SELECT action, symbol, description, amount FROM trading_transactions "
                    "WHERE account=? AND fingerprint=? AND occurrence=?", key,
                ).fetchone()
                if row is None:
                    raise HTTPException(404, "Cash transaction not found.")
                action, symbol, description, amount = row
                amount = Decimal(str(amount)) if amount not in (None, "") else None
                if cash_activity_type(action, symbol, description, amount) is None:
                    raise HTTPException(404, "Cash transaction not found.")
                db.execute(
                    "UPDATE trading_transactions SET cash_note=? WHERE account=? AND fingerprint=? AND occurrence=?",
                    (note or None, *key),
                )
                updated.append({"note": note, "description": cash_description(description, note)})
        return updated

    @app.put("/api/cash-activity-report/note")
    def save_cash_transaction_note(data: CashTransactionNote):
        return write_cash_transaction_notes([data], data.note.strip())[0]

    @app.put("/api/cash-activity-report/notes")
    def save_cash_transaction_notes(data: CashTransactionBulkNote):
        note = data.note.strip()
        if not note:
            raise HTTPException(422, "Enter a note for the selected transactions.")
        return {"updated": write_cash_transaction_notes(data.transactions, note)}

    @app.get("/api/cash-activity-report/pdf")
    def cash_activity_pdf(broker: str = "", account: str = "", download: bool = False, title: str = "",
                          year: int | None = None, accounts: Annotated[list[str] | None, Query()] = None,
                             grouping: Literal["weekly", "monthly", "quarterly", "annual"] | None = None,
                             no_notes: bool = False, note_query: str = "", show_details: bool = True):
        report = cash_activity_report(broker, account, year, accounts, grouping, no_notes, note_query)
        groups = report["groups"]
        if not groups:
            raise HTTPException(404, "No cash activity for the selected accounts and year.")
        disposition = "attachment" if download else "inline"
        labels = ", ".join(account_display(id) for id in dict.fromkeys(accounts or [account]))
        classification = status_label(import_status(broker, account)) if broker and account else ""
        return Response(build_cash_activity_report(broker, labels, groups, title=title,
                                                   account_classification=classification, year=year or 0,
                                                   show_account=len(set(accounts or [])) > 1,
                                                   activity_periods=report["activity_periods"], grouping=grouping, show_details=show_details,
                                                   duplicate_candidate_count=sum(not group["balance_supported"] and group["decision"] != "keep" for group in report["duplicate_candidates"])), media_type="application/pdf",
                        headers={"Content-Disposition": f'{disposition}; filename="RHTC_Cash_Activity_Report.pdf"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/trading-import", response_class=HTMLResponse)
    def trading_import_page(title: str = ""):
        return PAGE.replace("Import CSV files", escape(title.strip()[:300] or "Import CSV files"))

    def transaction_count(db, broker, account):
        if not known_format(db, broker) or not re.fullmatch(r"[A-Z0-9_-]{1,40}", account):
            raise HTTPException(422, "Choose a file format and enter an account ID.")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trading_transactions'").fetchone()
        if not exists:
            return 0
        if "broker" not in {col[1] for col in db.execute("PRAGMA table_info(trading_transactions)")}:
            db.execute("ALTER TABLE trading_transactions ADD COLUMN broker TEXT NOT NULL DEFAULT 'Fidelity'")
        return db.execute("SELECT COUNT(*) FROM trading_transactions WHERE broker=? AND account=?", (broker, account)).fetchone()[0]

    @app.get("/api/trading-import/formats")
    def list_transaction_formats():
        with closing(sqlite3.connect(database_path(), timeout=20)) as db:
            custom_format_table(db)
            return {"formats": [row[0] for row in db.execute("SELECT name FROM trading_csv_formats ORDER BY name_key")]}

    @app.post("/api/trading-import/formats/columns")
    async def get_transaction_format_columns(
        request: Request, delimiter: Literal["comma", "semicolon", "tab"] = "comma",
        header_row: int = Query(default=1, ge=1, le=100),
    ):
        payload = await read_csv_upload(request)
        try:
            headers = await run_in_threadpool(preview_csv_columns, payload, delimiter, header_row)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)) from None
        return {"headers": headers}

    @app.post("/api/trading-import/formats")
    def save_transaction_format(data: CustomTransactionFormat):
        name = " ".join(data.name.split())
        if not name or name.casefold() in {builtin.casefold() for builtin in FORMATS}:
            raise HTTPException(422, "Enter a unique name for the format.")
        columns = {field: heading.strip() for field, heading in data.columns.items() if heading.strip()}
        if not REQUIRED_FORMAT_FIELDS <= columns.keys() <= set(TRANSACTION_FIELDS):
            raise HTTPException(422, "Map the trade date, action, and net amount to CSV columns.")
        if len(set(columns.values())) != len(columns) or any(len(heading) > 300 for heading in columns.values()):
            raise HTTPException(422, "Assign a different CSV column to each field.")
        definition = data.model_copy(update={"name": name, "columns": columns})
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            custom_format_table(db)
            inserted = db.execute(
                "INSERT OR IGNORE INTO trading_csv_formats(name_key, name, configuration) VALUES (?, ?, ?)",
                (name.casefold(), name, definition.model_dump_json()),
            )
            if not inserted.rowcount:
                raise HTTPException(409, "A format already uses that name.")
        return {"name": name}

    @app.get("/api/trading-import/accounts")
    def list_import_accounts(broker: str):
        with closing(sqlite3.connect(database_path(), timeout=20)) as db:
            if not known_format(db, broker):
                raise HTTPException(422, "Choose a file format.")
            columns = {column[1] for column in db.execute("PRAGMA table_info(trading_transactions)")}
            if "account" not in columns:
                return {"accounts": []}
            if "broker" in columns:
                rows = db.execute(
                    "SELECT DISTINCT account FROM trading_transactions WHERE broker=? ORDER BY account",
                    (broker,),
                )
            elif broker == "Fidelity":
                rows = db.execute("SELECT DISTINCT account FROM trading_transactions ORDER BY account")
            else:
                return {"accounts": []}
            return {"accounts": [account for (account,) in rows if account]}

    @app.get("/api/trading-import/count")
    def count_history(broker: str, account: str):
        with closing(sqlite3.connect(database_path(), timeout=20)) as db:
            return {"count": transaction_count(db, broker, account)}

    @app.delete("/api/trading-import")
    def purge_history(request: Request, expected_count: int, broker: str, account: str):
        if request.headers.get("X-RHTC-Confirm") != "purge-trading-history":
            raise HTTPException(400, "Confirm the purge first.")
        with closing(sqlite3.connect(database_path(), timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = transaction_count(db, broker, account)
            if count != expected_count:
                raise HTTPException(409, "Trading history changed. Review the count and confirm again.")
            if count:
                db.execute("DELETE FROM trading_transactions WHERE broker=? AND account=?", (broker, account))
            return {"deleted": count}

    @app.post("/api/trading-import")
    async def trading_import(request: Request, account: str, broker: str = "Fidelity"):
        account = account.strip().upper()
        if (account or broker != "Fidelity IRA") and not re.fullmatch(r"[A-Z0-9_-]{1,40}", account):
            raise HTTPException(422, "Enter a consistent account ID using letters, digits, underscores or hyphens.")
        payload = await read_csv_upload(request)
        try:
            return await run_in_threadpool(import_history, database_path(), account, payload, broker)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)) from None


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Import CSV files</title><style>body{color-scheme:dark;background:#11171c;color:#edf1f4;font:16px system-ui;margin:auto;max-width:36rem;padding:2rem 1rem}label,input{display:block;margin:1rem 0}input,button{padding:.65rem;max-width:95%;font:inherit}select{max-width:100%;font:inherit}details{margin-block:1rem}summary{cursor:pointer;color:#e2c778}a{color:#e2c778}button{background:#e2c778;color:#141414;border:0;border-radius:.4rem}</style>
<a href="/options/">Back to dashboard</a><h1>Import CSV files</h1><p>Select a format for your account history CSV. Use the same account ID for future imports.</p>
<details id="custom-format-editor">
  <summary>Add file format</summary>
  <form id="custom-format-form">
    <label>Format name<input id="custom-format-name" maxlength="80" required></label>
    <label>Sample CSV<input id="custom-format-file" type="file" accept=".csv,text/csv" required></label>
    <label>Column separator <select id="custom-format-delimiter">
      <option value="comma">Comma</option><option value="semicolon">Semicolon</option><option value="tab">Tab</option>
    </select></label>
    <label>Header row <input id="custom-format-header" type="number" min="1" max="100" value="1" required></label>
    <button id="read-format-columns" type="button">Read columns</button>
    <fieldset id="custom-format-mapping" hidden>
      <legend>Map CSV columns</legend><p>For buys and sells, map the ticker, quantity, and price when the file provides them.</p>
      <label>Date order <select id="custom-format-date">
        <option value="MDY">Month/day/year</option><option value="DMY">Day/month/year</option><option value="ISO">Year-month-day</option>
      </select></label>
      <label>Decimal separator <select id="custom-format-decimal">
        <option value="dot">Period (1,234.56)</option><option value="comma">Comma (1.234,56)</option>
      </select></label>
      <div id="custom-format-columns"></div>
      <button type="submit">Save format</button>
    </fieldset>
    <p id="custom-format-status" role="status"></p>
  </form>
</details>
<form id="history-import-form"><label>File format<select id="broker" style="display:block;padding:.65rem;font:inherit"><option>Fidelity</option><option>Fidelity IRA</option><option>Schwab</option><option>Vanguard</option></select></label><p id="format-help" aria-live="polite"></p><label>History CSV<input id="file" type="file" accept=".csv,text/csv" required></label><label for="saved-account">Existing account</label><select id="saved-account" style="padding:.65rem;font:inherit;max-width:100%"><option value="">Select an account</option></select><label>Account ID<input id="account" required maxlength="40" pattern="[A-Za-z0-9_\\-]+" autocomplete="off"></label><button>Import transactions</button></form><hr><button type="button" id="purge" style="background:#a32c32;color:white">Purge selected account</button><p id="import-status" role="status"></p>

<script src="/options/static/trading-import.js?v=custom-csv-1"></script></html>"""
