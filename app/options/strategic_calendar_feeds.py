"""Bounded, allowlisted calendar retrieval and background refresh."""
import asyncio
import logging
import os
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx

from .strategic_calendar_bls_schedule import fetch_bls_annual_schedule, supplement_bls_schedule
from .strategic_calendar_ferc_events import fetch_ferc_event_calendar
from .strategic_calendar_industry_feeds import INDUSTRY_FEEDS, parse_industry_feed
from .strategic_calendar_macro_feeds import MACRO_FEEDS, parse_macro_feed
from .strategic_calendar_public_feeds import PUBLIC_FEEDS, parse_public_feed
from .strategic_calendar_sector_feeds import SECTOR_FEEDS, parse_sector_feed

FEEDS = {
    "Federal Reserve FOMC": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
    "FERC": "https://www.ferc.gov/news-events/events",
    "NRC": "https://www.nrc.gov/public-meetings-hearings/commission-meeting-schedule",
    "EIA": "https://www.eia.gov/outlooks/steo/release_schedule.php",
    "DOE": "https://www.energy.gov/edf/edf-events",
    "BLS": "https://www.bls.gov/schedule/news_release/bls.ics",
    "BEA": "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics",
    **SECTOR_FEEDS,
    **MACRO_FEEDS,
    **PUBLIC_FEEDS,
    **INDUSTRY_FEEDS,
}
OFFICIAL_HOSTS = frozenset(urlsplit(source).hostname for source in FEEDS.values())
FED = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FED_REVISION = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm"
FERC_ANNUAL_SCHEDULE = "https://www.ferc.gov/news-events/news/ferc-announces-{}-commission-meeting-schedule"
ECONOMIC_RELEASE = re.compile(
    r"consumer price|producer price|employment situation|job openings|gross domestic product|"
    r"\bgdp\s*\((?:advance|second|third) estimate\)|personal income and outlays|productivity|"
    r"employment cost|international trade|real earnings", re.I,
)

def fed_seed():
    # Published schedule snapshot, not a live synchronization.
    result = []
    for start, day, projections in (
        ("2026-12-08", "2026-12-09", True),
        ("2027-01-26", "2027-01-27", False),
        ("2027-03-16", "2027-03-17", True),
        ("2027-04-27", "2027-04-28", False),
        ("2027-06-08", "2027-06-09", True),
        ("2027-07-27", "2027-07-28", False),
        ("2027-09-14", "2027-09-15", True),
        ("2027-10-26", "2027-10-27", False),
        ("2027-11-16", "2027-11-17", True),
    ):
        strategy = day == "2027-10-27"
        result.append(dict(title="FOMC strategy meeting" if strategy else "FOMC policy decision",
                           date=day, category="Macro", source=FED if day.startswith("2026") else FED_REVISION,
                           status="tentative" if day.startswith("2027") else "scheduled",
                           verified_at="2026-12-30", feed="FOMC snapshot",
                           meeting_start_date=start, projections=projections))
    return result

def parse_ics(body, name, stamp):
    lines = re.sub(r"\r?\n[ \t]", "", body.strip()).splitlines()
    if not lines or lines[0] != "BEGIN:VCALENDAR" or lines[-1] != "END:VCALENDAR":
        raise ValueError("Incomplete calendar")
    events = {}
    entry = None
    for line in lines[1:-1]:
        if line == "BEGIN:VEVENT":
            if entry is not None:
                raise ValueError("Nested calendar event")
            entry = {}
        elif line == "END:VEVENT":
            if entry is None:
                raise ValueError("Unbalanced calendar event")
            title = entry.get("SUMMARY", "").replace(r"\,", ",").replace(r"\;", ";").strip()
            if ECONOMIC_RELEASE.search(title):
                raw = entry.get("DTSTART", "")
                if not re.fullmatch(r"\d{8}(?:T\d{6}Z?)?", raw):
                    raise ValueError("Missing or invalid economic release date")
                day = datetime.strptime(raw[:8], "%Y%m%d").date().isoformat()
                uid = entry.get("UID") or title + day
                status = {"CANCELLED": "cancelled", "TENTATIVE": "tentative"}.get(
                    entry.get("STATUS"), "scheduled",
                )
                event = dict(title=title[:300], date=day, category="Macro", source=FEEDS[name],
                             status=status, verified_at=stamp, feed=name, uid=uid)
                if uid in events and events[uid] != event:
                    raise ValueError("Conflicting calendar event identifier")
                events[uid] = event
            entry = None
        elif entry is not None and ":" in line:
            key, value = line.split(":", 1)
            entry[key.split(";", 1)[0]] = value
    if entry is not None:
        raise ValueError("Incomplete calendar event")
    if not events:
        raise ValueError("No qualifying events in calendar")
    return list(events.values())


def parse_fomc(body, stamp):
    """Read only dated meeting rows in the official yearly calendar sections."""
    from html.parser import HTMLParser
    from datetime import date
    import calendar as months
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
        def handle_starttag(self, tag, attrs):
            if tag == "div":
                classes = dict(attrs).get("class", "").split()
                for role in ("month", "date"):
                    if f"fomc-meeting__{role}" in classes:
                        self.parts.append(f"@meeting-{role}@")
        def handle_data(self, data):
            if data.strip():
                self.parts.append(data.strip())
    page = Page()
    page.feed(body)
    plain = " ".join(page.parts)
    headings = list(re.finditer(r"\b(20\d{2}) FOMC Meetings\b", plain))
    now = date.fromisoformat(stamp[:10])
    events = []
    monthmap = {m.lower(): i for i, m in enumerate(months.month_name) if m}
    monthmap.update({m.lower(): i for i, m in enumerate(months.month_abbr) if m})
    names = "|".join(sorted(monthmap, key=len, reverse=True))
    pattern = (rf"@meeting-month@\s+({names})(?:\s*/\s*({names}))?\s+@meeting-date@\s+"
               r"(\d{1,2})\s*[-–]\s*(\d{1,2})(\s*\*)?(?:\s*(Monetary Policy Strategy Meeting))?")
    for i, heading in enumerate(headings):
        year = int(heading.group(1))
        if year not in {now.year-1, now.year, now.year+1}:
            continue
        section = plain[heading.end():headings[i+1].start() if i+1<len(headings) else len(plain)]
        found = []
        for m in re.finditer(pattern, section, re.I):
            month = monthmap[(m.group(2) or m.group(1)).lower()]
            day = date(year, month, int(m.group(4)))
            start_month = monthmap[m.group(1).lower()]
            start = date(year - (start_month > month), start_month, int(m.group(3)))
            if not 0 < (day - start).days <= 3:
                raise ValueError("Invalid FOMC meeting date range")
            strategy = bool(m.group(6))
            found.append(dict(title="FOMC strategy meeting" if strategy else "FOMC policy decision",
                              date=day.isoformat(), category="Macro", source=FED,
                              status="tentative" if day > now else "scheduled",
                              verified_at=stamp, feed="Federal Reserve FOMC",
                              uid=f"fomc:{year}:{month}", projections=bool(m.group(5)) and not strategy,
                              meeting_start_date=start.isoformat()))
        if len(found) < 7 or len({e["uid"] for e in found}) != len(found):
            raise ValueError("Incomplete or ambiguous FOMC year")
        events.extend(found)
    if not any(e["date"] >= now.isoformat() for e in events):
        raise ValueError("No upcoming FOMC meetings")
    return events



def parse_ferc(body, stamp, year, source):
    """Extract the explicit dates from FERC's annual open-meeting announcement."""
    from html.parser import HTMLParser
    from datetime import date
    import calendar
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
        def handle_data(self, data):
            self.parts.append(data.strip())
    page = Page()
    page.feed(body)
    plain = " ".join(page.parts)
    match = re.search(rf"open meeting dates for calendar year {year} are as follows:\s*(.*?)\s*The meetings,", plain, re.I | re.S)
    if not match:
        raise ValueError("FERC schedule section missing")
    names = {m.lower(): i for i,m in enumerate(calendar.month_name) if m}
    dates = re.findall(r"\b(" + "|".join(names) + r")\s+(\d{1,2})\b", match.group(1), re.I)
    expected_months = set(names) - {"august"}
    if len(dates) != len(expected_months) or {m.lower() for m, _ in dates} != expected_months:
        raise ValueError("Incomplete or ambiguous FERC annual schedule")
    return [dict(title="FERC open commission meeting", date=date(year,names[m.lower()],int(d)).isoformat(),
                 category="EFM/I", source=source, status="tentative", verified_at=stamp,
                 feed="FERC", uid=f"ferc:{year}:{names[m.lower()]}") for m,d in dates]



def parse_nrc(body, stamp):
    """Parse dated Commission meeting rows, never treating a briefing as an approval."""
    from html.parser import HTMLParser
    from hashlib import sha256
    class Rows(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows = []
            self.row = None
            self.cell = None
        def handle_starttag(self, tag, attrs):
            if tag == "tr":
                self.row = []
            elif tag in ("td", "th") and self.row is not None:
                self.cell = []
        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)
        def handle_endtag(self, tag):
            if tag in ("td", "th") and self.cell is not None:
                self.row.append(" ".join(" ".join(self.cell).split()))
                self.cell = None
            elif tag == "tr" and self.row is not None:
                self.rows.append(self.row)
                self.row = None
    page = Rows()
    page.feed(body)
    events = []
    recognized = 0
    for row in page.rows:
        if len(row) < 2:
            continue
        match = re.search(r"\b([A-Z][a-z]+ \d{1,2},\s*20\d{2})\b", row[0])
        if not match:
            continue
        day = datetime.strptime(match.group(1), "%B %d, %Y").date().isoformat()
        recognized += 1
        title = re.split(r"\(Public Meeting\)|\(Closed Meeting\)|Additional Information:|\(Contact:", row[1], maxsplit=1, flags=re.I)[0].strip()
        if not re.search(r"reactor|licens|fuel cycle|uranium|nuclear fuel|construction permit|rulemaking", title, re.I):
            continue
        if re.search(r"all employees|personnel|internal administration", title, re.I):
            continue
        uid = sha256(" ".join(title.casefold().split()).encode()).hexdigest()
        events.append(dict(title="NRC: "+title[:290],date=day,category="EFM/I",
                           source=FEEDS["NRC"],status="tentative",verified_at=stamp,feed="NRC",uid=uid))
    # Reject an unrecognized page; a valid schedule can contain no relevant meetings.
    if not recognized and len(re.findall(r"There are no meetings scheduled for the week of",body,re.I)) < 6:
        raise ValueError("NRC schedule not recognized")
    return events



def parse_eia(body, stamp):
    """Use explicit STEO issue/release date pairs, including holiday adjustments."""
    from html.parser import HTMLParser
    import calendar
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
        def handle_data(self, data):
            self.parts.append(data.strip())
    page = Page()
    page.feed(body)
    plain = " ".join(page.parts)
    months = "|".join(calendar.month_name[1:])
    pattern = rf"\b({months})\s+(20\d{{2}})\s+(\d{{2}}/\d{{2}}/20\d{{2}})\b"
    events = {}
    for m in re.finditer(pattern, plain):
        day = datetime.strptime(m.group(3), "%m/%d/%Y").date()
        issue = datetime.strptime(m.group(1)+" "+m.group(2), "%B %Y")
        if (day.year, day.month) != (issue.year, issue.month):
            raise ValueError("Inconsistent STEO issue date")
        uid = f"steo:{day.year}:{day.month}"
        event = dict(title="EIA Short-Term Energy Outlook",date=day.isoformat(),
                     category="EFM/I",source=FEEDS["EIA"],status="scheduled",
                     verified_at=stamp,feed="EIA",uid=uid)
        if uid in events and events[uid] != event:
            raise ValueError("Conflicting STEO dates")
        events[uid] = event
    if not any(e["date"] >= stamp[:10] for e in events.values()) or len(events) < 12:
        raise ValueError("Incomplete STEO schedule")
    return list(events.values())



def parse_doe(body, stamp):
    """Extract explicit event titles and start dates from DOE EDF calendar links."""
    from html.parser import HTMLParser
    from urllib.parse import urljoin, urlsplit
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
            self.href = None
            self.label = []
            self.links = []
        def handle_starttag(self, tag, attrs):
            if tag == "a":
                self.href = dict(attrs).get("href")
                self.label = []
        def handle_data(self, data):
            if data.strip():
                self.parts.append(data.strip())
                if self.href:
                    self.label.append(data.strip())
        def handle_endtag(self, tag):
            if tag == "a" and self.href:
                self.links.append((self.href, " ".join(self.label), " ".join(self.parts)))
                self.href = None
    page = Page()
    page.feed(body)
    plain = " ".join(page.parts)
    if "EDF Events Calendar" not in plain:
        raise ValueError("DOE EDF calendar not recognized")
    events = {}
    for href, label, preceding in page.links:
        url = urljoin(FEEDS["DOE"], href)
        p = urlsplit(url)
        if p.scheme != "https" or p.hostname != "www.energy.gov" or not p.path.startswith("/edf/events/"):
            continue
        m = re.search(r"View Event Details(?: for (.+))?$", label, re.I)
        if not m:
            continue
        starts = list(re.finditer(r"Starts\s+([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,\s*(20\d{2})\s*[-–]", preceding, re.I))
        if not starts:
            continue
        d = starts[-1]
        # Require the date to be adjacent to the event-details link.
        if len(preceding) - d.end() > 180:
            continue
        title = (m.group(1) or "").strip()
        if not title or not re.search(r"nuclear|reactor|uranium|critical mineral|fuel cycle|grid|energy storage|power infrastructure|energy financ", title, re.I):
            continue
        day = datetime.strptime(f"{d.group(1)} {d.group(2)} {d.group(3)}","%B %d %Y").date().isoformat()
        events[p.path] = dict(title="DOE EDF: "+title[:280],date=day,category="EFM/I",source=url,
                              status="scheduled",verified_at=stamp,feed="DOE",uid=p.path)
    if not events:
        raise ValueError("No qualifying DOE EDF events; preserve previous records")
    return list(events.values())


def check_source(source, allowed_hosts):
    parsed = urlsplit(source)
    if (parsed.scheme != "https" or parsed.hostname not in allowed_hosts
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)):
        raise ValueError("Calendar source is outside the official HTTPS allowlist")
    return parsed.hostname


async def fetch_public_text(source, *, allowed_hosts=OFFICIAL_HOSTS, binary=False, max_bytes=2_000_000):
    origin = check_source(source, allowed_hosts)
    redirect_hosts = {origin}
    if origin == "www.ismworld.org":
        redirect_hosts.add("ismworld.org")
    headers = {"User-Agent": "RHTC Strategic Calendar/1.0"}
    async with asyncio.timeout(20), httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        for hop in range(4):
            async with client.stream("GET", source, headers=headers) as response:
                if response.is_redirect and response.headers.get("location") and hop < 3:
                    source = urljoin(source, response.headers["location"])
                    check_source(source, redirect_hosts)
                    continue
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ValueError("Calendar exceeds size limit")
                return bytes(body) if binary else body.decode("utf-8-sig", errors="replace")


async def fetch_feed(name):
    stamp = datetime.now(timezone.utc).isoformat()
    if name == "FERC":
        return await fetch_ferc_with_fallback(stamp)
    if name == "BLS":
        return await fetch_bls_schedule(stamp)
    options = {}
    if name == "PJM":
        options["binary"] = True
    elif name == "BIS export controls":
        options["max_bytes"] = 5_000_000
    decoded = await fetch_public_text(FEEDS[name], **options)
    if name in SECTOR_FEEDS:
        return parse_sector_feed(name, decoded, stamp)
    if name in MACRO_FEEDS:
        return parse_macro_feed(name, decoded, stamp)
    if name in PUBLIC_FEEDS:
        return parse_public_feed(name, decoded, stamp)
    if name in INDUSTRY_FEEDS:
        return parse_industry_feed(name, decoded, stamp)
    if name == "Federal Reserve FOMC":
        return parse_fomc(decoded, stamp)
    if name == "DOE":
        return parse_doe(decoded, stamp)
    if name == "EIA":
        return parse_eia(decoded, stamp)
    if name == "NRC":
        return parse_nrc(decoded, stamp)
    return parse_ics(decoded, name, stamp)


async def fetch_bls_schedule(stamp):
    from .strategic_calendar import PartialFeed, feed_failure

    async def read_ics():
        return parse_ics(await fetch_public_text(FEEDS["BLS"]), "BLS", stamp)

    rolling, annual = await asyncio.gather(read_ics(), fetch_bls_annual_schedule(stamp, fetch_public_text),
                                          return_exceptions=True)
    if isinstance(rolling, Exception) and isinstance(annual, Exception):
        raise rolling
    if isinstance(rolling, Exception):
        return PartialFeed(annual, "BLS calendar subscription could not be read. " + feed_failure(rolling))
    if isinstance(annual, Exception):
        return PartialFeed(rolling, "BLS annual schedule could not be read. " + feed_failure(annual))
    return supplement_bls_schedule(rolling, annual)


async def fetch_ferc_with_fallback(stamp):
    from .strategic_calendar import PartialFeed, feed_failure

    try:
        return await fetch_ferc_schedule(stamp)
    except (httpx.HTTPError, ValueError, TimeoutError) as annual_error:
        if isinstance(annual_error, httpx.HTTPStatusError) and annual_error.response.status_code == 429:
            raise
        try:
            events = await fetch_ferc_event_calendar(stamp, fetch_public_text)
        except httpx.HTTPStatusError as fallback_error:
            if fallback_error.response.status_code == 429:
                raise
            raise annual_error from fallback_error
        except (httpx.HTTPError, ValueError, TimeoutError) as fallback_error:
            raise annual_error from fallback_error
        return PartialFeed(events, "FERC annual schedule unavailable. Using its published monthly listings. "
                           + feed_failure(annual_error))


async def fetch_ferc_schedule(stamp):
    """Load the current schedule and next year's once FERC publishes it."""
    year = datetime.fromisoformat(stamp).astimezone(ZoneInfo("America/New_York")).year
    current = FERC_ANNUAL_SCHEDULE.format(year)
    events = parse_ferc(await fetch_public_text(current), stamp, year, current)
    upcoming = FERC_ANNUAL_SCHEDULE.format(year + 1)
    try:
        body = await fetch_public_text(upcoming)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in {404, 410}:
            raise
    else:
        events.extend(parse_ferc(body, stamp, year + 1, upcoming))
    return events


_refresh_lock = asyncio.Lock()
logger = logging.getLogger(__name__)

async def synchronize(force=False):
    from . import api, strategic_calendar
    from .dashboard_review import load, save
    async with _refresh_lock:
        now = datetime.now(timezone.utc)
        with closing(api.connect_watchlist_db()) as db:
            state = load(db, strategic_calendar.KEY, {})
        health = state.get("feeds", {}) if isinstance(state, dict) else {}
        paused_hosts = {
            urlsplit(FEEDS[name]).hostname for name, state in health.items()
            if name in FEEDS and state.get("retry_at", "") > now.isoformat()
        }
        names = []
        for name in FEEDS:
            if urlsplit(FEEDS[name]).hostname in paused_hosts:
                continue
            try:
                source_health = health[name]
                last = datetime.fromisoformat(source_health["last_attempt"])
                retrying = source_health.get("status") in {"partial", "stale", "unavailable"}
                interval = timedelta(minutes=5) if force else timedelta(hours=1 if retrying else 6)
                fresh = now - last < interval
            except (KeyError, ValueError, TypeError):
                fresh = False
            if not fresh:
                names.append(name)
        if not names:
            return {"feeds": health, "as_of": now.isoformat()}
        capacity = asyncio.Semaphore(12)

        origin_locks = {}
        rate_limits = {}

        async def read(name):
            host = urlsplit(FEEDS[name]).hostname
            async with origin_locks.setdefault(host, asyncio.Lock()), capacity:
                if host in rate_limits:
                    return rate_limits[host]
                try:
                    return await fetch_feed(name)
                except httpx.HTTPStatusError as error:
                    if error.response.status_code == 429:
                        rate_limits[host] = error
                    raise

        results = await asyncio.gather(*(read(name) for name in names), return_exceptions=True)
        stamp = datetime.now(timezone.utc).isoformat()
        with closing(api.connect_watchlist_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = strategic_calendar.merge_feeds(load(db, strategic_calendar.KEY, []), dict(zip(names, results)), stamp)
            save(db, strategic_calendar.KEY, state)
        return {"feeds": state["feeds"], "as_of": stamp}


def parse_fomc_statement(body, expected_date):
    """Accept only a dated FOMC statement with an explicit target range."""
    from html.parser import HTMLParser
    from decimal import Decimal
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
        def handle_data(self, data):
            self.parts.append(data.strip())
    page = Page()
    page.feed(body)
    plain = " ".join(" ".join(page.parts).split())
    day = datetime.fromisoformat(expected_date)
    label = f"{day.strftime('%B')} {day.day}, {day.year}"
    if label not in plain or "FOMC statement" not in plain:
        raise ValueError("Statement identity or publication date not verified")
    # Normalize the common Unicode vulgar fractions before extracting the range.
    for fraction, value in (("¼",".25"),("½",".5"),("¾",".75")):
        plain = re.sub(r"(\d)\s*"+fraction, lambda m: m.group(1)+value, plain)
        plain = plain.replace(fraction, "0"+value)
    def mixed_rate(match):
        whole, numerator, denominator = map(Decimal, match.groups())
        return str(whole + numerator / denominator)

    plain = re.sub(r"(\d+)\s*[-–]\s*([1-3])\s*/\s*([24])\b", mixed_rate, plain)
    pattern = (r"target range for the federal funds rate "
               r"(?:by\s+(?:\d+(?:\.\d+)?|\d+/\d+)\s+percentage points?\s+)?"
               r"(?:at|to|of)\s+(\d+(?:\.\d+)?)\s*(?:percent\s*)?"
               r"(?:to|[-–])\s*(\d+(?:\.\d+)?)\s*percent")
    matches = {(Decimal(lo),Decimal(hi)) for lo,hi in re.findall(pattern,plain,re.I)}
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous policy target range")
    lo, hi = matches.pop()
    if not Decimal(0) <= lo < hi <= Decimal(25):
        raise ValueError("Invalid target range")
    return {"target_lower_pct":float(lo),"target_upper_pct":float(hi)}

async def synchronize_fomc_outcomes():
    """Confirm only policy meetings backed by an exact-date official statement."""
    from . import api, strategic_calendar
    from .dashboard_review import load, save
    now = datetime.now(timezone.utc)
    eastern = now.astimezone(ZoneInfo("America/New_York"))
    today = eastern.date()
    latest = today if eastern.hour >= 14 else today - timedelta(days=1)
    with closing(api.connect_watchlist_db()) as db:
        state = load(db, strategic_calendar.KEY, {})
    if not isinstance(state, dict):
        return 0
    candidates = [e for e in state.get("events",[]) if e.get("feed") == "Federal Reserve FOMC"
                  and e.get("title") == "FOMC policy decision" and e.get("status") not in {"confirmed","cancelled"}
                  and (today-timedelta(days=365)).isoformat() <= e.get("date","") <= latest.isoformat()
                  and str(e.get("outcome_checked_at",""))[:10] != today.isoformat()]
    count = 0
    for event in sorted(candidates,key=lambda e:e["date"],reverse=True)[:3]:
        source = "https://www.federalreserve.gov/newsevents/pressreleases/monetary"+event["date"].replace("-","")+"a.htm"
        outcome = None
        released_during_session = False
        try:
            body = await fetch_public_text(source)
            outcome = parse_fomc_statement(body, event["date"])
            released_during_session = bool(re.search(
                r"For release at\s+2:00\s+p\.m\.\s+(?:EST|EDT)\b", body, re.I))
        except (httpx.HTTPError, ValueError, TimeoutError):
            pass
        with closing(api.connect_watchlist_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = load(db,strategic_calendar.KEY,{})
            if not isinstance(current,dict):
                continue
            for row in current.get("events",[]):
                if (row.get("feed"),row.get("uid"),row.get("date")) != (event["feed"],event["uid"],event["date"]):
                    continue
                if row.get("status") in {"confirmed","cancelled"}:
                    break
                row["outcome_checked_at"] = now.isoformat()
                if outcome:
                    row.update(status="confirmed",outcome=outcome,outcome_source=source,
                               outcome_verified_at=now.isoformat())
                    if released_during_session:
                        day = datetime.fromisoformat(row["date"])
                        row["release_time_et"] = day.replace(hour=14, tzinfo=eastern.tzinfo).isoformat()
                        # July 3, Thanksgiving Friday and Christmas Eve can have early closes.
                        if (day.month, day.day) not in {(7, 3), (12, 24)} and not (
                            day.month == 11 and day.weekday() == 4 and 23 <= day.day <= 29
                        ):
                            row["reaction_date"] = row["date"]
                    count += 1
                save(db,strategic_calendar.KEY,current)
                break
    return count


async def synchronize_reactions():
    """Process only verified events and persist adjusted-session reaction windows."""
    from . import api, strategic_calendar
    if os.getenv("RHTC_CALENDAR_REACTIONS", "1") != "1":
        return 0
    now = datetime.now(timezone.utc)
    async with strategic_calendar.YahooAdjustedHistory() as provider:
        return await asyncio.wait_for(strategic_calendar.refresh_verified_reactions(
            api.connect_watchlist_db, provider, provider.namespace,
            now.astimezone(ZoneInfo("America/New_York")).date(), now.isoformat(),
            watchlist=await asyncio.to_thread(api.read_watchlist)), timeout=180)


async def synchronize_predictions():
    from . import api, strategic_calendar_prediction

    return await asyncio.to_thread(strategic_calendar_prediction.synchronize, api.connect_watchlist_db)

async def scheduler():
    from .calendar_reaction_marks import synchronize_marks
    from .strategic_calendar_outcomes import synchronize_economic_outcomes

    if os.getenv("RHTC_CALENDAR_SYNC", "1") != "1":
        return
    await asyncio.sleep(60)
    while True:
        for job in (synchronize, synchronize_marks, synchronize_fomc_outcomes, synchronize_economic_outcomes,
                    synchronize_reactions, synchronize_predictions):
            try:
                await job()
            except Exception as exc:
                logger.warning("Calendar job %s failed: %s", job.__name__, type(exc).__name__)
        await asyncio.sleep(3600)

