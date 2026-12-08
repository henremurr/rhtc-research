import json
from datetime import date
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.options import short_interest as interest


TODAY = date(2026, 12, 8)


def row(symbol="AAPL", settlement="2026-11-30", **changes):
    return {
        "symbolCode": symbol,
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

    def test_30_day_change_uses_nearest_settlement_and_requires_nonzero_baseline(self):
        latest = row(settlement="2026-11-13")
        baseline = row(settlement="2026-10-15", currentShortPositionQuantity=10000)
        prior = row(settlement="2026-10-30", currentShortPositionQuantity=11000)
        result = interest.parse_equity_short_interest([latest, baseline, prior], "AAPL", TODAY)
        self.assertEqual(result["short_interest_change_30d_pct"], 20)
        self.assertEqual(result["comparison_settlement_date"], "2026-10-15")
        for rows in ([latest, prior], [latest, baseline | {"currentShortPositionQuantity": 0}]):
            self.assertIsNone(interest.parse_equity_short_interest(
                rows, "AAPL", TODAY
            )["short_interest_change_30d_pct"])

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
            self.assertEqual(query["domainFilters"], [{"fieldName": "symbolCode", "values": ["AAPL"]}])
            self.assertEqual(query["dateRangeFilters"], [{
                "fieldName": "settlementDate", "startDate": "2026-09-17", "endDate": "2026-12-08",
            }])
            self.assertEqual(query["limit"], 10)
            return httpx.Response(200, json=[row()])

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            result = await interest._fetch(client, "AAPL", TODAY)
        self.assertEqual(result["short_interest_shares"], 12000)

    async def test_lookup_coerces_symbols_and_caches_provider_failures(self):
        with patch.dict(interest._CACHE, clear=True), patch.object(
            interest, "_fetch", new_callable=AsyncMock, side_effect=httpx.ConnectError("upstream")
        ) as fetch, patch.object(interest, "_snapshot_report", new_callable=AsyncMock, return_value=None):
            self.assertIsNone(await interest.short_interest("invalid/symbol"))
            self.assertIsNone(await interest.short_interest(" aapl "))
            self.assertIsNone(await interest.short_interest("AAPL"))
            fetch.assert_awaited_once()

    async def test_cdn_checks_nearby_dates_and_reads_the_pipe_delimited_short_interest_file(self):
        requests = []
        body = (
            "accountingYearMonthNumber|symbolCode|issueName|issuerServicesGroupExchangeCode|"
            "marketClassCode|currentShortPositionQuantity|previousShortPositionQuantity|stockSplitFlag|"
            "averageDailyVolumeQuantity|daysToCoverQuantity|revisionFlag|changePercent|changePreviousNumber|settlementDate\n"
            "20261113|AAPL|Company Name|Q|NASDAQ|12000|11900||5000|2.40||0.84|100|2026-11-13\n"
            "20261113|MSFT|Other Inc.|Q|NASDAQ|4000|3900||4500|1.00||2.56|100|2026-11-13\n"
        )

        def provider(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "cdn.finra.org")
            requests.append(request.url.path)
            if request.url.path.endswith("/shrt20261113.csv"):
                return httpx.Response(200, text=body)
            return httpx.Response(403 if request.url.path.endswith("/shrt20261130.csv") else 404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            with patch.object(interest, "_file_snapshot", None), patch.object(interest, "_file_refresh_after", 0):
                aapl = await interest._snapshot_report(client, "AAPL", TODAY)
                msft = await interest._snapshot_report(client, "MSFT", TODAY)
        self.assertTrue(requests[0].endswith("/shrt20261130.csv"))
        self.assertTrue(requests[-1].endswith("/shrt20261113.csv"))
        self.assertEqual(len(requests), len(set(requests)))
        self.assertEqual(aapl["settlement_date"], "2026-11-13")
        self.assertEqual(aapl["days_to_cover"], 2.4)
        self.assertEqual(msft["short_interest_shares"], 4000)

    def test_cdn_refuses_daily_short_sale_columns_and_mismatched_publication_dates(self):
        with self.assertRaises(ValueError):
            interest._parse_snapshot("Date|Symbol|ShortVolume|TotalVolume\n20261130|AAPL|100|1000", TODAY)
        bad_date = ("symbolCode|settlementDate|currentShortPositionQuantity|daysToCoverQuantity|"
                    "averageDailyVolumeQuantity\nAAPL|2026-11-25|12000|2.40|5000")
        with self.assertRaises(ValueError):
            interest._parse_snapshot(bad_date, TODAY)
