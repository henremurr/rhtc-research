"""Build evidence-backed tracker drafts and retain review decisions."""

from datetime import date, timedelta
from hashlib import sha256
import re

CATALYST = re.compile(
    r"\b(?:award(?:s|ed)?|contract(?:s|ed)?|permit(?:s|ted)?|licen[cs](?:e|es|ed|ing)|"
    r"approval|financing|construction|commissioning|launch(?:es|ed)?|qualification|"
    r"shipment(?:s)?|production|deployment|guidance|backlog)\b", re.I
)
CALENDAR_CATALYST = re.compile(
    r"\b(?:GTC|keynote|export controls?|rulemaking|spectrum auction|interconnection|capacity auction)\b", re.I
)
CALENDAR_SCHEDULED = frozenset({"scheduled", "tentative", "reported"})


CATALYST_EVIDENCE = (
    (re.compile(r"permit|licen[cs]|approval", re.I),
     "The responsible agency publishes a decision that identifies the project, approval scope, and effective date.",
     "A filing shows a delay, denial, or conditions that prevent the next scheduled milestone."),
    (re.compile(r"award|contract|backlog", re.I),
     "A customer notice or company filing identifies the award, funded scope, or booking and delivery schedule.",
     "The scope is reduced, award funding is delayed, or the order is excluded from reported backlog."),
    (re.compile(r"production|shipment|qualification|launch|commissioning|deployment|construction", re.I),
     "A company or customer update confirms completion or delivery and names the next scheduled milestone.",
     "A documented schedule change, failed qualification, or lower delivered volume pushes the milestone out."),
    (re.compile(r"financing|guidance", re.I),
     "A filing or earnings release provides the amount, commitments, timing, and relevant assumptions.",
     "The company revises its assumptions, reduces guidance, or reports a funding gap."),
)


def proposals(positions, rules, changes, today):
    from .dashboard_review import ALL, PEAKS, Rule, label, parse_stamp, strike_price

    def draft(key, reason, **fields):
        return {"id": sha256(key.encode()).hexdigest(), "reason": reason,
                "rule": Rule(**fields).model_dump(mode="json")}

    def active(rule, ticker, account):
        return rule["ticker"] == ticker and rule["account"] in {ALL, account} and rule["status"] == "Watching"

    items = {}
    for row in positions:
        ticker, peak, account = row["ticker"], row["peak"], label(row["account"])
        if peak not in PEAKS or any(active(rule, ticker, account) and rule["capture"] for rule in rules):
            continue
        calls = [call for call in row["saved_calls"] if parse_stamp(call["expiry"])
                 and call["expiry"][:10] >= today.isoformat() and (call["saved_premium"] or 0) > 0
                 and call["contracts"] and strike_price(call["strike"])]
        if not calls:
            continue
        expiry = min(call["expiry"][:10] for call in calls)
        item = draft(f"capture:{account}:{ticker}", "A recorded open call has an opening premium. The saved Long Game plan uses 75% as a review point.",
                     title=f"Review {ticker} covered calls at 75% premium capture", ticker=ticker, peak=peak,
                     account=account, window="While eligible calls are open", due=expiry, capture=75,
                     confirms="An exact-contract closing ask implies at least 75% capture of the saved opening premium.",
                     weakens="The quote is stale or illiquid, or the estimated close or roll cost materially changes the economics.",
                     source="/options/long-game-report")
        items[item["id"]] = item

    for change in changes:
        if (change.get("kind") != "news" or change["peak"] not in PEAKS
                or len(change["tickers"]) != 1 or not CATALYST.search(change["title"])
                or not change["url"].startswith(("https://", "http://"))):
            continue
        ticker = change["tickers"][0]
        headline = " ".join(change["title"].split())
        title = f"Follow up on {headline}"[:160]
        if any(rule["ticker"] == ticker and (rule["title"] == title or rule["source"] == change["url"]) for rule in rules):
            continue
        event_key = " ".join(re.findall(r"\w+", headline.casefold()))
        confirms, weakens = next((positive, negative) for pattern, positive, negative in CATALYST_EVIDENCE
                                  if pattern.search(headline))
        item = draft(f"news:{ticker}:{event_key}", change["why"][:280] or f"Saved reporting from {change['source']}.",
                     title=title, ticker=ticker, peak=change["peak"], account=ALL,
                     window="Timing to verify with the primary source", due=today + timedelta(days=14),
                     confirms=confirms, weakens=weakens,
                     source=change["url"])
        items[item["id"]] = item
        if len(items) >= 24:
            break
    return items


def inbox(db, generated, scope, symbols, rules, today):
    from .dashboard_review import ALL, load, save

    key = "dashboard_suggestions_v1"
    db.execute("BEGIN IMMEDIATE")
    records = load(db, key, {})
    added = False
    for item_id, item in generated.items():
        if item_id not in records:
            # The evidence and proposed fields stay fixed while the draft is pending or deferred.
            records[item_id] = {**item, "decision": "pending", "until": None}
            added = True
        elif (item["rule"]["capture"] or item.get("calendar")) and records[item_id]["decision"] in {"pending", "defer"}:
            record = records[item_id]
            stored = record["rule"]
            if stored["due"] != item["rule"]["due"]:
                stored["due"] = item["rule"]["due"]
                added = True
            if item.get("calendar_event") and record.get("calendar_event") != item["calendar_event"]:
                record["calendar_event"] = item["calendar_event"]
                stored["source"] = item["rule"]["source"]
                added = True
    if added:
        save(db, key, records)
    visible = []
    for item in records.values():
        draft = item["rule"]
        if (draft["capture"] or item.get("calendar")) and not item.get("manual_calendar") and item["id"] not in generated:
            continue
        if scope != ALL and draft["account"] != scope and not (draft["account"] == ALL and draft["ticker"] in symbols):
            continue
        if item["decision"] in {"confirm", "deny", "removed"} or (item["until"] and item["until"] > today.isoformat()):
            continue
        if any(rule["id"] == item["id"] or (not item.get("research") and rule["ticker"] == draft["ticker"] and (
            rule["title"] == draft["title"] or (
                draft["capture"] and rule["capture"] and rule["account"] in {ALL, draft["account"]}
            )
        )) for rule in rules):
            continue
        visible.append(item)
    visible.reverse()
    visible.sort(key=lambda item: (not bool(item.get("research")), item["decision"] != "defer",
                                   not bool(item["rule"]["capture"])))
    return visible[:12]


def resolve(db, item_id, decision, today):
    from .dashboard_review import load, save
    from fastapi import HTTPException

    db.execute("BEGIN IMMEDIATE")
    records = load(db, "dashboard_suggestions_v1", {})
    item = records.get(item_id)
    if not item:
        raise HTTPException(404, "Tracking suggestion is unavailable.")
    if item["decision"] in {"confirm", "deny", "removed"}:
        if item["decision"] == decision:
            return item
        raise HTTPException(409, "This suggestion has already been reviewed.")
    if decision == "confirm":
        calendar_event = item.get("calendar_event")
        if calendar_event:
            from .strategic_calendar import KEY, records as calendar_records

            current = next((event for event in calendar_records(load(db, KEY, {}))
                            if event.get("feed") == calendar_event["feed"]
                            and event.get("uid") == calendar_event["source_uid"]), None)
            if (not current or current.get("status") not in CALENDAR_SCHEDULED
                    or current.get("date") != item["rule"]["due"]
                    or not today.isoformat() <= current["date"] <= (today + timedelta(days=30)).isoformat()):
                raise HTTPException(409, "The catalyst schedule changed. Refresh the dashboard before confirming.")
        rules = load(db, "dashboard_rules_v1", {})
        if item_id not in rules and len(rules) >= 100:
            raise HTTPException(409, "The thesis tracker allows up to 100 entries.")
        draft = dict(item["rule"])
        due = draft["due"]
        if due and date.fromisoformat(due) < today:
            draft["due"] = today.isoformat()
        if item.get("research") or not any(
            rule["ticker"] == draft["ticker"] and rule["account"] == draft["account"]
            and rule["title"] == draft["title"] for rule in rules.values()
        ):
            rules[item_id] = {"id": item_id, **draft}
            if item.get("research"):
                rules[item_id]["research"] = item["research"]
            if calendar_event:
                rules[item_id]["calendar_event"] = calendar_event
            save(db, "dashboard_rules_v1", rules)
    item["decision"] = decision
    item["until"] = (today + timedelta(days=7)).isoformat() if decision == "defer" else None
    save(db, "dashboard_suggestions_v1", records)
    return item


def add_from_research(db, data, watchlist, today):
    from fastapi import HTTPException
    from .dashboard_review import ALL, PEAKS, Rule, load, safe_url, save, tracked_rows

    text = " ".join(data.text.split())
    if not text:
        raise HTTPException(422, "The research item is empty.")
    account = data.context.account if data.context else ALL
    key = sha256(f"research:{account}:{text.casefold()}".encode()).hexdigest()
    by_ticker = {row["symbol"]: row["peak"] for row in tracked_rows(watchlist, account)}
    words = set(re.findall(r"(?<![\w.])[A-Z][A-Z0-9.\-]{0,9}\b", text))
    matches = words & by_ticker.keys()
    if not matches and data.context:
        matches = set(data.context.tickers) & by_ticker.keys()
    peaks = {by_ticker[ticker] for ticker in matches}
    peak = next(iter(peaks)) if len(peaks) == 1 and peaks <= set(PEAKS) else "Cross-Peak"
    ticker = next(iter(matches)) if len(matches) == 1 else ""
    sources = list({url: {"title": source.title, "url": url} for source in data.sources
                    if (url := safe_url(source.url))}.values())
    short_heading, separator, _ = text.partition(":")
    title = short_heading if separator and 8 <= len(short_heading) <= 90 else text
    if len(title) > 160:
        title = title[:157].rsplit(" ", 1)[0] + "…"
    rule = Rule(account=account, ticker=ticker, peak=peak, title=title,
                window="Timing from the research item", due=today + timedelta(days=14),
                confirms=text[:400], weakens="New evidence contradicts the signal, changes its timing, or reduces its relevance.",
                source=sources[0]["url"] if sources else "").model_dump(mode="json")
    db.execute("BEGIN IMMEDIATE")
    records = load(db, "dashboard_suggestions_v1", {})
    if key not in records:
        records[key] = {"id": key, "reason": "Added from Ask Three Peaks", "rule": rule,
                        "research": {"text": text, "sources": sources, "tickers": sorted(matches)},
                        "decision": "pending", "until": None}
        save(db, "dashboard_suggestions_v1", records)
    return {"id": key, "decision": records[key]["decision"]}


def calendar_key(event, account):
    source = event.get("source_uid") or event["id"]
    return sha256(f"calendar:{account}:{event.get('feed')}:{source}".encode()).hexdigest()


def add_calendar_suggestion(db, event, account):
    from .dashboard_review import Rule, load, safe_url, save

    key = calendar_key(event, account)
    source = safe_url(event.get("source"))
    title = event["title"]
    rule = Rule(account=account, ticker=event["ticker"], peak=event["peak"],
                title=("Monitor " + title)[:160], due=event["date"],
                source=source or "", window="Calendar date; subject to revision",
                confirms="Review the authoritative source for a material outcome.",
                weakens="The schedule changes or the event becomes irrelevant.").model_dump(mode="json")
    db.execute("BEGIN IMMEDIATE")
    records = load(db, "dashboard_suggestions_v1", {})
    item = records.setdefault(key, {"id": key, "rule": rule, "decision": "pending", "until": None})
    if item["decision"] in {"pending", "defer"}:
        item.update(manual_calendar=True, reason="Added from Strategic Catalyst Calendar")
        item["research"] = {"text": title, "tickers": [event["ticker"]] if event["ticker"] else [],
                            "sources": [{"title": title, "url": source}] if source else []}
        save(db, "dashboard_suggestions_v1", records)
    return {"id": key, "decision": item["decision"]}


def calendar_proposals(events, today, account, *, rules=()):
    """Draft reviews of near-term official events with holdings exposure."""
    from .dashboard_review import ALL, Rule, safe_url

    items = {}
    for event in events:
        if event.get("category") not in {"AI/I", "EFM/I", "DS/I"}:
            continue
        if event.get("status") not in CALENDAR_SCHEDULED:
            continue
        source = safe_url(event.get("source"))
        if not source.startswith("https://"):
            continue
        try:
            due = date.fromisoformat(event.get("date", ""))
        except (TypeError, ValueError):
            continue
        if not today <= due <= today + timedelta(days=30):
            continue
        title = event["title"]
        if (not event.get("exposure", {}).get("holdings")
                or not (CATALYST.search(title) or CALENDAR_CATALYST.search(title))):
            continue
        ticker = event.get("ticker") or ""
        rule_title = ("Monitor " + title)[:160]
        feed, source_uid = event.get("feed"), event.get("source_uid")
        key = calendar_key(event, account)
        if any(rule["account"] in {ALL, account} and (
                rule.get("id") == key or (rule["ticker"] == ticker and rule["title"] == rule_title)
        ) for rule in rules):
            continue
        rule = Rule(title=rule_title, ticker=ticker,
                    account=account, peak=event["category"], due=due,
                    window="Published calendar date; subject to revision",
                    confirms="Primary source verifies the event occurred and identifies a consequential outcome.",
                    weakens="Official notice changes the schedule, cancels the event, or reports no material outcome.",
                    source=source).model_dump(mode="json")
        items[key] = {"id":key,"reason":"Upcoming sourced catalyst with potential holdings exposure; confirm before tracking.",
                      "rule":rule,"calendar":True}
        if feed and source_uid:
            items[key]["calendar_event"] = {"feed": feed, "source_uid": source_uid,
                                             "status": event["status"], "source": source,
                                             "verified_at": event.get("verified_at")}
        if len(items) >= 5:
            break
    return items
