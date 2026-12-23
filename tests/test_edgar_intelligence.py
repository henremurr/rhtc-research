from app.options.edgar import quarterly_facts, alerts, filing_rows
from app.application_metrics import provider_for, estimate_cost

def test_direct_quarters_not_ytd_and_margin_alert():
    def fact(start,end,val,tag_unit="USD"):
        return {"form":"10-Q","start":start,"end":end,"val":val,"filed":"2026-11-01"}
    data={"facts":{"us-gaap":{
        "Revenues":{"units":{"USD":[fact("2026-01-01","2026-03-31",100),fact("2026-04-01","2026-06-30",120),fact("2026-01-01","2026-06-30",220)]}},
        "GrossProfit":{"units":{"USD":[fact("2026-01-01","2026-03-31",50),fact("2026-04-01","2026-06-30",48)]}},
    }}}
    periods=quarterly_facts(data)
    assert len(periods)==2
    assert periods[0]["values"]["revenue"]==120
    assert periods[0]["values"]["gross_margin"]==40
    assert alerts(periods)[0]["change"]==10
    assert "fcf" not in periods[0]["values"]

def test_filing_validation():
    data={"name":"Example","filings":{"recent":{"accessionNumber":["0000000001-26-000001","0000000001-26-000002"],"form":["10-Q","4"],"filingDate":["2026-12-01","2026-12-01"],"primaryDocument":["report.htm","../bad.xml"]}}}
    rows=list(filing_rows(data,"ABC",1,"2026-11-01",{"held":True,"peaks":["AI/I"]}))
    assert len(rows)==1
    assert rows[0]["url"]=="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/report.htm"

def test_sec_metrics_free():
    assert provider_for("data.sec.gov")=="SEC EDGAR"
    assert estimate_cost("SEC EDGAR","Unspecified",None,None,None,"HTTP")==0

def test_analysis_job_and_cached_view(monkeypatch, tmp_path):
    import asyncio, sqlite3, json
    from app.options import edgar
    path=tmp_path/"edgar.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE edgar_briefs (accession TEXT PRIMARY KEY, result TEXT)")
    monkeypatch.setattr(edgar,"db",lambda:sqlite3.connect(path))
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    accession="0000000001-26-000001"
    calls=[]
    async def mock_analysis(a, override, extended):
        calls.append((a,override,extended))
        with sqlite3.connect(path) as conn:
            conn.execute("INSERT INTO edgar_briefs VALUES (?,?)",(a,json.dumps({"briefing":"saved"})))
        return {"briefing":"saved"}
    monkeypatch.setattr(edgar,"analyze",mock_analysis)
    async def exercise():
        assert (await edgar.analysis_status(accession))["state"]=="idle"
        assert (await edgar.analysis_start(accession))["state"]=="running"
        assert (await edgar.analysis_start(accession))["state"]=="running"
        await edgar.ANALYSIS_TASK
        async with edgar.LOCK:
            assert (await edgar.analysis_status(accession))["result"]["cached"]
            assert (await edgar.analysis_start(accession))["state"]=="completed"
        assert calls==[(accession,False,False)]
    asyncio.run(exercise())


def test_analysis_job_returns_visible_error(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from app.options import edgar
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    async def fail(*args):
        raise HTTPException(422,"Full filing exceeds limit.")
    monkeypatch.setattr(edgar,"analyze",fail)
    asyncio.run(edgar._analysis_job("0000000001-26-000001",False,False))
    assert edgar.ANALYSIS_STATE["state"]=="failed"
    assert edgar.ANALYSIS_STATE["error"]=="Full filing exceeds limit."


def test_govinfo_saved_brief_is_read_only(monkeypatch,tmp_path):
    import asyncio, sqlite3, json
    from app.options import govinfo
    path=tmp_path/"gov.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE govinfo_briefings (url TEXT, modified TEXT, result TEXT)")
        conn.execute("CREATE TABLE govinfo_saved_text (url TEXT, modified TEXT)")
        conn.execute("INSERT INTO govinfo_briefings VALUES (?,?,?)",("official","v1",json.dumps({"briefing":"saved","analysis_version":govinfo.ANALYSIS_VERSION,"partial":False})))
    monkeypatch.setattr(govinfo,"db",lambda:sqlite3.connect(path))
    monkeypatch.setattr(govinfo,"document_record",lambda c,url:{"url":url,"modified":"v1","title":"Example"})
    async def forbidden(*args):
        raise AssertionError("Viewing saved analysis must not invoke AI or fetch text")
    monkeypatch.setattr(govinfo,"fetch_document_text",forbidden)
    monkeypatch.setattr(govinfo,"generate_document_brief",forbidden)
    result=asyncio.run(govinfo.document_action(govinfo.DocumentAction(url="official",action="briefing")))
    assert result["cached"] and result["incremental_cost_usd"]==0
    assert result["briefing"]=="saved"


def test_filing_list_reports_background_analysis(monkeypatch,tmp_path):
    import sqlite3, json
    from contextlib import closing
    from app.options import edgar, news
    path=tmp_path/"edgar.sqlite"
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(path))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[{"ticker":"ABC"},{"ticker":"XYZ"}])
    accession="0000000001-26-000001"
    other="0000000002-26-000002"
    with closing(edgar.db()) as c:
        for a,ticker in [(accession,"ABC"),(other,"XYZ")]:
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(a,ticker,"2026-12-01","10-Q",json.dumps({"accession":a,"ticker":ticker})))
        c.commit()
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{"accession":accession,"state":"running"})
    rows={r["accession"]:r for r in edgar.status()["filings"]}
    assert rows[accession]["analysis_running"]
    assert not rows[other]["analysis_running"]
    assert not rows[accession]["analyzed"]
    edgar.ANALYSIS_STATE["state"]="failed"
    assert not any(r["analysis_running"] for r in edgar.status()["filings"])
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)",(accession,json.dumps({"briefing":"## Takeaway\n[negative] risk"})))
        c.commit()
    edgar.ANALYSIS_STATE["state"]="completed"
    rows={r["accession"]:r for r in edgar.status()["filings"]}
    assert rows[accession]["analyzed"] and not rows[accession]["analysis_running"]
    assert rows[accession]["takeaway_sentiment"]=="negative"
    assert rows[other]["takeaway_sentiment"] is None


def test_filing_scope_filters_before_pagination(monkeypatch,tmp_path):
    import sqlite3, json
    from contextlib import closing
    import pytest
    from fastapi import HTTPException
    from app.options import edgar, news
    path=tmp_path/"edgar-scope.sqlite"
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(path))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[
        {"ticker":"HELD","held":True},{"ticker":"WATCH","held":False}])
    with closing(edgar.db()) as c:
        for i in range(102):
            a=f"0000000001-26-{i:06}"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(a,"WATCH","2026-12-02","10-Q",json.dumps({"accession":a,"ticker":"WATCH","held":True})))
        for i,form in enumerate(["8-K","10-Q"]):
            a=f"0000000002-26-{i:06}"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(a,"HELD","2026-12-01",form,json.dumps({"accession":a,"ticker":"HELD","held":False})))
        c.commit()
    held=edgar.status(scope="holding")
    assert len(held["filings"])==2 and not held["more"]
    assert (held["offset"],held["total"])==(0,2)
    assert all(f["ticker"]=="HELD" for f in held["filings"])
    watch=edgar.status(scope="watchlist")
    assert len(watch["filings"])==100 and watch["more"]
    assert all(f["ticker"]=="WATCH" for f in watch["filings"])
    last=edgar.status(scope="watchlist",offset=100)
    assert len(last["filings"])==2 and (last["offset"],last["total"],last["more"])==(100,102,False)
    all_last=edgar.status(scope="all",offset=100)
    assert len(all_last["filings"])==4 and all_last["total"]==104
    assert edgar.status(scope="all",offset=500)["offset"]==100
    assert len(edgar.status(scope="holding",form="8-K")["filings"])==1
    empty=edgar.status(scope="holding",ticker="WATCH",offset=100)
    assert not empty["filings"] and (empty["total"],empty["offset"],empty["more"])==(0,0,False)
    assert len(held["portfolio"])==2  # financial comparison/ticker options unchanged
    with pytest.raises(HTTPException) as exc:
        edgar.status(scope="invalid")
    assert exc.value.status_code==422


def test_takeaway_sentiment_uses_only_saved_takeaway():
    from app.options.edgar import takeaway_sentiment, saved_takeaway_sentiment
    for sentiment in ("positive","negative","neutral"):
        brief={"briefing":f"## Key points\n[positive] Other bullet\n## Takeaway\n- [{sentiment.upper()}] takeaway"}
        assert takeaway_sentiment(brief)==sentiment
    assert takeaway_sentiment({"briefing":"## Key points\n[negative] risk"}) is None
    assert takeaway_sentiment({"briefing":"## Takeaway\nUnlabeled\n## Actions\n[positive] follow up"}) is None
    assert saved_takeaway_sentiment("not-json") is None
    assert saved_takeaway_sentiment(None) is None
    assert saved_takeaway_sentiment("{}") is None
