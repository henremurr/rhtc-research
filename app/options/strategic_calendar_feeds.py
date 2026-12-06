"""Bounded, allowlisted economic calendar retrieval; no network during ordinary dashboard reads."""
from datetime import datetime, timezone
import re
import httpx
from .public_http import pinned_public_request

FEEDS = {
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
    return parse_ics(body.decode("utf-8-sig"),name,datetime.now(timezone.utc).isoformat())
