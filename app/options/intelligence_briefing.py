"""Read-only prioritization of stored research. No provider calls."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math

from . import edgar, news, usaspending


def quarterly_signals(periods):
    if len(periods) < 2:
        return
    a, b = periods[:2]
    if not 70 <= (date.fromisoformat(a["end"]) - date.fromisoformat(b["end"])).days <= 110:
        return
    for key, label, threshold, direction in (
        ("cash", "Cash", 20, 1),
        ("debt", "Long-term debt", 20, -1),
        ("shares", "Shares outstanding", 5, -1),
        ("revenue", "Revenue", 10, 1),
        ("operating_margin", "Operating margin", 5, 1),
        ("gross_margin", "Gross margin", 5, 1),
    ):
        x, y = a["values"].get(key), b["values"].get(key)
        if x is None or y is None:
            continue
        margin = key.endswith("_margin")
        if not margin and (y <= 0 or a["tags"].get(key) != b["tags"].get(key)):
            continue
        delta = x - y if margin else 100 * (x - y) / y
        if abs(delta) >= threshold:
            kind = "Risk" if delta * direction < 0 else "Opportunity"
            if key == "shares" and delta < 0:
                kind = "Change"
            yield kind, min(40, 20 + round(8 * abs(delta) / threshold)), (
                f"{label} {delta:+.1f}{' pp' if margin else '%'} quarter over quarter "
                f"({b['end']} to {a['end']})"
            )
    x, y = a["values"].get("net_income"), b["values"].get("net_income")
    if (
        x is not None
        and y is not None
        and x * y < 0
        and a["tags"].get("net_income") == b["tags"].get("net_income")
    ):
        yield ("Risk" if x < 0 else "Opportunity"), 38, (
            f"Net income turned {'negative' if x < 0 else 'positive'} "
            f"({y:,.0f} to {x:,.0f} USD, quarter ended {a['end']})"
        )


def build(c, now, days):
    portfolio = edgar.govinfo.portfolio_context(c)
    costs = edgar.holding_costs(c, portfolio)
    largest = max([1] + [v for v in costs.values() if v])
    symbols = {p["ticker"] for p in portfolio}
    since = now - timedelta(days=days)
    cutoff = since.date().isoformat()
    events = defaultdict(list)

    def add(ticker, stamp, family, kind, weight, text, url="", accession=""):
        if ticker not in symbols or not stamp:
            return
        try:
            when = datetime.fromisoformat(stamp)
        except ValueError:
            return
        if not when.tzinfo:
            when = when.replace(tzinfo=timezone.utc)
        # SEC and action dates have day precision only.
        if when > now or (when < since and (len(stamp) > 10 or when.date() < since.date())):
            return
        identity = json.dumps([stamp, family, text, url, accession])
        events[ticker].append(
            dict(
                id=hashlib.sha256(identity.encode()).hexdigest()[:20],
                date=stamp[:10],
                family=family,
                kind=kind,
                points=weight,
                text=text,
                url=url,
                accession=accession,
            )
        )

    def research(ticker, raw, family, title, url="", accession=""):
        info = edgar._research_excerpt(raw, 260)
        if info:
            tone = edgar.saved_takeaway_sentiment(raw)
            kind = {"negative": "Risk", "positive": "Opportunity"}.get(tone, "Change")
            prefix = "Partial " if info["partial"] else ""
            add(
                ticker,
                info["saved_at"],
                family,
                kind,
                10 if kind == "Change" else 22,
                prefix + title + " · " + info["excerpt"],
                url,
                accession,
            )

    for ticker, raw in c.execute(
        "SELECT ticker,result FROM edgar_executive WHERE rowid IN "
        "(SELECT MAX(rowid) FROM edgar_executive GROUP BY ticker)"
    ):
        research(ticker, raw, "Summary", "Saved executive assessment")
    for ticker, filed, form, accession, metadata, raw in c.execute(
        """
        SELECT ticker,filed,form,accession,metadata,result FROM edgar_filings
        LEFT JOIN edgar_briefs USING(accession) WHERE filed>=? OR result IS NOT NULL
    """,
        (cutoff,),
    ):
        if ticker not in symbols:
            continue
        data = json.loads(metadata)
        url = data.get("url")
        items = str(data.get("items") or "")
        issues = {
            "1.03": "bankruptcy or receivership",
            "2.04": "accelerated obligation",
            "3.01": "listing notice",
            "4.02": "non-reliance on financial statements",
        }
        flags = [label for code, label in issues.items() if code in items and form.startswith("8-K")]
        weight = {"10-Q": 22, "10-K": 25, "8-K": 18, "6-K": 14}.get(form.removesuffix("/A"), 6)
        label = form + (" · items " + items if items else "")
        add(
            ticker,
            filed,
            "SEC",
            "Risk" if flags else "Change",
            42 if flags else weight,
            label + (" · " + ", ".join(flags) if flags else ""),
            url,
            accession,
        )
        if raw:
            research(ticker, raw, "Analysis", f"Saved analysis of {form} filed {filed}", url, accession)
    for ticker, raw in c.execute("SELECT ticker,data FROM edgar_financials"):
        data = json.loads(raw)
        periods = data.get("periods", [])
        for kind, weight, text in quarterly_signals(periods):
            add(ticker, periods[0].get("filed"), "Financials", kind, weight, text, data.get("source"))

    rooms = [
        dict(r)
        for r in c.execute(
            """SELECT w.symbol,w.company,w.domain,w.newsroom,
        m.symbol IS NOT NULL AS manual_newsroom FROM watchlist_newsrooms w LEFT JOIN manual_newsrooms m USING(symbol)"""
        )
    ]
    matcher = news.news_ticker_matcher(symbols, rooms)
    domains = {r["domain"] for r in rooms if r["domain"]}
    for r in c.execute(
        """SELECT title,snippet,url,source,topic,relevance_score,
        COALESCE(NULLIF(published_at,''),first_seen_at) AS stamp, published_at
        FROM news_items WHERE source NOT IN ('usaspending.gov','sec.gov')
        AND COALESCE(NULLIF(published_at,''),first_seen_at)>=? AND COALESCE(relevance_score,1)>0""",
        (cutoff,),
    ):
        story = dict(r)
        for ticker in matcher(story, news.corporate_source_domain(r["source"], rooms, domains)):
            add(
                ticker,
                r["stamp"],
                "News",
                "Change",
                14 if (r["relevance_score"] or 0) >= 4 else 5,
                ("" if r["published_at"] else "First seen · ")
                + (r["topic"] or r["source"])
                + " · "
                + r["title"][:220],
                r["url"],
            )

    if symbols and usaspending.table_exists(c, "usaspending_actions"):
        exact, _, _ = usaspending.recipients(c)
        for stamp, url, raw in c.execute(
            """SELECT action_date,url,metadata FROM usaspending_actions
            JOIN news_items USING(url) WHERE action_date>=? AND conflicted=0""",
            (cutoff,),
        ):
            d = json.loads(raw)
            if d["identity_uncertain"] or exact.get(usaspending.name_key(d["recipient"])) != d["ticker"]:
                continue
            if d["category"] == "loans" or d["transaction_amount"] is None:
                continue
            amount = float(d["transaction_amount"])
            if amount and math.isfinite(amount):
                add(
                    d["ticker"],
                    stamp,
                    "Federal",
                    "Change",
                    18 if abs(amount) >= 1e6 else 8,
                    f"{d['category']} · {amount:+,.2f} USD federal obligation change (not revenue)",
                    url,
                )

    rows = []
    for p in portfolio:
        ticker = p["ticker"]
        evidence = events[ticker]
        if not evidence:
            continue
        evidence.sort(key=lambda e: (e["points"], e["date"], e["id"]), reverse=True)
        best = {}
        for e in evidence:
            best.setdefault(e["family"], e["points"])
        kinds = {e["kind"] for e in evidence}
        if {"Risk", "Opportunity"} <= kinds:
            kinds.add("Conflict")
        if any(
            len({e["family"] for e in evidence if e["kind"] == k}) >= 2 for k in ("Risk", "Opportunity")
        ):
            kinds.add("Confirmation")
        latest = max(e["date"] for e in evidence)
        age = (now.date() - date.fromisoformat(latest)).days
        best["Recency"] = 10 if age <= 1 else 6 if age <= 7 else 2
        if p["held"]:
            best["Exposure"] = 5 + round(10 * (costs.get(ticker) or 0) / largest)
        if "Conflict" in kinds:
            best["Conflict"] = 10
        rows.append(
            dict(
                ticker=ticker,
                held=p["held"],
                cost=costs.get(ticker),
                latest=latest,
                score=min(100, sum(best.values())),
                points=best,
                kinds=sorted(kinds),
                evidence=evidence,
            )
        )
    rows.sort(key=lambda r: (r["score"], sum(r["points"].values()), r["latest"]), reverse=True)
    return dict(rows=rows, total=len(symbols), as_of=now.isoformat())
