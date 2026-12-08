"""Read exact open-meeting dates from FERC's official monthly event calendar."""

import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo


FERC_EVENTS_URL = "https://www.ferc.gov/news-events/events"
_FERC_ZONE = ZoneInfo("America/New_York")
_OPEN_MEETING = re.compile(
    r"([A-Za-z]+ \d{1,2}, 20\d{2}) Open (?:Commission )?Meeting"
    r"(?:\s*[-–:(]\s*(Cancelled|Canceled)\)?)?",
    re.I,
)


class _CalendarRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.has_calendar = False
        self.rows = []
        self.row = None
        self.link_depth = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "td" and "data-calendar-view-day" in attributes:
            self.has_calendar = True
        elif tag == "li" and "calendar-view-day__row" in classes:
            if self.row is not None:
                raise ValueError("Unbalanced FERC meeting calendar")
            self.row = {"hrefs": set(), "labels": [], "timestamps": []}
        elif tag == "a" and self.row is not None:
            self.link_depth += 1
            if attributes.get("href"):
                self.row["hrefs"].add(attributes["href"])
        elif tag == "time" and self.row is not None and attributes.get("datetime"):
            self.row["timestamps"].append(attributes["datetime"])

    def handle_endtag(self, tag):
        if tag == "a" and self.link_depth:
            self.link_depth -= 1
        elif tag == "li" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
            self.link_depth = 0

    def handle_data(self, data):
        if self.row is not None and self.link_depth and data.strip():
            self.row["labels"].append(data.strip())


def parse_ferc_event_calendar(body, stamp, year, month):
    page = _CalendarRows()
    page.feed(body)
    if not page.has_calendar or page.row is not None:
        raise ValueError("FERC monthly calendar not recognized")
    events = {}
    for row in page.rows:
        match = _OPEN_MEETING.fullmatch(" ".join(row["labels"]))
        if not match:
            continue
        day = datetime.strptime(match.group(1), "%B %d, %Y").date()
        if (day.year, day.month) != (year, month):
            continue
        if not row["timestamps"] or any(
            datetime.fromisoformat(value).date() != day for value in row["timestamps"]
        ):
            raise ValueError("FERC open meeting date disagrees with calendar metadata")
        if len(row["hrefs"]) != 1:
            raise ValueError("Ambiguous FERC open meeting source")
        source = urlsplit(urljoin(FERC_EVENTS_URL, next(iter(row["hrefs"]))))
        if (source.scheme != "https" or source.netloc != "www.ferc.gov"
                or not re.fullmatch(r"/news-events/events/[a-z\d-]+/?", source.path)):
            raise ValueError("Invalid FERC open meeting source")
        uid = f"ferc:{day.year}:{day.month}"
        event = {
            "uid": uid, "title": "FERC open commission meeting", "category": "EFM/I",
            "date": day.isoformat(), "source": source._replace(query="", fragment="").geturl(),
            "status": "cancelled" if match.group(2) else "tentative", "verified_at": stamp, "feed": "FERC",
        }
        if uid in events and events[uid] != event:
            raise ValueError("Conflicting FERC open meeting calendar entries")
        events[uid] = event
    return list(events.values())


async def fetch_ferc_event_calendar(stamp, fetch_text):
    """Read two calendar months, a narrower window than the annual schedule."""
    now = datetime.fromisoformat(stamp).astimezone(_FERC_ZONE)
    current = datetime(now.year, now.month, 1, tzinfo=_FERC_ZONE)
    following = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=_FERC_ZONE)
    events = []
    for month in (current, following):
        params = urlencode({"calendar_timestamp": int(month.timestamp())})
        body = await fetch_text(f"{FERC_EVENTS_URL}?{params}")
        events.extend(parse_ferc_event_calendar(body, stamp, month.year, month.month))
    if not events:
        raise ValueError("No open meetings in FERC monthly calendars")
    return events
