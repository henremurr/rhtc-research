import re
from calendar import monthrange
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
"""Printable RHTC trade report."""
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.options.uncertainty_pdf import normalize_pdf_text


_RESEARCH_CITATION = re.compile(r"\[([^\[\]\n]+)\]\((https?://(?:[^\s<>()]+|\([^\s<>()]*\))+)\)")


def _research_link(url, label):
    return f'<link href={quoteattr(url)} color="#315980"><u>{label}</u></link>'


def _research_pdf_text(text):
    """Convert stored Markdown citations into compact PDF links."""
    fragments = []
    start = 0
    for match in _RESEARCH_CITATION.finditer(text):
        label, url = match.groups()
        fragments.append(escape(normalize_pdf_text(text[start:match.start()])))
        fragments.append(_research_link(url, escape(normalize_pdf_text(label))))
        start = match.end()
    fragments.append(escape(normalize_pdf_text(text[start:])))
    return "".join(fragments)


def draw_report_title(canvas, x, y, width, title):
    size = 17
    text_width = canvas.stringWidth(title, "Helvetica-Bold", size)
    if text_width > width:
        size *= width / text_width
    canvas.setFont("Helvetica-Bold", size)
    canvas.drawString(x, y, title)


def build_report(account, year, groups, summaries, title="", account_classification="Unknown / Unknown", *, group_labels=None):
    title = title.strip()[:300] or "Transaction report"
    output = BytesIO()
    width, height = landscape(letter)
    doc = SimpleDocTemplate(output, pagesize=(width, height), leftMargin=32,
                            rightMargin=32, topMargin=75, bottomMargin=38,
                            title=title)
    ink = colors.HexColor("#182229")
    gold = colors.HexColor("#C6A45C")
    body = ParagraphStyle("Trade", fontName="Helvetica", fontSize=8, leading=10)
    logo = Path(__file__).parent / "static" / "apple-touch-icon.png"

    def decorate(canvas, document):
        canvas.saveState()
        canvas.drawImage(str(logo), 38, height-55, width=34, height=34, mask="auto")
        canvas.setFillColor(ink)
        draw_report_title(canvas, 82, height-37, width-120, title)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(82, height-52, f"Account {account}   |   {year}   |   {account_classification}")
        canvas.setStrokeColor(gold)
        canvas.line(38, height-64, width-38, height-64)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width-38, 20, f"Rocking Horse Trading Co.   |   {document.page}")
        canvas.restoreState()

    def cents(value):
        return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    story = []
    for ticker, trades in groups.items():
        label = (group_labels or {}).get(ticker, ticker)
        heading = "     ".join([label, *(line for line in summaries[ticker] if line.endswith(" | OPEN"))])
        rows = [[heading, "", "", "", "", ""],
                ["Date", "Action", "Security", "Quantity", "Price ($)", "Amount ($)"]]
        amounts = []
        for day, action, symbol, quantity, price, amount in trades:
            if amount not in (None, ""):
                amounts.append(cents(amount))
            money = [f"{cents(v):,.2f}" if v not in (None, "") else "—" for v in (price, amount)]
            rows.append([day, Paragraph(escape(action), body), Paragraph(escape(symbol or "—"), body),
                         quantity if quantity not in (None, "") else "—", *money])
        rows.append([f"{label} net amount total ($)", "", "", "", "",
                     f"{sum(amounts):,.2f}" if amounts else "—"])
        table = LongTable(rows, colWidths=[69, 295, 108, 55, 83, 106], repeatRows=2,
                          hAlign="LEFT", splitInRow=1)
        table.setStyle(TableStyle([
            ("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), ink),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#E6E9EB")),
            ("FONTNAME", (0, 0), (-1, 1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ALIGN", (3, 1), (-1, -1), "RIGHT"), ("SPAN", (0, -1), (4, -1)),
            ("NOSPLIT", (0, -2), (-1, -1)), ("LINEABOVE", (0, -1), (-1, -1), 1, gold),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold")
        ]))
        story.extend([table, Spacer(1, 4)])
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


INCOME_PERIOD_HEADINGS = {"weekly": "Week", "monthly": "Month", "quarterly": "Quarter"}


def weekly_income_rows(lots, year, include_details=False, grouping="weekly", *, drill_down=False, bounds=None):
    """Summarize closing dates in the selected tax year's income periods."""
    if year in (0, "All years"):
        by_year = {}
        for lot in lots:
            by_year.setdefault(date.fromisoformat(lot["sold"]).year, []).append(lot)
        rows = []
        for calendar_year, entries in sorted(by_year.items()):
            for row in weekly_income_rows(entries, calendar_year, include_details, grouping, drill_down=drill_down):
                row["dates"] = f"{calendar_year} | {row['dates']}"
                rows.append(row)
        return rows
    start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    def period_index(day):
        if grouping == "monthly":
            return day.month
        if grouping == "quarterly":
            return (day.month - 1) // 3 + 1
        return min(52, (day - start).days // 7 + 1)

    buckets = {}
    for lot in lots:
        period = period_index(date.fromisoformat(lot["sold"]))
        buckets.setdefault(period, []).append(lot)

    first_period, last_period = (tuple(map(period_index, bounds)) if bounds
                                 else (1, max(buckets, default=0)))
    child_grouping = {"quarterly": "monthly", "monthly": "weekly"}.get(grouping)
    rows = []
    for period in range(first_period, last_period + 1):
        entries = buckets.get(period, [])
        if grouping == "weekly":
            first = start + timedelta(weeks=period - 1)
            last = year_end if period == 52 else first + timedelta(days=6)
            label = {"week": period}
        else:
            months = 1 if grouping == "monthly" else 3
            first = date(year, (period - 1) * months + 1, 1)
            end_month = period * months
            last = date(year, end_month, monthrange(year, end_month)[1])
            label = {"label": first.strftime("%B") if grouping == "monthly" else f"Q{period}"}
        if bounds:
            first, last = max(first, bounds[0]), min(last, bounds[1])
        row = {**label, "dates": f"{first:%m/%d} – {last:%m/%d}", "count": len(entries)}
        for key in ("proceeds", "basis", "gain"):
            values = [lot[key] for lot in entries]
            row[key] = None if any(value in (None, "") for value in values) else str(
                sum((Decimal(value) for value in values), Decimal("0.00")))
        if include_details:
            row["lots"] = sorted(entries, key=lambda lot: (
                lot["sold"], lot["ticker"], not lot["is_option"], lot["acquired"],
            ))
            row["ticker_groups"] = []
            for ticker, group in groupby(sorted(row["lots"], key=lambda lot: lot["ticker"]),
                                         key=lambda lot: lot["ticker"]):
                ticker_lots = list(group)
                subtotal = weekly_income_totals([
                    {"count": 1, **{key: lot[key] if lot[key] != "" else None
                                    for key in ("proceeds", "basis", "gain")}}
                    for lot in ticker_lots
                ])
                row["ticker_groups"].append({"ticker": ticker, "lots": ticker_lots, **subtotal})
        if drill_down and child_grouping:
            row["children"] = weekly_income_rows(
                entries, year, grouping=child_grouping, drill_down=True, bounds=(first, last),
            )
        rows.append(row)
    return rows


def weekly_income_totals(weeks):
    totals = {"count": sum(week["count"] for week in weeks)}
    for key in ("proceeds", "basis", "gain"):
        values = [week[key] for week in weeks]
        totals[key] = None if None in values else str(
            sum((Decimal(value) for value in values), Decimal("0.00")))
    return totals


def build_federal_tax_guideline(account, year, report):
    return build_section_report("Federal Tax Filing Guideline",
                                f"{account} | Tax year {year} | {report['classification']}",
                                report["sections"])


def build_section_report(title, subtitle, sections):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=letter, title=title)
    ink = colors.HexColor("#182229")
    heading = ParagraphStyle("GuidelineHeading", fontName="Helvetica-Bold", fontSize=12,
                             leading=16, textColor=ink, spaceBefore=10, keepWithNext=True)
    body = ParagraphStyle("GuidelineBody", fontSize=10, leading=14, spaceAfter=6)
    title_style = ParagraphStyle("GuidelineTitle", parent=heading, fontSize=20, leading=24)
    story = [
        Paragraph(title, title_style),
        Paragraph(escape(normalize_pdf_text(subtitle)), body),
    ]
    for section in sections:
        story.append(Paragraph(escape(normalize_pdf_text(section["title"])), heading))
        story.extend(Paragraph(escape(normalize_pdf_text(item)), body) for item in section["items"])
    doc.build(story)
    return output.getvalue()


def build_tax_lot_report(account, year, lots, ticker="", weekly_income=False, weekly_detail=False, title="", account_classification="Unknown / Unknown", grouping="weekly"):
    """Create a printable Form 8949 style tax lot schedule."""
    if weekly_income:
        default_title = f"{grouping.title()} Income {'Detail' if weekly_detail else 'Summary'} Report"
    else:
        default_title = "Ticker tax lot report · Form 8949" if ticker else "Tax lot report · Form 8949"
    title = title.strip()[:300] or default_title
    if not weekly_income and account_classification == "Non-taxable / Cash":
        title = title.replace("Form 8949", "Internal performance only")
        if "Internal performance only" not in title:
            title += " - Internal performance only"
    output = BytesIO()
    width, height = landscape(letter)
    doc = SimpleDocTemplate(output, pagesize=(width, height), leftMargin=28,
                            rightMargin=28, topMargin=75, bottomMargin=38,
                            title=title)
    ink = colors.HexColor("#182229")
    gold = colors.HexColor("#C6A45C")
    body = ParagraphStyle("TaxLot", fontName="Helvetica", fontSize=7, leading=8)
    logo = Path(__file__).parent / "static" / "apple-touch-icon.png"

    print_timestamp = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%m/%d/%Y %I:%M:%S %p %Z") if weekly_income else None

    def decorate(canvas, document):
        canvas.saveState()
        canvas.drawImage(str(logo), 34, height-55, width=34, height=34, mask="auto")
        canvas.setFillColor(ink)
        draw_report_title(canvas, 78, height-37, width-112, title)
        canvas.setFont("Helvetica", 10)
        scope = f"Account {account}   |   " + ("All tax years" if year == "All years" else f"Tax year {year}") + (f"   |   Ticker {ticker}" if ticker else "")
        canvas.drawString(78, height-52, scope + "   |   " + account_classification)
        canvas.setStrokeColor(gold)
        canvas.line(34, height-64, width-34, height-64)
        canvas.setFont("Helvetica", 8)
        if print_timestamp:
            canvas.drawString(34, 20, print_timestamp)
        canvas.drawRightString(width-34, 20, f"Rocking Horse Trading Co.   |   {document.page}")
        canvas.restoreState()

    headings = ["(a) Description", "(b) Acquired", "(c) Sold", "(d) Proceeds", "(e) Cost/basis", "(f) Code", "(g) Adjustment", "(h) Gain/loss"]
    def display_date(value):
        parts = value.split("-")
        return f"{parts[1]}/{parts[2]}/{parts[0]}" if len(parts) == 3 else value
    def money(value):
        return f"${Decimal(value):,.2f}" if value not in (None, "") else "--"

    loss_color = colors.HexColor("#a12531")

    def negative_cells(rows):
        return [
            ("TEXTCOLOR", (column, index), (column, index), loss_color)
            for index, row in enumerate(rows[1:], start=1)
            for column, value in enumerate(row)
            if isinstance(value, str) and value.startswith("$-")
        ]

    story = []
    if weekly_income:
        weeks = weekly_income_rows(lots, 0 if year == "All years" else int(year), include_details=weekly_detail, grouping=grouping)
        show_year = (year == "All years"
                     and len({row["dates"].partition(" | ")[0] for row in weeks}) > 1)
        data = [[*(["Year"] if show_year else []), INCOME_PERIOD_HEADINGS[grouping],
                 "Date range", "Closed lots", "Proceeds", "Cost basis", "Net gain/loss"]]
        previous_year = None
        for row in weeks:
            dates = row["dates"]
            year_cells = []
            if show_year:
                calendar_year, _, dates = dates.partition(" | ")
                year_cells = [calendar_year if calendar_year != previous_year else ""]
                previous_year = calendar_year
            data.append([*year_cells, row.get("week", row.get("label")), dates, row["count"],
                         *(money(row[key]) for key in ("proceeds", "basis", "gain"))])
        totals = weekly_income_totals(weeks)
        data.append(["Total", *([""] if show_year else []), "", totals["count"],
                     *(money(totals[key]) for key in ("proceeds", "basis", "gain"))])
        widths = [46, 64, 70, 90, 128, 128, 134] if show_year else [60, 120, 90, 128, 128, 134]
        table = LongTable(data, repeatRows=1, colWidths=widths)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), ink),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ALIGN", (3 if show_year else 2, 0), (-1, -1), "RIGHT"),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("LINEABOVE", (0, -1), (-1, -1), 1, gold),
            ("LINEBELOW", (0, 0), (-1, 0), 1, gold),
            ("LINEBELOW", (0, 1), (-1, -1), .3, colors.lightgrey),
            *(negative_cells(data) if weekly_detail else []),
        ]))
        story = [table]
        if weekly_detail:
            if any(week["lots"] for week in weeks):
                story.append(PageBreak())
            for week in weeks:
                if not week["lots"]:
                    continue
                label = f'Week {week["week"]}' if grouping == "weekly" else week["label"]
                gain = money(week["gain"])
                amount = f'<font color="#a12531">{gain}</font>' if gain.startswith("$-") else gain
                heading = escape(f'{label} | {week["dates"]} | Net gain/loss ') + amount
                story.append(Paragraph(heading, ParagraphStyle(
                    "WeeklyDetailHeading", parent=body, fontName="Helvetica-Bold",
                    fontSize=9, leading=11, spaceBefore=4 if grouping == "weekly" else 14,
                    spaceAfter=3, keepWithNext=True)))
                detail = [headings]
                subtotals = []
                for group in week["ticker_groups"]:
                    for lot in group["lots"]:
                        detail.append([
                            Paragraph(escape(lot["description"]), body),
                            display_date(lot["acquired"]), display_date(lot["sold"]),
                            money(lot["proceeds"]), money(lot["basis"]), lot["code"] or "",
                            money(lot["adjustment"]) if lot["adjustment"] not in (None, "") else "",
                            money(lot["gain"]),
                        ])
                    subtotals.append(len(detail))
                    detail.append([f'{group["ticker"] or "Unknown ticker"} subtotal', "", "",
                                   money(group["proceeds"]), money(group["basis"]), "", "",
                                   money(group["gain"])])
                lots_table = LongTable(detail, repeatRows=1,
                                       colWidths=[142, 62, 62, 82, 86, 48, 86, 80])
                lots_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), ink),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTSIZE", (0, 0), (-1, -1), 7),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
                    ("LINEBELOW", (0, 1), (-1, -1), .3, colors.lightgrey),
                    *negative_cells(detail),
                    *(("BACKGROUND", (0, index), (-1, index), colors.HexColor("#F0F2F3")) for index in subtotals),
                    *(("FONTNAME", (0, index), (-1, index), "Helvetica-Bold") for index in subtotals),
                    *(("LINEABOVE", (0, index), (-1, index), .75, gold) for index in subtotals),
                    *(("TOPPADDING", (0, index + 1), (-1, index + 1), 9) for index in subtotals[:-1]),
                ]))
                story.append(lots_table)
        doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
        return output.getvalue()

    sections = (("short", "Part I - Short-term transactions (held 1 year or less)"),
                ("long", "Part II - Long-term transactions (held more than 1 year)"))
    totals = {term: {key: Decimal(0) for key in ("proceeds", "basis", "gain")} for term, _ in sections}
    for term, section_title in sections:
        selected = sorted((lot for lot in lots if lot["term"] == term),
                          key=lambda lot: (lot["sold"], lot["acquired"], lot["ticker"], lot["is_option"]))
        if not selected:
            continue
        story.append(Paragraph(escape(section_title), ParagraphStyle("TaxLotSection", parent=body, fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=ink)))
        data = [headings]
        for lot in selected:
            data.append([
                Paragraph(escape(lot["description"] + (
                    {"expired": " (e)", "assigned": " (a)"}.get(lot.get("contract_outcome"), "")
                    if lot.get("is_option") else "")), body), display_date(lot["acquired"]), display_date(lot["sold"]),
                money(lot["proceeds"]), money(lot["basis"]), lot["code"] or "",
                money(lot["adjustment"]) if lot["adjustment"] not in (None, "") else "", money(lot["gain"]),
            ])
            if lot["gain"] not in (None, ""):
                for key in totals[term]:
                    totals[term][key] += Decimal(lot[key])
        sold_date_shading = []
        first_row = 1
        for index, (_, group) in enumerate(groupby(selected, key=lambda lot: lot["sold"])):
            next_row = first_row + sum(1 for _ in group)
            if index % 2:
                sold_date_shading.append(
                    ("BACKGROUND", (0, first_row), (-1, next_row - 1), colors.HexColor("#F0F2F3"))
                )
            first_row = next_row
        table = LongTable(data, colWidths=[142, 62, 62, 82, 86, 48, 86, 80],
                          repeatRows=1, hAlign="LEFT", splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), ink), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
            ("BACKGROUND", (0, 1), (-1, -1), colors.white),
            ("LINEBELOW", (0, 0), (-1, 0), 1, gold), ("LINEBELOW", (0, 1), (-1, -1), .3, colors.HexColor("#D5DADD")),
            *sold_date_shading,
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.extend([table, Spacer(1, 9)])

    totals_data = [["Holding period", "Proceeds", "Cost or basis", "Net gain/(loss)"]]
    for term, label in (("short", "Short-term"), ("long", "Long-term")):
        totals_data.append([label, *(money(totals[term][key]) for key in ("proceeds", "basis", "gain"))])
    totals_table = Table(totals_data, colWidths=[260, 120, 140, 148], hAlign="LEFT")
    totals_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ink), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTNAME", (0, -2), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"), ("LINEBELOW", (0, 0), (-1, 0), 1, gold),
        ("LINEABOVE", (0, -2), (-1, -2), .7, gold), ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.extend([Paragraph("Capital gain/(loss) totals", ParagraphStyle("TaxLotSummaryHeading", parent=body, fontName="Helvetica-Bold", fontSize=10, leading=13, textColor=ink)), totals_table])
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


def build_open_tax_lot_report(account, year, lots, title="", account_classification="Unknown / Unknown"):
    """Create a printable inventory of tax lots still open at year end."""
    title = title.strip()[:300] or "Open tax lot report"
    output = BytesIO()
    width, height = landscape(letter)
    doc = SimpleDocTemplate(output, pagesize=(width, height), leftMargin=34,
                            rightMargin=34, topMargin=75, bottomMargin=38,
                            title=title)
    ink = colors.HexColor("#182229")
    gold = colors.HexColor("#C6A45C")
    body = ParagraphStyle("OpenTaxLot", fontName="Helvetica", fontSize=8, leading=10)
    logo = Path(__file__).parent / "static" / "apple-touch-icon.png"

    def decorate(canvas, document):
        canvas.saveState()
        canvas.drawImage(str(logo), 38, height-55, width=34, height=34, mask="auto")
        canvas.setFillColor(ink)
        draw_report_title(canvas, 82, height-37, width-120, title)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(82, height-52, f"Account {account}   |   As of {year}{' year-end' if str(year).isdigit() else ''}   |   {account_classification}")
        canvas.setStrokeColor(gold)
        canvas.line(38, height-64, width-38, height-64)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width-38, 20, f"Rocking Horse Trading Co.   |   {document.page}")
        canvas.restoreState()

    def money(value):
        if value in (None, ""):
            return "—"
        amount = Decimal(value)
        return f"-${abs(amount):,.2f}" if amount < 0 else f"${amount:,.2f}"

    data = [["Ticker / security", "Side", "Date acquired", "Holding period", "Open quantity", "Cost/Premium", "Per unit"]]
    subtotal_rows = []

    def group_key(lot):
        if lot.get("amount_type") in ("Cost", "Proceeds"):
            return ("stock", lot["ticker"])
        if lot.get("amount_type") == "Premium":
            security = lot["description"].split(" ", 2)[-1]
            return ("contract", lot["ticker"], security)
        return None

    def add_subtotal(group):
        if group[0].get("amount_type") in ("Cost", "Proceeds"):
            summary_lots = [lot for lot in group if lot.get("amount_type") == "Cost"]
            if not summary_lots:
                return
            label = f"Total Long · {group[0]['ticker']}"
            quantity = sum((Decimal(lot["quantity"]) for lot in summary_lots), Decimal(0))
            amount = sum((Decimal(lot["amount"]) for lot in summary_lots if lot.get("amount") not in (None, "")), Decimal(0))
            unit = amount / quantity if quantity else None
        else:
            summary_lots = [lot for lot in group if lot.get("amount_type") == "Premium" and lot.get("side") == "short"]
            if not summary_lots:
                return
            security = summary_lots[0]["description"].split(" ", 2)[-1]
            label = f"Total Short · {summary_lots[0]['ticker']} · {security}"
            quantity = sum((Decimal(lot["quantity"]) for lot in summary_lots), Decimal(0))
            amount = sum((Decimal(lot["amount"]) for lot in summary_lots if lot.get("amount") not in (None, "")), Decimal(0))
            unit = amount / (quantity * 100) if quantity else None
        data.append([Paragraph(escape(label), subtotal_style), "", "", "",
                     format(quantity.normalize(), ",f"), money(amount), money(unit) if unit is not None else "—"])
        subtotal_rows.append(len(data) - 1)

    subtotal_style = ParagraphStyle("OpenTaxLotSubtotal", parent=body, fontName="Helvetica-Bold")
    group_row_ranges = []
    active_key = None
    active_lots = []
    active_start = 1
    for lot in lots:
        key = group_key(lot)
        if key != active_key:
            if active_lots:
                before_subtotal = len(data)
                add_subtotal(active_lots)
                if len(data) > before_subtotal:
                    group_row_ranges.append((active_start, len(data) - 1))
            active_key, active_lots = key, []
            active_start = len(data)
        data.append([Paragraph(escape(lot["description"]), body), lot["side"].title(),
                     lot["acquired"], lot["term"].title(), lot["quantity"], money(lot["amount"]),
                     money(lot["unit_amount"])])
        if key is not None:
            active_lots.append(lot)
    if active_lots:
        before_subtotal = len(data)
        add_subtotal(active_lots)
        if len(data) > before_subtotal:
            group_row_ranges.append((active_start, len(data) - 1))
    table = LongTable(data, colWidths=[210, 60, 84, 80, 80, 100, 74], repeatRows=1,
                      hAlign="LEFT", splitInRow=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ink), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (4, 1), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, 0), 1, gold), ("LINEBELOW", (0, 1), (-1, -1), .3, colors.HexColor("#D5DADD")),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ] + [("LINEABOVE", (0, row), (-1, row), .75, gold) for row in subtotal_rows]
        + [("FONTNAME", (0, row), (-1, row), "Helvetica-Bold") for row in subtotal_rows]
        + [("BACKGROUND", (0, row), (-1, row), colors.HexColor("#F7F3E8")) for row in subtotal_rows]
        + [("NOSPLIT", (0, start), (-1, end)) for start, end in group_row_ranges]))
    doc.build([table], onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


def build_cash_activity_report(broker, account, groups, title="", account_classification="Unknown / Unknown", *, year=0, show_account=False,
                               activity_periods=(), grouping=None, show_details=True, duplicate_candidate_count=0):
    output = BytesIO()
    width, height = landscape(letter)
    title = title.strip()[:300] or "Cash Activity Report"
    doc = SimpleDocTemplate(output, pagesize=(width, height), title=title,
                            leftMargin=34, rightMargin=34, topMargin=75, bottomMargin=38)
    body = ParagraphStyle("CashActivity", fontName="Helvetica", fontSize=8, leading=11)
    heading = ParagraphStyle("CashActivityHeading", fontName="Helvetica-Bold", fontSize=12,
                             leading=15)
    story = []
    ink = colors.HexColor("#182229")
    gold = colors.HexColor("#C6A45C")
    logo = Path(__file__).parent / "static" / "apple-touch-icon.png"

    def decorate(canvas, document):
        canvas.saveState()
        canvas.drawImage(str(logo), 38, height-55, width=34, height=34, mask="auto")
        canvas.setFillColor(ink)
        draw_report_title(canvas, 82, height-37, width-120, title)
        canvas.setFont("Helvetica", 10)
        scope = "   |   ".join(part for part in (broker, f"{'Accounts' if show_account else 'Account'} {account}",
                                                   f"Tax year {year}" if year else "All years" if grouping else "All dates",
                                                   grouping.title() if grouping else "", account_classification) if part)
        size = min(10, 10 * (width - 120) / canvas.stringWidth(scope, "Helvetica", 10))
        canvas.setFont("Helvetica", size)
        canvas.drawString(82, height-52, scope)
        canvas.setStrokeColor(gold)
        canvas.line(38, height-64, width-38, height-64)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width-38, 20, f"Rocking Horse Trading Co.   |   {document.page}")
        canvas.restoreState()

    def money(value):
        return "—" if value is None else f"${Decimal(value):,.2f}"

    if duplicate_candidate_count:
        story.extend([Paragraph(
            f"Review required: {duplicate_candidate_count} possible duplicate groups in selected account/date scope "
            "(before note filtering). Totals include all selected stored rows; reconcile against brokerage statements.",
            body), Spacer(1, 10)])
    if groups:
        summary_style = ParagraphStyle(
            "CashActivitySummaryHeading", fontName="Helvetica-Bold", fontSize=12,
            leading=15, textColor=ink, spaceAfter=5, keepWithNext=True,
        )
        summary_rows = [[("Year" if grouping == "annual" else INCOME_PERIOD_HEADINGS[grouping]) if grouping else "Activity type",
                         "Transactions", "Cash In", "Cash Out", "Net amount"]]
        valid_subtotals = []
        total_in = total_out = Decimal("0.00")
        summary_groups = activity_periods if grouping else groups
        for group in summary_groups:
            subtotal = group.get("subtotal")
            if subtotal is not None:
                valid_subtotals.append(Decimal(str(subtotal)))
            cash_in = cash_out = Decimal("0.00")
            for activity in group["groups"] if grouping else [group]:
                for transaction in activity["rows"]:
                    if transaction["amount"] is None:
                        continue
                    amount = Decimal(str(transaction["amount"]))
                    if amount > 0:
                        cash_in += amount
                    elif amount < 0:
                        cash_out -= amount
            total_in += cash_in
            total_out += cash_out
            summary_rows.append([
                group["label"] if grouping else group["type"],
                str(group["count"] if grouping else len(group["rows"])),
                money(cash_in), money(cash_out), money(subtotal),
            ])
        total = sum(valid_subtotals, Decimal("0.00")) if len(valid_subtotals) == len(summary_groups) else None
        summary_rows.append(["Net total", str(sum(len(group["rows"]) for group in groups)),
                             money(total_in), money(total_out), money(total)])
        summary = Table(summary_rows, colWidths=[215, 80, 100, 100, 100], hAlign="LEFT", repeatRows=1)
        summary.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), ink),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F0F2F3")),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("LINEBELOW", (0, 0), (-1, 0), 1, gold),
            ("LINEABOVE", (0, -1), (-1, -1), 1, gold),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.extend([Paragraph("Cash Flow Summary", summary_style), summary, Spacer(1, 10)])

    if groups and (year or grouping):
        month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        by_year = {}
        for group in groups:
            for transaction in group["rows"]:
                day = date.fromisoformat(transaction["date"])
                amounts = by_year.setdefault(day.year, {}).setdefault(group["type"], [None] * 12)
                if transaction["amount"] is not None:
                    month = day.month - 1
                    amounts[month] = (amounts[month] or Decimal("0.00")) + Decimal(transaction["amount"])
        story.extend([PageBreak(), Paragraph("Activity Type Summary", summary_style)])
        for calendar_year, activity in sorted(by_year.items()):
            monthly_rows = [["Activity type", *month_names, "Type total"]]
            for label, amounts in activity.items():
                monthly_rows.append([
                    Paragraph(escape(label), body),
                    *(money(amount) for amount in amounts),
                    money(sum(amount for amount in amounts if amount is not None)),
                ])
            if not year:
                story.append(Paragraph(str(calendar_year), summary_style))
            monthly = Table(monthly_rows, colWidths=[112, *([45] * 12), 64],
                            hAlign="LEFT", repeatRows=1)
            monthly.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), ink),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (-1, 1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (-1, 1), (-1, -1), colors.HexColor("#F0F2F3")),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("LINEBELOW", (0, 0), (-1, 0), 1, gold),
                ("LINEBELOW", (0, 1), (-1, -1), .3, colors.lightgrey),
            ]))
            story.extend([monthly, Spacer(1, 10)])

    detail_groups = [(period["label"] + " · " + group["type"], group)
                     for period in activity_periods for group in period["groups"]] if grouping else [
                         (group["type"], group) for group in groups
                     ]
    if not show_details:
        detail_groups = []
    if detail_groups:
        detail_title = f"{grouping.title()} Cash Transaction Detail" if grouping else "Cash Transaction Detail"
        story.extend([PageBreak(), Paragraph(detail_title, summary_style)])
    for label, group in detail_groups:
        story.append(Paragraph(escape(label), heading))
        rows = [["Date", *(["Account"] if show_account else []), "Transaction", "Ticker", "Description", "Amount"]]
        for row in group["rows"]:
            action = escape(row["action"] or "")
            if row.get("note"):
                action += "<br/>" + escape(row["note"])
            rows.append([row["date"] or "—", *([Paragraph(escape(row["account"]), body)] if show_account else []), Paragraph(action, body),
                         row["symbol"] or "—", Paragraph(escape(row.get("original_description", row["description"]) or ""), body),
                         money(row["amount"])])
        rows.append(["Subtotal", *([""] * (len(rows[0]) - 2)), money(group["subtotal"])])
        table = LongTable(rows, colWidths=[65, 100, 140, 55, 253, 85] if show_account else [75, 175, 80, 283, 85], repeatRows=1, splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), ink),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEABOVE", (0, -1), (-1, -1), 1, gold),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ]))
        story.extend([table, Spacer(1, 12)])
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


def trade_sheet_dte_subtotals(headings, rows, total_rows):
    dte_column = headings.index("DTE")
    total_rows = set(total_rows)
    output, totals = [], []
    for is_total, block in groupby(enumerate(rows), key=lambda entry: entry[0] in total_rows):
        block_rows = [row for _, row in block]
        if is_total:
            totals.extend(range(len(output), len(output) + len(block_rows)))
            output.extend(block_rows)
            continue
        for dte, group in groupby(block_rows, key=lambda row: row[dte_column]):
            detail = list(group)
            output.extend(detail)
            subtotal = [""] * len(headings)
            subtotal[0] = "DTE subtotal"
            subtotal[dte_column] = dte
            amounts = {}
            for column, heading in enumerate(headings):
                if heading not in ("# Calls", "Action Value", "Cost", "Income", "Assigned", "Maximum"):
                    continue
                values = [row[column].replace("$", "").replace(",", "").replace("−", "-") for row in detail]
                if not any(values) and heading == "Action Value":
                    continue
                if all(re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value)
                       or (value == "" and heading == "Action Value") for value in values):
                    amount = sum((Decimal(value or "0") for value in values), Decimal(0))
                    amounts[heading] = amount
                    subtotal[column] = f"{amount:,}" if heading == "# Calls" else f"${amount:,.2f}"
                else:
                    subtotal[column] = "—"
            if "Return %" in headings:
                cost, income = amounts.get("Cost"), amounts.get("Income")
                subtotal[headings.index("Return %")] = f"{income / cost:.2%}" if cost and income is not None else "—"
            totals.append(len(output))
            output.append(subtotal)
    return output, totals


def build_holdings_report(account, timestamp, headings, rows, summary, note, *,
                          title=None, column_widths=None, total_rows=(), analysis=(), month_rows=(),
                          show_negatives_in_red=False, fit_columns=False, ledger_columns=(),
                          header_background=None, dte_grouped=False):
    output = BytesIO()
    width, height = landscape(letter)
    title = title or f"Holdings Report for {account}"
    doc = SimpleDocTemplate(output, pagesize=(width, height), title=title,
                            leftMargin=34, rightMargin=34, topMargin=75, bottomMargin=38)
    ink = colors.HexColor("#182229")
    gold = colors.HexColor("#C6A45C")
    logo = Path(__file__).parent / "static" / "apple-touch-icon.png"
    body = ParagraphStyle("Holdings", fontName="Helvetica", fontSize=8, leading=11)
    header = ParagraphStyle("HoldingsHeader", parent=body, fontName="Helvetica-Bold",
                            textColor=colors.white)

    def decorate(canvas, document):
        canvas.saveState()
        canvas.drawImage(str(logo), 38, height-55, width=34, height=34, mask="auto")
        canvas.setFillColor(ink)
        draw_report_title(canvas, 82, height-37, width-120, title)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(82, height-52, f"As of {timestamp}")
        canvas.setStrokeColor(gold)
        canvas.line(38, height-64, width-38, height-64)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width-38, 20, f"Rocking Horse Trading Co.   |   {document.page}")
        canvas.restoreState()

    total_rows = set(total_rows)
    month_rows = set(month_rows)
    column_padding = []
    if fit_columns:
        padding = 4
        text_widths = [stringWidth(label, header.fontName, header.fontSize) for label in headings]
        for index, row in enumerate(rows):
            if index in month_rows:
                continue
            font = header.fontName if index in total_rows else body.fontName
            for column, value in enumerate(row):
                if column == 0 and index in total_rows and not row[1]:
                    continue  # Subtotal labels already span the first two columns.
                text_widths[column] = max(text_widths[column], *(
                    stringWidth(line, font, body.fontSize) for line in value.split("\n")
                ))

        # Reserve the frame's 6 pt inset on each side and a little room for rounding.
        available = doc.width - 12 - (padding * 2 + 1) * len(headings)
        scale = min(1, available / sum(text_widths)) if any(text_widths) else 1
        extra = (available - scale * sum(text_widths)) / len(headings)
        column_widths = [cell_width * scale + padding * 2 + 1 + extra for cell_width in text_widths]
        body = ParagraphStyle("TradeSheetBody", parent=body, fontSize=body.fontSize * scale)
        header = ParagraphStyle("TradeSheetHeader", parent=header, fontSize=body.fontSize)
        column_padding = [
            ("LEFTPADDING", (0, 0), (-1, -1), padding),
            ("RIGHTPADDING", (0, 0), (-1, -1), padding),
        ]

    ledger_columns = set(ledger_columns)
    header_number = ParagraphStyle("HoldingsHeaderNumber", parent=header, alignment=TA_RIGHT)
    cells = [[Paragraph(escape(label), header_number if label in ledger_columns else header)
              for label in headings]]
    total = ParagraphStyle("ReportTotal", parent=body, fontName="Helvetica-Bold")
    body_number = ParagraphStyle("HoldingsBodyNumber", parent=body, alignment=TA_RIGHT)
    total_number = ParagraphStyle("HoldingsTotalNumber", parent=total, alignment=TA_RIGHT)
    trade_styles = []
    shade_ticker = False
    for index, row in enumerate(rows):
        table_row = index + 1
        if index in month_rows:
            trade_styles.extend([
                ("SPAN", (0, table_row), (-1, table_row)),
                ("BACKGROUND", (0, table_row), (-1, table_row), colors.HexColor("#E6E8E9")),
                ("LINEABOVE", (0, table_row), (-1, table_row), 1, gold),
            ])
            cells.append([Paragraph(escape(row[0]), total), *([""] * (len(headings) - 1))])
            shade_ticker = False
            continue
        is_total = index in total_rows
        is_month_subtotal = is_total and month_rows and (index + 1 in month_rows or index == len(rows) - 2)
        is_grand_total = is_total and row[0] == "Grand total"
        if shade_ticker and not dte_grouped and not is_grand_total and not is_month_subtotal:
            trade_styles.append(("BACKGROUND", (0, table_row), (-1, table_row), colors.HexColor("#FAF3DF")))
        if dte_grouped and row[0] == "DTE subtotal":
            trade_styles.extend([
                ("LINEABOVE", (0, table_row), (-1, table_row), 1, gold),
                ("NOSPLIT", (0, table_row - 1), (-1, table_row)),
            ])
        if is_total and row[1] == "":
            trade_styles.append(("SPAN", (0, table_row), (1, table_row)))
        if is_total and not is_grand_total:
            shade_ticker = not shade_ticker
        style = total if is_total else body
        number_style = total_number if is_total else body_number
        row_cells = []
        for label, value in zip(headings, row):
            content = escape(value).replace("\n", "<br/>")
            if show_negatives_in_red and re.fullmatch(r"\s*(?:[-−]\$?|\$[-−])\d[\d,]*(?:\.\d+)?%?\s*", value):
                content = f'<font color="#a12531">{content}</font>'
            row_cells.append(Paragraph(content, number_style if label in ledger_columns else style))
        cells.append(row_cells)

    table = LongTable(cells, colWidths=column_widths or [49, 76, 49, 50, 62, 56, 66, 66, 240],
                      repeatRows=1, splitInRow=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_background) if header_background else ink),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, 0), 1, gold),
        *([] if dte_grouped else [("LINEBELOW", (0, 1), (-1, -1), .35, colors.lightgrey)]),
        *column_padding,
        *trade_styles,
    ]))
    story = []
    if summary:
        story.append(Paragraph(escape(summary), body))
    if note:
        story.append(Paragraph(f"Totals exclude missing values ({escape(note)}).", body))
    story.extend([Spacer(1, 10), table])
    if analysis:
        section = ParagraphStyle("TradeSheetSection", parent=total, fontSize=12, leading=15,
                                 spaceBefore=12, spaceAfter=6, keepWithNext=True)
        ticker = ParagraphStyle("TradeSheetTicker", parent=total, fontSize=10, leading=13,
                                spaceBefore=8, spaceAfter=4, keepWithNext=True)
        detail = ParagraphStyle("TradeSheetDetail", parent=body, spaceAfter=7)
        tone_colors = {"positive": "#21633e", "negative": "#9a292c", "neutral": "#47596c"}
        story.append(Paragraph("Three Peaks trade analysis", section))
        story.append(Paragraph("Uses saved research and displayed quotes. News headlines without a saved impact "
                               "assessment are shown as Neutral.", detail))
        previous_symbol = None
        for point in analysis:
            symbol = point["symbol"]
            if symbol != previous_symbol:
                story.append(Paragraph(escape(symbol or "Three Peaks news context"), ticker))
                previous_symbol = symbol
            tone = point["tone"]
            marker = f'<font color="{tone_colors[tone]}"><b>{tone.title()}</b></font>'
            url = point.get("url", "")
            source = " " + _research_link(url, "Source") if url else ""
            label = escape(normalize_pdf_text(point["label"]))
            story.append(Paragraph(f"{marker} &nbsp; <b>{label}</b><br/>"
                                   f'{_research_pdf_text(point["text"])}{source}', detail))
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()
