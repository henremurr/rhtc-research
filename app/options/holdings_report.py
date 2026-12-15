"""Account stock cost and recorded open covered-call holdings."""

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
import json
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.options import api

router = APIRouter()
PACIFIC = ZoneInfo("America/Los_Angeles")
CENT = Decimal("0.01")


def number(value):
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() and parsed >= 0 else None


def money(value):
    if value is None:
        return "—"
    return ("−" if value < 0 else "") + f"${abs(value):,.2f}"


def quantity(value):
    if value is None:
        return "—"
    return f"{value:,f}".rstrip("0").rstrip(".") if value % 1 else f"{value:,.0f}"


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def expiry_date(value):
    raw = str(value or "").strip()
    if len(raw) == 6 and raw.isdecimal():
        raw = f"20{raw[:2]}-{raw[2:4]}-{raw[4:]}"
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def holding_rows(watchlist, today):
    stocks, options = [], []
    for row in watchlist:
        symbol = row["symbol"]
        if symbol == "CASH":
            continue
        account = row.get("account") or "No account"
        basis, shares = number(row.get("share_price")), number(row.get("quantity"))
        if shares:
            stocks.append((account, symbol, shares, basis, cents(shares * basis) if basis is not None else None))
        for call in (row, *(row.get("additional_calls") or [])):
            contracts = number(call.get("lt_qty"))
            if not contracts:
                continue
            expiry = expiry_date(call.get("lt_expy"))
            if expiry and expiry < today:
                continue
            strike, premium = number(call.get("lt_call")), number(call.get("lt_premium"))
            net = cents((strike - basis) * contracts * 100) if strike is not None and basis is not None else None
            options.append((symbol, account, expiry, strike, contracts, cents(premium) if premium is not None else None, net))
    stocks.sort(key=lambda row: (row[0].casefold(), row[1]))
    options.sort(key=lambda row: (row[0], row[1].casefold(), row[2] or date.max))
    return stocks, options


def company_names():
    names = {}
    with closing(api.connect_watchlist_db()) as connection:
        rows = connection.execute(
            "SELECT symbol, quote_json FROM stock_analysis_reports ORDER BY report_id DESC"
        )
        for row in rows:
            if row["symbol"] in names:
                continue
            try:
                quote = json.loads(row["quote_json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(quote, dict):
                continue
            profile = quote.get("company_profile")
            name = (profile.get("name") if isinstance(profile, dict) else None) or quote.get("description")
            if isinstance(name, str) and name.strip():
                names[row["symbol"]] = name.strip()
    return names


def known_total(values):
    return sum((value for value in values if value is not None), Decimal(0))


def table(headings, groups, totals):
    header = "".join(f'<th scope="col">{escape(label)}</th>' for label in headings)
    body = []
    for label, rows, subtotal in groups:
        body.append("<tbody>")
        if label is not None:
            body.append(f'<tr class="group"><th scope="rowgroup" colspan="{len(headings)}">{escape(label)}</th></tr>')
        for row in rows:
            body.append("<tr>" + "".join(f"<td>{escape(value)}</td>" for value in row) + "</tr>")
        if subtotal is not None:
            body.append(f'<tr class="subtotal"><th scope="row" colspan="{len(headings)-1}">Account subtotal</th>'
                        f"<td>{escape(subtotal)}</td></tr>")
        body.append("</tbody>")
    cells = "".join(f"<td>{escape(value)}</td>" for value in totals)
    return (f'<div class="scroll"><table><thead><tr>{header}</tr></thead>{"".join(body)}'
            f'<tfoot><tr><th scope="row" colspan="{len(headings)-len(totals)}">Total</th>{cells}</tr></tfoot>'
            "</table></div>")


@router.get("/holdings-report", response_class=HTMLResponse)
def active_trading_holdings_report():
    today = datetime.now(PACIFIC).date()
    stocks, options = holding_rows(api.read_watchlist(), today)
    names = company_names()
    by_account = defaultdict(list)
    for stock in stocks:
        by_account[stock[0]].append(stock)
    stock_table = table(
        ("Ticker", "Company name", "Shares", "Cost/share", "Position cost"),
        [(account, [(symbol, names.get(symbol, "—"), quantity(shares), money(basis), money(cost))
                    for _, symbol, shares, basis, cost in positions],
          money(known_total(row[4] for row in positions))) for account, positions in by_account.items()],
        [money(known_total(row[4] for row in stocks))],
    ) if stocks else "<p>No recorded stock holdings.</p>"
    option_table = table(
        ("Ticker", "Company name", "Account", "Expiration", "Strike", "Contracts", "Premium collected", "If assigned (net)"),
        [(None, [(symbol, names.get(symbol, "—"), account, expiry.isoformat() if expiry else "—",
                    money(strike), quantity(contracts), money(premium), money(net))
                   for symbol, account, expiry, strike, contracts, premium, net in options], None)],
        [quantity(known_total(row[4] for row in options)), money(known_total(row[5] for row in options)),
         money(known_total(row[6] for row in options))],
    ) if options else "<p>No recorded open covered calls.</p>"
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Active Trading Holdings Report</title>
<script src="/options/static/holdings-report.js" defer></script>
<style>
body{{margin:0;background:#f5f3ee;color:#182431;font:15px/1.45 system-ui,sans-serif}}
main{{max-width:1200px;margin:auto;padding:24px}}a{{color:#735316}}h1{{line-height:1.1}}h2{{margin-top:28px}}
nav{{display:flex;align-items:center;flex-wrap:wrap;gap:12px 24px}}
nav button{{font:inherit;font-weight:600;color:#182431;background:#e2c778;border:1px solid #9b7529;border-radius:6px;padding:8px 14px;cursor:pointer}}
.report-date{{font-size:1.375rem;font-weight:600;margin-top:0}}
.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;background:#fff;font-variant-numeric:tabular-nums}}
th,td{{padding:8px 10px;border-bottom:1px solid #dedad0;text-align:left;vertical-align:top}}
thead,tfoot,.group{{background:#eee4ce}}.subtotal{{background:#f6f3ed}}
td:nth-child(n+4),tfoot td{{white-space:nowrap}}
.print-watermark{{display:none}}
@page{{size:landscape;margin:12mm}}
@media print{{body{{background:white;font-size:10pt}}main{{position:relative;z-index:1;padding:0}}nav{{display:none}}.scroll{{overflow:visible}}
.print-watermark{{display:block;position:fixed;top:50%;left:50%;width:140mm;max-width:85%;max-height:85%;
  transform:translate(-50%,-50%);object-fit:contain;opacity:.14;pointer-events:none}}
table,thead,tfoot,.group,.subtotal{{background:transparent}}
th,td{{padding:5px 6px}}tr{{break-inside:avoid}}h2{{break-after:avoid}}}}
</style>
<img class="print-watermark" src="/options/static/holdings-watermark.webp" alt="" aria-hidden="true">
<main><nav><a href="/options/">Return to dashboard</a>
<button id="holdings-print" type="button">Print / Save PDF</button></nav>
<h1>Active Trading Holdings Report</h1><p class="report-date"><time datetime="{today.isoformat()}">{today.isoformat()}</time> PT</p>
<section><h2>Stock holdings by account</h2>{stock_table}</section>
<section><h2>Options holdings by ticker</h2>
<p>If assigned (net) equals (strike − recorded cost per share) × contracts × 100. Premium collected is shown separately.</p>
{option_table}</section>
<p>Totals add recorded values. A dash marks an unavailable input. Calls with an unknown expiration are included when a contract quantity is recorded.</p>
</main></html>""", headers={"Cache-Control": "no-store"})
