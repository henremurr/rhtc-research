"""Build the printable Current Holdings report with a page-centered watermark."""

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle


def build_holdings_pdf(timestamp, stock_data, option_data, stock_heading, option_heading, stock_empty, option_empty, *, by_peak=False):
    output = BytesIO()
    width, height = landscape(letter)
    doc = SimpleDocTemplate(output, pagesize=(width, height), leftMargin=30, rightMargin=30,
                            topMargin=68, bottomMargin=28, title="Current Holdings")
    ink = HexColor("#182431")
    border = HexColor("#dedad0")
    body = ParagraphStyle("Holding", fontName="Helvetica", fontSize=9, leading=11, textColor=ink)
    heading = ParagraphStyle("Holding heading", parent=body, fontName="Helvetica-Bold", fontSize=12, leading=15)
    logo = ImageReader(str(Path(__file__).with_name("static") / "holdings-watermark.webp"))
    watermark_size = 397

    def decorate(canvas, document):
        canvas.saveState()
        canvas.setFillAlpha(.27)
        canvas.drawImage(logo, (width - watermark_size) / 2, (height - watermark_size) / 2,
                         width=watermark_size, height=watermark_size, mask="auto")
        canvas.restoreState()
        canvas.setFillColor(ink)
        canvas.setFont("Helvetica-Bold", 19)
        canvas.drawString(36, height - 37, "Current Holdings")
        canvas.setFont("Helvetica-Bold", 13)
        canvas.drawString(208, height - 37, timestamp)

    def section(data, title, empty, widths, numeric_from):
        labels, groups, totals = data
        columns = len(labels)
        if not any(rows for _, rows, _ in groups):
            return [Paragraph(title, heading), Spacer(1, 10), Paragraph(empty, body)]
        rows = [[Paragraph(title, heading)] + [""] * (columns - 1), list(labels)]
        styles = [
            ("SPAN", (0, 0), (-1, 0)),
            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 12),
            ("LINEBELOW", (0, 1), (-1, 1), .5, border),
            ("ALIGN", (numeric_from, 1), (-1, -1), "RIGHT"),
            ("TEXTCOLOR", (0, 0), (-1, -1), ink),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
        ]

        def add_summary(label, values):
            index = len(rows)
            span = columns - len(values)
            rows.append([label] + [""] * (span - 1) + list(values))
            styles.append(("SPAN", (0, index), (span - 1, index)))
            styles.append(("FONTNAME", (0, index), (0, index), "Helvetica-Bold"))
            styles.append(("LINEABOVE", (0, index), (-1, index), .5, border))

        for group_index, (label, holdings, subtotal) in enumerate(groups):
            if label is not None:
                index = len(rows)
                rows.append([Paragraph(f"<b>{escape(label)}</b>", body)] + [""] * (columns - 1))
                styles.extend([("SPAN", (0, index), (-1, index)), ("NOSPLIT", (0, index), (-1, index + 1))])
                if group_index:
                    styles.append(("TOPPADDING", (0, index), (-1, index), 15))
            for values in holdings:
                rows.append([Paragraph(escape(value), body) for value in values[:numeric_from]]
                            + [value.replace("−", "-") for value in values[numeric_from:]])
                styles.append(("LINEBELOW", (0, len(rows) - 1), (-1, len(rows) - 1), .35, border))
            if subtotal is not None:
                add_summary("Peak subtotal" if by_peak else "Account subtotal", subtotal)
        add_summary("Total", [value.replace("−", "-") for value in totals])
        return [LongTable(rows, colWidths=widths, repeatRows=2, hAlign="LEFT", style=TableStyle(styles))]

    stock_widths = [58, 180, 110, 67, 85, 100, 120] if by_peak else [72, 262, 73, 85, 108, 120]
    stock = section(stock_data, stock_heading, stock_empty, stock_widths, 3 if by_peak else 2)
    options = section(option_data, option_heading, option_empty, [62, 160, 120, 75, 58, 62, 87, 96], 4)
    doc.build([*stock, PageBreak(), *options], onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()
