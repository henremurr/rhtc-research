"""Account stock cost and recorded open covered-call holdings."""

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
from typing import Literal
import asyncio
import json
import os
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from app.options import api

router = APIRouter()
PACIFIC = ZoneInfo("America/Los_Angeles")
CENT = Decimal("0.01")
PEAK_LABELS = {
    "AI/I": "AI / Infrastructure",
    "EFM/I": "Energy / Infrastructure",
    "DS/I": "Defense / Space",
    "Other": "Outside the Peaks",
}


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
            stocks.append((account, symbol, shares, basis, cents(shares * basis) if basis is not None else None, row.get("peak")))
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


def table(headings, groups, totals, section_heading, report_heading, *, numeric_from, subtotal_label="Account subtotal"):
    header = "".join(
        f'<th scope="col" class="numeric">{escape(label)}</th>' if column >= numeric_from
        else f'<th scope="col">{escape(label)}</th>'
        for column, label in enumerate(headings)
    )
    body = []
    for group_index, (label, rows, subtotal) in enumerate(groups):
        body.append("<tbody>")
        if label is not None:
            if group_index:
                body.append(f'<tr class="heading-gap" aria-hidden="true"><td colspan="{len(headings)}"></td></tr>')
            body.append(f'<tr class="group"><th scope="rowgroup" colspan="{len(headings)}">{escape(label)}</th></tr>')
        for row in rows:
            cells = "".join(
                f'<td class="numeric">{escape(value)}</td>' if column >= numeric_from
                else f'<td>{escape(value)}</td>'
                for column, value in enumerate(row)
            )
            body.append(f"<tr>{cells}</tr>")
        if subtotal is not None:
            body.append(f'<tr class="subtotal"><th scope="row" colspan="{len(headings)-len(subtotal)}">{escape(subtotal_label)}</th>'
                        + "".join(f'<td class="numeric">{escape(value)}</td>' for value in subtotal) + "</tr>")
        body.append("</tbody>")
    cells = "".join(f'<td class="numeric">{escape(value)}</td>' for value in totals)
    return (f'<div class="scroll"><table><thead><tr class="print-heading"><td colspan="{len(headings)}">'
            f'{report_heading}<h2>{escape(section_heading)}</h2></td></tr><tr>{header}</tr>'
            f'<tr class="heading-gap" aria-hidden="true"><td colspan="{len(headings)}"></td></tr>'
            f'</thead>{"".join(body)}'
            f'<tfoot><tr><th scope="row" colspan="{len(headings)-len(totals)}">Total</th>{cells}</tr></tfoot>'
            "</table></div>")


async def fifty_two_week_highs(symbols):
    token = os.getenv("TRADIER_API_TOKEN", "").strip()
    if not token or not symbols:
        return {}
    provider = api.Tradier(token)
    try:
        results = await asyncio.gather(*(
            provider.get("/markets/quotes", {"symbols": ",".join(symbols[start:start + 50])})
            for start in range(0, len(symbols), 50)
        ), return_exceptions=True)
    finally:
        await provider.close()
    highs = {}
    for result in results:
        if not isinstance(result, dict):
            continue
        quotes = (result.get("quotes") or {}).get("quote") or []
        for quote in quotes if isinstance(quotes, list) else [quotes]:
            if isinstance(quote, dict) and quote.get("symbol"):
                high = number(quote.get("week_52_high"))
                if high:
                    highs[quote["symbol"]] = high
    return highs


@router.get("/holdings-report", response_class=HTMLResponse)
async def holdings_report_route(pdf: bool = False, group_by: Literal["account", "peak"] = "account"):
    watchlist = await run_in_threadpool(api.read_watchlist)
    symbols = sorted({row["symbol"] for row in watchlist if row["symbol"] != "CASH" and number(row.get("quantity"))})
    highs = await fifty_two_week_highs([symbol for symbol in symbols if symbol not in api.FIXED_52_WEEK_PRICES])
    return await run_in_threadpool(active_trading_holdings_report, pdf, watchlist=watchlist, highs=highs, group_by=group_by)


def active_trading_holdings_report(pdf: bool = False, *, watchlist=None, highs=None, group_by="account"):
    generated_at = datetime.now(PACIFIC)
    timestamp = generated_at.strftime("%Y-%m-%d %I:%M %p PT")
    report_heading = (
        '<header class="report-heading"><h1>Current Holdings</h1>'
        f'<p class="report-date"><time datetime="{generated_at.isoformat()}">{timestamp}</time></p></header>'
    )
    by_peak = group_by == "peak"
    stock_heading = f"Stock holdings by {group_by}"
    subtotal_label = "Peak subtotal" if by_peak else "Account subtotal"
    option_heading = "Options holdings by ticker"
    stocks, options = holding_rows(api.read_watchlist() if watchlist is None else watchlist, generated_at.date())
    highs = {**(highs or {}), **api.FIXED_52_WEEK_PRICES}
    stocks = [(*stock, cents(stock[2] * highs[stock[1]]) if stock[1] in highs else None) for stock in stocks]
    names = company_names()
    groups = defaultdict(list)
    for stock in stocks:
        groups[PEAK_LABELS.get(stock[5], "Outside the Peaks") if by_peak else stock[0]].append(stock)
    if by_peak:
        groups = {label: sorted(groups[label], key=lambda row: (row[1], row[0].casefold()))
                  for label in PEAK_LABELS.values() if label in groups}
    def stock_totals(positions):
        what_if = [row[6] for row in positions]
        return [money(known_total(row[4] for row in positions)),
                money(sum(what_if, Decimal(0)) if all(value is not None for value in what_if) else None)]

    stock_data = (
        ("Ticker", "Company name", *(("Account",) if by_peak else ()), "Shares", "Cost/share", "Position cost", "What If"),
        [(label, [(symbol, names.get(symbol, "—"), *((account,) if by_peak else ()),
                   quantity(shares), money(basis), money(cost), money(what_if))
                  for account, symbol, shares, basis, cost, _, what_if in positions],
          stock_totals(positions)) for label, positions in groups.items()],
        stock_totals(stocks),
    )
    option_data = (
        ("Ticker", "Company name", "Account", "Expiration", "Strike", "Contracts", "Premium collected", "If assigned (net)"),
        [(None, [(symbol, names.get(symbol, "—"), account, expiry.isoformat() if expiry else "—",
                    money(strike), quantity(contracts), money(premium), money(net))
                   for symbol, account, expiry, strike, contracts, premium, net in options], None)],
        [quantity(known_total(row[4] for row in options)), money(known_total(row[5] for row in options)),
         money(known_total(row[6] for row in options))],
    )
    stock_empty = "No recorded stock holdings."
    option_empty = "No recorded open covered calls."
    if pdf:
        from app.options.holdings_pdf import build_holdings_pdf

        content = build_holdings_pdf(timestamp, stock_data, option_data, stock_heading, option_heading,
                                     stock_empty, option_empty, by_peak=by_peak)
        return Response(content, media_type="application/pdf", headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="Current Holdings.pdf"',
        })
    stock_table = (table(*stock_data, stock_heading, report_heading, numeric_from=3 if by_peak else 2, subtotal_label=subtotal_label)
                   if stocks else f"<p>{stock_empty}</p>")
    option_table = (table(*option_data, option_heading, report_heading, numeric_from=4)
                    if options else f"<p>{option_empty}</p>")
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Current Holdings</title>
<style>
body{{margin:0;background:#f5f3ee;color:#182431;font:15px/1.45 system-ui,sans-serif}}
main{{max-width:1200px;margin:auto;padding:24px}}a{{color:#735316}}h1{{line-height:1.1}}h2{{margin-top:28px}}
nav{{display:flex;align-items:center;flex-wrap:wrap;gap:12px 24px}}
nav .pdf-link{{text-decoration:none;font:inherit;font-weight:600;color:#182431;background:#e2c778;border:1px solid #9b7529;border-radius:6px;padding:8px 14px;cursor:pointer}}
.report-heading{{display:flex;align-items:baseline;flex-wrap:wrap;gap:0 1rem;margin:1.25rem 0}}
.report-heading h1,.report-date{{margin:0}}
.report-date{{font-size:1.375rem;font-weight:600;white-space:nowrap}}
.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;background:#fff;font-variant-numeric:tabular-nums}}
th,td{{padding:8px 10px;border-bottom:1px solid #dedad0;text-align:left;vertical-align:top}}
thead,tfoot,.group{{background:#eee4ce}}.subtotal{{background:#f6f3ed}}
td:nth-child(n+4){{white-space:nowrap}}
.numeric{{text-align:right;white-space:nowrap}}
.print-watermark,.print-heading,.empty-options-heading{{display:none}}
.heading-gap td{{height:10px;padding:0;border:0;background:#f5f3ee}}
@page{{size:landscape;margin:12mm}}
@media print{{body{{background:white;font-size:10pt}}main{{position:relative;z-index:1;padding:0}}nav{{display:none}}.scroll{{overflow:visible}}
.print-watermark{{display:block;position:fixed;inset:0;margin:auto;width:140mm;height:140mm;
  max-width:85%;max-height:85%;object-fit:contain;opacity:.27;pointer-events:none}}
table,thead,tfoot,.group,.subtotal{{background:transparent}}
th,td{{padding:5px 6px}}tr{{break-inside:avoid;page-break-inside:avoid}}
thead{{display:table-header-group;break-inside:avoid;page-break-inside:avoid}}
.heading-gap td{{height:4mm;padding:0;background:transparent}}
.print-heading{{display:table-row}}.print-heading td{{padding:0;border:0}}
.print-heading .report-heading{{margin:0}}.print-heading h2{{margin:4mm 0 3mm}}
main.has-stocks > .report-heading,section.has-holdings > .section-heading{{display:none}}
.empty-options-heading{{display:block}}
.options-holdings{{page-break-before:always;break-before:page}}
h2{{break-after:avoid}}}}
</style>
<img class="print-watermark" src="/options/static/holdings-watermark.webp" alt="" aria-hidden="true">
<main class="{'has-stocks' if stocks else ''}"><nav><a href="/options/">Return to dashboard</a>
<a id="holdings-print" class="pdf-link" href="?pdf=true&amp;group_by={group_by}" target="_blank" rel="noopener">Print / Save PDF</a>
<form method="get"><label>Group by <select name="group_by">
<option value="account"{' selected' if not by_peak else ''}>Account</option>
<option value="peak"{' selected' if by_peak else ''}>Peak</option>
</select></label> <button type="submit">Apply</button></form></nav>
{report_heading}
<section class="{'has-holdings' if stocks else ''}"><h2 class="section-heading">{stock_heading}</h2>{stock_table}</section>
<section class="options-holdings {'has-holdings' if options else ''}">
{f'<div class="empty-options-heading">{report_heading}</div>' if not options else ""}
<h2 class="section-heading">{option_heading}</h2>{option_table}</section>
</main></html>""", headers={"Cache-Control": "no-store"})
