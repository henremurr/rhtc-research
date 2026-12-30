"""Local news matching against the SEC issuer directory."""
import html
import json
import os
import re
import tempfile
from collections import defaultdict
from functools import lru_cache

BRANDS = {
    "google": "GOOGL", "youtube": "GOOGL", "waymo": "GOOGL",
    "amazon web services": "AMZN", "aws": "AMZN", "whole foods market": "AMZN",
    "instagram": "META", "whatsapp": "META", "facebook": "META",
    "linkedin": "MSFT", "github": "MSFT", "tsmc": "TSM", "ibm": "IBM",
    "ge aerospace": "GE", "nvidia": "NVDA", "cloudflare": "NET",
}
TOKEN = re.compile(r"[a-z0-9]+")
QUALIFIED = re.compile(r"(\$|\b(?:NASDAQ|NYSE(?:\s+AMERICAN)?|AMEX)\s*:\s*)([A-Z][A-Z0-9]*(?:[.-][A-Z])?)\b", re.I)
SUFFIXES = set("inc incorporated corp corporation co company ltd limited plc llc holdings group".split())


def cache_path():
    from .news import db_path
    return db_path().with_name("news-issuers.json")


def save_index(raw):
    rows = {r["ticker"]: r["title"] for r in raw.values() if r.get("title") and r.get("ticker")}
    if not rows:
        return
    path = cache_path()
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(rows, f)
    os.replace(f.name, path)


def directory():
    path = cache_path()
    try:
        return load(path, path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return Directory({})


@lru_cache(maxsize=2)
def load(path, version):
    return Directory(json.loads(path.read_text()))


class Directory:
    def __init__(self, rows):
        self.rows = rows
        self.names = defaultdict(set)
        self.exact = set()
        for symbol, title in rows.items():
            words = TOKEN.findall(title.lower())
            if len(words) >= 2 and words[-1] in SUFFIXES:
                self.exact.add(tuple(words))
            while words:
                self.names[tuple(words)].add(symbol)
                if words[-1] not in SUFFIXES:
                    break
                words.pop()
        for alias, symbol in BRANDS.items():
            key = tuple(alias.split())
            self.names[key] = {symbol}
            self.exact.add(key)

        self.lengths = defaultdict(set)
        for key in self.names:
            self.lengths[key[0]].add(len(key))
        self.lengths = {k: sorted(v, reverse=True) for k, v in self.lengths.items()}

    def match(self, row, review=False):
        found = {}
        if row["source"] == "usaspending.gov":
            return found
        for field in ("title", "snippet"):
            text = html.unescape(row[field] or "")
            for m in QUALIFIED.finditer(text):
                symbol = m[2].upper().replace(".", "-")
                if symbol in self.rows or (m[1] != "$" and len(symbol) <= 5 and not self.rows):
                    found[symbol] = m[0]
            words = TOKEN.findall(text.lower())
            for i, word in enumerate(words):
                for n in self.lengths.get(word, ()):
                    if i+n > len(words):
                        continue
                    key = tuple(words[i:i+n])
                    symbols = self.names.get(key)
                    if not symbols or len(symbols) != 1:
                        continue
                    if key not in self.exact and (not review or (n == 1 and len(word) < 5)):
                        continue
                    found.setdefault(next(iter(symbols)), " ".join(key))
                    break
        return found
