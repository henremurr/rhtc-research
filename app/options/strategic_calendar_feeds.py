"""Bounded, allowlisted economic calendar retrieval; no network during ordinary dashboard reads."""
from datetime import datetime, timezone
import re
import httpx
from .public_http import pinned_public_request

FEEDS = {
    "Federal Reserve FOMC": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
    "FERC": "https://ferc.gov/news-events/news/ferc-announces-2027-commission-meeting-schedule",
    "NRC": "https://www.nrc.gov/public-meetings-hearings/commission-meeting-schedule",
    "EIA": "https://www.eia.gov/outlooks/steo/release_schedule.php",
    "DOE": "https://www.energy.gov/edf/edf-events",
    "BLS": "https://www.bls.gov/schedule/news_release/bls.ics",
    "BEA": "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics",
}
FED = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FED_REVISION = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm"

def fed_seed():
    # Published schedule snapshot, not a live synchronization.
    result = []
    for day in ("2026-12-09","2027-01-27","2027-03-17","2027-04-28","2027-06-09",
                "2027-07-28","2027-09-15","2027-10-27","2027-11-17"):
        strategy = day == "2027-10-27"
        result.append(dict(title="FOMC strategy meeting" if strategy else "FOMC policy decision",
                           date=day, category="Macro", source=FED if day.startswith("2026") else FED_REVISION,
                           status="tentative" if day.startswith("2027") else "scheduled",
                           verified_at="2026-12-06", feed="FOMC snapshot"))
    return result

def parse_ics(body, name, stamp):
    if "BEGIN:VCALENDAR" not in body or "END:VCALENDAR" not in body:
        raise ValueError("Incomplete calendar")
    lines = re.sub(r"\r?\n[ \t]", "", body).splitlines()
    events = {}
    entry = None
    for line in lines:
        if line == "BEGIN:VEVENT":
            entry = {}
        elif line == "END:VEVENT" and entry is not None:
            title = entry.get("SUMMARY","").replace(r"\,",",").replace(r"\;",";").strip()
            raw = entry.get("DTSTART","")
            if title and re.fullmatch(r"\d{8}(?:T\d{6}Z?)?",raw):
                try:
                    day = datetime.strptime(raw[:8],"%Y%m%d").date().isoformat()
                except ValueError:
                    entry = None
                    continue
                if re.search(r"consumer price|producer price|employment situation|job openings|gross domestic product|personal income and outlays|productivity|employment cost|international trade|real earnings",title,re.I):
                    uid = entry.get("UID") or title + day
                    events[uid] = dict(title=title[:300],date=day,category="Macro",
                                       source=FEEDS[name],status="cancelled" if entry.get("STATUS")=="CANCELLED" else "tentative" if entry.get("STATUS")=="TENTATIVE" else "scheduled",
                                       verified_at=stamp,feed=name,uid=uid)
            entry = None
        elif entry is not None and ":" in line:
            key,value = line.split(":",1)
            entry[key.split(";",1)[0]] = value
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
    pattern = rf"\b({names})(?:\s*/\s*({names}))?\s+(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})(\s*\*)?(?:\s*(Monetary Policy Strategy Meeting))?"
    for i, heading in enumerate(headings):
        year = int(heading.group(1))
        if year not in {now.year-1, now.year, now.year+1}:
            continue
        section = plain[heading.end():headings[i+1].start() if i+1<len(headings) else len(plain)]
        found = []
        for m in re.finditer(pattern, section, re.I):
            month = monthmap[(m.group(2) or m.group(1)).lower()]
            day = date(year, month, int(m.group(4)))
            strategy = bool(m.group(6))
            found.append(dict(title="FOMC strategy meeting" if strategy else "FOMC policy decision",
                              date=day.isoformat(), category="Macro", source=FED,
                              status="tentative" if day > now else "reported",
                              verified_at=stamp, feed="Federal Reserve FOMC",
                              uid=f"fomc:{year}:{month}", projections=bool(m.group(5))))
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
    if len(dates) != 11 or len({m.lower() for m,d in dates}) != 11:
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


async def fetch_feed(name):
    url, headers, extensions = await pinned_public_request(FEEDS[name])
    headers["User-Agent"] = "RHTC Strategic Calendar/1.0"
    async with httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False) as client:
        async with client.stream("GET",url,headers=headers,extensions=extensions) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body)>2_000_000:
                    raise ValueError("Calendar exceeds size limit")
    stamp = datetime.now(timezone.utc).isoformat()
    decoded = body.decode("utf-8-sig")
    if name == "Federal Reserve FOMC":
        return parse_fomc(decoded, stamp)
    if name == "DOE":
        return parse_doe(decoded, stamp)
    if name == "EIA":
        return parse_eia(decoded, stamp)
    if name == "NRC":
        return parse_nrc(decoded, stamp)
    if name == "FERC":
        return parse_ferc(decoded, stamp, 2027, FEEDS[name])
    return parse_ics(decoded, name, stamp)


# Serialize refreshes inside the application process.
import asyncio
import logging
import os
from contextlib import closing
from datetime import timedelta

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
        names = []
        for name in FEEDS:
            try:
                last = datetime.fromisoformat(health[name]["last_attempt"])
                fresh = now - last < timedelta(hours=6)
            except (KeyError, ValueError, TypeError):
                fresh = False
            if force or not fresh:
                names.append(name)
        if not names:
            return {"feeds": health, "as_of": now.isoformat()}
        results = await asyncio.gather(*(fetch_feed(name) for name in names), return_exceptions=True)
        stamp = datetime.now(timezone.utc).isoformat()
        with closing(api.connect_watchlist_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = strategic_calendar.merge_feeds(load(db, strategic_calendar.KEY, []), dict(zip(names, results)), stamp)
            save(db, strategic_calendar.KEY, state)
        return {"feeds": state["feeds"], "as_of": stamp}

async def synchronize_reactions():
    """Process only previously verified events; absence of credentials is not an error."""
    from . import api, strategic_calendar
    from zoneinfo import ZoneInfo
    token = os.getenv("TRADIER_API_TOKEN", "").strip()
    if not token or os.getenv("RHTC_CALENDAR_REACTIONS", "1") != "1":
        return 0
    now = datetime.now(timezone.utc)
    provider = api.Tradier(token)
    try:
        return await asyncio.wait_for(strategic_calendar.refresh_verified_reactions(
            api.connect_watchlist_db, provider, os.getenv("TRADIER_BASE_URL", "https://sandbox.tradier.com/v1").strip(),
            now.astimezone(ZoneInfo("America/New_York")).date(), now.isoformat()), timeout=180)
    finally:
        await provider.client.aclose()

async def scheduler():
    if os.getenv("RHTC_CALENDAR_SYNC", "1") != "1":
        return
    await asyncio.sleep(60)
    while True:
        try:
            await synchronize()
        except Exception:
            logger.exception("Strategic calendar refresh failed")
        try:
            await synchronize_reactions()
        except Exception as exc:
            logger.warning("Strategic calendar reaction refresh failed: %s", type(exc).__name__)
        await asyncio.sleep(3600)
