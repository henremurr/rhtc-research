from datetime import date
import unittest

import httpx

from app.options.short_sales import fetch_latest, parse_daily_file

HEADER = "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"
BODY = HEADER + "20261204|AAOI|250|10|1000|Q,N\n20261204|BAD|9|0|3|Q\n"


class ShortSalesTest(unittest.IsolatedAsyncioTestCase):
    def test_reads_reported_short_volume_and_uses_finra_total(self):
        self.assertEqual(parse_daily_file(BODY, date(2026, 12, 4)), {"AAOI": (250, 1000)})
        with self.assertRaises(ValueError):
            parse_daily_file("<html>Unavailable</html>", date(2026, 12, 4))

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
