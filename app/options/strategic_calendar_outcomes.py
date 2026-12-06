"""Acquire official release-vintage economic figures and pre-release survey forecasts."""

import asyncio
import calendar
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import json
import logging
import os
import re
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx

ET = ZoneInfo("America/New_York")
BLS = "https://www.bls.gov"
BEA = "https://www.bea.gov"
FORECAST_API = "https://api.tradingeconomics.com"
FORECAST_SOURCE = "https://tradingeconomics.com/calendar"
BEA_INDEXES = (
    BEA + "/news/current-releases",
    BEA + "/news/archive?field_related_product_target_id=451&created_1=All&title=",
    BEA + "/news/archive?field_related_product_target_id=All&created_1=All&title=Personal%20Income%20and%20Outlays",
)
OFFICIAL_HOSTS = frozenset(("www.bls.gov", "www.bea.gov"))
BLS_TITLES = {
    "Consumer Price Index": "cpi",
    "Producer Price Index": "ppi",
    "Employment Situation": "empsit",
    "Job Openings and Labor Turnover Survey": "jolts",
}
BLS_HEADERS = {
    "cpi": r"CONSUMER PRICE INDEX\s*[-–—]+\s*",
    "ppi": r"PRODUCER PRICE INDEXES?\s*[-–—]+\s*",
    "empsit": r"THE EMPLOYMENT SITUATION\s*[-–—]+\s*",
    "jolts": r"JOB OPENINGS AND LABOR TURNOVER(?:\s*[-–—�]+)?\s+",
}
MONTHS = {name.casefold(): i for i, name in enumerate(calendar.month_name) if i}
MONTH_NAMES = "|".join(calendar.month_name[1:])
RISING = r"increased|rose|advanced|climbed|(?:edged|inched|moved|went) up"
FALLING = r"decreased|fell|dropped|declined|(?:edged|inched|moved|went) down"
CHANGE = rf"(?:(?P<up>{RISING})|(?P<down>{FALLING}))\s+(?P<number>\d+(?:\.\d+)?) percent"
RELEASE_TIME = re.compile(
    rf"\b(?:embargoed until(?: release at)?|for release)\s*(?:USDL[- ]\d{{2}}-\d+\s+)?"
    rf"(?P<hour>\d{{1,2}}):(?P<minute>\d{{2}})\s*(?P<ampm>a\.m\.|p\.m\.)\s*"
    rf"\(?(?:ET|EST|EDT)\)?[,]?\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+"
    rf"(?P<month>{MONTH_NAMES})\s+(?P<day>\d{{1,2}}),\s+(?P<year>20\d{{2}})",
    re.I,
)
FORECAST_EVENTS = {
    "cpi": {
        "inflation rate mom": "cpi_mom_pct",
        "inflation rate yoy": "cpi_yoy_pct",
        "core inflation rate mom": "core_cpi_mom_pct",
        "core inflation rate yoy": "core_cpi_yoy_pct",
    },
    "ppi": {
        "ppi mom": "ppi_mom_pct",
        "ppi yoy": "ppi_yoy_pct",
    },
    "empsit": {
        "non farm payrolls": "nonfarm_payroll_change",
        "unemployment rate": "unemployment_rate_pct",
    },
    "jolts": {"jolts job openings": "job_openings"},
    "pce": {
        "pce price index mom": "pce_price_mom_pct",
        "pce price index yoy": "pce_price_yoy_pct",
        "core pce price index mom": "core_pce_price_mom_pct",
        "core pce price index yoy": "core_pce_price_yoy_pct",
    },
}
STALE_FORECAST_HOURS = 6
MAX_OUTCOMES_PER_REFRESH = 12
logger = logging.getLogger(__name__)
_refresh_lock = asyncio.Lock()


class ReleasePage(HTMLParser):
    """Collect readable text, preformatted release abstracts and semantic table data."""

    def __init__(self, body):
        super().__init__()
        self.parts = []
        self.preformatted = []
        self.tables = {}
        self.row = None
        self.table_id = None
        self._cell = None
        self._pre = None
        self._hidden = None
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style"}:
            self._hidden = tag
        elif tag == "pre":
            self._pre = []
        elif tag == "table":
            self.table_id = attrs.get("id", "")
        elif tag == "tr":
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self._cell = {"text": [], **attrs}
        elif self._cell is not None:
            if tag == "a" and "href" in attrs:
                self._cell["href"] = attrs["href"]
            elif tag == "time" and "datetime" in attrs:
                self._cell["datetime"] = attrs["datetime"]

    def handle_endtag(self, tag):
        if tag == self._hidden:
            self._hidden = None
        elif tag == "pre" and self._pre is not None:
            self.preformatted.append(self.clean(self._pre))
            self._pre = None
        elif tag in {"td", "th"} and self._cell is not None:
            self._cell["text"] = self.clean(self._cell["text"])
            self.row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self.row is not None:
            self.tables.setdefault(self.table_id, []).append(self.row)
            self.row = None
        elif tag == "table":
            self.table_id = None

    def handle_data(self, text):
        if self._hidden or not text.strip():
            return
        self.parts.append(text)
        if self._pre is not None:
            self._pre.append(text)
        if self._cell is not None:
            self._cell["text"].append(text)

    @staticmethod
    def clean(parts):
        return " ".join(" ".join(parts).replace("\u2212", "-").split())


def _kind(feed, title):
    if feed == "BLS":
        return BLS_TITLES.get(title)
    if feed != "BEA":
        return None
    if title.startswith("Personal Income and Outlays"):
        return "pce"
    if re.match(r"^(?:Gross Domestic Product|GDP)\b", title, re.I) and not re.search(
        r"\bby (?:state|county|industry)\b", title, re.I
    ):
        return "gdp"
    return None


def _publication(text, expected_date):
    for match in RELEASE_TIME.finditer(text):
        parts = match.groupdict()
        day = date(int(parts["year"]), MONTHS[parts["month"].casefold()], int(parts["day"]))
        if day.isoformat() != expected_date:
            continue
        hour = int(parts["hour"])
        if not 1 <= hour <= 12:
            continue
        hour = hour % 12 + (12 if parts["ampm"].casefold() == "p.m." else 0)
        return datetime(day.year, day.month, day.day, hour, int(parts["minute"]), tzinfo=ET)
    raise ValueError("Official release date and time did not match the calendar")


def _monthly(period_match):
    return f"{period_match[2]}-{MONTHS[period_match[1].casefold()]:02d}"


def _reference_quarter(title):
    match = re.search(r"\b([1-4])(?:st|nd|rd|th) Quarter(?: and Year)?\s+(20\d{2})\b", title, re.I)
    return f"{match[2]}-Q{match[1]}" if match else None


def _pce_period(title):
    match = re.search(rf"\bPersonal Income and Outlays,\s+({MONTH_NAMES})\s+(20\d{{2}})\b", title, re.I)
    return _monthly(match) if match else None


def _gdp_stage(title):
    match = re.search(r"\b(advance|second|third) estimate\b", title, re.I)
    return match[1].casefold() if match else None


def _movement(text, before, after=""):
    match = re.search(before + rf"\s+(?:{CHANGE}|(?P<flat>was unchanged|was flat))" + after, text, re.I)
    if match is None:
        return None
    if match["flat"]:
        return 0.0
    value = float(match["number"])
    return -value if match["down"] else value


def _cpi(text):
    return {
        "cpi_mom_pct": _movement(text, r"\(CPI-U\)"),
        "cpi_yoy_pct": _movement(text, r"\ball items index", r"\s+(?:for the 12 months|before seasonal adjustment)"),
        "core_cpi_mom_pct": _movement(text, r"\bindex for all items less food and energy", rf"\s+in (?:{MONTH_NAMES})\b"),
        "core_cpi_yoy_pct": _movement(text, r"\ball items less food and energy index", r"\s+(?:over|for) the last 12 months"),
    }


def _ppi(text):
    return {
        "ppi_mom_pct": _movement(text, r"\bProducer Price Index for final demand"),
        "ppi_yoy_pct": _movement(text, r"\bindex for final demand", r"\s+for the 12 months"),
    }


def _employment(text):
    payroll = re.search(
        rf"\bTotal nonfarm payroll employment (?:changed little in (?:{MONTH_NAMES}) \(([+-][\d,]+)\)|"
        rf"(?:{RISING}|{FALLING})(?: by)? ([\d,]+) in (?:{MONTH_NAMES})\b)", text, re.I
    )
    unemployment = re.search(
        rf"\bunemployment rate(?:, at\s+|\D{{0,50}}?\b(?:to|at|was)\s+)(\d+(?:\.\d+)?) percent",
        text, re.I
    )
    signed_payroll = None
    if payroll:
        signed_payroll = int((payroll[1] or payroll[2]).replace(",", ""))
        if payroll[2] and re.search(rf"\b(?:{FALLING})(?: by)? [\d,]+", payroll[0], re.I):
            signed_payroll = -signed_payroll
    return {
        "nonfarm_payroll_change": signed_payroll,
        "unemployment_rate_pct": float(unemployment[1]) if unemployment else None,
    }


def _jolts(page, reference):
    # The abstract rounds to tenths of a million. Table 1 supplies releases to
    # the nearest thousand. Use semantic column IDs and match the reference month.
    year, month = map(int, reference.split("-"))
    lead = page.tables.get("jolts_table1", [])
    if not lead or not any(cell["text"] == "Levels (in thousands)" for cell in lead[0]):
        return {}
    short_month = r"Sept?" if month == 9 else calendar.month_abbr[month]
    label = rf"(?:{calendar.month_name[month]}|{short_month}\.?)\s+{year}(?:\s*\(\s*p\s*\))?"
    columns = {cell["id"] for row in lead for cell in row
               if cell.get("headers") == "jolts_table1.h.1.2" and cell.get("id")
               and re.fullmatch(label, cell["text"], re.I)}
    total = next((row for row in lead if row and row[0]["text"] in {"Total", "Total nonfarm"}), [])
    matches = [cell["text"] for cell in total if columns.intersection(cell.get("headers", "").split())]
    if len(matches) != 1 or not re.fullmatch(r"[\d,]+", matches[0]):
        return {}
    return {"job_openings": int(matches[0].replace(",", "")) * 1000}


def parse_bls_release(body, kind, day):
    page = ReleasePage(body)
    headline = BLS_HEADERS[kind] + rf"({MONTH_NAMES})\s+(20\d{{2}})"
    for abstract in page.preformatted:
        match = re.search(headline, abstract, re.I)
        if match:
            break
    else:
        raise ValueError("Archived BLS release abstract was not recognized")
    published = _publication(abstract, day)
    reference = _monthly(match)
    if reference >= day[:7]:
        raise ValueError("Archived BLS reference month did not precede publication")
    text = abstract[match.end():]
    if kind == "jolts":
        figures = _jolts(page, reference)
    else:
        figures = {"cpi": _cpi, "ppi": _ppi, "empsit": _employment}[kind](text)
    return _result(published, reference, figures)


def _result(published, reference, figures):
    actual = {metric: value for metric, value in figures.items() if value is not None}
    if not actual:
        raise ValueError("Official release contained no supported metric")
    return {
        "outcome": actual,
        "reference_period": reference,
        "release_time_et": published.isoformat(),
        # Triggers the first eligible session search only for verified pre-close
        # US economic releases. The analytics provider resolves holidays.
        **({"reaction_date": published.date().isoformat()} if published.hour < 13 else {}),
    }


def parse_bea_index(body):
    """Resolve exact-date releases from official BEA listings, excluding other domains."""
    page = ReleasePage(body)
    releases = {}
    for rows in page.tables.values():
        for row in rows:
            if len(row) != 2 or not row[0].get("href") or not row[1].get("datetime"):
                continue
            title = row[0]["text"]
            kind = _kind("BEA", title)
            source = urljoin(BEA, row[0]["href"])
            url = urlsplit(source)
            if not kind or url.scheme != "https" or url.netloc != "www.bea.gov" or not re.fullmatch(
                r"/news/20\d{2}/[a-z0-9-]+", url.path
            ) or url.query or url.fragment:
                continue
            try:
                published = datetime.fromisoformat(row[1]["datetime"])
            except ValueError:
                continue
            if not published.tzinfo:
                continue
            key = (published.astimezone(ET).date().isoformat(), kind)
            releases.setdefault(key, set()).add((title, source))
    return releases


def parse_bea_release(body, kind, release_title, scheduled_title, day):
    text = ReleasePage.clean(ReleasePage(body).parts)
    published = _publication(text, day)
    if kind == "gdp":
        reference = _reference_quarter(release_title)
        if not reference or _reference_quarter(scheduled_title) != reference:
            raise ValueError("BEA GDP reference quarter was not verified")
        stage = _gdp_stage(scheduled_title)
        if not stage or stage != _gdp_stage(release_title):
            raise ValueError("BEA GDP estimate stage was not verified")
        metric = re.search(
            rf"\bReal gross domestic product \(GDP\s*\)\s+(?:(?P<up>{RISING})|(?P<down>{FALLING}))\s+"
            r"at an annual rate of (\d+(?:\.\d+)?) percent", text, re.I
        )
        figures = {"real_gdp_annualized_qoq_pct": (
            float(metric[3]) * (-1 if metric["down"] else 1) if metric else None
        )}
    else:
        reference = _pce_period(release_title)
        if not reference or reference != _pce_period(scheduled_title):
            raise ValueError("BEA PCE reference month was not verified")
        month = calendar.month_name[int(reference[-2:])]
        preceding, _, year_ago = text.partition("From the same month one year ago,")
        pce = rf"\bPCE price index(?: for {month})?"
        figures = {
            "pce_price_mom_pct": _movement(preceding.split("From the preceding month,")[-1], pce),
            "core_pce_price_mom_pct": _movement(preceding.split("From the preceding month,")[-1],
                r"Excluding food and energy, the PCE price index(?: also)?"),
            "pce_price_yoy_pct": _movement(year_ago[:500], pce),
            "core_pce_price_yoy_pct": _movement(year_ago[:500],
                r"Excluding food and energy, the PCE price index(?: also)?"),
        }
    return _result(published, reference, figures)


def _forecast_number(text, metric):
    """Normalize only explicitly labeled percentages and reported job counts."""
    if not isinstance(text, str):
        return None
    number = re.fullmatch(r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*([%KkMm]?)", text.strip())
    if not number:
        return None
    value = Decimal(number[1].replace(",", ""))
    unit = number[2].casefold()
    if metric.endswith("_pct"):
        return float(value) if unit == "%" and abs(value) <= 100 else None
    if unit not in {"", "k", "m"}:
        return None
    value *= {"": 1, "k": 1_000, "m": 1_000_000}[unit]
    return int(value) if abs(value) < 100_000_000 and value == value.to_integral_value() else None


def _forecast_metric(row, kind, title):
    name = str(row.get("Event", "")).strip().casefold()
    if kind != "gdp":
        return FORECAST_EVENTS.get(kind, {}).get(name)
    labels = {
        "advance": {"gdp growth rate qoq adv", "gdp growth rate qoq (advance)", "gdp growth rate qoq advance"},
        "second": {"gdp growth rate qoq 2nd est", "gdp growth rate qoq (2nd est)"},
        "third": {"gdp growth rate qoq final", "gdp growth rate qoq (final)"},
    }
    if name in labels.get(_gdp_stage(title), ()):
        return "real_gdp_annualized_qoq_pct"
    return None


def _forecast_for_event(entries, kind, event, observed_at):
    day = date.fromisoformat(event["date"])
    # Exclude the entire release day so a revised or early release cannot
    # contaminate the recorded forecast. Ignore the provider's own model forecast.
    if observed_at.astimezone(ET).date() >= day:
        return {}
    values = {}
    conflicts = set()
    for row in entries:
        if (not isinstance(row, dict) or row.get("Country") != "United States"
                or row.get("Actual") not in (None, "") or str(row.get("Date", ""))[:10] != event["date"]):
            continue
        metric = _forecast_metric(row, kind, event["title"])
        if not metric:
            continue
        value = _forecast_number(row.get("Forecast"), metric)
        try:
            reference = date.fromisoformat(str(row["ReferenceDate"])[:10])
        except (KeyError, ValueError):
            continue
        if value is None or reference > day:
            continue
        if kind == "gdp":
            period = f"{reference.year}-Q{(reference.month - 1) // 3 + 1}"
            if period != _reference_quarter(event["title"]):
                continue
        else:
            period = reference.isoformat()[:7]
            if kind == "pce" and period != _pce_period(event["title"]):
                continue
        record = {"value": value, "reference_period": period, "source": FORECAST_SOURCE,
                  "captured_at": observed_at.isoformat()}
        if metric in values and values[metric] != record:
            conflicts.add(metric)
        values[metric] = record
    return {metric: value for metric, value in values.items() if metric not in conflicts}


def _surprise(outcome, forecasts):
    comparable = {}
    published = datetime.fromisoformat(outcome["release_time_et"])
    for metric, actual in outcome["outcome"].items():
        forecast = forecasts.get(metric)
        if not isinstance(forecast, dict) or forecast.get("reference_period") != outcome["reference_period"]:
            continue
        try:
            captured = datetime.fromisoformat(forecast["captured_at"])
            if not captured.tzinfo or captured >= published:
                continue
            expected = forecast["value"]
            difference = Decimal(str(actual)) - Decimal(str(expected))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        if difference.is_finite():
            comparable[metric] = {
                "actual": actual, "consensus": expected, "difference": float(difference),
                "unit": "percentage points" if metric.endswith("_pct") else "jobs",
                "direction": "above" if difference > 0 else "below" if difference < 0 else "in line",
            }
    return comparable


async def _fetch_forecasts(credentials, now):
    today = now.astimezone(ET).date()
    end = today + timedelta(days=14)
    source = f"{FORECAST_API}/calendar/country/united%20states/{today}/{end}"
    # Match the provider SDK by authenticating only in an Authorization header.
    # Use a fixed HTTPS origin and do not follow redirects.
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        async with client.stream("GET", source, headers={"Authorization": credentials}) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 2_000_000:
                    raise ValueError("Forecast calendar exceeds body limit")
    results = json.loads(body)
    if not isinstance(results, list) or len(results) > 5_000:
        raise ValueError("Forecast calendar response was not recognized")
    return results


async def _fetch_official(source):
    from .strategic_calendar_feeds import fetch_public_text
    return await asyncio.wait_for(fetch_public_text(source, allowed_hosts=OFFICIAL_HOSTS), timeout=20)


async def _indexes(fetch):
    results = await asyncio.gather(*(fetch(url) for url in BEA_INDEXES), return_exceptions=True)
    releases = {}
    for result in results:
        if not isinstance(result, Exception):
            for key, records in parse_bea_index(result).items():
                releases.setdefault(key, set()).update(records)
    return releases


def _select_bea_release(releases, event, kind):
    candidates = releases.get((event["date"], kind), set())
    if kind == "gdp":
        candidates = {(title, url) for title, url in candidates
                      if _reference_quarter(title) == _reference_quarter(event["title"])
                      and _gdp_stage(title) == _gdp_stage(event["title"])}
    if len(candidates) != 1:
        raise ValueError("No unique matching BEA release")
    return next(iter(candidates))


async def _verified_outcome(fetch, releases, event, kind, now):
    day = event["date"]
    if kind in BLS_HEADERS:
        archive_date = date.fromisoformat(day).strftime("%m%d%Y")
        source = f"{BLS}/news.release/archives/{kind}_{archive_date}.htm"
        outcome = parse_bls_release(await fetch(source), kind, day)
    else:
        title, source = _select_bea_release(releases, event, kind)
        outcome = parse_bea_release(await fetch(source), kind, title, event["title"], day)
    if datetime.fromisoformat(outcome["release_time_et"]) > now:
        raise ValueError("Publication time is in the future")
    return {**outcome, "outcome_source": source, "outcome_verified_at": now.isoformat(),
            "status": "confirmed"}


def _identity(event):
    return tuple(event.get(field) for field in ("feed", "uid", "date", "title"))


def _is_due(checked_at, now):
    try:
        checked = datetime.fromisoformat(checked_at)
        return now - checked >= timedelta(hours=STALE_FORECAST_HOURS)
    except (TypeError, ValueError):
        return True


async def refresh_economic_outcomes(connect, fetch, fetch_forecasts, now, *, clock=None):
    """Refresh a bounded batch and commit only against unchanged event identities."""
    from .dashboard_review import load, save
    from .strategic_calendar import KEY
    with closing(connect()) as db:
        state = load(db, KEY, {})
    if not isinstance(state, dict):
        return {"outcomes": 0, "expectations": 0}

    local_day = now.astimezone(ET).date()
    today = local_day.isoformat()
    candidates = []
    upcoming = []
    for event in state.get("events", []):
        kind = _kind(event.get("feed"), event.get("title", ""))
        if not kind or not event.get("uid") or event.get("status") in {"confirmed", "cancelled"}:
            continue
        try:
            scheduled = date.fromisoformat(event["date"])
        except (KeyError, TypeError, ValueError):
            continue
        if local_day - timedelta(days=365) <= scheduled <= local_day and _is_due(
            event.get("outcome_checked_at"), now
        ):
            candidates.append((event, kind))
        if local_day < scheduled <= local_day + timedelta(days=14):
            upcoming.append((event, kind))
    candidates.sort(key=lambda choice: choice[0]["date"], reverse=True)
    candidates.sort(key=lambda choice: choice[0].get("outcome_checked_at") or "")
    candidates = candidates[:MAX_OUTCOMES_PER_REFRESH]
    index_task = asyncio.create_task(_indexes(fetch)) if any(kind in {"pce", "gdp"} for _, kind in candidates) else None
    forecasts = {}
    forecast_checked = False
    if fetch_forecasts and upcoming and _is_due(state.get("economic_forecast_checked_at"), now):
        forecast_checked = True
        try:
            records = await fetch_forecasts(now)
            observed_at = max(now, clock()) if clock else now
            # Use the actual completion time in the scheduler, even if this
            # request happened to cross midnight in the release timezone.
            for event, kind in upcoming:
                forecasts[_identity(event)] = _forecast_for_event(records, kind, event, observed_at)
        except (httpx.HTTPError, TimeoutError, ValueError) as exc:
            logger.warning("Economic survey forecast refresh failed: %s", type(exc).__name__)
    releases = await index_task if index_task else {}
    slots = asyncio.Semaphore(4)

    async def verify(event, kind):
        async with slots:
            try:
                return await _verified_outcome(fetch, releases, event, kind, now)
            except (httpx.HTTPError, TimeoutError, ValueError):
                return None

    resolved = await asyncio.gather(*(verify(event, kind) for event, kind in candidates))
    checked = {_identity(event): result for (event, _), result in zip(candidates, resolved)}
    if not checked and not forecast_checked:
        return {"outcomes": 0, "expectations": 0}

    count = {"outcomes": 0, "expectations": 0}
    stamp = now.isoformat()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = load(db, KEY, {})
        if not isinstance(current, dict):
            return count
        for row in current.get("events", []):
            if row.get("status") in {"confirmed", "cancelled"}:
                continue
            key = _identity(row)
            if key in checked and _is_due(row.get("outcome_checked_at"), now):
                row["outcome_checked_at"] = stamp
                if result := checked[key]:
                    row.update(result)
                    consensus = row.get("consensus")
                    if isinstance(consensus, dict):
                        surprise = _surprise(result, consensus)
                        if surprise:
                            row["surprise"] = surprise
                        # Remove forecasts for different periods and records
                        # captured after release rather than comparing them.
                        row["consensus"] = {metric: record for metric, record in consensus.items()
                                            if metric in surprise}
                    count["outcomes"] += 1
            if forecasts.get(key) and row.get("date", "") > today:
                previous = row.get("consensus")
                merged = dict(previous) if isinstance(previous, dict) else {}
                for metric, forecast in forecasts[key].items():
                    existing = merged.get(metric)
                    if not isinstance(existing, dict) or existing.get("captured_at", "") < forecast["captured_at"]:
                        merged[metric] = forecast
                        count["expectations"] += 1
                row["consensus"] = merged
                row["consensus_checked_at"] = stamp
        if forecast_checked and _is_due(current.get("economic_forecast_checked_at"), now):
            current["economic_forecast_checked_at"] = stamp
        save(db, KEY, current)
    return count


async def synchronize_economic_outcomes():
    from .api import connect_watchlist_db
    credentials = os.getenv("RHTC_ECONOMIC_CALENDAR_TE_CREDENTIALS", "").strip()

    async def forecast(now):
        return await _fetch_forecasts(credentials, now)

    async with _refresh_lock:
        return await refresh_economic_outcomes(
            connect_watchlist_db, _fetch_official, forecast if credentials else None,
            datetime.now(timezone.utc), clock=lambda: datetime.now(timezone.utc),
        )
