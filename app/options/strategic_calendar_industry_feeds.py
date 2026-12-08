"""Read official grid auction schedules and industry regulatory announcements."""

from calendar import month_abbr, month_name
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from io import BytesIO
import json
import re
from urllib.parse import urlencode, urljoin, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


REGISTER = "https://www.federalregister.gov/api/v1/documents.json"
AGENCIES = {
    "FAA": ("federal-aviation-administration", "commercial space"),
    "FCC": ("federal-communications-commission", "satellite"),
    "Space Force": ("air-force-department", '"Space Force"'),
}


def _register_url(agency, term):
    return REGISTER + "?" + urlencode({
        "conditions[agencies][]": agency,
        "conditions[term]": term,
        "order": "newest",
        "per_page": 50,
        "fields[]": ["agencies", "comments_close_on", "document_number", "effective_on",
                     "html_url", "publication_date", "title", "type"],
    }, doseq=True)


INDUSTRY_FEEDS = {
    "USGS": "https://www.usgs.gov/centers/national-minerals-information-center/news",
    "PJM": "https://www.pjm.com/-/media/DotCom/markets-ops/rpm/rpm-auction-info/rpm-auction-schedule.xlsx",
    "Defense contracts": "https://www.war.gov/News/Contracts/",
    **{name: _register_url(*parameters) for name, parameters in AGENCIES.items()},
}

_MINERAL_RELEASE = re.compile(
    r"\b(?:critical minerals?|mineral commodity|mineral production|mineral resources?|"
    r"mineral industry|minerals? supply|rare earth)\b", re.I,
)
_REGISTER_SUBJECT = {
    "FAA": re.compile(r"\b(?:commercial space|reentry|re-entry|space launch|launch vehicle)\b", re.I),
    "FCC": re.compile(r"\b(?:satellites?|space stations?|earth stations?|direct-to-device|"
                      r"supplemental coverage from space)\b", re.I),
    "Space Force": re.compile(r"\b(?:space force|space launch delta)\b", re.I),
}
_XML_MAX = 250_000
_XLSX_MAX = 2_000_000
_PJM_HEADERS = ["Delivery Year", "Auction", "Activity Type", "Activity", "Responsible Party", "Date"]
_PJM_ACTIVITY = {
    "Auction window opens": "opens",
    "Auction window closes": "closes",
    "Auction results posted": "scheduled results publication",
}
_AUCTION_NAMES = {
    "BRA": "Base Residual",
    "1st IA": "First Incremental",
    "2nd IA": "Second Incremental",
    "3rd IA": "Third Incremental",
}
_CONTRACT_PATH = re.compile(
    r"/News/Contracts/Contract/Article/(\d{6,10})/contracts-for-([a-z]{3,9})-(\d{1,2})-(20\d{2})/?",
    re.I,
)
_CONTRACT_MONTHS = {
    name.casefold(): number
    for months in (month_abbr, month_name)
    for number, name in enumerate(months)
    if name
} | {"sept": 9}


def _event(name, category, uid, title, day, stamp, source, *, status="scheduled", **extra):
    return {
        "feed": name, "category": category, "uid": uid, "title": title[:300],
        "date": day.isoformat(), "source": source, "status": status, "verified_at": stamp, **extra,
    }


def _official_link(base, link, path_prefix):
    parsed = urlsplit(urljoin(base, link))
    if (parsed.scheme != "https" or parsed.netloc != urlsplit(base).netloc
            or not parsed.path.startswith(path_prefix)
            or not re.fullmatch(r"/[A-Za-z0-9/_-]+", parsed.path)):
        raise ValueError("Unexpected official release link")
    return parsed._replace(query="", fragment="").geturl()


class _USGSNews(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards = []
        self.card = None
        self.depth = 0
        self.field = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "div":
            if {"node--type--news", "node--view-mode--teaser"} <= classes:
                if self.card is not None:
                    raise ValueError("Nested USGS news teaser")
                self.card = {"title": [], "date": []}
            if self.card is not None:
                self.depth += 1
        if self.card is None:
            return
        if tag == "time":
            self.card["timestamp"] = attributes.get("datetime")
            self.field = "date"
        elif tag == "h4" and "d-title" in classes:
            self.field = "title"
        elif tag == "a" and classes.intersection({"d-link", "green-link"}):
            link = attributes.get("href")
            if link:
                self.card.setdefault("links", set()).add(link)

    def handle_data(self, data):
        if self.field is not None:
            self.card[self.field].append(data)

    def handle_endtag(self, tag):
        if (tag == "h4" and self.field == "title") or (tag == "time" and self.field == "date"):
            self.field = None
        elif tag == "div" and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self.cards.append(self.card)
                self.card, self.field = None, None


def _parse_usgs(body, stamp):
    page = _USGSNews()
    page.feed(body)
    if not page.cards or page.card is not None:
        raise ValueError("USGS National Minerals Information Center news teasers missing")
    today = date.fromisoformat(stamp[:10])
    items = []
    for card in page.cards:
        title = " ".join("".join(card["title"]).split())
        if not _MINERAL_RELEASE.search(title):
            continue
        sources = {_official_link(INDUSTRY_FEEDS["USGS"], link, "/news/") for link in card.get("links", [])}
        if len(sources) != 1:
            raise ValueError("USGS announcement requires a single official source")
        source = sources.pop()
        displayed = " ".join("".join(card["date"]).split())
        day = datetime.strptime(displayed, "%B %d, %Y").date()
        timestamp = datetime.fromisoformat(card.get("timestamp") or "")
        if not timestamp.tzinfo or abs((timestamp.date() - day).days) > 1:
            raise ValueError("USGS publication day differs from source metadata")
        if today - timedelta(days=365) <= day <= today:
            items.append(_event("USGS", "EFM/I", urlsplit(source).path, f"USGS release: {title}", day, stamp,
                                source, status="confirmed", outcome={"announcement": title[:300]},
                                outcome_source=source, outcome_verified_at=stamp))
    if not items:
        raise ValueError("No current mineral announcements identified")
    return items


def _xml_member(archive, name):
    member = archive.getinfo(name)
    if member.file_size > _XML_MAX:
        raise ValueError("PJM workbook component exceeds size limit")
    data = archive.read(member)
    # Only admit the published UTF-8 OOXML format. Never resolve workbook links or DTDs.
    data = data.decode("utf-8-sig")
    if "<!DOCTYPE" in data or "<!ENTITY" in data:
        raise ValueError("Unexpected declaration in PJM XML")
    return ElementTree.fromstring(data)


def _xlsx_cell(cell, strings):
    kind = cell.get("t")
    if cell.find("{*}f") is not None:
        return ""
    if kind == "inlineStr":
        return "".join(node.text or "" for node in cell.findall(".//{*}t")).strip()
    value = cell.findtext("{*}v", "").strip()
    if kind == "s":
        if not value.isdecimal() or len(value) > 6 or int(value) >= len(strings):
            raise ValueError("PJM shared string index is invalid")
        return strings[int(value)].strip()
    return value


def _pjm_worksheets(archive):
    workbook = _xml_member(archive, "xl/workbook.xml")
    epoch = workbook.find("{*}workbookPr")
    if epoch is not None and epoch.get("date1904") not in (None, "0", "false"):
        raise ValueError("Unexpected PJM workbook date epoch")
    relations = {
        item.get("Id"): item.get("Target", "")
        for item in _xml_member(archive, "xl/_rels/workbook.xml.rels")
        if item.get("Type", "").endswith("/worksheet") and item.get("TargetMode") != "External"
    }
    strings = []
    if "xl/sharedStrings.xml" in archive.namelist():
        strings = ["".join(node.text or "" for node in entry.findall(".//{*}t"))
                   for entry in _xml_member(archive, "xl/sharedStrings.xml")]
    worksheets = workbook.findall("./{*}sheets/{*}sheet")
    for sheet in worksheets:
        if not re.fullmatch(r"\d{2}-\d{2} (?:BRA|[123](?:st|nd|rd) IA) Post", sheet.get("name", "")):
            continue
        target = relations.get(sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"), "")
        if not re.fullmatch(r"worksheets/sheet\d{1,3}\.xml", target):
            raise ValueError("Unexpected PJM worksheet path")
        rows = _xml_member(archive, "xl/" + target).findall("./{*}sheetData/{*}row")
        fields = [
            {cell.get("r", "")[:1]: _xlsx_cell(cell, strings)
             for cell in row if re.fullmatch(r"[A-F]\d+", cell.get("r", ""))}
            for row in rows
        ]
        index = next((index for index, row in enumerate(fields)
                      if [row.get(column) for column in "ABCDEF"] == _PJM_HEADERS), None)
        if index is None:
            raise ValueError("PJM auction detail column labels missing")
        yield from fields[index + 1:]


def _parse_pjm(body, stamp):
    if not isinstance(body, bytes) or len(body) > _XLSX_MAX:
        raise ValueError("Expected bounded binary PJM XLSX")
    results = {}
    try:
        with ZipFile(BytesIO(body)) as archive:
            if len(archive.infolist()) > 100:
                raise ValueError("PJM workbook exceeds member limit")
            for row in _pjm_worksheets(archive):
                activity = _PJM_ACTIVITY.get(row.get("D"))
                if not activity or row.get("C") != "Auction":
                    continue
                year, auction, serial = row.get("A", ""), row.get("B"), row.get("F", "")
                if (not re.fullmatch(r"20\d{2}/20\d{2}", year)
                        or not auction or auction not in _AUCTION_NAMES
                        or not re.fullmatch(r"\d{5}", serial)):
                    raise ValueError("Incomplete PJM auction date")
                day = date(1899, 12, 30) + timedelta(days=int(serial))
                key = f"auction:{year}:{auction}:{activity}"
                event = _event("PJM", "EFM/I", key,
                               f"PJM {year} {_AUCTION_NAMES[auction]} capacity auction {activity}",
                               day, stamp, INDUSTRY_FEEDS["PJM"])
                if key in results and results[key] != event:
                    raise ValueError("Conflicting PJM auction milestone")
                results[key] = event
    except (BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ValueError("Invalid PJM workbook") from exc
    if not results:
        raise ValueError("PJM detailed auction dates missing")
    return list(results.values())


class _DefenseContractLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()

    def handle_starttag(self, tag, attrs):
        link = dict(attrs).get("href")
        if tag == "a" and link and _CONTRACT_PATH.fullmatch(urlsplit(link).path):
            self.links.add(link)


def _parse_contracts(body, stamp):
    name = "Defense contracts"
    page = _DefenseContractLinks()
    page.feed(body)
    today = date.fromisoformat(stamp[:10])
    events = {}
    for link in sorted(page.links):
        source = _official_link(INDUSTRY_FEEDS[name], link, "/News/Contracts/Contract/Article/")
        article, month, number, year = _CONTRACT_PATH.fullmatch(urlsplit(source).path).groups()
        month_number = _CONTRACT_MONTHS.get(month.casefold())
        if not month_number:
            raise ValueError("Invalid month in Defense contract digest")
        day = date(int(year), month_number, int(number))
        if not today - timedelta(days=365) <= day <= today:
            continue
        title = f"Defense contract award digest published for {day.isoformat()}"
        event = _event(name, "DS/I", article, title, day, stamp, source, status="confirmed",
                       outcome={"publication": "Official daily contract award digest"},
                       outcome_source=source, outcome_verified_at=stamp)
        if article in events and events[article] != event:
            raise ValueError("Conflicting Defense contract digest identity")
        events[article] = event
    if not events:
        raise ValueError("No dated, official Defense contract digest links found")
    return list(events.values())


def _parse_register(name, body, stamp):
    agency = AGENCIES[name][0]
    today = date.fromisoformat(stamp[:10])
    payload = json.loads(body)
    rows = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) > 50 or payload.get("errors"):
        raise ValueError("Unexpected Federal Register documents response")
    events = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("agencies"), list):
            raise ValueError("Invalid Federal Register agency metadata")
        if not any(isinstance(item, dict) and item.get("slug") == agency for item in row["agencies"]):
            continue
        title = row.get("title") or ""
        if not isinstance(title, str) or not _REGISTER_SUBJECT[name].search(title):
            continue
        document = row.get("document_number", "")
        if not re.fullmatch(r"(?:20\d{2}|[A-Z]\d{1,2})-\d{4,6}", document):
            raise ValueError("Invalid Federal Register document identifier")
        source = _official_link(REGISTER, row["html_url"], "/documents/")
        published = date.fromisoformat(row["publication_date"])
        if document != urlsplit(source).path.split("/")[5]:
            raise ValueError("Federal Register document identity mismatch")
        if published > today:
            continue
        if published >= today - timedelta(days=365):
            events.append(_event(name, "DS/I", document + ":publication", f"{name} publication: {title}",
                                 published, stamp, source, status="confirmed", outcome={"publication": title[:300]},
                                 outcome_source=source, outcome_verified_at=stamp))
        field = {"Rule": "effective_on", "Proposed Rule": "comments_close_on",
                 "Notice": "comments_close_on"}.get(row.get("type"))
        if field and (value := row.get(field)):
            day = date.fromisoformat(value)
            if day < published:
                raise ValueError("Invalid Federal Register milestone date")
            if today - timedelta(days=365) <= day <= today + timedelta(days=366):
                suffix = "effective date" if field == "effective_on" else "comment deadline"
                events.append(_event(name, "DS/I", document + ":" + field, f"{name} {suffix}: {title}",
                                     day, stamp, source))
    return events


def parse_industry_feed(name, body, stamp):
    if name == "USGS":
        return _parse_usgs(body, stamp)
    if name == "PJM":
        return _parse_pjm(body, stamp)
    if name == "Defense contracts":
        return _parse_contracts(body, stamp)
    return _parse_register(name, body, stamp)
