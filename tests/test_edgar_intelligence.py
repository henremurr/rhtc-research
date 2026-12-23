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
