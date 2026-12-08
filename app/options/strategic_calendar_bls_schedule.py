"""Official BLS annual release dates that can extend its rolling ICS feed."""

from datetime import datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

import httpx


BLS_ANNUAL_SCHEDULE = "https://www.bls.gov/schedule/{year}/home.htm"
_SERIES = {
    "consumer price index": "cpi",
    "employment cost index": "eci",
    "employment situation": "employment",
    "job openings and labor turnover survey": "jolts",
    "producer price index": "ppi",
    "productivity and costs (p)": "productivity-preliminary",
    "productivity and costs (r)": "productivity-revised",
    "real earnings": "real-earnings",
}


class _ReleaseRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.page_title = []
        self.in_title = False
        self.rows = []
        self.row = None
        self.cell = None
        self.in_series_name = False

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag == "title":
            self.in_title = True
        elif tag == "tr" and {"release-list-even-row", "release-list-odd-row"}.intersection(classes):
            if self.row is not None:
                raise ValueError("Unbalanced BLS annual release row")
            self.row = {}
        elif tag == "td" and self.row is not None:
            self.cell = next((name for name in ("date-cell", "desc-cell") if name in classes), None)
        elif tag == "strong" and self.cell == "desc-cell":
            self.in_series_name = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "td":
            self.cell = None
        elif tag == "strong":
            self.in_series_name = False

    def handle_data(self, data):
        if self.in_title:
            self.page_title.append(data.strip())
        if self.cell and self.row is not None:
            label = "series" if self.in_series_name else self.cell
            self.row.setdefault(label, []).append(data)


def parse_bls_annual_schedule(body, year, stamp):
    page = _ReleaseRows()
    page.feed(body)
    if " ".join(page.page_title) != f"Schedule of Selected Releases {year}" or page.row is not None:
        raise ValueError("BLS annual schedule identity is incomplete")

    events = {}
    for row in page.rows:
        title = " ".join("".join(row.get("series", ())).split())
        series = _SERIES.get(title.casefold())
        if not series:
            continue
        period = " ".join("".join(row.get("desc-cell", ())).split())
        if not period.startswith("for ") or len(period) <= 4:
            raise ValueError("Missing BLS reference period")
        date_label = " ".join("".join(row.get("date-cell", ())).split())
        day = datetime.strptime(date_label, "%A, %B %d, %Y").date()
        if day.year != year or day.strftime("%A") != date_label.split(",", 1)[0]:
            raise ValueError("Inconsistent BLS annual release date")
        uid = f"bls-annual:{series}:{period[4:].casefold().replace(' ', '-')}"
        event = dict(uid=uid, title=title, date=day.isoformat(), category="Macro", feed="BLS",
                     source=BLS_ANNUAL_SCHEDULE.format(year=year), status="scheduled", verified_at=stamp)
        if uid in events and events[uid] != event:
            raise ValueError("Conflicting BLS annual release dates")
        events[uid] = event
    if not events:
        raise ValueError("No qualifying events in BLS annual schedule")
    return list(events.values())


async def fetch_bls_annual_schedule(stamp, fetch_text):
    """Read the current calendar year and the next year's published tables."""
    year = datetime.fromisoformat(stamp).astimezone(ZoneInfo("America/New_York")).year
    current = BLS_ANNUAL_SCHEDULE.format(year=year)
    events = parse_bls_annual_schedule(await fetch_text(current), year, stamp)
    upcoming = BLS_ANNUAL_SCHEDULE.format(year=year + 1)
    try:
        body = await fetch_text(upcoming)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in {404, 410}:
            raise
    else:
        next_events = parse_bls_annual_schedule(body, year + 1, stamp)
        if {event["uid"] for event in events}.intersection(event["uid"] for event in next_events):
            raise ValueError("Conflicting BLS annual release years")
        events.extend(next_events)
    return events


def supplement_bls_schedule(ics, annual):
    """Preserve ICS UIDs and add release dates beyond that series' ICS horizon."""
    horizon = {}
    for event in ics:
        title = event["title"].casefold()
        horizon[title] = max(horizon.get(title, ""), event["date"])
    return [
        *ics,
        *(event for event in annual if event["date"] > horizon.get(event["title"].casefold(), "")),
    ]
