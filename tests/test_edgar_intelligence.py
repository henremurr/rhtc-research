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


def test_batch_candidates_match_scope_dedupe_and_skip_saved(monkeypatch,tmp_path):
    import sqlite3, json, asyncio
    from contextlib import closing
    from app.options import edgar, news
    path=tmp_path/"batch.sqlite"
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(path))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[
        {"ticker":"HELD","held":True},{"ticker":"HELD2","held":True},{"ticker":"WATCH","held":False}])
    with closing(edgar.db()) as c:
        for i in range(105):
            a=f"0000000001-26-{i:06}"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(a,"HELD","2026-12-02","4",json.dumps({"accession":a,"ticker":"HELD"})))
        for ticker in ("HELD2","WATCH"):
            a="0000000001-26-000104"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(a,ticker,"2026-12-02","4",json.dumps({"accession":a,"ticker":ticker})))
        c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",("0000000001-26-000105","WATCH","2026-12-03","10-Q","{}"))
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)",("0000000001-26-000000","{}"))
        c.commit()
    selected=edgar.batch_candidates("","4","holding")
    assert len(selected)==104 and len(set(selected))==104
    assert selected[0]=="0000000001-26-000104"
    assert "0000000001-26-000000" not in selected
    assert edgar.batch_candidates("WATCH","4","holding")==[]
    assert len(edgar.batch_candidates("","4","watchlist"))==1
    assert len(edgar.batch_candidates("","","all"))==105
    preview=asyncio.run(edgar.batch_preview("","4","holding"))
    assert preview=={"count":104,"token":edgar.batch_token(selected)}


def test_batch_job_confirmation_and_budget_stop(monkeypatch):
    import asyncio
    import pytest
    from fastapi import HTTPException
    from app.options import edgar
    accessions=["0000000001-26-000001","0000000001-26-000002","0000000001-26-000003","0000000001-26-000004"]
    monkeypatch.setattr(edgar,"batch_candidates",lambda *args:accessions)
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    monkeypatch.setattr(edgar,"BATCH_STATE",{})
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    calls=[]
    async def analysis(a,override,extended):
        assert not override and not extended
        calls.append(a)
        if a==accessions[1]: raise HTTPException(422,"Full filing exceeds limit")
        if a==accessions[2]: raise HTTPException(403,"Research deferred")
        return {"briefing":"## Takeaway\n[positive] test","estimated_cost_usd":0.02}
    monkeypatch.setattr(edgar,"analyze",analysis)
    async def exercise():
        with pytest.raises(HTTPException) as exc:
            await edgar.batch_start("invalid")
        assert exc.value.status_code==409 and not calls
        started=await edgar.batch_start(edgar.batch_token(accessions),scope="holding")
        assert started["total"]==4 and started["state"]=="running"
        with pytest.raises(HTTPException) as exc:
            await edgar.batch_start(edgar.batch_token(accessions))
        assert exc.value.status_code==409
        await edgar.ANALYSIS_TASK
        assert calls==accessions[:3]
        assert edgar.BATCH_STATE["state"]=="stopped"
        assert edgar.BATCH_STATE["completed"]==1 and edgar.BATCH_STATE["failed"]==2
        assert edgar.BATCH_STATE["estimated_cost_usd"]==0.02
        assert edgar.BATCH_STATE["last_error"]=="Research deferred"
    asyncio.run(exercise())


def test_batch_stop_finishes_current_only(monkeypatch):
    import asyncio
    from app.options import edgar
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    monkeypatch.setattr(edgar,"BATCH_STATE",{})
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    accessions=["0000000001-26-000001","0000000001-26-000002"]
    monkeypatch.setattr(edgar,"batch_candidates",lambda *args:accessions)
    calls=[]
    async def exercise():
        entered=asyncio.Event()
        release=asyncio.Event()
        async def analysis(a,*args):
            calls.append(a)
            entered.set()
            await release.wait()
            return {"estimated_cost_usd":0.01}
        monkeypatch.setattr(edgar,"analyze",analysis)
        await edgar.batch_start(edgar.batch_token(accessions))
        await entered.wait()
        assert (await edgar.batch_stop())["stop_requested"]
        release.set()
        await edgar.ANALYSIS_TASK
        assert calls==accessions[:1]
        assert edgar.BATCH_STATE["state"]=="stopped"
        assert edgar.BATCH_STATE["completed"]==1
    asyncio.run(exercise())


def test_executive_snapshot_all_metrics_and_filings(monkeypatch,tmp_path):
    import sqlite3, json
    from contextlib import closing
    from app.options import edgar, news
    dbfile=tmp_path/"executive.sqlite"
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(dbfile))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[{"ticker":"ABC","held":True}])
    with closing(edgar.db()) as c:
        facts={"ticker":"ABC","periods":[{"end":str(i),"values":{"revenue":100+i,"cash":0}} for i in range(7)],
               "source":"https://data.sec.gov/example","alerts":[]}
        c.execute("INSERT INTO edgar_financials VALUES (?,?,?)",("ABC","today",json.dumps(facts)))
        for i in range(101):
            a=f"0000000001-26-{i:06}"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(a,"ABC","2026-12-01","4",json.dumps({"form":"4","filed":"2026-12-01"})))
            if i<100:
                c.execute("INSERT INTO edgar_briefs VALUES (?,?)",(a,json.dumps({"briefing":"evidence "+str(i)})))
        c.commit()
    coverage,content,_=edgar.executive_snapshot("ABC")
    assert coverage["quarters"]==6 and coverage["filings"]==101 and coverage["missing"]==1
    evidence=json.loads(content)
    assert set(evidence["periods"][0]["values"])==set(edgar.EXECUTIVE_METRICS)
    assert evidence["periods"][0]["values"]["cash"]==0
    assert evidence["periods"][0]["values"]["debt"] is None
    assert len(evidence["filings"])==101
    assert sum(x["reviewed"] for x in evidence["filings"])==100
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)",("0000000001-26-000100",json.dumps({"briefing":"new"})))
        c.commit()
    updated,_,_=edgar.executive_snapshot("ABC")
    assert updated["missing"]==0 and updated["fingerprint"]!=coverage["fingerprint"]


def test_executive_confirm_partial_cache_and_no_repeat_cost(monkeypatch,tmp_path):
    import asyncio, sqlite3, json
    import pytest
    from fastapi import HTTPException
    from app.options import edgar, news
    path=tmp_path/"executive.sqlite"
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(path))
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"EXECUTIVE_STATE",{})
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    coverage={"ticker":"ABC","quarters":6,"filings":4,"reviewed":3,"missing":1,"fingerprint":"snapshot"}
    monkeypatch.setattr(edgar,"executive_snapshot",lambda ticker:(coverage,"all evidence",None))
    calls=[]
    async def summarize(doc,content,portfolio):
        calls.append(content)
        return {"briefing":"## Outlook\n[neutral] mixed","estimated_cost_usd":0.02}
    monkeypatch.setattr(edgar.govinfo,"generate_sec_executive_brief",summarize)
    async def exercise():
        assert (await edgar.executive_status("ABC"))["state"]=="idle"
        with pytest.raises(HTTPException) as e:
            await edgar.executive_start("ABC","stale",True)
        assert e.value.status_code==409
        with pytest.raises(HTTPException) as e:
            await edgar.executive_start("ABC","snapshot")
        assert e.value.status_code==422 and calls==[]
        started=await edgar.executive_start("ABC","snapshot",True)
        assert started["state"]=="running"
        await edgar.ANALYSIS_TASK
        saved=await edgar.executive_status("ABC")
        assert saved["state"]=="completed" and saved["result"]["cached"] and saved["result"]["partial"]
        assert "1 filing(s) metadata only" in saved["result"]["scope"]
        assert (await edgar.executive_start("ABC","snapshot",True))["state"]=="completed"
        assert calls==["all evidence"]
    asyncio.run(exercise())


def test_holding_filing_coverage_ignores_filters_and_requires_complete_briefs(monkeypatch,tmp_path):
    import sqlite3, json
    from contextlib import closing
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"coverage.sqlite"))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[
        {"ticker":"HELD","held":True},{"ticker":"EMPTY","held":True},{"ticker":"WATCH","held":False}])
    with closing(edgar.db()) as c:
        for index, tone in enumerate(["positive","negative",None]):
            key=f"0000000002-26-{index:06}"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(key,"WATCH",f"2026-12-0{index+1}","4",json.dumps({"ticker":"WATCH","accession":key})))
            if tone:
                c.execute("INSERT INTO edgar_briefs VALUES (?,?)",(key,json.dumps({"briefing":f"## Takeaway\n- [{tone}] test"})))
        for i in range(102):
            accession=f"0000000001-26-{i:06}"
            form="10-Q" if i==0 else "4"
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(accession,"HELD","2026-12-01",form,json.dumps({"ticker":"HELD","accession":accession})))
            if i<101:
                c.execute("INSERT INTO edgar_briefs VALUES (?,?)",(accession,json.dumps({"briefing":"complete"})))
        c.commit()
    snapshot=edgar.status(ticker="HELD",form="10-Q",scope="holding")
    negative=edgar.status(sentiment="negative",analysis="unanalyzed")
    assert [row["ticker"] for row in negative["portfolio"]]==["WATCH"]
    assert negative["total"]==1
    assert edgar.filter_options(sentiment="negative")["portfolio"]==negative["portfolio"]
    assert edgar.batch_candidates("","","all",sentiment="negative")==["0000000002-26-000002"]
    assert edgar.status(sentiment="neutral")["portfolio"]==[]
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_executive VALUES (?,?,?)",("key","WATCH",json.dumps({"briefing":"## Takeaway\n- [positive] test"})))
        c.commit()
    assert edgar.status(sentiment="positive")["total"]==3
    assert edgar.status(sentiment="negative")["total"]==0
    options=edgar.filter_options()
    assert options["portfolio"]==snapshot["portfolio"]
    assert options["accounts"]==snapshot["accounts"] and options["peaks"]==snapshot["peaks"]
    assert snapshot["total"]==1
    assert snapshot["filing_coverage"]=={"HELD":{"total":102,"analyzed":101},"EMPTY":{"total":0,"analyzed":0},
                                        "WATCH":{"total":3,"analyzed":2,"latest_sentiment":"negative"}}
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)",("0000000001-26-000101",json.dumps({"briefing":"partial","partial":True})))
        c.commit()
    assert edgar.status()["filing_coverage"]["HELD"]["analyzed"]==101
    with closing(edgar.db()) as c:
        c.execute("UPDATE edgar_briefs SET result=? WHERE accession=?",(json.dumps({"briefing":"complete"}),"0000000001-26-000101"))
        c.commit()
    assert edgar.status(scope="watchlist")["filing_coverage"]["HELD"]=={"total":102,"analyzed":102}
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",("0000000001-26-000102","HELD","2026-12-23","8-K",json.dumps({"ticker":"HELD","accession":"0000000001-26-000102"})))
        c.commit()
    assert edgar.status()["filing_coverage"]["HELD"]=={"total":103,"analyzed":102}


def test_batch_confirmed_override_shared_cap(monkeypatch,tmp_path):
    import asyncio, sqlite3
    from contextlib import closing
    import pytest
    from fastapi import HTTPException
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"edgar-override.sqlite"))
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    monkeypatch.setattr(edgar,"BATCH_STATE",{})
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    accessions=["0000000001-26-000001","0000000001-26-000002","0000000001-26-000003","0000000001-26-000004"]
    monkeypatch.setattr(edgar,"batch_candidates",lambda *args:accessions)
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_config VALUES (?,?)",(1,edgar.Settings(daily_limit=2).model_dump_json()))
        for _ in range(2):
            c.execute("INSERT INTO edgar_requests VALUES (?,?,?)",("previous",edgar.now().date().isoformat(),"scan"))
        c.commit()
    calls=[]
    async def fake_sec_get(client,url):
        calls.append(url)
        return None
    monkeypatch.setattr(edgar,"sec_get",fake_sec_get)
    async def analyze(accession,override,extended):
        assert not override
        assert extended == (edgar.BATCH_OVERRIDE_BUDGET.get() is not None)
        budget=edgar.BATCH_OVERRIDE_BUDGET.get() or edgar.Budget()
        await budget.get(None,accession,"filing text")
        return {"briefing":"complete","estimated_cost_usd":0.01}
    monkeypatch.setattr(edgar,"analyze",analyze)
    async def exercise():
        token=edgar.batch_token(accessions)
        preview=await edgar.batch_preview(scope="holding",override=True)
        assert preview["override_limit"]==2 and preview["count"]==4
        assert preview["character_limit"]==edgar.EXTENDED_ANALYSIS
        with pytest.raises(HTTPException) as exc:
            await edgar.batch_start(token,scope="holding",override=True)
        assert exc.value.status_code==409
        assert not calls
        await edgar.batch_start(token,scope="holding")
        await edgar.ANALYSIS_TASK
        assert edgar.BATCH_STATE["state"]=="stopped" and not calls
        started=await edgar.batch_start(token,scope="holding",override=True,override_limit=2)
        assert started["override"] and started["override_limit"]==2
        assert started["character_limit"]==edgar.EXTENDED_ANALYSIS
        await edgar.ANALYSIS_TASK
        assert calls==accessions[:2]
        assert edgar.BATCH_STATE["state"]=="stopped"
        assert edgar.BATCH_STATE["completed"]==2
        assert edgar.BATCH_STATE["override_requests"]==2
        assert edgar.BATCH_OVERRIDE_BUDGET.get() is None
        with closing(edgar.db()) as c:
            assert c.execute("SELECT COUNT(*) FROM edgar_requests").fetchone()[0]==4
    asyncio.run(exercise())


def test_override_batch_analyzes_complete_extended_cached_filings(monkeypatch,tmp_path):
    import asyncio, sqlite3, json
    from contextlib import closing
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"edgar-extended.sqlite"))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[{"ticker":"ABC","held":True}])
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    monkeypatch.setattr(edgar,"BATCH_STATE",{})
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    a,b="0000000001-26-000001","0000000001-26-000002"
    content="begin"+("x"*249129)+"end!!"
    oversized="x"*(edgar.EXTENDED_ANALYSIS+1)
    with closing(edgar.db()) as c:
        for accession,body in [(a,content),(b,oversized)]:
            metadata={"ticker":"ABC","accession":accession,"form":"10-Q","filed":"2026-12-01",
                      "company":"Example", "url":"https://www.sec.gov/example"}
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(accession,"ABC","2026-12-01","10-Q",json.dumps(metadata)))
            c.execute("INSERT INTO edgar_text VALUES (?,?)",(accession,body))
        c.commit()
    calls=[]
    async def mock_brief(doc,body,portfolio):
        calls.append(body)
        return {"briefing":"complete","partial":False,"estimated_cost_usd":0.01}
    monkeypatch.setattr(edgar.govinfo,"generate_sec_brief",mock_brief)
    async def exercise():
        preview=await edgar.batch_preview(scope="holding")
        await edgar.batch_start(preview["token"],scope="holding")
        await edgar.ANALYSIS_TASK
        assert edgar.BATCH_STATE["failed"]==2 and not calls
        preview=await edgar.batch_preview(scope="holding",override=True)
        await edgar.batch_start(preview["token"],scope="holding",override=True,override_limit=preview["override_limit"])
        await edgar.ANALYSIS_TASK
        assert calls==[content] and len(content)==249139
        assert edgar.BATCH_STATE["completed"]==1 and edgar.BATCH_STATE["failed"]==1
        assert edgar.BATCH_STATE["override_requests"]==0
        assert (await edgar.analysis_status(a))["state"]=="completed"
        assert edgar.batch_candidates("","","holding")==[b]
    asyncio.run(exercise())


def test_edgar_holding_costs_are_aggregated_and_ui_only(monkeypatch,tmp_path):
    import sqlite3
    from contextlib import closing
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"holding-cost.sqlite"))
    with closing(edgar.db()) as c:
        c.execute("CREATE TABLE symbols(symbol TEXT, peak TEXT, quantity REAL, share_price REAL, account TEXT)")
        c.execute("CREATE TABLE watchlist_newsrooms(symbol TEXT, company TEXT)")
        c.executemany("INSERT INTO symbols VALUES (?,?,?,?,?)",[
            ("ABC","AI/I",100,12.50,"Brokerage"),
            ("ABC","AI/I",25.5,20,"IRA"),
            ("ABC","AI/I",0,999,"Watchlist"),
            ("DEF","DS/I",2,10,"Brokerage"),
            ("DEF","DS/I",3,None,"IRA"),
            ("ZERO","AI/I",10,0,"IRA"),
            ("WATCH","AI/I",None,20,"Watchlist"),
        ])
        c.commit()
        portfolio=edgar.govinfo.portfolio_context(c)
        assert all("holding_costs" not in p and "share_price" not in p and "quantity" not in p for p in portfolio)
    result=edgar.status(scope="holding")
    assert result["holding_costs"]=={"ABC":1760.0,"DEF":None,"ZERO":0.0}
    assert result["portfolio"]==portfolio
    assert result["filing_coverage"]["ABC"]=={"total":0,"analyzed":0}

    brokerage=edgar.status(account=["Brokerage"])
    assert brokerage["accounts"]==["Brokerage","IRA","Watchlist"]
    assert brokerage["holding_costs"]=={"ABC":1250,"DEF":20}
    assert [p["ticker"] for p in brokerage["portfolio"]]==["ABC","DEF"]
    assert edgar.status(account=["Watchlist"])["holding_costs"]=={}
    assert edgar.status(account=["Brokerage","IRA"])["holding_costs"]==result["holding_costs"]

    with closing(edgar.db()) as c:
        import json
        for symbol in ("ABC","DEF","ZERO"):
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",
                      (symbol,symbol,"2026-12-01","4",json.dumps({"ticker":symbol})))
        c.commit()
    for accounts,expected in [(["Brokerage"],{"ABC"}),(["IRA","Brokerage"],{"ABC","ZERO"}),(["Unknown"],set())]:
        filtered=edgar.status(ticker="ABC,ZERO",scope="holding",account=accounts)
        assert {f["ticker"] for f in filtered["filings"]}==expected
        assert set(edgar.batch_candidates("ABC,ZERO","","holding",accounts))==expected

    with closing(edgar.db()) as c:
        c.execute("UPDATE symbols SET peak='DS/I' WHERE account='IRA' AND symbol='ABC'")
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)", ("ABC",json.dumps({"briefing":"## Takeaway\n[negative] risk"})))
        c.commit()
    filtered=edgar.status(peak="AI/I",analysis="negative")
    assert filtered["ticker_choices"] == ["ABC"]
    assert edgar.status(analysis="positive")["ticker_choices"] == []
    assert edgar.status(analysis="analyzed")["ticker_choices"] == ["ABC"]
    for endpoint in (edgar.status, edgar.filter_options):
        assert set(endpoint(analysis="unanalyzed")["ticker_choices"]) == {"DEF","ZERO"}
    assert set(edgar.status(ticker="DEF", analysis="unanalyzed")["ticker_choices"]) == {"DEF","ZERO"}
    assert filtered["peaks"]==["AI/I","DS/I"]
    assert filtered["holding_costs"]=={"ABC":1250,"ZERO":0}
    assert filtered["total"]==1 and filtered["filings"][0]["ticker"]=="ABC"
    assert edgar.status(peak="AI/I",account=["IRA"],analysis="analyzed")["total"]==0
    assert edgar.status(analysis="analyzed")["total"]==1
    assert edgar.status(analysis="neutral")["total"]==0
    assert edgar.status(analysis="positive")["total"]==0
    assert edgar.status(analysis="unanalyzed")["total"]==2
    assert edgar.batch_candidates("","","all",peak="AI/I",analysis="unanalyzed")==["ZERO"]
    assert edgar.batch_candidates("","","all",analysis="negative")==[]
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_executive VALUES ('saved','ZERO','{}')")
        c.commit()
    missing = edgar.status(analysis="no executive summary")
    assert "ZERO" not in {p["ticker"] for p in missing["portfolio"]}
    assert {f["ticker"] for f in missing["filings"]} == {"ABC", "DEF"}
    assert edgar.batch_candidates("","","all",analysis="no executive summary") == ["DEF"]
    with closing(edgar.db()) as c:
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)", ("DEF", json.dumps({"briefing":"complete"})))
        c.commit()
    assert edgar.status(analysis="unanalyzed")["ticker_choices"] == ["ZERO"]
    assert "DEF" in edgar.status()["ticker_choices"]


def test_saved_executive_remains_viewable_after_evidence_changes(monkeypatch,tmp_path):
    import asyncio, sqlite3, json
    import pytest
    from contextlib import closing
    from fastapi import HTTPException
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"saved-executive.sqlite"))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[{"ticker":"ABC","held":True}])
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    monkeypatch.setattr(edgar,"EXECUTIVE_STATE",{})
    monkeypatch.setattr(edgar,"LOCK",asyncio.Lock())
    monkeypatch.setattr(edgar,"DOC_LOCK",asyncio.Lock())
    def facts(revenue):
        with closing(edgar.db()) as c:
            data={"ticker":"ABC","periods":[{"end":"2026-09-30","values":{"revenue":revenue}}]}
            c.execute("INSERT OR REPLACE INTO edgar_financials VALUES (?,?,?)",("ABC","2026-12-23",json.dumps(data)))
            c.commit()
    calls=[]
    async def summarize(doc,content,portfolio):
        calls.append(content)
        return {"briefing":f"Assessment {len(calls)}","estimated_cost_usd":0.02}
    monkeypatch.setattr(edgar.govinfo,"generate_sec_executive_brief",summarize)
    async def exercise():
        facts(10)
        assert edgar.status()["executive_saved"]==[]
        with pytest.raises(HTTPException) as e:
            edgar.executive_saved("ABC")
        assert e.value.status_code==404
        first=await edgar.executive_status("ABC")
        await edgar.executive_start("ABC",first["fingerprint"])
        assert edgar.status()["executive_running"]=="ABC"
        await edgar.ANALYSIS_TASK
        assert edgar.status()["executive_running"] is None
        assert edgar.status()["executive_saved"]==["ABC"]
        saved=edgar.executive_saved("ABC")
        assert saved["cached"] and not saved["stale"] and saved["saved_at"]
        assert saved["briefing"]=="Assessment 1"
        facts(20)
        assert (await edgar.executive_status("ABC"))["state"]=="idle"
        old=edgar.executive_saved("ABC")
        assert old["stale"] and old["cached"] and old["briefing"]=="Assessment 1"
        assert len(calls)==1
        second=await edgar.executive_status("ABC")
        await edgar.executive_start("ABC",second["fingerprint"])
        await edgar.ANALYSIS_TASK
        assert edgar.executive_saved("ABC")["briefing"]=="Assessment 2"
        assert not edgar.executive_saved("ABC")["stale"]
        assert len(calls)==2
    asyncio.run(exercise())


def test_local_executive_is_saved_and_does_not_block_paid_summary(monkeypatch,tmp_path):
    import asyncio, sqlite3, json
    from contextlib import closing
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"local.sqlite"))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[{"ticker":"ABC","held":True}])
    monkeypatch.setattr(edgar,"EXECUTIVE_STATE",{})
    with closing(edgar.db()) as c:
        data={"ticker":"ABC","periods":[{"end":"2026-09-30","values":{"revenue":100,"gross_margin":30,"operating_margin":-10}}]}
        c.execute("INSERT INTO edgar_financials VALUES (?,?,?)",("ABC","2026-12-23",json.dumps(data)))
        c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",("0000000001-26-000001","ABC","2026-12-01","4",json.dumps({"ticker":"ABC","accession":"0000000001-26-000001","filed":"2026-12-01","form":"4"})))
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)",("0000000001-26-000001",json.dumps({"briefing":"## Takeaway\n- [negative] Example"})))
        c.commit()
    async def forbidden(*args,**kwargs):
        raise AssertionError("Local assessment must never call AI")
    monkeypatch.setattr(edgar.govinfo,"generate_sec_executive_brief",forbidden)
    fp=edgar.executive_snapshot("ABC")[0]["fingerprint"]
    result=edgar.executive_local("ABC",fp)
    assert result["local"] and result["estimated_cost_usd"]==0
    assert "Indeterminate" in result["briefing"] and "saved takeaway: negative" in result["briefing"]
    assert "Revenue — 2026-09-30: $100" in result["briefing"]
    assert edgar.executive_local("ABC",fp)["cached"]
    assert edgar.executive_saved("ABC")["local"] and not edgar.executive_saved("ABC")["stale"]
    assert edgar.status()["executive_saved"]==["ABC"]
    assert asyncio.run(edgar.executive_status("ABC"))["state"]=="idle"


def test_batch_defers_duplicate_and_continues(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from app.options import edgar
    monkeypatch.setattr(edgar,"ANALYSIS_STATE",{})
    monkeypatch.setattr(edgar,"BATCH_STATE",dict(deferred=0,completed=0,failed=0,estimated_cost_usd=0))
    async def analysis(accession,*args):
        if accession=="first":
            raise HTTPException(409,"Already active",headers={"X-Research-Deferred":"duplicate"})
        return {"briefing":"Saved","estimated_cost_usd":0.02}
    monkeypatch.setattr(edgar,"analyze",analysis)
    asyncio.run(edgar._batch_analysis_job(["first","second"]))
    assert edgar.BATCH_STATE["state"]=="completed"
    assert edgar.BATCH_STATE["deferred"]==edgar.BATCH_STATE["completed"]==1
    assert edgar.BATCH_STATE["failed"]==0


def test_executive_batch_filters_confirmation_stop_and_cache(tmp_path,monkeypatch):
    import asyncio, sqlite3, json, pytest
    from contextlib import closing
    from fastapi import HTTPException
    from app.options import edgar, news
    monkeypatch.setattr(news,"connect_db",lambda:sqlite3.connect(tmp_path/"summary.sqlite"))
    monkeypatch.setattr(edgar.govinfo,"portfolio_context",lambda c:[
        {"ticker":"ABC","held":True},{"ticker":"DEF","held":False}])
    monkeypatch.setattr(edgar,"BATCH_STATE",{})
    monkeypatch.setattr(edgar,"EXECUTIVE_STATE",{})
    monkeypatch.setattr(edgar,"ANALYSIS_TASK",None)
    with closing(edgar.db()) as c:
        for symbol in ["ABC","DEF"]:
            c.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",(symbol,symbol,"2026-01-01","4","{}"))
        c.execute("INSERT INTO edgar_briefs VALUES (?,?)",("ABC",json.dumps({"briefing":"Reviewed"})))
        c.commit()
    calls=[]
    async def generate(doc,content,portfolio):
        calls.append(json.loads(content)["ticker"])
        if len(calls)==1:
            await edgar.batch_stop()
        return {"briefing":"Test","estimated_cost_usd":0.05}
    monkeypatch.setattr(edgar.govinfo,"generate_sec_executive_brief",generate)
    async def exercise():
        normal=edgar.executive_batch_preview()
        assert normal["tickers"]==["ABC"] and normal["incomplete"]==1
        assert edgar.executive_batch_preview(scope="watchlist",override=True)["tickers"]==["DEF"]
        assert edgar.executive_batch_preview(form="10-Q")["count"]==0
        with pytest.raises(HTTPException):
            await edgar.executive_batch_start(normal["token"],override=True)
        assert not calls
        preview=edgar.executive_batch_preview(override=True)
        assert preview["partial"]==1
        await edgar.executive_batch_start(preview["token"],override=True)
        await edgar.ANALYSIS_TASK
        assert calls==["ABC"] and edgar.BATCH_STATE["state"]=="stopped"
        assert edgar.BATCH_STATE["estimated_cost_usd"]==0.05
        remaining=edgar.executive_batch_preview(override=True)
        assert remaining["saved"]==1 and remaining["tickers"]==["DEF"]
        await edgar.executive_batch_start(remaining["token"],override=True)
        await edgar.ANALYSIS_TASK
        assert calls==["ABC","DEF"] and edgar.BATCH_STATE["state"]=="completed"
        assert edgar.executive_saved("DEF")["partial"]
        assert edgar.executive_batch_preview(override=True)["count"]==0
    asyncio.run(exercise())


def test_full_text_safety_limit(monkeypatch, tmp_path):
    from contextlib import closing
    from types import SimpleNamespace
    import pytest
    from fastapi import HTTPException
    from pydantic import ValidationError
    from app.options import edgar, news

    monkeypatch.setattr(news, "db_path", lambda: tmp_path / "limits.sqlite")
    assert edgar.Settings.model_validate_json("{}").full_text_limit_mb == 8
    for invalid in [0, 33, 1.5, True]:
        with pytest.raises(ValidationError):
            edgar.Settings(full_text_limit_mb=invalid)
    response = SimpleNamespace(content=bytes(9_000_000))
    for label in ["Filing", "Submission"]:
        with pytest.raises(HTTPException) as exc:
            edgar.check_download_size(response, label, 8)
        assert exc.value.status_code == 422
        assert "9,000,000 bytes" in exc.value.detail
        edgar.check_download_size(response, label, 9)
    edgar.save_settings(edgar.Settings(full_text_limit_mb=16))
    edgar.save_settings(edgar.Settings(lookback=20))
    with closing(edgar.db()) as db:
        assert edgar.config(db).full_text_limit_mb == 16


def test_extended_filing_limit_preserves_complete_text(monkeypatch, tmp_path):
    import asyncio
    import json
    from contextlib import closing
    from unittest.mock import AsyncMock
    import pytest
    from fastapi import HTTPException
    from app.options import edgar, news

    monkeypatch.setattr(news, "db_path", lambda: tmp_path / "limits.sqlite")
    monkeypatch.setattr(edgar.govinfo, "portfolio_context", lambda c: [])
    brief = AsyncMock(return_value={"briefing": "complete"})
    monkeypatch.setattr(edgar.govinfo, "generate_sec_brief", brief)
    text = "x" * 1_301_195
    doc = dict(ticker="FLEX", form="8-K", filed="2026-12-14", company="Flex", url="https://example.org")
    with closing(edgar.db()) as db:
        db.execute("INSERT INTO edgar_filings VALUES (?,?,?,?,?)",
                   ("test","FLEX",doc["filed"],"8-K",json.dumps(doc)))
        db.execute("INSERT INTO edgar_text VALUES (?,?)", ("test",text))
        db.commit()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(edgar.analyze("test", extended=True))
    assert "1,000,000-character" in exc.value.detail
    edgar.save_settings(edgar.Settings(full_text_limit_mb=32, extended_filing_chars=1_500_000))
    monkeypatch.setattr(edgar, "batch_candidates", lambda *args: ["test"])
    preview = asyncio.run(edgar.batch_preview(override=True))
    assert preview["character_limit"] == 1_500_000
    with pytest.raises(HTTPException) as exc:
        asyncio.run(edgar.analyze("test"))
    assert "240,000-character" in exc.value.detail
    brief.assert_not_awaited()
    async def run():
        await edgar.batch_start(preview["token"], override=True, override_limit=preview["override_limit"],
                                character_limit=preview["character_limit"])
        await edgar.ANALYSIS_TASK
    monkeypatch.setattr(edgar, "ANALYSIS_TASK", None)
    monkeypatch.setattr(edgar, "BATCH_STATE", {})
    monkeypatch.setattr(edgar, "ANALYSIS_STATE", {})
    asyncio.run(run())
    brief.assert_awaited_once()
    assert brief.await_args.args[1] == text
    assert "".join(edgar.govinfo.document_sections(text)) == text
