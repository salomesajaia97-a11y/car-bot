import datetime as dt
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
SEEN_FILE = os.path.join(HERE, "seen.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


# ----------------------------------------------------------------- helpers
def first(d, *keys, default=None):
    """Return the first non-empty value among several possible field names."""
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return default


def to_num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"[\d,]+(\.\d+)?", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def engine_cc(text):
    """'1.6L 4' -> 1600 ; '1580' -> 1580"""
    if not text:
        return None
    s = str(text)
    m = re.search(r"(\d\.\d)\s*L", s, re.I)
    if m:
        return int(float(m.group(1)) * 1000)
    n = to_num(s)
    if n and 600 < n < 8000:
        return int(n)
    if n and 0.6 < n < 8:
        return int(n * 1000)
    return None


# ------------------------------------------------------------ normalizing
def normalize(raw, source):
    """Map Copart-internal keys and typical Apify keys to one shape."""
    title = first(raw, "title", "ld", "name", "vehicleTitle", default="")
    make = first(raw, "make", "mkn", default="")
    model = first(raw, "model", "lm", "lmg", "modelGroup", default="")
    year = to_num(first(raw, "year", "lcy", "modelYear"))
    lot = str(first(raw, "lotNumber", "lot_number", "ln", "lot", "stockNumber",
                    "stock_number", "id", default=""))
    url = first(raw, "url", "lotUrl", "lot_url", "link", "detailUrl")
    if not url and source.startswith("copart") and lot:
        url = f"https://www.copart.com/lot/{lot}"
    return {
        "source": source,
        "lot": lot,
        "title": title or f"{int(year) if year else ''} {make} {model}".strip(),
        "make": str(make),
        "model": str(model),
        "year": int(year) if year else None,
        "damage": str(first(raw, "primaryDamage", "primary_damage", "dd", "damage",
                            "damageDescription", default="")),
        "damage2": str(first(raw, "secondaryDamage", "secondary_damage", "sdd", default="")),
        "condition":
