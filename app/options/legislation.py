"""Legislative intelligence from stored official GovInfo publications.

Grouping identifies a measure, never an inferred vote, enactment, funding or
beneficiary. No network or model calls; following a measure is a local preference.
"""
from datetime import timedelta
import json
import re

BILL_TYPES = {
    "hr": ("H.R.", "house-bill"), "s": ("S.", "senate-bill"),
    "hjres": ("H.J.Res.", "house-joint-resolution"), "sjres": ("S.J.Res.", "senate-joint-resolution"),
    "hconres": ("H.Con.Res.", "house-concurrent-resolution"), "sconres": ("S.Con.Res.", "senate-concurrent-resolution"),
    "hres": ("H.Res.", "house-resolution"), "sres": ("S.Res.", "senate-resolution"),
}
BILL = re.compile(r"BILLS-(\d{1,3})(" + "|".join(BILL_TYPES) + r")(\d{1,7})[a-z]+", re.I)
LAW = re.compile(r"PLAW-(\d{1,3})publ(\d{1,7})", re.I)
FOCUSES = {
    "Appropriations / budget": r"\b(?:appropriations?|budget|continuing resolution|supplemental funding)\b",
    "Authorization / industrial policy": r"\b(?:authorization|authorizing|CHIPS act|defense production act|industrial policy)\b",
    "Regulation / permitting": r"\b(?:regulat\w*|licens\w*|permitting|export controls?|proposed rule|final rule)\b",
    "Supply chain / procurement": r"\b(?:procurement|acquisition|supply chains?|domestic manufacturing|domestic production|critical minerals?)\b",
    "Research / infrastructure": r"\b(?:research|demonstration|infrastructure|modernization|deployment)\b",
}
COLLECTION_KINDS = {"BILLS": "Bill / resolution", "PLAW": "Law publication", "FR": "Regulatory publication",
                    "CRPT": "Committee report", "CHRG": "Hearing", "CPD": "Presidential document", "BUDGET": "Budget document"}
ROW_LIMIT = 5000
PAGE_SIZE = 30


def identity(doc):
    package = doc["package"]
    if doc["collection"] == "BILLS" and (m := BILL.fullmatch(package)):
        congress, typ, number = m.groups()
        typ = typ.lower()
        label, slug = BILL_TYPES[typ]
        n = int(congress)
        suffix = "th" if 11 <= n % 100 <= 13 else {1:"st", 2:"nd", 3:"rd"}.get(n % 10, "th")
        return (f"bill:{congress}:{typ}:{number}", f"{label} {number} · Congress {congress}",
                f"https://www.congress.gov/bill/{congress}{suffix}-congress/{slug}/{number}")
    if doc["collection"] == "PLAW" and (m := LAW.fullmatch(package)):
        congress, number = m.groups()
        return (f"law:{congress}:{number}", f"Public Law {congress}-{number}", "")
    return ("document:" + doc["url"], package + (" / " + doc["granule"] if doc.get("granule") else ""), "")


def load_view(c, today, matcher, *, days=90, peak="", kind="", focus="", stage="", ticker="", q="", followed=False, page=1):
    """Filter measure groups, keeping all available versions in each returned history."""
    rows = c.execute("""SELECT d.metadata FROM govinfo_documents d JOIN news_items n ON n.url=d.url
        WHERE NOT EXISTS (SELECT 1 FROM permanently_deleted_news p WHERE p.url=d.url)
        ORDER BY n.published_at DESC,d.url LIMIT ?""", (ROW_LIMIT + 1,)).fetchall()
    follows = {r[0] for r in c.execute("SELECT measure_id FROM govinfo_legislative_follow")}
    groups = {}
    for row in rows[:ROW_LIMIT]:
        doc = json.loads(row[0])
        key, label, congress_url = identity(doc)
        group = groups.setdefault(key, dict(id=key, label=label, congress_url=congress_url,
                kind=COLLECTION_KINDS.get(doc["collection"], "Government document"), versions=[],
                peaks=set(), focus=set(), tickers=set(), followed=key in follows))
        body = doc["title"] + " " + doc.get("excerpt", "")
        tags = [tag for tag, pattern in FOCUSES.items() if re.search(pattern, body, re.I)]
        # Only topic tags, not legislative findings. A ticker is a text match, never an award.
        tickers = matcher({"title":doc["title"], "snippet":doc.get("excerpt", "")}, "")
        doc_stage = doc["stage"]
        if doc["collection"] == "PLAW" and not LAW.fullmatch(doc["package"]):
            doc_stage = "Law publication; public-law status requires verification"
        group["versions"].append(dict(title=doc["title"], url=doc["url"], published_at=doc["published_at"],
                modified=doc["modified"], stage=doc_stage, dates=doc.get("dates", []), tickers=tickers))
        group["peaks"].add(doc["peak"])
        group["focus"].update(tags)
        group["tickers"].update(tickers)
    cutoff = (today - timedelta(days=days-1)).isoformat() if days else ""
    q = q.casefold().strip()
    q_compact = re.sub(r"[^a-z0-9]", "", q)
    stages = set()
    result = []
    for g in groups.values():
        g["versions"].sort(key=lambda v:(v["published_at"],v["url"]), reverse=True)
        latest = g["versions"][0]
        g["latest_date"] = latest["published_at"]
        g["latest_title"] = latest["title"]
        # Multiple versions published the same day have no known intra-day order.
        g["latest_stages"] = sorted({v["stage"] for v in g["versions"] if v["published_at"] == g["latest_date"]})
        stages.update(g["latest_stages"])
        for field in ("peaks", "focus", "tickers"):
            g[field] = sorted(g[field])
        if cutoff and g["latest_date"] < cutoff or followed and not g["followed"]:
            continue
        if (peak and peak not in g["peaks"] or kind and kind != g["kind"] or focus and focus not in g["focus"]
                or stage and stage not in g["latest_stages"] or ticker and ticker not in g["tickers"]):
            continue
        if q and not (any(q in v.casefold() for v in [g["label"],g["id"],*g["tickers"],*[v["title"] for v in g["versions"]]])
                      or (q_compact and q_compact in re.sub(r"[^a-z0-9]", "", g["label"].casefold()))):
            continue
        g["version_count"] = len(g["versions"])
        result.append(g)
    result.sort(key=lambda g:(g["followed"],g["latest_date"],g["id"]),reverse=True)
    start=(page-1)*PAGE_SIZE
    return {"measures": result[start:start+PAGE_SIZE], "total":len(result), "page":page,
            "page_size":PAGE_SIZE, "followed_count":sum(g["followed"] for g in groups.values()), "bounded":len(rows)>ROW_LIMIT,
            "stored_documents":min(len(rows),ROW_LIMIT), "focuses":list(FOCUSES), "kinds":list(COLLECTION_KINDS.values()), "stages":sorted(stages)}


def set_followed(c, key, followed, stamp):
    if not followed:
        c.execute("DELETE FROM govinfo_legislative_follow WHERE measure_id=?", (key,))
        return True
    # Never allow invented IDs. Check the bounded existing evidence, not arbitrary user URLs.
    rows = c.execute("""SELECT d.metadata FROM govinfo_documents d JOIN news_items n ON n.url=d.url
        WHERE NOT EXISTS (SELECT 1 FROM permanently_deleted_news p WHERE p.url=d.url)
        ORDER BY n.published_at DESC,d.url LIMIT ?""", (ROW_LIMIT,))
    if not any(identity(json.loads(row[0]))[0] == key for row in rows):
        return False
    c.execute("INSERT OR IGNORE INTO govinfo_legislative_follow VALUES(?,?)", (key, stamp))
    return True
