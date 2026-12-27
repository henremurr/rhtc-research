import json
import sqlite3
import unittest
from datetime import date
from app.options import cross_source


class CrossSourceTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.c.executescript("""
          CREATE TABLE symbols(symbol,peak,quantity);
          CREATE TABLE watchlist_newsrooms(symbol,company);
          CREATE TABLE news_items(url PRIMARY KEY,published_at);
          CREATE TABLE permanently_deleted_news(url PRIMARY KEY);
          CREATE TABLE news_source_settings(domain,enabled);
          CREATE TABLE govinfo_documents(url PRIMARY KEY,metadata);
          CREATE TABLE lobbying_filings(url PRIMARY KEY,metadata);
          CREATE TABLE usaspending_aliases(ticker,recipient);
          CREATE TABLE usaspending_actions(url PRIMARY KEY,metadata,conflicted,action_date);
          CREATE TABLE edgar_filings(accession,ticker,filed,metadata);
          CREATE TABLE edgar_text(accession,content);
          INSERT INTO symbols VALUES('XYZ','DS/I',100),('ABC','EFM/I',0);
          INSERT INTO watchlist_newsrooms VALUES('XYZ','Example Aerospace Inc'),('ABC','Example Energy Corp');
          INSERT INTO news_source_settings VALUES('govinfo.gov',1),('lda.gov',1),('sec.gov',1),('usaspending.gov',1);
        """)
        self.today=date(2026,12,27)

    def tearDown(self):self.c.close()

    def story(self,d,table,extra=()):
        self.c.execute("INSERT INTO news_items VALUES(?,?)",(d["url"],"2026-12-20"))
        self.c.execute(f"INSERT INTO {table} VALUES("+",".join("?" for _ in range(2+len(extra)))+")",
                       (d["url"],json.dumps(d),*extra))

    def gov(self,number=10,title="NASA satellite authorization",excerpt=""):
        url=f"https://www.govinfo.gov/app/details/BILLS-119hr{number}ih"
        d=dict(url=url,package=f"BILLS-119hr{number}ih",collection="BILLS",granule="",title=title,
               excerpt=excerpt,published_at="2026-12-20",stage="Introduced in House")
        self.story(d,"govinfo_documents");return url

    def lda(self,client="Example Aerospace Inc",issues="H.R. 10 (119th Congress)"):
        url="https://lda.gov/filings/public/filing/123/print"
        self.story(dict(url=url,client=client,title="Lobbying disclosure",posted="2026-12-20T00:00:00Z",issues=issues),"lobbying_filings")
        return url

    def award(self,n,amount,conflicted=False,category="contracts",uncertain=False,recipient="Example Aerospace Inc"):
        url=f"https://usaspending.gov/award/CONT_AWD_{n}?rhtc_action={n}"
        d=dict(url=url,official_url=f"https://www.usaspending.gov/award/CONT_AWD_{n}",ticker="XYZ",category=category,
               recipient=recipient,action_date="2026-12-20",description="Satellite procurement",mod=str(n),
               transaction_amount=str(amount),identity_uncertain=uncertain)
        self.story(d,"usaspending_actions",(int(conflicted),"2026-12-20"));return url

    def edgar(self,text=None,number=1):
        url=f"https://www.sec.gov/Archives/edgar/data/123/{number}/filing.htm"
        d=dict(ticker="XYZ",company="Example Aerospace Inc",filed="2026-12-20",form="8-K",url=url)
        self.c.execute("INSERT INTO edgar_filings VALUES(?,?,?,?)",(str(number),"XYZ",d["filed"],json.dumps(d)))
        if text is not None:self.c.execute("INSERT INTO edgar_text VALUES(?,?)",(str(number),text))
        return url

    def test_attribution_and_exact_bill_links(self):
        self.gov()
        self.gov(11,excerpt="Example Aerospace Inc is mentioned.")
        self.lda()
        self.award(1,1000)
        self.award(2,-200)
        self.award(3,5000,conflicted=True)
        self.award(4,2000,category="loans")
        self.edgar("BILLS-119hr10ih is cited.")
        d=cross_source.view(self.c,self.today,ticker="XYZ",held=True)
        self.assertEqual(len(d["matrix"]),1)
        self.assertEqual(d["matrix"][0]["counts"],{"govinfo":1,"lobbying":1,"awards":3,"edgar":1})
        self.assertEqual(d["matrix"][0]["source_count"],4)
        self.assertEqual(d["detail"]["net_obligations"],{"contracts":"800","grants":None})
        self.assertEqual(d["detail"]["excluded_awards"],1)
        self.assertEqual(d["detail"]["link_count"],1)
        self.assertEqual(d["detail"]["links"][0]["policy_id"],"bill:119:hr:10")
        self.assertEqual(d["detail"]["links"][0]["reference_count"],2)
        self.assertEqual(d["detail"]["context_count"],1)
        self.assertEqual(d["detail"]["sec_cached_text_checked"],1)

    def test_ambiguous_client_bare_ticker_and_unqualified_citation_not_linked(self):
        self.gov(excerpt="XYZ is not qualified.")
        self.lda(issues="H.R. 10 without Congress")
        self.edgar("S. 10 without Congress")
        self.c.execute("UPDATE watchlist_newsrooms SET company='Example Aerospace Inc' WHERE symbol='ABC'")
        d=cross_source.view(self.c,self.today,ticker="XYZ")
        self.assertEqual(d["detail"]["link_count"],0)
        xyz=next(m for m in d["matrix"] if m["ticker"]=="XYZ")
        self.assertEqual(xyz["counts"]["govinfo"],0)
        self.assertEqual(xyz["counts"]["lobbying"],0)
        self.assertEqual(xyz["counts"]["edgar"],1)

    def test_deleted_records_and_removed_alias(self):
        self.gov(excerpt="NASDAQ: XYZ")
        deleted=self.lda()
        filing=self.edgar()
        self.award(1,99,recipient="Unknown subsidiary")
        self.award(2,200,uncertain=True)
        self.c.executemany("INSERT INTO permanently_deleted_news VALUES(?)",[(deleted,),(filing,)])
        d=cross_source.view(self.c,self.today,ticker="XYZ")
        self.assertEqual(d["detail"]["total_events"],1)
        self.assertEqual(d["detail"]["excluded_awards"],1)
        self.assertIsNone(d["detail"]["net_obligations"]["contracts"])

    def test_public_law_citations_remain_distinct(self):
        url="https://www.govinfo.gov/app/details/PLAW-119publ10"
        self.story(dict(url=url,package="PLAW-119publ10",collection="PLAW",granule="",title="NASA law",
                        excerpt="",published_at="2026-12-20",stage="Enacted public law"),"govinfo_documents")
        self.gov()
        self.lda(issues="Public Law 119-10")
        d=cross_source.view(self.c,self.today,ticker="XYZ")
        self.assertEqual([g["policy_id"] for g in d["detail"]["links"]],["law:119:10"])
        self.assertEqual(cross_source.policy_refs("Public Law 119-10; PLAW-118publ3"),{"law:119:10","law:118:3"})

    def test_missing_source_tables_and_bill_identity(self):
        for table in ("edgar_filings","edgar_text","usaspending_actions","usaspending_aliases","lobbying_filings","govinfo_documents"):
            self.c.execute("DROP TABLE "+table)
        d=cross_source.view(self.c,self.today,ticker="ABC")
        self.assertFalse(any(v["available"] for v in d["coverage"].values()))
        self.assertEqual(d["detail"]["total_events"],0)
        self.assertEqual(cross_source.bill_refs("H.J.Res. 7 (119th Congress); H.R. 8; BILLS-118s9es"),{"bill:119:hjres:7","bill:118:s:9"})
