"""Summarize saved Three Peaks research relevant to a selected call sheet."""
from contextlib import closing
from datetime import date
import json
import re
from urllib.parse import urlsplit

from app.options.news import connect_db as connect_news_db
from app.options.prediction_markets import research_context


def collect_trade_sheet_research(symbols, connection, watchlist, today: date):
    from app.options.news import NEWS_TICKER_MENTION_RE

    points = []

    def add(symbol, tone, label, text, url=""):
        if text:
            point = dict(symbol=symbol, tone=tone, label=label, text=text[:900])
            if url.startswith(("https://", "http://")):
                point["url"] = url[:2048]
            points.append(point)

    with closing(connect_news_db()) as news:
        stories = [dict(row) for row in news.execute("""
            SELECT title, source, peak, url, snippet, published_at, first_seen_at,
                   COALESCE(relevance_override, relevance_score, 0) AS relevance
            FROM news_items
            ORDER BY COALESCE(NULLIF(published_at, ''), first_seen_at) DESC
            LIMIT 500
        """)]
        newsrooms = {row["symbol"]: row["domain"] for row in news.execute(
            "SELECT symbol, domain FROM watchlist_newsrooms"
        )}
    stories.sort(key=lambda story: story["relevance"], reverse=True)
    for story in stories:
        excerpt = story["title"] + " " + story["snippet"]
        story["tickers"] = {ticker.upper() for ticker in NEWS_TICKER_MENTION_RE.findall(excerpt)}
        story["tickers"].update(re.findall(r"\b(?:NASDAQ|NYSE|AMEX)\s*:\s*([A-Z][A-Z0-9.-]{0,9})\b",
                                           excerpt.upper()))
        try:
            story["domain"] = (urlsplit(story["url"]).hostname or "").removeprefix("www.")
        except ValueError:
            story["domain"] = ""
    predictions = research_context()
    watchlist_by_symbol = {row["symbol"]: row for row in watchlist}
    for symbol, expirations in symbols.items():
        watch = watchlist_by_symbol.get(symbol, {})
        stock = connection.execute("""
            SELECT created_at, rating, rating_label, summary FROM stock_analysis_reports
            WHERE symbol = ? ORDER BY created_at DESC, report_id DESC LIMIT 1
        """, (symbol,)).fetchone()
        ceo = connection.execute("""
            SELECT created_at, risk_rating, report_json FROM ceo_risk_reports
            WHERE symbol = ? ORDER BY created_at DESC, report_id DESC LIMIT 1
        """, (symbol,)).fetchone()
        buffett = connection.execute("""
            SELECT created_at, buffett_pass, buffett_score, report_json FROM buffett_screen_reports
            WHERE symbol = ? ORDER BY created_at DESC, report_id DESC LIMIT 1
        """, (symbol,)).fetchone()
        earnings = connection.execute("SELECT next_json FROM ticker_earnings WHERE symbol = ?", (symbol,)).fetchone()
        missing = []
        if stock:
            rating = stock["rating"]
            tone = "positive" if rating and rating >= 4 else "negative" if rating and rating <= 2 else "neutral"
            add(symbol, tone, "Stock research",
                f'{stock["rating_label"]} ({stock["created_at"][:10]}). {stock["summary"] or ""}')
        else:
            missing.append("stock research")
        if ceo:
            risk = ceo["risk_rating"]
            tone = "positive" if risk == "Low" else "negative" if risk in {"Elevated", "High", "Critical"} else "neutral"
            ceo_report = json.loads(ceo["report_json"])
            add(symbol, tone, "Leadership risk",
                f'{risk} ({ceo["created_at"][:10]}). {ceo_report.get("summary", "")}')
            for factor in ceo_report.get("factors", []):
                score = factor.get("risk_score")
                direction = "negative" if score in {3, 4} else "positive" if score in {0, 1} else "neutral"
                add(symbol, direction, f'CEO risk: {factor.get("name", "Factor")}'[:120], factor.get("evidence", ""))
        else:
            missing.append("leadership research")
        if buffett:
            score = buffett["buffett_score"]
            report = json.loads(buffett["report_json"])
            summary = report.get("summary") if isinstance(report, dict) else ""
            score_text = f" Score {score:g}%." if score is not None else ""
            passed = str(buffett["buffett_pass"]).lower() in {"1", "true", "pass", "yes"}
            add(symbol, "positive" if passed else "negative", "Business quality screen",
                f'{"Pass" if passed else "Below the pass threshold"} ({buffett["created_at"][:10]}).{score_text} {summary or ""}')
        else:
            missing.append("business quality screen")
        if watch.get("call_score") is not None:
            add(symbol, "neutral", "Saved call-set score",
                f'{watch["call_score"]:g}/5. This is the ticker’s call-set score, which can differ from the individual trades above.')
        if watch.get("rhtc_composite_score") is not None:
            add(symbol, "neutral", "Three Peaks composite score", f'{watch["rhtc_composite_score"]:g}/10.')
        fis = watch.get("forward_intelligence") or {}
        if fis.get("fis") is not None:
            fresh = not fis.get("stale") and fis.get("review_approved")
            tone = {"positive": "positive", "negative": "negative"}.get(fis.get("direction"), "neutral") if fresh else "neutral"
            status = "stale" if fis.get("stale") else fis.get("status", "unreviewed")
            add(symbol, tone, "Forward Intelligence", f'{fis["fis"]}/100 ({status}). {fis.get("rationale") or ""}')
        event = json.loads(earnings["next_json"]) if earnings and earnings["next_json"] else {}
        valid_expirations = [value for value in expirations if value]
        if event.get("date", "") >= today.isoformat():
            affected = sorted(value for value in valid_expirations if value >= event["date"])
            add(symbol, "negative" if affected else "neutral", "Earnings timing",
                f'Next saved earnings date: {event["date"]}. ' +
                (f'Results can move the stock while these calls are open: {", ".join(affected)}.'
                 if affected else "The saved date follows the selected expirations."))
        else:
            missing.append("upcoming earnings date")
        if missing:
            add(symbol, "neutral", "Research gaps", "No current saved record for " + ", ".join(missing) + ".")
        company_domain = newsrooms.get(symbol, "").lower().removeprefix("www.")
        ticker_stories = [
            story for story in stories if symbol in story["tickers"]
            or (company_domain and (story["domain"] == company_domain
                or story["domain"].endswith("." + company_domain)))
        ]
        for story in ticker_stories[:3]:
            add(symbol, "neutral", "Company news",
                f'{story["title"]} ({story["source"] or "saved news"}, {(story["published_at"] or story["first_seen_at"])[:10]}). {story["snippet"]}', story["url"])
        markets = predictions.get("selected", [])
        direct = [market for market in markets if symbol in (market.get("watchlist_matches") or [])
                  or symbol in (market.get("research") or {}).get("tickers", [])]
        themes = [market for market in markets if watch.get("peak") in (market.get("topics") or [])
                  and market not in direct]
        if not direct and not themes:
            add(symbol, "neutral", "Prediction markets",
                "No fresh reviewed market was matched to this ticker or its Three Peaks theme.")
        for market in (direct or themes)[:2]:
            probabilities = market.get("probabilities") or {}
            quoted = ", ".join(f"{outcome}: {value:.0%}" for outcome, value in probabilities.items()
                               if isinstance(value, (int, float)) and 0 <= value <= 1)
            changes = (market.get("changes_pp") or {}).get("1", {})
            movement = ", ".join(f"{outcome}: {value:+.1f} points in 24 hours" for outcome, value in changes.items()
                                 if isinstance(value, (int, float)))
            timing = f' Event ends {market["end_date"][:10]}.' if market.get("end_date") else ""
            add(symbol, "neutral", "Prediction market" if direct else "Prediction market theme",
                f'{market["title"]} ({market["provider"]}, {(market.get("snapshot_as_of") or "")[:10]}). '
                f'{quoted + ". " if quoted else ""}{movement + ". " if movement else ""}'
                f'Market expectations are uncertain and can change.{timing}')
            if direct:
                review = market.get("research") or {}
                if review.get("opportunity"):
                    add(symbol, "positive", "Prediction research: potential upside",
                        "From the saved scenario review: " + review["opportunity"])
                if review.get("risk"):
                    add(symbol, "negative", "Prediction research: potential risk",
                        "From the saved scenario review: " + review["risk"])
                if review.get("confirmation"):
                    add(symbol, "neutral", "Prediction research: what to watch",
                        review["confirmation"])

    for peak, name in (("AI/I", "AI and infrastructure"), ("EFM/I", "Energy and infrastructure"),
                       ("DS/I", "Defense and security"), ("Cross-Peak", "Cross-Peak")):
        story = next((entry for entry in stories if entry["peak"] == peak), None)
        if story:
            add("", "neutral", name, f'{story["title"]} ({story["source"] or "saved news"}, '
                f'{(story["published_at"] or story["first_seen_at"])[:10]}). {story["snippet"]}', story["url"])
    return points
