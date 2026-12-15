from datetime import date
from decimal import Decimal
from unittest.mock import patch

from app.options import holdings_report


def test_holdings_grouping_and_net_assignment():
    positions = [
        {"symbol": "ZZZ", "account": "First", "quantity": 200, "share_price": 12.5,
         "lt_call": "18", "lt_expy": "291219", "lt_qty": 1, "lt_premium": 200,
         "additional_calls": [
             {"lt_call": "10", "lt_expy": "291219", "lt_qty": 1, "lt_premium": 150},
             {"lt_call": "15", "lt_expy": "191219", "lt_qty": 8, "lt_premium": 900},
         ]},
        {"symbol": "AAA", "account": "Second", "quantity": 100, "share_price": 22,
         "lt_call": "25", "lt_expy": "291219", "lt_qty": 1, "lt_premium": 100},
        {"symbol": "CASH", "account": "First", "quantity": 500, "share_price": 1},
    ]
    stocks, options = holdings_report.holding_rows(positions, date(2026, 12, 14))
    assert [row[0] for row in stocks] == ["First", "Second"]
    assert [row[0] for row in options] == ["AAA", "ZZZ", "ZZZ"]
    assert sum(row[4] for row in stocks) == Decimal("4700.00")
    assert sum(row[5] for row in options) == Decimal("450.00")
    assert sum(row[6] for row in options) == Decimal("600.00")

    with patch.object(holdings_report.api, "read_watchlist", return_value=positions), patch.object(
        holdings_report, "company_names", return_value={"AAA": "A & A Company"}
    ):
        response = holdings_report.active_trading_holdings_report()
    markup = response.body.decode()
    assert "A &amp; A Company" in markup
    assert "$4,700.00" in markup
    assert "$450.00" in markup
    assert "$600.00" in markup
    assert markup.count("Account subtotal") == 2
    assert 'id="holdings-print"' in markup
    assert 'class="report-date"><time' in markup
    assert "Recorded Watchlist holdings" not in markup
    assert "Position cost equals" not in markup
    assert markup.count('class="group"') == 2
