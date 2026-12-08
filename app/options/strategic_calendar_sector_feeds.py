"""Parse sector catalyst schedules published by the responsible organizations."""

import calendar
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin, urlsplit


SECTOR_FEEDS = {
    "NVIDIA GTC": "https://www.nvidia.com/gtc/",
    "EIA petroleum release": "https://www.eia.gov/petroleum/supply/weekly/schedule.php",
    "NASA": "https://www.nasa.gov/event-type/launch-schedule/",
    "NASA press releases": (
        "https://www.nasa.gov/wp-json/wp/v2/press-release"
        "?per_page=50&_fields=id,date,link,title,excerpt"
    ),
}


def parse_sector_feed(name, body, stamp):
    return _PARSERS[name](body, stamp)


def _event(name, category, uid, title, day, stamp, *, source=None, status="scheduled"):
    return {
        "feed": name,
        "category": category,
        "uid": uid,
        "title": title,
        "date": day.isoformat(),
        "source": source or SECTOR_FEEDS[name],
        "status": status,
        "verified_at": stamp,
    }


class _OpenGraph(HTMLParser):
    title = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("property") == "og:title":
            title = attributes.get("content")
            if self.title is not None and self.title != title:
                raise ValueError("Conflicting NVIDIA GTC titles")
            self.title = title


def _parse_gtc(body, stamp):
    page = _OpenGraph()
    page.feed(body)
    match = re.search(
        r"\bNVIDIA GTC\s+(20\d{2})\b[^\d]*?\b([A-Za-z]+)\s+(\d{1,2})\s*[–—-]\s*(\d{1,2})\b",
        page.title or "",
        re.I,
    )
    if not match:
        raise ValueError("NVIDIA GTC date range missing")
    year, month, start, end = match.groups()
    opening = datetime.strptime(f"{month} {start} {year}", "%B %d %Y").date()
    closing = opening.replace(day=int(end))
    if not timedelta(0) < closing - opening <= timedelta(days=7):
        raise ValueError("Invalid NVIDIA GTC date range")
    current_year = date.fromisoformat(stamp[:10]).year
    if not current_year - 1 <= opening.year <= current_year + 1:
        raise ValueError("NVIDIA GTC schedule is outside the supported year range")
    return [_event("NVIDIA GTC", "AI/I", f"gtc:{year}", "NVIDIA GTC conference opens", opening, stamp)]


class _ReleaseSchedule(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.in_schedule = False
        self.row = None
        self.cell = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.in_schedule = "schedule" in (dict(attrs).get("class") or "").split()
        elif self.in_schedule and tag == "tr":
            self.row = []
        elif self.row is not None and tag in {"th", "td"}:
            self.cell = []

    def handle_data(self, data):
        if data.strip():
            self.text.append(data.strip())
            if self.cell is not None:
                self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "table":
            self.in_schedule = False
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag in {"td", "th"} and self.cell is not None and self.row is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None


def _parse_petroleum(body, stamp):
    page = _ReleaseSchedule()
    page.feed(body)
    text = " ".join(" ".join(page.text).split()).casefold()
    if ("weekly petroleum status report schedule" not in text
            or not re.search(r"10:30 a\.m\. eastern time on wednesday with the following exceptions", text)
            or not page.rows or page.rows[0][:2] != ["Data for the week ending", "Alternate release date"]):
        raise ValueError("EIA petroleum release schedule not recognized")

    alternate = {}
    for row in page.rows[1:]:
        if len(row) != 5:
            raise ValueError("Incomplete EIA release exception")
        period, release = (datetime.strptime(value, "%B %d, %Y").date() for value in row[:2])
        if (period.weekday() != 4 or not 1 <= (release - period).days <= 10
                or release.strftime("%A") != row[2] or period in alternate):
            raise ValueError("Invalid EIA release exception")
        alternate[period] = release

    today = date.fromisoformat(stamp[:10])
    if not alternate or max(alternate) < today:
        raise ValueError("EIA release exceptions have not been published for the requested window")

    # Generate the Wednesdays specified by EIA and replace them by reporting period.
    # Keep the ordinary schedule within a rolling quarter and the published exception horizon.
    first_period = today - timedelta(days=10)
    period = first_period + timedelta(days=(4 - first_period.weekday()) % 7)
    horizon = min(today + timedelta(days=91), max(alternate))
    dates = dict(alternate)
    while period <= horizon:
        dates.setdefault(period, period + timedelta(days=5))
        period += timedelta(days=7)
    return [
        _event("EIA petroleum release", "EFM/I", f"wpsr:{period.isoformat()}",
               "EIA Weekly Petroleum Status Report", release, stamp)
        for period, release in sorted(dates.items())
        if today - timedelta(days=365) <= release <= today + timedelta(days=366)
    ]


class _LaunchSchedule(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.entries = []
        self.entry = None
        self.field = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "a" and "hds-event-item" in classes:
            if self.entry is not None:
                raise ValueError("Incomplete NASA event card")
            self.entry = {"href": attributes.get("href") or "", "title": [], "label": []}
        elif self.entry is not None and tag == "span" and "hds-event-date" in classes:
            self.entry["uid"] = attributes.get("data-event-id")
            self.entry["start"] = attributes.get("data-event-start-date")
            self.field = "label"
        elif self.entry is not None and tag == "h3" and "hds-event-title" in classes:
            self.field = "title"

    def handle_data(self, data):
        if self.field:
            self.entry[self.field].append(data)

    def handle_endtag(self, tag):
        if (tag == "span" and self.field == "label") or (tag == "h3" and self.field == "title"):
            self.field = None
        elif tag == "li" and self.entry is not None:
            self.entries.append(self.entry)
            self.entry = None
            self.field = None


def _parse_nasa(body, stamp):
    page = _LaunchSchedule()
    page.feed(body)
    if not page.entries or page.entry is not None:
        raise ValueError("NASA launch schedule not recognized")
    rows = {}
    for entry in page.entries:
        title = " ".join(" ".join(entry["title"]).split())
        label = " ".join(" ".join(entry["label"]).split())
        uid = entry.get("uid") or ""
        url = urlsplit(urljoin(SECTOR_FEEDS["NASA"], entry["href"]))
        if (not title or not label or not re.fullmatch(r"\d+", uid)
                or url.netloc != "www.nasa.gov" or url.scheme != "https"
                or not re.fullmatch(r"/event/[a-z\d-]+/?", url.path)):
            raise ValueError("Malformed NASA launch event card")
        # NASA's underlying timestamps can use year-end placeholders. Require
        # an explicit civil day in its public date label and agreement with metadata.
        day_label = re.fullmatch(
            r"(?:No Earlier Than\s+|NET\s+)?([A-Za-z]+)\.?\s+(\d{1,2})"
            r"(?:,?\s+(20\d{2}))?",
            label, re.I,
        )
        if not day_label:
            continue
        label_month, number, year = day_label.groups()
        month = _MONTH_NUMBERS.get(label_month.casefold())
        if month is None:
            continue
        day = datetime.fromisoformat(entry.get("start") or "").date()
        if (day.month, day.day) != (month, int(number)) or (year and day.year != int(year)):
            raise ValueError("NASA launch date does not match event metadata")
        event = _event("NASA", "DS/I", f"nasa:{uid}", f"NASA: {title}"[:300], day, stamp,
                       source=url._replace(query="", fragment="").geturl(), status="tentative")
        if uid in rows and rows[uid] != event:
            raise ValueError("Conflicting NASA launch event dates")
        rows[uid] = event
    return list(rows.values())


class _Text(HTMLParser):
    def __init__(self, markup):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.feed(markup)

    def handle_data(self, data):
        self.parts.append(data)

    def text(self):
        return " ".join("".join(self.parts).split())


_NASA_SUBJECT = re.compile(r"\b(?:moon base|lunar|satellite|artemis|space station|space communications|telescope|orbital|earth orbit)\b", re.I)
_NASA_AWARD = re.compile(r"^NASA (?:Awards?\b|Announces .{1,140}\bAwards?\b)", re.I)
_NASA_ADVISORY = re.compile(
    r"\b(?:to provide update|to host|to hold|to brief|invites (?:media|public)|sets coverage)\b",
    re.I,
)
_NASA_ADVISORY_DATE = re.compile(
    r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+"
    r"([A-Za-z]+)\.?\s+(\d{1,2})(?:,?\s+(20\d{2}))?\b",
    re.I,
)
_MONTH_NUMBERS = {
    name.casefold(): number
    for months in (calendar.month_name, calendar.month_abbr)
    for number, name in enumerate(months)
    if name
}
_MONTH_NUMBERS["sept"] = 9


def _advisory_date(excerpt, published):
    # Restrict to the leading future-tense statement, before logistics and RSVPs.
    normalized = re.sub(r"\b([ap])\.m\.", r"\1m", excerpt, flags=re.I)
    first_statement = re.split(r"[.!?](?=\s+[A-Z])", normalized, maxsplit=1)[0]
    if not re.match(r"^NASA\b.{0,170}\b(?:will|is scheduled to|are targeting)\b", first_statement, re.I):
        return None
    dates = set()
    for weekday, label, number, year in _NASA_ADVISORY_DATE.findall(first_statement):
        month = _MONTH_NUMBERS.get(label.casefold())
        if not month:
            continue
        for candidate_year in ([int(year)] if year else [published.year, published.year + 1]):
            try:
                day = date(candidate_year, month, int(number))
            except ValueError:
                continue
            if (published <= day <= published + timedelta(days=90)
                    and day.strftime("%A").casefold() == weekday.casefold()):
                dates.add(day)
    return next(iter(dates)) if len(dates) == 1 else None


def _parse_nasa_releases(body, stamp):
    releases = json.loads(body)
    if not isinstance(releases, list) or not releases:
        raise ValueError("NASA press release index not recognized")
    events = {}
    today = date.fromisoformat(stamp[:10])
    for release in releases:
        try:
            uid = release["id"]
            published = datetime.fromisoformat(release["date"]).date()
            source = urlsplit(release["link"])
            title = _Text(release["title"]["rendered"]).text()
            excerpt = _Text(release["excerpt"]["rendered"]).text()
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Malformed NASA press release") from exc
        if (not isinstance(uid, int) or uid <= 0 or not title
                or source.scheme != "https" or source.netloc != "www.nasa.gov"
                or not re.fullmatch(r"/news-release/[a-z\d-]+/?", source.path)):
            raise ValueError("Invalid NASA press release identity")
        if published > today or not _NASA_SUBJECT.search(title):
            continue
        source_url = source._replace(query="", fragment="").geturl()
        if _NASA_AWARD.search(title):
            # The published announcement itself is the verified event. The date
            # of the procurement decision may be different.
            event = _event("NASA press releases", "DS/I", f"nasa-release:{uid}",
                           f"Announcement: {title}"[:300], published, stamp,
                           source=source_url, status="confirmed")
            event.update(outcome={"announcement": title[:300]}, outcome_source=source_url,
                         outcome_verified_at=stamp)
        elif _NASA_ADVISORY.search(title):
            day = _advisory_date(excerpt, published)
            if day is None:
                continue
            event = _event("NASA press releases", "DS/I", f"nasa-release:{uid}",
                           title[:300], day, stamp, source=source_url, status="tentative")
        else:
            continue
        if uid in events and events[uid] != event:
            raise ValueError("Conflicting NASA press release records")
        events[uid] = event
    return list(events.values())


_PARSERS = {
    "NVIDIA GTC": _parse_gtc,
    "EIA petroleum release": _parse_petroleum,
    "NASA": _parse_nasa,
    "NASA press releases": _parse_nasa_releases,
}
