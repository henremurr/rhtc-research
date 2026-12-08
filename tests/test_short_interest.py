import json
from datetime import date
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.options import short_interest as interest


TODAY = date(2026, 12, 8)


def row(symbol="AAPL", settlement="2026-11-30", **changes):
    return {
        "issueSymbolIdentifier": symbol,
        "settlementDate": settlement,
        "currentShortPositionQuantity": 12000,
        "averageDailyVolumeQuantity": 5000,
        "daysToCoverQuantity": "2.40",
    } | changes


class ShortInterestTests(unittest.IsolatedAsyncioTestCase):
    def test_latest_fresh_issue_matches_by_symbol_and_settlement_date(self):
        result = interest.parse_equity_short_interest([
            row("MSFT", "2026-12-06", currentShortPositionQuantity=15000),
            row(settlement="2026-12-15"),
            row(settlement="2026-11-12", currentShortPositionQuantity=9999),
            row(),
        ], "AAPL", TODAY)
        self.assertEqual(result["settlement_date"], "2026-11-30")
        self.assertEqual(result["short_interest_shares"], 12000)
        self.assertEqual(result["days_to_cover"], 2.4)
        self.assertEqual(result["average_daily_volume_shares"], 5000)
        self.assertEqual(result["source"], "FINRA Equity Short Interest")
        self.assertNotIn("short_volume_pct", result)

    def test_missing_values_do_not_substitute_short_volume_or_guess_days_to_cover(self):
        missing = row(daysToCoverQuantity=None, short_volume_pct=8.1)
        self.assertIsNone(interest.parse_equity_short_interest([missing], "AAPL", TODAY)["days_to_cover"])
        self.assertIsNone(interest.parse_equity_short_interest(
            [row(settlement="2026-10-01"), row(currentShortPositionQuantity="NaN")], "AAPL", TODAY))
        for invalid in (True, -1, "1.2", "inf", "1e999999999999"):
            self.assertIsNone(interest.parse_equity_short_interest(
                [row(currentShortPositionQuantity=invalid)], "AAPL", TODAY))
        with self.assertRaises(ValueError):
            interest.parse_equity_short_interest([row(), row(currentShortPositionQuantity=12500)], "AAPL", TODAY)

    async def test_finra_lookup_is_a_bounded_read_only_symbol_query(self):
        def provider(request):
            self.assertEqual(str(request.url), interest.DATASET)
            self.assertEqual(request.method, "POST")
            query = json.loads(request.content)
            self.assertEqual(query["compareFilters"], [{
                "compareType": "EQUAL", "fieldName": "issueSymbolIdentifier", "fieldValue": "AAPL",
            }])
            self.assertEqual(query["sortFields"], ["-settlementDate"])
            self.assertEqual(query["limit"], 10)
            return httpx.Response(200, json=[row()])

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            result = await interest._fetch(client, "AAPL", TODAY)
        self.assertEqual(result["short_interest_shares"], 12000)

    async def test_lookup_coerces_symbols_and_caches_provider_failures(self):
        with patch.dict(interest._CACHE, clear=True), patch.object(
            interest, "_fetch", new_callable=AsyncMock, side_effect=httpx.ConnectError("upstream")
        ) as fetch:
            self.assertIsNone(await interest.short_interest("invalid/symbol"))
            self.assertIsNone(await interest.short_interest(" aapl "))
            self.assertIsNone(await interest.short_interest("AAPL"))
            fetch.assert_awaited_once()
