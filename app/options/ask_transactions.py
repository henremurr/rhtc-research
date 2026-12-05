"""Read and summarize imported transactions without exposing account identifiers."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re

from app.options.account_policy import ACCOUNT_TYPES, account_display
from app.options.trading_import import cash_activity_type, trade_kind, transaction_ticker, transaction_type


def transaction_window(question, today):
    dates = []
    for token in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question):
        try:
            dates.append(date.fromisoformat(token))
        except ValueError:
            continue
    if len(dates) >= 2:
        return min(dates), max(dates)
    if dates:
        if re.search(r"\b(since|after|from)\b", question, re.I):
            return dates[0], today
        if re.search(r"\b(before|through|until)\b", question, re.I):
            return date.min, dates[0]
        return dates[0], dates[0]
    month = re.search(
        r"\b(?:in|for|during)\s+(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"(?:\s+(20\d{2}))?\b", question, re.I
    )
    if month:
        number = datetime.strptime(month[1].title(), "%B").month
        year = int(month[2]) if month[2] else today.year - (number > today.month)
        return date(year, number, 1), date(year, number, monthrange(year, number)[1])
    years = [int(year) for year in re.findall(r"\b20\d{2}\b", question)]
    if years:
        return date(min(years), 1, 1), date(max(years), 12, 31)
    if re.search(r"\b(?:year.to.date|ytd|this year)\b", question, re.I):
        return date(today.year, 1, 1), today
    if "this week" in question.lower():
        return today - timedelta(days=today.weekday()), today
    if "last week" in question.lower():
        monday = today - timedelta(days=today.weekday())
        return monday - timedelta(days=7), monday - timedelta(days=1)
    relative = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+(days?|weeks?)\b", question, re.I)
    if relative:
        days = int(relative[1]) * (7 if relative[2].lower().startswith("week") else 1)
        return today - timedelta(days=max(0, days - 1)), today
    return date.min, date.max


def decimal_amount(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def transaction_evidence(db, question, today, symbols, context=None):
    columns = {row[1] for row in db.execute("PRAGMA table_info(trading_transactions)")}
    if not columns:
        return None
    broker_column = "broker" if "broker" in columns else "'Fidelity'"
    start, end = transaction_window(question, today)
    if context:
        start, end = context.start or start, context.through or end
    known_aliases = (*ACCOUNT_TYPES, "Schwab PCRA Trust")
    selected_aliases = {name for name in known_aliases if name.casefold() in question.casefold()}
    for broker, accounts in (
        ("schwab", ("Schwab PCRA Trust", "Schwab PRCA")),
        ("fidelity", ("Fidelity Brokerage", "Fidelity IRA")),
        ("vanguard", ("Vanguard 401k", "Vanguard IRA-M")),
    ):
        if broker in question.casefold() and not selected_aliases.intersection(accounts):
            selected_aliases.update(accounts)
    if context and context.account != "All Accounts":
        selected_aliases = {"Schwab PCRA Trust" if context.account == "Schwab PRCA" else context.account}
    aliases = {}
    summaries = defaultdict(lambda: defaultdict(lambda: [0, 0, Decimal(0), Decimal(0), Decimal(0), Decimal(0)]))
    scoped_count = 0
    examples = []
    account_dates = {}
    max_examples = 24
    rows = db.execute(f"""
        SELECT account, {broker_column} AS broker, trade_date, action, symbol, description,
               quantity, price, amount, commission, fees, interest
        FROM trading_transactions WHERE trade_date BETWEEN ? AND ?
        ORDER BY trade_date DESC, account, fingerprint, occurrence
    """, (start.isoformat(), end.isoformat()))
    for row in rows:
        ticker = transaction_ticker(row["symbol"]).upper()
        if symbols and ticker not in symbols:
            continue
        account = account_display(row["account"])
        if account == "Schwab PRCA":
            account = "Schwab PCRA Trust"
        if selected_aliases == {"No account"}:
            if account in known_aliases:
                continue
        elif selected_aliases and account not in selected_aliases:
            continue
        if account not in known_aliases:
            key = (row["broker"], row["account"])
            account = aliases.setdefault(key, f"Unclassified account {len(aliases) + 1}")
        scoped_count += 1
        stamp = row["trade_date"]
        newest, _ = account_dates.setdefault(account, (stamp, stamp))
        account_dates[account] = (newest, stamp)
        amount = decimal_amount(row["amount"])
        action = row["action"] or ""
        kind = (trade_kind(action, row["symbol"], row["description"])
                or cash_activity_type(action, row["symbol"], row["description"], amount)
                or transaction_type(action) or "Other transaction")
        # Preserve signed cash movement and reported fields separately. Brokers may already include
        # fees and commissions in amount, so summing them a second time would misstate cash flow.
        bucket = summaries[account, stamp[:4]][kind]
        bucket[0] += 1
        bucket[1] += amount is not None
        for index, value in enumerate((amount, *(decimal_amount(row[key]) for key in ("commission", "fees", "interest"))), 2):
            bucket[index] += value or Decimal(0)
        if len(examples) < max_examples:
            examples.append({"account": account, "date": stamp, "type": kind, "symbol": row["symbol"],
                             "quantity": row["quantity"], "price": row["price"], "amount": row["amount"],
                             "commission": row["commission"], "fees": row["fees"], "interest": row["interest"]})
    totals = []
    for (account, year), kinds in sorted(summaries.items()):
        totals.append({
            "account": account, "year": year,
            "by_type": {kind: [*values[:2], *(str(value) for value in values[2:])]
                        for kind, values in sorted(kinds.items())},
        })
    return {"count": scoped_count, "from": start.isoformat() if start != date.min else "",
            "through": end.isoformat() if end != date.max else "", "account_dates": account_dates,
            "totals": totals, "examples": examples}
