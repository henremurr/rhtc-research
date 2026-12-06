import asyncio
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from app.options.dashboard_review import load, save
from app.options.strategic_calendar import KEY
from app.options.strategic_calendar_outcomes import (
    _forecast_for_event,
    parse_bea_index,
    parse_bea_release,
    parse_bls_release,
    refresh_economic_outcomes,
)


CPI = """<pre>
Transmission of material in this release is embargoed until USDL-25-1356
8:30 a.m. (ET) Thursday, September 11, 2025

CONSUMER PRICE INDEX - AUGUST 2025

The Consumer Price Index for All Urban Consumers (CPI-U) increased 0.4 percent
on a seasonally adjusted basis in August. Over the last 12 months,
the all items index increased 2.9 percent before seasonal adjustment.
The index for all items less food and energy rose 0.3 percent in August.
The all items less food and energy index rose 3.1 percent over the last 12 months.
</pre>"""
EVENT = {
    "feed": "BLS", "title": "Consumer Price Index", "uid": "bls-cpi-2025-08",
    "status": "scheduled", "date": "2025-09-11", "category": "Macro",
}
FORECAST = {
    "Country": "United States", "Date": "2025-09-11T12:30:00",
    "ReferenceDate": "2025-08-31T00:00:00", "Event": "Inflation Rate MoM",
    "Forecast": "0.3%", "Actual": "", "TEForecast": "0.2%",
}
PCE = """<article>
<div>EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026</div>
<h1>Personal Income and Outlays, October 2026</h1>
<p>From the preceding month, the PCE price index for October decreased 0.1 percent.
Excluding food and energy, the PCE price index also increased 0.3 percent.</p>
<p>From the same month one year ago, the PCE price index for October increased
3.8 percent. Excluding food and energy, the PCE price index increased 3.3 percent
from one year ago.</p>
</article>"""
GDP = """<article>
<p>EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026</p>
<p>Real gross domestic product (GDP) increased at an annual rate of 4.3 percent
in the third quarter of 2026, according to the second estimate released today.</p>
</article>"""
DAY_BEFORE = datetime(2025, 9, 10, 14, tzinfo=timezone.utc)
RELEASE_DAY = datetime(2025, 9, 11, 14, tzinfo=timezone.utc)


class EconomicOutcomeParsingTest(unittest.TestCase):
    def test_cpi_confirms_exact_date_and_reference_month(self):
        result = parse_bls_release(CPI, "cpi", "2025-09-11")
        self.assertEqual(result["reference_period"], "2025-08")
        self.assertEqual(result["release_time_et"], "2025-09-11T08:30:00-04:00")
        self.assertEqual(result["outcome"], {
            "cpi_mom_pct": 0.4, "cpi_yoy_pct": 2.9, "core_cpi_mom_pct": 0.3, "core_cpi_yoy_pct": 3.1,
        })
        with self.assertRaises(ValueError):
            parse_bls_release(CPI, "cpi", "2025-09-10")

    def test_employment_preserves_negative_payroll_change(self):
        release = """<pre>
        Transmission of material in this news release is embargoed until USDL-25-1344
        8:30 a.m. (ET) Friday, September 5, 2025
        THE EMPLOYMENT SITUATION -- AUGUST 2025
        Total nonfarm payroll employment declined by 33,000 in August.
        The unemployment rate, at 4.3 percent, changed little.
        </pre>"""
        self.assertEqual(parse_bls_release(release, "empsit", "2025-09-05")["outcome"],
                         {"nonfarm_payroll_change": -33000, "unemployment_rate_pct": 4.3})

    def test_jolts_uses_reference_month_column_and_full_precision(self):
        release = """<pre>For release 10:00 a.m. (ET) Wednesday, September 3, 2025 USDL-25-1342
        JOB OPENINGS AND LABOR TURNOVER — JULY 2025
        The number of job openings was little changed at 7.2 million in July.</pre>
        <table id="jolts_table1">
        <tr><th>Industry and region</th><th id="jolts_table1.h.1.2">Levels (in thousands)</th></tr>
        <tr><th id="jul-24" headers="jolts_table1.h.1.2">July<br/>2024</th>
        <th id="jul-25" headers="jolts_table1.h.1.2">July<br/>2025 (<a>p</a>)</th></tr>
        <tr><th>Total</th><td headers="jul-24">8,012</td><td headers="jul-25">7,181</td></tr>
        </table>"""
        self.assertEqual(parse_bls_release(release, "jolts", "2025-09-03")["outcome"],
                         {"job_openings": 7181000})
        september = (release.replace("July<br/>", "Sept.<br/>").replace("JULY 2025", "SEPTEMBER 2025")
                     .replace("Wednesday, September 3", "Wednesday, November 5"))
        self.assertEqual(parse_bls_release(september, "jolts", "2025-11-05")["outcome"],
                         {"job_openings": 7181000})

    def test_bea_distinguishes_month_over_month_and_year_over_year(self):
        title = "Personal Income and Outlays, October 2026"
        result = parse_bea_release(PCE, "pce", title, title, "2026-11-25")
        self.assertEqual(result["reference_period"], "2026-10")
        self.assertEqual(result["outcome"], {
            "pce_price_mom_pct": -0.1, "core_pce_price_mom_pct": 0.3,
            "pce_price_yoy_pct": 3.8, "core_pce_price_yoy_pct": 3.3,
        })

    def test_bea_requires_same_gdp_estimate_and_quarter(self):
        release = "GDP (Second Estimate) and Corporate Profits, 3rd Quarter 2026"
        schedule = "Gross Domestic Product, 3rd Quarter 2026 (Second Estimate)"
        result = parse_bea_release(GDP, "gdp", release, schedule, "2026-11-25")
        self.assertEqual(result["outcome"], {"real_gdp_annualized_qoq_pct": 4.3})
        for mismatch in (schedule.replace("Second", "Advance"), schedule.replace("3rd", "2nd")):
            with self.assertRaises(ValueError):
                parse_bea_release(GDP, "gdp", release, mismatch, "2026-11-25")

    def test_bea_index_ignores_offsite_and_non_national_titles(self):
        time = '<td><time datetime="2026-11-25T08:30:00-05:00">November 25, 2026</time></td>'
        links = (
            ('/news/2026/pce-separate', 'Personal Income and Outlays, October 2026'),
            ('https://example.com/news/2026/gdp', 'GDP (Second Estimate), 3rd Quarter 2026'),
            ('/news/2026/gdp-state', 'Gross Domestic Product by State, 3rd Quarter 2026'),
        )
        body = "<table>" + "".join(f'<tr><td><a href="{href}">{title}</a></td>{time}</tr>'
                                 for href, title in links) + "</table>"
        self.assertEqual(parse_bea_index(body), {
            ("2026-11-25", "pce"): {(links[0][1], "https://www.bea.gov" + links[0][0])},
        })

    def test_forecast_uses_only_known_unreleased_survey(self):
        preferred = _forecast_for_event([FORECAST], "cpi", EVENT, DAY_BEFORE)
        self.assertEqual(preferred["cpi_mom_pct"]["value"], 0.3)
        for records in (
            [{**FORECAST, "Actual": "0.4%"}],
            [{**FORECAST, "Forecast": ""}],
            [{**FORECAST, "Forecast": "0.3M"}],
            [FORECAST, {**FORECAST, "Forecast": "0.5%"}],
        ):
            self.assertEqual(_forecast_for_event(records, "cpi", EVENT, DAY_BEFORE), {})
        self.assertEqual(_forecast_for_event([FORECAST], "cpi", EVENT, RELEASE_DAY), {})


class EconomicOutcomeRefreshTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = f"{temporary.name}/state.sqlite"
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT)")
            save(db, KEY, {"events": [dict(EVENT)], "feeds": {}})

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def event(self):
        with closing(self.connect()) as db:
            return load(db, KEY, {})["events"][0]

    @staticmethod
    async def forecasts(now):
        return [FORECAST, {
            **FORECAST, "Event": "Inflation Rate YoY", "Forecast": "2.8%",
            "ReferenceDate": "2025-07-31T00:00:00",
        }]

    @staticmethod
    async def official(url):
        if url.endswith("cpi_09112025.htm"):
            return CPI
        raise AssertionError(f"Unexpected fetch of {url}")

    def test_saves_actuals_and_only_valid_same_reference_period_surprises(self):
        expected = asyncio.run(refresh_economic_outcomes(self.connect, self.official, self.forecasts, DAY_BEFORE))
        self.assertEqual(expected, {"outcomes": 0, "expectations": 2})
        actual = asyncio.run(refresh_economic_outcomes(self.connect, self.official, None, RELEASE_DAY))
        self.assertEqual(actual, {"outcomes": 1, "expectations": 0})
        event = self.event()
        self.assertEqual(event["reaction_date"], "2025-09-11")
        self.assertEqual(event["status"], "confirmed")
        self.assertEqual(event["surprise"], {
            "cpi_mom_pct": {"actual": 0.4, "consensus": 0.3, "difference": 0.1,
                            "unit": "percentage points", "direction": "above"},
        })
        self.assertEqual(set(event["consensus"]), {"cpi_mom_pct"})

    def test_concurrent_reschedule_does_not_get_outdated_release(self):
        async def rescheduled(url):
            with closing(self.connect()) as db, db:
                save(db, KEY, {"events": [{**EVENT, "date": "2025-09-12"}]})
            return await self.official(url)

        count = asyncio.run(refresh_economic_outcomes(self.connect, rescheduled, None, RELEASE_DAY))
        self.assertEqual(count["outcomes"], 0)
        self.assertNotIn("outcome", self.event())

    def test_future_publication_is_not_confirmed(self):
        early = datetime(2025, 9, 11, 12, tzinfo=timezone.utc)
        count = asyncio.run(refresh_economic_outcomes(self.connect, self.official, None, early))
        self.assertEqual(count["outcomes"], 0)
        self.assertEqual(self.event()["status"], "scheduled")
