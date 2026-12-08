"""Read explicitly dated milestones from official US schedules."""

import calendar
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlencode, urljoin, urlsplit

from .strategic_calendar import ScheduleFormatError


_FEDERAL_REGISTER_FIELDS = (
    "document_number", "html_url", "title", "type", "agencies", "significant",
    "effective_on", "comments_close_on",
)
PUBLIC_FEEDS = {
    "Federal Register": "https://www.federalregister.gov/api/v1/documents.json?" + urlencode(
        [("per_page", "100"), ("order", "newest"), *[("fields[]", field) for field in _FEDERAL_REGISTER_FIELDS]]
    ),
    "BIS export controls": "https://www.bis.gov/regulations/federal-register-notices",
    "NYSE": "https://www.nyse.com/trade/hours-calendars",
    "SEC": "https://www.sec.gov/newsroom/meetings-events",
    "IRS": "https://www.irs.gov/filing/individuals/when-to-file",
}
FY_MONTH = "|".join(calendar.month_name[1:])
WEEKDAY = "|".join(calendar.day_name)
_DATES = re.compile(rf"(?:(?:{WEEKDAY}),?\s+)?({FY_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?", re.I)
_BIS_AI = re.compile(
    r"\b(?:semiconductors?|advanced comput(?:ing|ers?)|artificial intelligence|"
    r"integrated circuits?|microchips?|high-bandwidth memory|graphics processing units?|"
    r"chipmaking|chip manufacturing)\b", re.I,
)
_FR_DEDICATED = re.compile(
    r"\b(?:bureau of industry and security|industry and security bureau|"
    r"federal aviation administration|federal communications commission)\b", re.I,
)


def _event(name, category, uid, title, day, stamp, source=None):
    return {
        "feed": name, "category": category, "uid": uid, "title": title[:300],
        "date": day.isoformat(), "status": "scheduled", "verified_at": stamp,
        "source": source or PUBLIC_FEEDS[name],
    }


def _day(raw):
    if not isinstance(raw, str) or not re.match(r"^\d{4}-\d{2}-\d{2}(?:$|T)", raw):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _safe_source(raw, base, prefix):
    if not isinstance(raw, str):
        return None
    try:
        parsed = urlsplit(urljoin(base, raw))
    except ValueError:
        return None
    if (parsed.scheme != "https" or parsed.netloc != urlsplit(base).netloc
            or not parsed.path.startswith(prefix) or parsed.path == prefix):
        return None
    return parsed._replace(query="", fragment="").geturl()


def _add_milestones(events, name, category, number, title, source, dates, stamp):
    today = date.fromisoformat(stamp[:10])
    for kind, raw in dates.items():
        day = _day(raw)
        if day and today - timedelta(days=365) <= day <= today + timedelta(days=366):
            uid = f"{number}:{kind}"
            events[uid] = _event(name, category, uid, f"{kind.capitalize()}: {title}", day, stamp, source)


def _parse_register(body, stamp):
    document = json.loads(body)
    rows = document.get("results")
    if not isinstance(rows, list) or (not rows and document.get("count") != 0):
        raise ScheduleFormatError("Federal Register API results missing")
    if rows and not any(isinstance(row, dict) and row.get("document_number") for row in rows):
        raise ScheduleFormatError("Federal Register document identifiers missing")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("significant") is not True:
            continue
        if row.get("type") not in {"Rule", "Proposed Rule"}:
            continue
        agencies = row.get("agencies") or []
        if not agencies or any(_FR_DEDICATED.search(
            f"{agency.get('name', '')} {str(agency.get('slug', '')).replace('-', ' ')}"
        ) for agency in agencies if isinstance(agency, dict)):
            continue
        number = row.get("document_number")
        title = row.get("title")
        source = _safe_source(row.get("html_url"), PUBLIC_FEEDS["Federal Register"], "/documents/")
        if not isinstance(title, str) or not title.strip() or not source or not number:
            continue
        if re.search(r"\b(?:space force|space launch delta)\b", title, re.I):
            continue
        dates = {"comments due": row.get("comments_close_on")}
        if row["type"] == "Rule":
            dates["rule effective date"] = row.get("effective_on")
        _add_milestones(result, "Federal Register", "Macro", number, title, source, dates, stamp)
    return list(result.values())


class _NextData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.collect = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.collect = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.collect = False

    def handle_data(self, text):
        if self.collect:
            self.parts.append(text)


def _parse_bis(body, stamp):
    page = _NextData()
    page.feed(body)
    payload = json.loads("".join(page.parts))
    rows = payload.get("props", {}).get("pageProps", {}).get("frns")
    if not isinstance(rows, list) or not rows or not any(
        isinstance(row, dict) and row.get("frnTitle") and row.get("frnUrl") for row in rows
    ):
        raise ScheduleFormatError("BIS embedded notice list missing")
    result = {}
    for row in rows:
        title = row.get("frnTitle") or ""
        abstract = (row.get("frnAbstract") or {}).get("processed") or ""
        if not title or not _BIS_AI.search(f"{title} {abstract}"):
            continue
        kind = row.get("frnDocumentType")
        if kind not in {"rule", "proposed_rule", "notice"}:
            continue
        source = _safe_source((row.get("frnUrl") or {}).get("url"),
                              PUBLIC_FEEDS["Federal Register"], "/documents/")
        if not source:
            continue
        # Use the Federal Register document number so title changes do not
        # create a second entry for the same rule and milestone.
        path = urlsplit(source).path
        match = re.match(r"^/documents/\d{4}/\d{2}/\d{2}/([^/]+)/", path)
        if not match:
            continue
        dates = {"comments due": (row.get("frnCommentsCloseOnDate") or {}).get("time")}
        if kind == "rule":
            dates["rule effective date"] = (row.get("frnEffectiveOnDate") or {}).get("time")
        _add_milestones(result, "BIS export controls", "AI/I", match[1], title, source, dates, stamp)
    return list(result.values())


class _SECSchedule(HTMLParser):
    def __init__(self):
        super().__init__()
        self.item = None
        self.heading = False
        self.anchor = False
        self.items = []

    def handle_starttag(self, tag, attrs):
        entry = dict(attrs)
        classes = (entry.get("class") or "").split()
        if tag == "li" and "usa-collection__item" in classes:
            self.item = {"title": []}
        elif self.item is None:
            return
        elif tag == "time":
            self.item["time"] = entry.get("datetime")
        elif tag == "h3" and "usa-collection__heading" in classes:
            self.heading = True
        elif tag == "a" and self.heading:
            self.anchor = True
            self.item["href"] = entry.get("href")

    def handle_endtag(self, tag):
        if tag == "a":
            self.anchor = False
        elif tag == "h3":
            self.heading = False
        elif tag == "li" and self.item is not None:
            self.items.append(self.item)
            self.item = None

    def handle_data(self, text):
        if self.anchor and self.item is not None:
            self.item["title"].append(text)


def _parse_sec(body, stamp):
    page = _SECSchedule()
    page.feed(body)
    result = {}
    for item in page.items:
        title = " ".join(" ".join(item["title"]).split())
        source = _safe_source(item.get("href"), PUBLIC_FEEDS["SEC"], "/newsroom/meetings-events/")
        day = _day(item.get("time"))
        if not source or not title or not day:
            continue
        uid = urlsplit(source).path
        result[uid] = _event("SEC", "Portfolio", uid, f"SEC: {title}", day, stamp, source)
    if not result:
        raise ScheduleFormatError("SEC meetings collection missing dated entries")
    return list(result.values())


class _SchedulePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ignored = None
        self.row = None
        self.cell = None
        self.rows = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.ignored = tag
        elif tag == "tr":
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag == self.ignored:
            self.ignored = None
        elif tag in {"td", "th"} and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, text):
        if not self.ignored:
            self.text.append(text)
            if self.cell is not None:
                self.cell.append(text)


def _month_day(month, day, year):
    try:
        return datetime.strptime(f"{month} {day} {year}", "%B %d %Y").date()
    except ValueError:
        return None


def _parse_nyse(body, stamp):
    page = _SchedulePage()
    page.feed(body)
    holidays = {}
    years = []
    for row in page.rows:
        if len(row) >= 2 and row[0].casefold() == "holiday" and all(re.fullmatch(r"20\d{2}", cell) for cell in row[1:]):
            years = row[1:]
        elif years and len(row) == len(years) + 1:
            title = row[0]
            for year, cell in zip(years, row[1:]):
                match = _DATES.search(cell)
                day = _month_day(*match.groups(), year) if match else None
                if day:
                    uid = f"closure:{year}:{title.casefold()}"
                    holidays[uid] = _event("NYSE", "Portfolio", uid, f"NYSE market closed: {title}", day, stamp)
    if not holidays:
        raise ScheduleFormatError("NYSE annual holiday table missing")
    # Official footnotes list date and year explicitly. Never extrapolate
    # early closing times from recurring holiday conventions.
    text = " ".join(" ".join(page.text).split())
    exact_day = rf"{_DATES.pattern},\s+(20\d{{2}})"
    dates = rf"(?:{exact_day})(?:(?:,\s+(?:and\s+)?|\s+and\s+)(?:{exact_day}))*"
    footnotes = rf"\bclose early at 1:00 p\.m\.\s*(?:\([^)]{{1,100}}\)\s*)?on\s+({dates})"
    for footnote in re.finditer(footnotes, text, re.I):
        for match in re.finditer(exact_day, footnote[1], re.I):
            day = _month_day(*match.groups())
            if day and all(event["date"] != day.isoformat() for event in holidays.values()):
                uid = f"early-close:{day}"
                holidays[uid] = _event("NYSE", "Portfolio", uid, "NYSE scheduled 1:00 p.m. ET close",
                                       day, stamp)
    return list(holidays.values())


def _parse_irs(body, stamp):
    page = _SchedulePage()
    page.feed(body)
    text = " ".join(" ".join(page.text).split())
    # Keep only explicit dates in the IRS national individual-filing prose.
    # Exclude locality-specific relief and do not infer a date from April 15.
    exact_day = rf"{_DATES.pattern},\s*(20\d{{2}})"
    filing = r"(?:filing|to file) (?:your )?(?:(?:federal|individual|income) ){0,3}tax returns?"
    patterns = (
        rf"\bthe (?:due date|deadline) (?:for )?{filing}\s+(?:is|was)\s+{exact_day}\b",
        rf"\b{exact_day}\s+is the due date to file (?:calendar year )?20\d{{2}} returns\b",
    )
    result = {}
    for match in (match for pattern in patterns for match in re.finditer(pattern, text, re.I)):
        day = _month_day(*match.groups())
        if day:
            uid = f"individual-filing:{day.year}"
            result[uid] = _event("IRS", "Portfolio", uid, "IRS individual federal income tax filing deadline",
                                 day, stamp)
    if not result:
        raise ScheduleFormatError("IRS explicit national filing deadline missing")
    return list(result.values())


def nyse_snapshot():
    """Use the published 2026–2028 NYSE Arca schedule retained in market status."""
    from .api import _NYSE_EARLY_CLOSES, _NYSE_HOLIDAYS

    name = "NYSE snapshot"
    source = PUBLIC_FEEDS["NYSE"]
    stamp = "2026-12-02"  # Date of the market-session schedule checked into the repository.
    dates = {
        f"{year}-{month_day}": "NYSE Arca market closed · published schedule snapshot"
        for year, month_days in _NYSE_HOLIDAYS.items()
        for month_day in month_days
    } | {
        day: "NYSE Arca scheduled 1:00 p.m. ET close · published schedule snapshot"
        for day in _NYSE_EARLY_CLOSES
    }
    return [
        _event(name, "Portfolio", day, title, date.fromisoformat(day), stamp, source)
        for day, title in sorted(dates.items())
    ]


_PARSERS = {
    "Federal Register": _parse_register,
    "BIS export controls": _parse_bis,
    "NYSE": _parse_nyse,
    "SEC": _parse_sec,
    "IRS": _parse_irs,
}


def parse_public_feed(name, body, stamp):
    return _PARSERS[name](body, stamp)
