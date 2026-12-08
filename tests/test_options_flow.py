from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.options import options_flow


NOW = datetime(2026, 12, 8, 21, 30, tzinfo=timezone.utc)
EXPIRY = "2026-12-18"


def option(kind, volume, *, identifier=None, session=NOW, expiry=EXPIRY):
    return {
        "symbol": identifier or f"XYZ_{kind}",
        "underlying": "XYZ",
        "expiration_date": expiry,
        "option_type": kind,
        "volume": volume,
        "trade_date": int(session.timestamp() * 1000) if session else None,
    }


def summarize(*rows):
    return options_flow.summarize_volume({"options": {"option": list(rows)}}, symbol="XYZ",
                                         expiry=EXPIRY, source="tradier", now=NOW)


class VolumeSummaryTest(unittest.TestCase):
    def test_traded_volume_counts_each_option_once(self):
        call = option("call", 20)
        put = option("put", "15")
        result = summarize(call, call, put)
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["session_date"], "2026-12-08")
        self.assertEqual(result["call_volume"], 20)
        self.assertEqual(result["put_volume"], 15)
        self.assertEqual(result["put_call_ratio"], .75)
        self.assertEqual(result["buy_write"]["status"], "unavailable")

    def test_mixed_sessions_are_partial_and_cannot_produce_ratio(self):
        result = summarize(
            option("call", 20),
            option("put", 15, session=NOW - timedelta(days=1)),
            option("put", 5, identifier="XYZ_second_put"),
        )
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["session_date"], "2026-12-08")
        self.assertEqual(result["put_volume"], 5)
        self.assertIsNone(result["put_call_ratio"])

    def test_missing_wrong_expiry_and_conflicting_duplicates_are_excluded(self):
        result = summarize(option("call", True), option("put", 15, expiry="2026-12-25"),
                           option("put", 12), option("put", 18), option("call", 50, session=None))
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["call_volume"])
        self.assertIsNone(result["put_volume"])

    def test_zero_volume_is_numeric_but_zero_call_denominator_has_no_ratio(self):
        result = summarize(option("call", 0, session=None), option("put", 10))
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["call_volume"], 0)
        self.assertIsNone(result["put_call_ratio"])


class OptionsFlowProviderTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        options_flow._CACHE.clear()
        self.addCleanup(options_flow._CACHE.clear)

    async def test_nearest_expiry_reuses_cached_chain_and_returns_independent_data(self):
        observed = datetime.now(timezone.utc).astimezone(options_flow.EASTERN)
        session = observed - timedelta(days=max(0, observed.weekday() - 4))
        nearby = observed.date() + timedelta(days=14)
        expiry = nearby.isoformat()
        later = (nearby + timedelta(days=7)).isoformat()
        provider = AsyncMock()
        provider.get.side_effect = [
            {"expirations": {"date": [later, expiry, "invalid"]}},
            {"options": {"option": [
                option("call", 100, session=session, expiry=expiry),
                option("put", 50, session=session, expiry=expiry),
            ]}},
        ]
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test", "TRADIER_BASE_URL": "https://sandbox.tradier.com/v1"}):
            with patch("app.options.api.Tradier", return_value=provider):
                first = await options_flow.options_flow("xyz")
                first["buy_write"]["status"] = "changed"
                repeated = await options_flow.options_flow("XYZ", nearby)
                self.assertEqual(repeated["buy_write"]["status"], "unavailable")
                self.assertEqual(repeated["status"], "available")
                self.assertEqual(repeated["source"], "tradier_sandbox")
                self.assertEqual(repeated["put_call_ratio"], 0.5)
                self.assertEqual(provider.get.await_count, 2)
                provider.close.assert_awaited_once()
                self.assertEqual(provider.get.await_args.args[1]["expiration"], expiry)

    async def test_no_credentials_does_not_request_or_return_demo_data(self):
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": ""}):
            with patch("app.options.api.Tradier") as provider:
                result = await options_flow.options_flow("XYZ")
                provider.assert_not_called()
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["source"])
        self.assertIsNone(result["call_volume"])

    async def test_transport_failure_is_unavailable_and_sanitized(self):
        provider = AsyncMock()
        provider.get.side_effect = httpx.ConnectError("untrusted detail")
        with patch.dict(os.environ, {"TRADIER_API_TOKEN": "test"}):
            with patch("app.options.api.Tradier", return_value=provider):
                result = await options_flow.options_flow("XYZ")
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("untrusted detail", result["reason"])
        provider.close.assert_awaited_once()
