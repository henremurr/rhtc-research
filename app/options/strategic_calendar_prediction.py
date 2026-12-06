"""Associate completed prediction-market observations with public calendar events."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import logging
from math import isfinite
import re

from .prediction_comparison import canonical, compare, timestamp

KEY = "strategic_catalyst_market_leads_v1"
MAX_AGE = timedelta(hours=12)
HORIZON = timedelta(days=60)
WARNING = (
    "Exchange prices are research leads. Check the contract terms, threshold, and deadline against "
    "the official event. A contract deadline cannot establish the event date or its occurrence. "
    "Exchange agreement is not independent corroboration or a reason to change a score."
)
ASSOCIATION = "Matched event subject and nearby contract deadline; verify resolution terms"
log = logging.getLogger(__name__)
US_SCOPE = re.compile(
    r"\b(?:united states|bureau of labor statistics|bureau of economic analysis|federal reserve|fomc)\b"
    r"|\bu\.s\.(?!\w)",
    re.IGNORECASE,
)


# The official schedule title defines the subject. Apply aliases only to the
# corresponding release type, never to every event in an economic category.
RELEASES = (
    (r"^fomc policy decision", r"\b(?:fed(?:eral reserve)?|fomc)\b.*\b(?:rate|rates|cut|hike|hold|basis points)\b|\b(?:rate cut|rate hike)\b.*\b(?:fed|fomc)\b"),
    (r"^consumer price index", r"\b(?:cpi|consumer price index)\b"),
    (r"^producer price index", r"\b(?:ppi|producer price index)\b"),
    (r"^employment situation", r"\b(?:unemployment rate|nonfarm payrolls?|non-farm payrolls?)\b"),
    (r"^job openings", r"\b(?:jolts|job openings)\b"),
    (r"^gross domestic product", r"\b(?:gdp|gross domestic product)\b"),
    (r"^personal income and outlays", r"\b(?:pce|personal consumption expenditures)\b"),
    (r"^(?:nvidia )?gtc\b", r"\b(?:nvidia gtc|gtc keynote)\b"),
)


def _subject(event):
    title = canonical(event["title"])
    for release, aliases in RELEASES:
        if re.search(release, title):
            return aliases
    if event["category"] not in {"AI/I", "EFM/I", "DS/I"}:
        return None
    # Sector contracts need a named event. Never associate a contract solely
    # on broad topics, ticker mentions, or matching deadlines.
    name = title.split(": ", 1)[-1].strip(" .")
    if len(name.split()) < 3 or len(name) > 120:
        return None
    return r"\b" + re.escape(name) + r"\b"


def _event_key(event):
    value = tuple(event.get(field, "") for field in ("feed", "source", "title", "date"))
    return sha256(repr(value).encode()).hexdigest()


def _eligible(event, today):
    try:
        day = date.fromisoformat(event["date"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        today <= day <= today + HORIZON
        and event.get("status") in {"scheduled", "tentative"}
        and event.get("feed")
        and str(event.get("source", "")).startswith("https://")
    )


def _fresh(value, now):
    stamp = timestamp(value)
    return stamp is not None and timedelta(0) <= now - stamp <= MAX_AGE


def _public_url(row):
    slug = row.get("slug")
    if row["provider"] == "polymarket" and isinstance(slug, str) and re.fullmatch(r"[a-zA-Z0-9-]{1,160}", slug):
        return "https://polymarket.com/market/" + slug
    # Kalshi's hosted market URL also requires the series slug; its ticker alone
    # does not provide a reliable direct URL.
    return None


def _probabilities(values):
    return {
        label: value for label, value in values.items()
        if isinstance(label, str) and 0 < len(label) <= 120
        and isinstance(value, (int, float)) and not isinstance(value, bool)
        and isfinite(value) and 0 <= value <= 1
    }


def _market(row, provider, stamp, now):
    if not _fresh(row.get("observed_at"), now):
        return None
    close = timestamp(row.get("end_date"))
    if close is None or close <= now:
        return None
    rules = row.get("description") or ""
    title = row.get("title") or ""
    values = _probabilities(row.get("probabilities") or {})
    if not values or not rules.strip() or not title.strip():
        return None
    # Expected settlement can be sooner than the exchange's final close date.
    deadline = timestamp(row.get("expected_expiration")) or close
    if deadline <= now:
        return None
    return {
        "id": row["id"], "provider": provider, "title": title, "description": rules,
        "quality": row.get("quality"), "probabilities": values,
        "end_date": row["end_date"], "observed_at": row["observed_at"],
        "snapshot_as_of": stamp, "resolution_source": row.get("resolution_source"),
        "url": _public_url({**row, "provider": provider}), "deadline": deadline,
        "association": ASSOCIATION,
    }


def _display_market(row):
    return {
        key: row[key] for key in (
            "id", "provider", "title", "quality", "probabilities", "end_date",
            "observed_at", "snapshot_as_of", "resolution_source", "url", "association",
        )
    } | {"rules": row["description"][:1600], "expected_resolution_at": row["deadline"].isoformat()}


def _candidate_markets(events, sources, now, excluded):
    candidates = {}
    by_date = defaultdict(list)
    for provider, stamp, rows in sources:
        if not _fresh(stamp, now):
            continue
        for raw in rows:
            if excluded(raw.get("title", "")):
                continue
            market = _market(raw, provider, stamp, now)
            if market:
                by_date[market["deadline"].date()].append(market)
    for event, subject in events:
        day = date.fromisoformat(event["date"])
        eligible = [
            market for offset in range(-1, 5)
            for market in by_date[day + timedelta(days=offset)]
            if subject.search(canonical(market["title"]))
            and (event["category"] != "Macro" or US_SCOPE.search(
                f"{market['title']} {market['description']}"
            ))
        ]
        selected = []
        for provider in ("polymarket", "kalshi"):
            options = sorted((m for m in eligible if m["provider"] == provider), key=lambda m: (
                abs((m["deadline"].date() - day).days),
                m["quality"] != "higher liquidity",
                m["id"],
            ))
            selected.extend(options[:3])
        if selected:
            deadlines = {(market["provider"], market["id"]): market["deadline"] for market in selected}
            candidates[_event_key(event)] = {
                "markets": [_display_market(market) for market in selected],
                # Compare full rules and exact deadline using the shared policy
                # before truncating the rules for display.
                "cross_provider_comparisons": [
                    comparison for comparison in compare(selected)
                    if deadlines["polymarket", comparison["polymarket_id"]]
                    == deadlines["kalshi", comparison["kalshi_id"]]
                ],
            }
    return candidates


def synchronize(connect, now=None):
    """Refresh stored leads from local completed snapshots without network I/O."""
    from . import kalshi_ingestion, prediction_exclusions, prediction_markets
    from .dashboard_review import load, save
    from .strategic_calendar import KEY as CALENDAR_KEY, records

    now = now or datetime.now(timezone.utc)
    with closing(connect()) as db:
        state = load(db, CALENDAR_KEY, {})
        previous = load(db, KEY, {})
    prior_stamp = timestamp(previous.get("generated_at"))
    if prior_stamp is not None and timedelta(0) <= now - prior_stamp < timedelta(minutes=15):
        return len(previous.get("events", {}))

    events = []
    for event in records(state):
        if _eligible(event, now.date()) and (subject := _subject(event)):
            events.append((event, re.compile(subject, re.IGNORECASE)))
    sources = []
    if events:
        search = re.compile("|".join(f"(?:{pattern})" for pattern in sorted({subject.pattern for _, subject in events})),
                            re.IGNORECASE)
        for provider, latest in (
            ("polymarket", prediction_markets.latest),
            ("kalshi", kalshi_ingestion.latest),
        ):
            try:
                scan, rows = latest(search=search)
                if scan and not scan.get("partial"):
                    sources.append((provider, scan["stamp"], rows))
            except Exception:
                log.exception("Calendar prediction snapshot unavailable: %s", provider)
    matches = _candidate_markets(events, sources, now, prediction_exclusions.predicate()) if sources else {}
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = load(db, KEY, {})
        latest_stamp = timestamp(current.get("generated_at"))
        if latest_stamp is None or latest_stamp < now:
            save(db, KEY, {"generated_at": now.isoformat(), "events": matches})
    return len(matches)


def enrich(db, events, now=None):
    """Annotate already-account-scoped events with still-current public leads."""
    from . import prediction_exclusions
    from .dashboard_review import load

    now = now or datetime.now(timezone.utc)
    saved = load(db, KEY, {}).get("events", {})
    if not saved:
        return
    excluded = prediction_exclusions.predicate()
    for event in events:
        if not _eligible(event, now.date()) or not (context := saved.get(_event_key(event))):
            continue
        markets = [
            market for market in context["markets"]
            if _fresh(market["observed_at"], now) and _fresh(market["snapshot_as_of"], now)
            and (timestamp(market["end_date"]) or now) > now
            and (timestamp(market["expected_resolution_at"]) or now) > now
            and not excluded(market["title"])
        ]
        if markets:
            visible = {(market["provider"], market["id"]) for market in markets}
            event["prediction_intelligence"] = {
                "markets": markets,
                "cross_provider_comparisons": [
                    comparison for comparison in context["cross_provider_comparisons"]
                    if ("polymarket", comparison["polymarket_id"]) in visible
                    and ("kalshi", comparison["kalshi_id"]) in visible
                ],
                "warning": WARNING,
            }
