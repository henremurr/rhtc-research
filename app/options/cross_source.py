"""Read-only cross-source evidence, not causality, scoring, or trade advice."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import json
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query

from . import govinfo, legislation, usaspending

router = APIRouter(prefix="/cross-source", tags=["government intelligence"])
SOURCES = {"govinfo":"GovInfo", "lobbying":"Federal LDA", "awards":"USAspending", "edgar":"SEC EDGAR"}
DOMAINS = dict(zip(SOURCES, ("govinfo.gov","lda.gov","usaspending.gov","sec.gov")))
RUNS = dict(zip(SOURCES, ("govinfo_runs","lobbying_runs","usaspending_runs","edgar_runs")))
LIMIT = 5000
TIMELINE_LIMIT = 60
SEC_TEXT_LIMIT = 30
SEC_CHARS = 200000
BILL_PACKAGE = re.compile(r"\bBILLS-(\d{1,3})("+"|".join(legislation.BILL_TYPES)+r")(\d{1,7})[a-z]*\b",re.I)
BILL_CITATION = re.compile(r"(?<!\w)(H\.?\s*R\.?|S\.?|H\.?\s*J\.?\s*RES\.?|S\.?\s*J\.?\s*RES\.?|H\.?\s*CON\.?\s*RES\.?|S\.?\s*CON\.?\s*RES\.?|H\.?\s*RES\.?|S\.?\s*RES\.?)\s*(\d{1,7})\s*[,;(]?\s*(\d{1,3})(?:st|nd|rd|th)\s+Congress\b",re.I)
LAW_CITATION = re.compile(r"\b(?:PLAW-(\d{1,3})publ(\d{1,7})|Public\s+Law\s+(\d{1,3})\s*[-–]\s*(\d{1,7}))\b",re.I)
EXPLICIT_TICKER = re.compile(r"(?:\$|\b(?:NASDAQ|NYSE(?: AMERICAN)?|AMEX|OTC)\s*:\s*)([A-Z][A-Z0-9.-]{0,9})(?![\w.-])",re.I)
PEAKS = {"AI/I","EFM/I","DS/I"}


def table(c,name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def bill_refs(body):
    """Require an explicit Congress number; unqualified HR/S references are ambiguous."""
    refs = {f"bill:{int(m[1])}:{m[2].lower()}:{int(m[3])}" for m in BILL_PACKAGE.finditer(body)}
    for m in BILL_CITATION.finditer(body):
        typ = re.sub(r"[^a-z]","",m[1].lower())
        if typ in legislation.BILL_TYPES:
            refs.add(f"bill:{int(m[3])}:{typ}:{int(m[2])}")
    return refs


def policy_refs(body):
    refs=bill_refs(body)
    for m in LAW_CITATION.finditer(body):
        congress,number=(m[1],m[2]) if m[1] else (m[3],m[4])
        refs.add(f"law:{int(congress)}:{int(number)}")
    return refs


def names(c, portfolio):
    """Unique issuer/client names only. Award-specific subsidiary aliases are not lobbying aliases."""
    aliases=defaultdict(set)
    for ticker,p in portfolio.items():
        key=usaspending.name_key(p.get("company") or "")
        if usaspending.usable_name(key,ticker):
            aliases[key].add(ticker)
    if table(c,"edgar_filings"):
        for ticker,company in c.execute("""SELECT ticker,json_extract(metadata,'$.company') FROM
            (SELECT ticker,metadata,ROW_NUMBER() OVER(PARTITION BY ticker ORDER BY filed DESC,rowid DESC) rn
             FROM edgar_filings WHERE json_valid(metadata)) WHERE rn=1"""):
            if ticker in portfolio and isinstance(company,str) and usaspending.usable_name(company,ticker):
                aliases[usaspending.name_key(company)].add(ticker)
    exact={k:next(iter(v)) for k,v in aliases.items() if len(v)==1}
    # Multiword unique normalized names only in narrative; no bare ticker or single-word company match.
    phrases={k:v for k,v in exact.items() if len(k.split())>=2}
    pattern=re.compile(r"(?<!\w)(?:"+"|".join(re.escape(k) for k in sorted(phrases,key=lambda k:(-len(k),k)))+r")(?!\w)") if phrases else None
    def mentions(text):
        hits={m[1].upper() for m in EXPLICIT_TICKER.finditer(text)} & portfolio.keys()
        normalized=" ".join(re.findall(r"[A-Z0-9]+",text.upper()))
        if pattern:
            hits.update(phrases[m[0]] for m in pattern.finditer(normalized))
        return hits
    return exact,mentions


def record(source,day,title,url,basis,detail="",**extra):
    parsed=urlsplit(url)
    allowed={"govinfo":{"www.govinfo.gov","govinfo.gov"},"lobbying":{"lda.gov"},
             "awards":{"www.usaspending.gov","usaspending.gov"},"edgar":{"www.sec.gov","sec.gov"}}
    if parsed.scheme!="https" or parsed.netloc not in allowed[source]:
        return None
    return dict(source=source,date=day,title=title,url=url,basis=basis,detail=detail[:1000],**extra)


def metadata(row):
    try:
        value=json.loads(row)
        return value if isinstance(value,dict) else {}
    except (TypeError,ValueError):
        return {}


def view(c,today,days=90,ticker="",peak="",held=False,*,signal_inputs=False):
    cutoff=(today-timedelta(days=days-1)).isoformat()
    end=today.isoformat()
    universe={p["ticker"]:p for p in govinfo.portfolio_context(c)
              if p["ticker"]!="CASH" and set(p["peaks"]) & PEAKS}
    if ticker and ticker not in universe:
        raise HTTPException(422,"Choose a current Three Peaks ticker.")
    aliases,mentions=names(c,universe)
    coverage={}
    found=defaultdict(lambda:defaultdict(list))
    policies=[]
    bill_index=defaultdict(list)
    ref_records=defaultdict(list)
    excluded_awards=defaultdict(int)
    totals=defaultdict(lambda:defaultdict(lambda:Decimal(0)))
    included=defaultdict(lambda:defaultdict(int))
    for source in SOURCES:
        enabled=c.execute("SELECT enabled FROM news_source_settings WHERE domain=?",(DOMAINS[source],)).fetchone()
        last=None
        if table(c,RUNS[source]):
            row=c.execute(f"SELECT started,result FROM {RUNS[source]} WHERE trigger!='test' ORDER BY started DESC LIMIT 1").fetchone()
            if row:
                last={"started":row[0],"status":metadata(row[1]).get("status","unknown")}
        coverage[source]={"enabled":bool(enabled[0]) if enabled else None,"last_scan":last,"records_reviewed":0,"bounded":False,"available":False}
    def bounded(source, sql):
        rows=c.execute(sql,(cutoff,end,LIMIT+1)).fetchall()
        coverage[source].update(available=True,records_reviewed=min(len(rows),LIMIT),bounded=len(rows)>LIMIT)
        return rows[:LIMIT]
    def add(t,ev,refs=()):
        if ev and t in universe:
            found[t][ev["source"]].append(ev)
            if t==ticker:
                for ref in refs:
                    ref_records[ref].append(ev)
    if table(c,"govinfo_documents"):
        for row in bounded("govinfo","""SELECT d.metadata FROM govinfo_documents d JOIN news_items n USING(url)
             WHERE substr(n.published_at,1,10) BETWEEN ? AND ? AND NOT EXISTS
             (SELECT 1 FROM permanently_deleted_news p WHERE p.url=d.url) ORDER BY n.published_at DESC,d.url LIMIT ?"""):
            d=metadata(row[0])
            if not d:continue
            body=d["title"]+" "+d.get("excerpt","")
            ev=record("govinfo",d["published_at"],d["title"],d["url"],"Explicit company name or qualified ticker mention",
                      d.get("excerpt",""),stage=d["stage"],policy_peaks=govinfo.subject_peaks(body))
            if not ev:continue
            direct=mentions(body)
            policies.append((ev,direct))
            key=legislation.identity(d)[0]
            if key.startswith(("bill:","law:")):
                bill_index[key].append(ev)
            for t in direct:add(t,ev)
    if table(c,"lobbying_filings"):
        for row in bounded("lobbying","""SELECT f.metadata FROM lobbying_filings f JOIN news_items n USING(url)
             WHERE substr(n.published_at,1,10) BETWEEN ? AND ? AND NOT EXISTS
             (SELECT 1 FROM permanently_deleted_news p WHERE p.url=f.url) ORDER BY n.published_at DESC,f.url LIMIT ?"""):
            d=metadata(row[0])
            if not d:continue
            t=aliases.get(usaspending.name_key(d["client"]))
            if not t:continue
            ev=record("lobbying",d["posted"][:10],d["title"],d["url"],"Unique normalized issuer/client name",
                      d.get("issues",""),period=d.get("period",""))
            add(t,ev,policy_refs(d.get("issues","")) if t==ticker else ())
    if table(c,"usaspending_actions") and table(c,"usaspending_aliases"):
        exact,_,_=usaspending.recipients(c)
        for row in bounded("awards","""SELECT a.metadata,a.conflicted FROM usaspending_actions a JOIN news_items n USING(url)
             WHERE a.action_date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM permanently_deleted_news p WHERE p.url=a.url)
             ORDER BY a.action_date DESC,a.url LIMIT ?"""):
            d=metadata(row[0])
            if not d:continue
            t=d["ticker"]
            if t not in universe or exact.get(usaspending.name_key(d["recipient"]))!=t:continue
            if row[1] or d.get("identity_uncertain"):
                excluded_awards[t]+=1
                continue
            category=d["category"]
            ev=record("awards",d["action_date"],f'{d["recipient"]} — {category}',d["official_url"],"Verified unique recipient mapping; action identity not conflicted",
                      d.get("description",""),category=category,agency=d.get("agency",""),mod=d.get("mod",""),
                      amount=d.get("transaction_amount") if category!="loans" else None,loan_value=d.get("loan_value"),
                      subsidy_cost=d.get("subsidy_cost"))
            if not ev:continue
            add(t,ev,policy_refs(d.get("description","")) if t==ticker else ())
            if category in {"contracts","grants"} and d.get("transaction_amount") is not None:
                totals[t][category]+=Decimal(d["transaction_amount"])
                included[t][category]+=1
    text_reviewed=0
    text_truncated=0
    if table(c,"edgar_filings"):
        for row in bounded("edgar","""SELECT f.metadata,f.accession FROM edgar_filings f
             WHERE f.filed BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM permanently_deleted_news p
             WHERE p.url=json_extract(f.metadata,'$.url')) ORDER BY f.filed DESC,f.accession,f.ticker LIMIT ?"""):
            d=metadata(row[0])
            if not d:continue
            t=d["ticker"]
            if t not in universe:continue
            ev=record("edgar",d["filed"],f'{t} — SEC Form {d["form"]}',d["url"],"Issuer filing metadata; contents not inferred",
                      "Report period: "+str(d.get("period") or "not supplied"))
            refs=set()
            if ev and ticker==t and table(c,"edgar_text") and text_reviewed<SEC_TEXT_LIMIT:
                cached=c.execute("SELECT substr(content,1,?),length(content) FROM edgar_text WHERE accession=?",(SEC_CHARS,row[1])).fetchone()
                if cached and cached[0]:
                    text_reviewed+=1
                    text_truncated+=int(cached[1]>SEC_CHARS)
                    refs=policy_refs(cached[0])
                    if refs:ev["basis"]="Issuer filing; explicit bill/law citation in locally cached text"
                    ev["cached_text_checked"]=True
            add(t,ev,refs)
    matrix=[]
    for t,p in universe.items():
        if peak and peak not in p["peaks"] or held and not p["held"]:continue
        counts={s:len(found[t][s]) for s in SOURCES}
        row={**p,"counts":counts,"source_count":sum(bool(x) for x in counts.values()),
             "excluded_awards":excluded_awards[t]}
        if signal_inputs:
            events=[e for items in found[t].values() for e in items]
            recent=(today-timedelta(days=6)).isoformat()
            positive=[e for e in events if e["source"]=="awards" and e.get("amount") is not None and Decimal(e["amount"])>0]
            negative=[e for e in events if e["source"]=="awards" and e.get("amount") is not None and Decimal(e["amount"])<0]
            policy=[e for e in events if e["source"] in {"govinfo","lobbying"}]
            def latest(items):return sorted(items,key=lambda e:(e["date"],e["url"]),reverse=True)[:3]
            row["signal_inputs"]={"positive_actions":len(positive),"negative_actions":len(negative),
                "policy_7d":sum(e["date"]>=recent for e in policy),
                "policy_30d":len(policy),"sec_7d":sum(e["source"]=="edgar" and e["date"]>=recent for e in events),
                "net_obligations":{k:format(totals[t][k],"f") if included[t][k] else None for k in ("contracts","grants")},
                "evidence":{"positive":latest(positive),"negative":latest(negative),"policy":latest(policy),
                            "sec":latest([e for e in events if e["source"]=="edgar" and e["date"]>=recent])}}
        matrix.append(row)
    matrix.sort(key=lambda x:(-x["source_count"],not x["held"],x["ticker"]))
    detail=None
    if ticker:
        events=[e for values in found[ticker].values() for e in values]
        events.sort(key=lambda e:(e["date"],e["source"],e["url"]),reverse=True)
        links=[]
        for key,refs in sorted(ref_records.items()):
            if key not in bill_index:continue
            pubs=sorted(bill_index[key],key=lambda e:e["date"],reverse=True)
            links.append({"policy_id":key,"publications":[{**e,"basis":"Identical explicitly cited bill/law identifier; not a company attribution"} for e in pubs[:5]],"references":refs[:8],"reference_count":len(refs),"publication_count":len(pubs)})
        context=[{**e,"basis":"Shared Three Peaks topic only; no company attribution"} for e,direct in policies
                 if ticker not in direct and set(e["policy_peaks"])&set(universe[ticker]["peaks"])]
        context.sort(key=lambda e:e["date"],reverse=True)
        detail={"ticker":ticker,"events":events[:TIMELINE_LIMIT],"total_events":len(events),"links":links[:20],
                "link_count":len(links),"context":context[:10],"context_count":len(context),
                "net_obligations":{k:format(totals[ticker][k],"f") if included[ticker][k] else None for k in ("contracts","grants")},
                "included_actions":dict(included[ticker]),"excluded_awards":excluded_awards[ticker],
                "sec_cached_text_checked":text_reviewed,"sec_text_truncated":text_truncated}
    return {"as_of":end,"cutoff":cutoff,"coverage":coverage,"matrix":matrix,"detail":detail,"api_cost_usd":0,
            "source_limit":LIMIT,"sec_text_limit":SEC_TEXT_LIMIT,"sec_chars":SEC_CHARS,"sources":SOURCES}


@router.get("")
def status(days:int=Query(90,ge=7,le=365),ticker:str=Query("",max_length=10),
           peak:str=Query("",max_length=20),held:bool=False):
    if peak and peak not in PEAKS:raise HTTPException(422,"Choose a Three Peaks classification.")
    # One read snapshot. No schema writes, external API calls, or paid model calls.
    with govinfo.read_connection() as c:
        c.execute("BEGIN")
        return view(c,govinfo.now().date(),days,ticker.strip().upper(),peak,held)
