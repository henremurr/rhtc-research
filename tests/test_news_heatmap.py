import unittest
from app.options.news import news_ticker_matcher


class NewsTickerHeatmapTests(unittest.TestCase):
    def setUp(self):
        self.matches = news_ticker_matcher(
            {"NVDA", "MU", "LNG", "OKLO", "CASH", "AMD"},
            [
                {"symbol": "NVDA", "company": "NVIDIA Corporation", "domain": "nvidia.com"},
                {"symbol": "MU", "company": "Micron Technology, Inc.", "domain": "micron.com"},
                {"symbol": "OKLO", "company": "Oklo Inc.", "domain": "shared.com"},
                {"symbol": "AMD", "company": "Advanced Micro Devices, Inc.", "domain": "shared.com"},
                {"symbol": "LNG", "company": "Cheniere Energy Inc.", "domain": ""},
            ],
        )

    def test_company_names_cashtags_and_exchange_symbols(self):
        self.assertEqual(self.matches({"title": "NVIDIA and Micron Technology expand", "snippet": "NASDAQ: MU, $OKLO and NVDA."}, ""), ["MU", "NVDA", "OKLO"])
        self.assertEqual(self.matches({"title": "Advanced Micro Devices published results"}, ""), ["AMD"])

    def test_unmatched_and_ambiguous_references(self):
        self.assertEqual(self.matches({"title": "AI and LNG (LNG) drive demand; CASH and $OTHER"}, ""), [])
        self.assertEqual(self.matches({"title": "NYSE: LNG"}, ""), ["LNG"])
        self.assertEqual(self.matches({"title": "Cheniere Energy announces expansion"}, ""), ["LNG"])

    def test_corporate_source_and_shared_domain(self):
        self.assertEqual(self.matches({"title": "Earnings update"}, "nvidia.com"), ["NVDA"])
        self.assertEqual(self.matches({"title": "Earnings update"}, "shared.com"), [])
        self.assertEqual(self.matches({"title": "Oklo update"}, "shared.com"), ["OKLO"])

# Run database cleanup regression with the existing news heatmap CI suite.
from test_residual_assignments import ResidualAssignmentsTest
