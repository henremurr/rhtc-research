from datetime import date
from io import BytesIO
import json
import unittest
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from app.options.strategic_calendar_industry_feeds import INDUSTRY_FEEDS, parse_industry_feed


STAMP = "2026-12-08T11:00:00+00:00"


def detail_workbook(day, *, target="worksheets/sheet1.xml", declaration=""):
    values = [
        ["Delivery Year", "Auction", "Activity Type", "Activity", "Responsible Party", "Date"],
        ["2029/2030", "BRA", "Auction", "Auction window opens", "All",
         str((day - date(1899, 12, 30)).days)],
        ["2031/2032", "BRA", "Auction", "Future month only", "PJM", "January"],
    ]
    rows = []
    for index, row in enumerate(values, 1):
        cells = [f'<c r="{letter}{index}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
                 for letter, value in zip("ABCDEF", row)]
        rows.append("<row>" + "".join(cells) + "</row>")
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as workbook:
        workbook.writestr("xl/workbook.xml", '<workbook xmlns:r="http://schemas.openxmlformats.org/'
                          'officeDocument/2006/relationships"><sheets>'
                          '<sheet name="29-30 BRA Post" r:id="schedule"/></sheets></workbook>')
        workbook.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="schedule" '
                          f'Type="schema/worksheet" Target="{target}"/></Relationships>')
        workbook.writestr("xl/worksheets/sheet1.xml", declaration + "<worksheet><sheetData>"
                          + "".join(rows) + "</sheetData></worksheet>")
    return stream.getvalue()


class StrategicCalendarIndustryTests(unittest.TestCase):
    def test_pjm_uses_detailed_auction_dates_and_stable_milestone_identity(self):
        first = parse_industry_feed("PJM", detail_workbook(date(2026, 12, 9)), STAMP)
        second = parse_industry_feed("PJM", detail_workbook(date(2026, 12, 10)), STAMP)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["date"], "2026-12-09")
        self.assertEqual(first[0]["category"], "EFM/I")
        self.assertEqual(first[0]["status"], "scheduled")
        self.assertEqual(first[0]["source"], INDUSTRY_FEEDS["PJM"])
        self.assertEqual(first[0]["uid"], second[0]["uid"])

    def test_pjm_rejects_untrusted_archive_material(self):
        day = date(2026, 12, 9)
        for body in (b"not a workbook", detail_workbook(day, target="../sheet1.xml"),
                     detail_workbook(day, declaration='<!DOCTYPE foo [<!ENTITY b "boom">]>')):
            with self.assertRaises(ValueError):
                parse_industry_feed("PJM", body, STAMP)

    def test_usgs_uses_the_release_day_from_its_official_teaser(self):
        release = """
          <div class="node node--type--news node--view-mode--teaser">
            <div><a class="d-link" href="/news/technical-announcement/mineral-update/"></a>
            <time datetime="2026-02-06T17:00:00Z">February 6, 2026</time>
            <h4 class="d-title">USGS Mineral Commodity Summaries release</h4></div>
            <a class="green-link" href="/news/technical-announcement/mineral-update/">Read Article</a>
          </div>
        """
        event, = parse_industry_feed("USGS", release, STAMP)
        self.assertEqual(event["status"], "confirmed")
        self.assertEqual(event["date"], "2026-02-06")
        self.assertEqual(event["outcome_source"],
                         "https://www.usgs.gov/news/technical-announcement/mineral-update/")
        with self.assertRaises(ValueError):
            parse_industry_feed("USGS", release.replace("February 6", "February 19"), STAMP)
        with self.assertRaises(ValueError):
            parse_industry_feed("USGS", release.replace('href="', 'href="https://other.example'), STAMP)

    def test_federal_register_filters_agency_subject_and_milestone(self):
        def document(agency, title):
            return {
                "agencies": [{"slug": agency}],
                "title": title,
                "document_number": "2026-24985",
                "type": "Proposed Rule",
                "publication_date": "2026-12-07",
                "comments_close_on": "2027-02-05",
                "html_url": "https://www.federalregister.gov/documents/2026/12/07/2026-24985/rule",
            }
        for name, slug, subject in (
            ("FAA", "federal-aviation-administration", "Commercial Space Launch Rules"),
            ("FCC", "federal-communications-commission", "Satellite Communications Rules"),
            ("Space Force", "air-force-department", "United States Space Force Notice"),
        ):
            row = document(slug, subject)
            unrelated = document("other-agency", subject)
            body = json.dumps({"results": [unrelated, row, document(slug, "Routine reporting")]})
            publication, deadline = parse_industry_feed(name, body, STAMP)
            self.assertEqual(publication["status"], "confirmed")
            self.assertEqual(publication["outcome_source"], row["html_url"])
            self.assertEqual(deadline["status"], "scheduled")
            self.assertEqual(deadline["date"], "2027-02-05")
            self.assertIsNone(deadline.get("outcome"))
            future = row | {"publication_date": "2026-12-10"}
            self.assertEqual(parse_industry_feed(name, json.dumps({"results": [future]}), STAMP), [])

    def test_defense_contract_scope_is_the_published_digest(self):
        path = "/News/Contracts/Contract/Article/2026180/contracts-for-dec-7-2026/"
        body = f'<a href="{path}">Contracts For Dec. 7, 2026</a>'
        release, = parse_industry_feed("Defense contracts", body, STAMP)
        self.assertEqual(release["date"], "2026-12-07")
        self.assertEqual(release["status"], "confirmed")
        self.assertEqual(release["outcome"], {"publication": "Official daily contract award digest"})
        self.assertNotIn("reaction_date", release)
        with self.assertRaises(ValueError):
            parse_industry_feed("Defense contracts", body.replace('href="', 'href="https://invalid.test'), STAMP)
