"""Official macroeconomic and central-bank schedules."""

import calendar
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import json
import re

from .strategic_calendar import ScheduleFormatError


TREASURY_FEED = "Treasury auctions"
FED_FEED = "Federal Reserve releases"
ISM_FEED = "ISM"
ECB_FEED = "ECB"
BOJ_FEED = "Bank of Japan"
BOE_FEED = "Bank of England"

MACRO_FEEDS = {
    TREASURY_FEED: "https://www.treasurydirect.gov/TA_WS/securities/upcoming?format=json",
    FED_FEED: "https://www.federalreserve.gov/data/statcalendar.json",
    ISM_FEED: "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-pmi-reports/pmi-release-dates/",
    ECB_FEED: "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html",
    BOJ_FEED: "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm",
    BOE_FEED: "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates",
}

TREASURY_SCHEDULE = "https://www.treasurydirect.gov/auctions/upcoming/"
FED_SCHEDULE = "https://www.federalreserve.gov/data/releaseschedule.htm"
FED_RELEASES = {
    "G.17": "Industrial Production and Capacity Utilization",
    "G.19": "Consumer Credit",
    "H.6": "Money Stock Measures",
    "H.8": "Assets and Liabilities of Commercial Banks in the United States",
    "Z.1": "Financial Accounts of the United States",
    "SLOOS": "Senior Loan Officer Opinion Survey on Bank Lending Practices",
    "SCOOS": "Senior Credit Officer Opinion Survey on Dealer Financing Terms",
}
TREASURY_TYPES = {"Bill", "Note", "Bond", "TIPS", "FRN"}
MONTHS = {name.casefold(): i for i, name in enumerate(calendar.month_name) if name}
MONTH_NAMES = "|".join(calendar.month_name[1:])
DATE_TEXT = re.compile(
    rf"(?<![\d–—-])(?P<day>\d{{1,2}})\s+(?P<month>{MONTH_NAMES})(?:,?\s+(?P<year>20\d{{2}}))?\b",
    re.I,
)
MONTH_FIRST = re.compile(
    rf"\b(?P<month>{MONTH_NAMES})\s+(?P<day>\d{{1,2}})(?:,?\s+(?P<year>20\d{{2}}))?\b", re.I,
)
NUMERIC_DATE = re.compile(r"(?<!\d)(?P<day>\d{1,2})[./](?P<month>\d{1,2})[./](?P<year>20\d{2})(?!\d)")
YEAR = re.compile(r"\b(20\d{2})\b")


def _event(name, uid, title, day, stamp, source, status="scheduled"):
    return {
        "feed": name,
        "uid": uid,
        "title": title,
        "date": day.isoformat(),
        "verified_at": stamp,
        "category": "Macro",
        "status": status,
        "source": source,
    }


def _dates_in_window(events, stamp, name):
    today = date.fromisoformat(stamp[:10])
    begin = (today - timedelta(days=365)).isoformat()
    end = (today + timedelta(days=366)).isoformat()
    rows = [event for event in events if begin <= event["date"] <= end]
    if not any(event["date"] >= today.isoformat() for event in rows):
        raise ScheduleFormatError(f"{name} schedule has no verified upcoming dates")
    return rows


def _parse_fed(body, stamp):
    feed = json.loads(body)
    if not isinstance(feed, dict) or not isinstance(feed.get("events"), list):
        raise ScheduleFormatError("Federal Reserve statistical schedule not recognized")
    events = {}
    today = date.fromisoformat(stamp[:10])
    first_month = (today - timedelta(days=365)).isoformat()[:7]
    last_month = (today + timedelta(days=366)).isoformat()[:7]
    for row in feed["events"]:
        # The official client ends this array with an empty sentinel object.
        if not row:
            continue
        if not isinstance(row, dict):
            raise ScheduleFormatError("Malformed Federal Reserve statistical schedule entry")
        if row.get("type") != "Stat":
            continue
        title = row.get("title", "")
        if not isinstance(title, str):
            raise ScheduleFormatError("Malformed Federal Reserve statistical title")
        match = re.match(r"^(G\.17|G\.19|H\.6|H\.8|Z\.1)\s+-", title)
        survey = re.search(r"\((SLOOS|SCOOS)\)$", title.strip())
        code = match[1] if match else survey[1] if survey else None
        if code is None:
            continue
        month = row.get("month", "")
        days = row.get("days", "")
        if (not isinstance(month, str) or not re.fullmatch(r"20\d{2}-\d{2}", month)
                or not isinstance(days, str) or not re.fullmatch(r"\d{1,2}(?:\s*,\s*\d{1,2})*", days)):
            raise ScheduleFormatError("Malformed Federal Reserve statistical release date")
        if not first_month <= month <= last_month:
            continue
        dates = [date.fromisoformat(f"{month}-{int(value):02}") for value in days.split(",")]
        for day in dates:
            # H.8 is published weekly. The other selected reports have at most
            # one scheduled release per monthly calendar slot.
            uid = f"fed-stat:{code}:{day if code == 'H.8' else month}"
            status = "tentative" if "approximate" in str(row.get("description", "")).casefold() else "scheduled"
            event = _event(FED_FEED, uid, f"Federal Reserve: {FED_RELEASES[code]}",
                           day, stamp, FED_SCHEDULE, status)
            if uid in events and events[uid] != event:
                raise ScheduleFormatError("Conflicting Federal Reserve release schedule entries")
            events[uid] = event
    return _dates_in_window(events.values(), stamp, FED_FEED)


def _treasury_date(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"20\d{2}-\d{2}-\d{2}(?:T00:00:00(?:\.0+)?Z?)?", raw):
        raise ScheduleFormatError("Malformed Treasury auction date")
    return date.fromisoformat(raw[:10])


def _parse_treasury(body, stamp):
    rows = json.loads(body)
    if not isinstance(rows, list) or len(rows) > 1_000:
        raise ScheduleFormatError("TreasuryDirect auction feed not recognized")
    events = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ScheduleFormatError("Malformed TreasuryDirect auction row")
        security_type = row.get("securityType")
        cusip = row.get("cusip")
        term = row.get("securityTerm")
        if (not isinstance(security_type, str) or security_type not in TREASURY_TYPES or not isinstance(cusip, str)
                or not re.fullmatch(r"[0-9A-Z]{9}", cusip) or not isinstance(term, str)
                or not re.fullmatch(r"\d{1,3}-(?:Day|Week|Month|Year)(?: [1-9]\d?-[A-Za-z]+)?", term)):
            raise ScheduleFormatError("TreasuryDirect auction security fields not recognized")
        auction = _treasury_date(row.get("auctionDate"))
        issue = _treasury_date(row.get("issueDate"))
        if issue < auction:
            raise ScheduleFormatError("TreasuryDirect issue precedes the auction")
        uid = f"treasury:{cusip}:{issue.isoformat()}"
        if row.get("inflationIndexSecurity") == "Yes":
            security_type = "TIPS"
        elif row.get("floatingRate") == "Yes":
            security_type = "FRN"
        event = _event(TREASURY_FEED, uid, f"U.S. Treasury {term} {security_type} auction",
                       auction, stamp, TREASURY_SCHEDULE)
        if uid in events and events[uid] != event:
            raise ScheduleFormatError("Conflicting TreasuryDirect auction entries")
        events[uid] = event
    return _dates_in_window(events.values(), stamp, TREASURY_FEED)


class _ScheduleHTML(HTMLParser):
    """Retain readable blocks and table cells without executing page content."""

    BLOCKS = {"h1", "h2", "h3", "h4", "h5", "caption", "p", "dt", "dd", "li", "div", "section", "article"}

    def __init__(self, body):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.rows = []
        self._frames = []
        self._hidden = None
        self._year = None
        self._cells = None
        self._cell = None
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "nav", "footer"} and self._hidden is None:
            self._hidden = tag
        if self._hidden:
            return
        if tag in self.BLOCKS:
            self._frames.append((tag, []))
        elif tag == "tr":
            self._cells = []
        elif tag in {"th", "td"} and self._cells is not None:
            self._cell = []

    def handle_data(self, data):
        if self._hidden or not data.strip():
            return
        if self._frames:
            self._frames[-1][1].append(data)
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if self._hidden:
            if tag == self._hidden:
                self._hidden = None
            return
        if self._frames and self._frames[-1][0] == tag:
            parts = self._frames.pop()[1]
            text = " ".join(" ".join(parts).split())
            if text:
                if tag in {"h2", "h3", "h4", "caption"}:
                    years = YEAR.findall(text)
                    if len(years) == 1 and not DATE_TEXT.search(text) and not MONTH_FIRST.search(text):
                        self._year = int(years[0])
                self.blocks.append((tag, text, self._year))
        elif tag in {"th", "td"} and self._cell is not None:
            self._cells.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._cells is not None:
            if self._cells:
                self.rows.append((self._cells, self._year))
            self._cells = None
            self._cell = None


def _day_match(match, year):
    month = match["month"]
    year = int(match["year"]) if match["year"] else year
    if year is None:
        return None
    month = int(month) if month.isdigit() else MONTHS[month.casefold()]
    return date(year, month, int(match["day"]))


def _date_text(text, year=None, *, numeric=False):
    patterns = (DATE_TEXT, MONTH_FIRST, NUMERIC_DATE) if numeric else (DATE_TEXT, MONTH_FIRST)
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return _day_match(match, year)
    return None


def _single_date_label(text, year=None, *, numeric=False):
    text = re.sub(r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+", "", text.strip(), flags=re.I)
    for pattern in (DATE_TEXT, MONTH_FIRST, NUMERIC_DATE) if numeric else (DATE_TEXT, MONTH_FIRST):
        if match := pattern.fullmatch(text):
            return _day_match(match, year)
    return None


def _calendar_dates(name, grouped, stamp, title):
    events = {}
    for day, status in grouped:
        uid = f"policy:{day:%Y-%m}"
        event = _event(name, uid, title, day, stamp, MACRO_FEEDS[name], status)
        if uid in events and events[uid] != event:
            raise ScheduleFormatError(f"Ambiguous {name} policy decision dates")
        events[uid] = event
    return _dates_in_window(events.values(), stamp, name)


def _ecb_meeting_close(label, year, *, numeric=True):
    label = label.strip()
    # An ECB monetary policy meeting can cover two calendar days, with
    # policy announcements on the final day. Require the published range.
    match = re.fullmatch(
        rf"(\d{{1,2}})(?:\s+({MONTH_NAMES}))?\s*(?:[-–—]|and|to)\s*"
        rf"(\d{{1,2}})\s+({MONTH_NAMES})(?:\s+(20\d{{2}}))?",
        label, re.I,
    )
    if not match:
        return _single_date_label(label, year, numeric=numeric)
    first, first_month, last, last_month, explicit_year = match.groups()
    last_year = int(explicit_year) if explicit_year else year
    if last_year is None:
        return None
    start_month = MONTHS[(first_month or last_month).casefold()]
    end_month = MONTHS[last_month.casefold()]
    start = date(last_year - (start_month > end_month), start_month, int(first))
    end = date(last_year, end_month, int(last))
    if end - start != timedelta(days=1):
        raise ScheduleFormatError("ECB monetary policy meeting range is not two consecutive days")
    return end


def _parse_ecb(body, stamp):
    page = _ScheduleHTML(body)
    entries = [(text, year) for _, text, year in page.blocks] + [
        (" ".join(cells), year) for cells, year in page.rows
    ]
    text = " ".join(block for block, _ in entries)
    if not re.search(r"Governing Council of the ECB|Governing Council meetings", text, re.I):
        raise ScheduleFormatError("ECB governing council directory not recognized")
    conference = re.compile(r"Press conference following the Governing Council meeting", re.I)
    meeting = re.compile(r"Governing Council of the ECB:\s*monetary policy meeting\b", re.I)
    grouped = []
    previous = None
    for label, year in entries:
        announcement = conference.search(label)
        match = announcement or meeting.search(label)
        if match:
            extractor = _single_date_label if announcement else _ecb_meeting_close
            before = label[:match.start()].rstrip(" –—:-")
            day = extractor(before, year, numeric=True)
            if day is None and previous:
                day = extractor(*previous, numeric=True)
            if day:
                grouped.append((day, "scheduled"))
        previous = (label, year)
    return _calendar_dates(ECB_FEED, grouped, stamp, "ECB monetary policy decision")


def _boj_ending_date(text, year):
    # BOJ prints "January 22 and 23" for a meeting whose policy decision
    # falls on the closing day. If two months appear, use the last one.
    text = re.sub(r"\s*\((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\.?\)", "", text, flags=re.I)
    matches = list(MONTH_FIRST.finditer(text))
    if not matches:
        return None
    last = matches[-1]
    ending = re.match(r"\s*(?:and|to|[–—-])\s*(\d{1,2})(?:,?\s+(20\d{2}))?\b", text[last.end():], re.I)
    opening = _day_match(last, year)
    if opening and ending:
        if int(ending[1]) < opening.day:
            raise ScheduleFormatError("Invalid Bank of Japan meeting date range")
        return date(int(ending[2]) if ending[2] else opening.year, opening.month, int(ending[1]))
    return opening


def _parse_boj(body, stamp):
    page = _ScheduleHTML(body)
    text = " ".join(block for _, block, _ in page.blocks)
    if "monetary policy meeting" not in text.casefold():
        raise ScheduleFormatError("Bank of Japan monetary policy schedule not recognized")
    grouped = []
    in_schedule = False
    for cells, year in page.rows:
        label = cells[0].casefold()
        if re.search(r"meeting dates|dates of (?:the )?monetary policy meetings|^monetary policy meetings?$", label):
            in_schedule = True
            continue
        if in_schedule and (day := _boj_ending_date(cells[0], year)):
            grouped.append((day, "scheduled"))
    return _calendar_dates(BOJ_FEED, grouped, stamp, "Bank of Japan monetary policy decision")


def _parse_boe(body, stamp):
    page = _ScheduleHTML(body)
    text = " ".join(block for _, block, _ in page.blocks).casefold()
    if "mpc dates" not in text and "monetary policy committee dates" not in text:
        raise ScheduleFormatError("Bank of England MPC date list not recognized")
    summary = re.compile(r"monetary policy (?:summary and minutes|committee decision|decision)", re.I)
    entries = page.blocks + [("tr", " ".join(cells), year) for cells, year in page.rows]
    grouped = {}
    previous = None
    section_year = None
    section_status = "scheduled"
    for tag, label, year in entries:
        if re.fullmatch(r"h[1-6]", tag):
            heading = re.fullmatch(r"(?:MPC )?(20\d{2}) (provisional |confirmed )?dates", label, re.I)
            section_year = int(heading[1]) if heading else None
            section_status = "tentative" if heading and (heading[2] or "").strip().casefold() == "provisional" else "scheduled"
        day = None
        if summary.search(label):
            before = summary.split(label, maxsplit=1)[0]
            day = _single_date_label(before.rstrip(" –—:-"), year)
            if day is None and previous:
                day = _single_date_label(previous[0], previous[1])
        elif section_year and re.match(r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b", label, re.I):
            day = _single_date_label(label, section_year)
            if day and day.strftime("%A").casefold() != label.split()[0].rstrip(",").casefold():
                raise ScheduleFormatError("Bank of England scheduled date and weekday do not match")
        if day:
            grouped[day] = section_status if section_year == day.year else grouped.get(day, "scheduled")
        previous = (label, year)
    return _calendar_dates(BOE_FEED, grouped.items(), stamp, "Bank of England MPC decision")


def _parse_ism(body, stamp):
    page = _ScheduleHTML(body)
    text = " ".join(block for _, block, _ in page.blocks)
    if not re.search(r"PMI.{0,40}release dates|PMI.{0,40}release schedule|release dates for", text, re.I):
        raise ScheduleFormatError("ISM PMI release schedule not recognized")
    events = {}
    sections = {
        "manufacturing": "Manufacturing",
        "services": "Services",
    }
    columns = {}
    for cells, year in page.rows:
        headings = {index: sector for index, cell in enumerate(cells)
                    for sector in sections if re.search(rf"\b{sector} PMI\b", cell, re.I)}
        if headings:
            columns = headings
            continue
        for index, sector in columns.items():
            if index >= len(cells):
                raise ScheduleFormatError("Incomplete ISM PMI release date row")
            day = _date_text(cells[index], year)
            if day:
                uid = f"ism:{sector}:{day:%Y-%m}"
                event = _event(ISM_FEED, uid, f"ISM {sections[sector]} PMI", day, stamp,
                               MACRO_FEEDS[ISM_FEED])
                if uid in events and events[uid] != event:
                    raise ScheduleFormatError("Conflicting ISM PMI release dates")
                events[uid] = event
    return _dates_in_window(events.values(), stamp, ISM_FEED)


_PARSERS = {
    TREASURY_FEED: _parse_treasury,
    FED_FEED: _parse_fed,
    ISM_FEED: _parse_ism,
    ECB_FEED: _parse_ecb,
    BOJ_FEED: _parse_boj,
    BOE_FEED: _parse_boe,
}


def parse_macro_feed(name, body, stamp):
    """Parse a fixed authoritative source into dated calendar records."""
    return _PARSERS[name](body, stamp)
