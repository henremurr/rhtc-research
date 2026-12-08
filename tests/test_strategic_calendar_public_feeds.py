import json
from urllib.parse import parse_qs, urlsplit

import pytest

from app.options.strategic_calendar_public_feeds import PUBLIC_FEEDS, nyse_snapshot, parse_public_feed


STAMP = "2026-12-08T12:00:00+00:00"


def test_federal_register_keeps_significant_structured_milestones_and_skips_dedicated_feeds():
    record = {
        "document_number": "2026-24000", "title": "Market Reporting Rule", "type": "Rule",
        "significant": True, "effective_on": "2027-01-21", "comments_close_on": "2027-01-15",
        "agencies": [{"name": "Commodity Futures Trading Commission"}],
        "html_url": "https://www.federalregister.gov/documents/2026/12/08/2026-24000/market-rule",
    }
    request = parse_qs(urlsplit(PUBLIC_FEEDS["Federal Register"]).query)
    assert "effective_on" in request["fields[]"]
    ignored = [
        dict(record, document_number="ignored-bis", agencies=[{"slug": "industry-and-security-bureau"}]),
        dict(record, document_number="ignored-faa", agencies=[{"slug": "federal-aviation-administration"}]),
        dict(record, document_number="ignored-fcc", agencies=[{"name": "Federal Communications Commission"}]),
        dict(record, document_number="irrelevant", significant=False),
        dict(record, document_number="offsite", html_url="https://example.com/documents/bad"),
    ]
    rows = parse_public_feed("Federal Register", json.dumps({"count": 6, "results": [record, *ignored]}), STAMP)
    assert [(row["uid"], row["date"]) for row in rows] == [
        ("2026-24000:comments due", "2027-01-15"), ("2026-24000:rule effective date", "2027-01-21")
    ]


def test_bis_next_dataset_uses_official_explicit_dates_and_distinct_milestones():
    record = {
        "frnTitle": "Semiconductor export administration rules", "frnDocumentType": "rule",
        "frnAbstract": {"processed": "<p>Data center export rules.</p>"},
        "frnUrl": {"url": "https://www.federalregister.gov/documents/2026/12/08/2026-19588/rule"},
        "frnEffectiveOnDate": {"time": "2027-02-10T12:00:00+00:00"},
        "frnCommentsCloseOnDate": {"time": "2027-01-26T12:00:00+00:00"},
    }
    document = {"props": {"pageProps": {"frns": [record, dict(record, frnTitle="General notice")]}}}
    body = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(document)}</script>'
    rows = parse_public_feed("BIS export controls", body, STAMP)
    assert [(row["category"], row["date"]) for row in rows] == [("AI/I", "2027-01-26"), ("AI/I", "2027-02-10")]
    assert all(row["status"] == "scheduled" for row in rows)


def test_sec_binds_listed_time_and_title_to_official_event_page():
    body = """
    <li class="usa-collection__item">
      <time datetime="2026-12-14T10:00:00-05:00">14</time>
      <h3 class="usa-collection__heading">
        <a href="/newsroom/meetings-events/open-meeting-121426">Open Meeting</a>
      </h3>
    </li>
    <li class="usa-collection__item">
      <time datetime="2026-12-08">08</time>
      <h3 class="usa-collection__heading">
        <a href="//example.com/newsroom/meetings-events/untrusted">Off-site event</a>
      </h3>
    </li>
    """
    [event] = parse_public_feed("SEC", body, STAMP)
    assert event["source"] == "https://www.sec.gov/newsroom/meetings-events/open-meeting-121426"
    assert event["date"] == "2026-12-14"
    assert event["title"] == "SEC: Open Meeting"


def test_nyse_uses_explicit_year_columns_and_early_close_footnotes():
    body = """
    <table><tr><th>Holiday</th><th>2026</th><th>2027</th></tr>
      <tr><th>Christmas Day</th><td>Friday, December 25</td><td>Friday, December 24 (observed)</td></tr>
      <tr><th>New Year's Day</th><td>Thursday, January 1</td><td>Friday, January 1</td></tr>
    </table>
    <p>Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options)
       on Friday, November 27, 2026, and Friday, November 26, 2027 (day after Thanksgiving).</p>
    <p>NYSE annual report December 31, 2027.</p>
    """
    events = parse_public_feed("NYSE", body, STAMP)
    assert {event["date"] for event in events} == {
        "2026-01-01", "2026-11-27", "2026-12-25", "2027-01-01", "2027-11-26", "2027-12-24"
    }


def test_irs_requires_explicit_national_due_date_year():
    body = """
    <p>The due date for filing your federal individual income tax return is generally April 15.</p>
    <p>April 15, 2027 is the due date to file calendar year 2026 returns.</p>
    """
    [event] = parse_public_feed("IRS", body, STAMP)
    assert event["date"] == "2027-04-15"
    assert event["uid"] == "individual-filing:2027"


@pytest.mark.parametrize("name", PUBLIC_FEEDS)
def test_unrecognized_documents_fail_closed(name):
    with pytest.raises(ValueError):
        parse_public_feed(name, "<h1>Unavailable</h1>", STAMP)


def test_nyse_snapshot_reuses_existing_dates_and_labels_provenance():
    from app.options.api import _NYSE_EARLY_CLOSES, _NYSE_HOLIDAYS

    events = {event["date"]: event for event in nyse_snapshot()}
    assert set(events) == set(_NYSE_EARLY_CLOSES) | {
        f"{year}-{month_day}" for year, days in _NYSE_HOLIDAYS.items() for month_day in days
    }
    assert all(event["feed"] == "NYSE snapshot" and "snapshot" in event["title"] for event in events.values())
