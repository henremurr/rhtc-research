from datetime import date, timedelta
from decimal import Decimal
import unittest

import httpx

from app.options.short_sales import _symbol_average, fetch_latest, parse_daily_file

HEADER = "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"
BODY = HEADER + "20261204|AAOI|250|10|1000|Q,N\n20261204|BAD|9|0|3|Q\n"


class ShortSalesTest(unittest.IsolatedAsyncioTestCase):
    def test_reads_reported_short_volume_and_uses_finra_total(self):
        self.assertEqual(parse_daily_file(BODY, date(2026, 12, 4)), {"AAOI": (250, 1000)})
        with self.assertRaises(ValueError):
            parse_daily_file("<html>Unavailable</html>", date(2026, 12, 4))

    def test_accepts_fractional_shares_from_the_published_file(self):
        row = "20261204|AAOI|1720527.519541|259970.644830|4157261.107446|B,Q,N\n"
        rows = parse_daily_file(HEADER + row, date(2026, 12, 4))
        self.assertEqual(rows["AAOI"], (Decimal("1720527.519541"), Decimal("4157261.107446")))

    def test_20_session_average_weights_sessions_equally_and_requires_full_coverage(self):
        end = date(2026, 12, 4)
        sessions = tuple(
            (end - timedelta(days=offset), {"AAOI": (10, 10) if offset == 0 else (0, 1000)})
            for offset in range(20)
        )
        self.assertEqual(_symbol_average("AAOI", sessions)["average_short_volume_pct"], 5)
        self.assertIsNone(_symbol_average("AAOI", sessions[:-1]))
        self.assertIsNone(_symbol_average("AAOI", sessions[:-1] + ((end, {}),)))

    async def test_uses_previous_file_when_latest_session_is_unpublished(self):
        requested = []

        def respond(request):
            requested.append(request.url.path)
            if request.url.path.endswith("20261204.txt"):
                return httpx.Response(200, text=BODY)
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            result = await fetch_latest(client, date(2026, 12, 7))
        self.assertEqual(result, (date(2026, 12, 4), {"AAOI": (250, 1000)}))
        self.assertEqual(len(requested), 2)
