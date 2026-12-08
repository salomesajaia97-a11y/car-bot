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
        "condition": str(first(raw, "condition", "runAndDrive", "run_and_drive", "lcd",
                               "highlights", "startCode", "start_code", default="")),
        "title_type": str(first(raw, "titleType", "title_type", "td", "saleDocument",
                                default="")),
        "fuel": str(first(raw, "fuelType", "fuel_type", "ft", "fuel", default="")),
        "engine_cc": engine_cc(first(raw, "engine", "engineSize", "egn", "engine_size")),
        "drive_side": str(first(raw, "steering", "driveSide", "drive_side", default="")),
        "bid": to_num(first(raw, "currentBid", "current_bid", "hb", "highBid", "bid",
                            "currentBidUSD")) or 0.0,
        "buy_now": to_num(first(raw, "buyItNowPrice", "buy_it_now", "bnp", "buyNowPrice")),
        "odometer": to_num(first(raw, "odometer", "orr", "mileage")),
        "location": str(first(raw, "location", "yn", "yardName", "branch", "city",
                              default="")),
        "sale_date": first(raw, "saleDate", "sale_date", "ad", "auctionDate"),
        "url": url,
        "airbags": str(first(raw, "airbags", "airbag", default="")),
        "raw_text": json.dumps(raw, ensure_ascii=False).lower(),
    }


# ---------------------------------------------------------------- filters
def is_hybrid(c):
    text = f"{c['fuel']} {c['title']} {c['model']}".lower()
    if "hybrid" in text or re.search(r"\bhev\b", text):
        return True
    return False


def bad_damage(c):
    text = f"{c['damage']} {c['damage2']} {c['title_type']}".lower()
    for w in CONFIG["exclude_damage_words"]:
        if w in text:
            return w
    if "deploy" in c["airbags"].lower():
        return "airbags deployed"
    return None


def runs_and_drives(c):
    cond = c["condition"].lower()
    if not cond:
        return None  # unknown
    return ("run" in cond and "drive" in cond) or cond in ("true", "yes")


def right_hand(c):
    return "right" in c["drive_side"].lower() or "rhd" in c["drive_side"].lower()


# ------------------------------------------------------------ cost model
def auction_fee(price):
    for limit, fee in CONFIG["costs"]["auction_fee_table_usd"]:
        if price <= limit:
            return fee
    return CONFIG["costs"]["auction_fee_table_usd"][-1][1]


def customs_usd(c):
    k = CONFIG["costs"]
    cc = c["engine_cc"] or k["default_engine_cc"]
    age = dt.date.today().year - (c["year"] or 0)
    if age <= 6:
        rate = k["excise_gel_per_cc_0_6_years"]
        if not right_hand(c):
            rate *= (1 - k["hybrid_excise_discount"])
    else:
        rate = k["excise_gel_per_cc_over_6_years"]
    return cc * rate / k["gel_per_usd"] + k["customs_fees_usd"]


def costs(c):
    k = CONFIG["costs"]
    fixed = k["us_inland_and_ocean_usd"] + k["repair_reserve_usd"] + customs_usd(c)
    budget = CONFIG["budget_usd"]
    # highest bid that still keeps total <= budget
    max_bid = 0
    for b in range(0, budget, 50):
        if b + auction_fee(b) + fixed <= budget:
            max_bid = b
    price = c["bid"]
    total_now = price + auction_fee(price) + fixed
    return {"fixed": fixed, "customs": customs_usd(c), "max_bid": max_bid,
            "total_now": total_now}


def check(c):
    """Return (ok, reason)."""
    if not c["year"] or c["year"] < CONFIG["min_year"]:
        return False, "year"
    if not is_hybrid(c):
        return False, "not hybrid"
    if right_hand(c):
        return False, "right-hand drive"
    bd = bad_damage(c)
    if bd:
        return False, f"damage: {bd}"
    if CONFIG.get("require_run_and_drive") and runs_and_drives(c) is False:
        return False, "not run&drive"
    k = costs(c)
    if c["bid"] > k["max_bid"]:
        return False, "over budget"
    return True, ""


# ---------------------------------------------------------------- sources
def copart_direct(query, max_items):
    """Free: Copart's own public search JSON (the one its website uses)."""
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    hdr = {"User-Agent": UA, "Accept": "application/json, text/plain, */*",
           "Accept-Language": "en-US,en;q=0.9"}
    try:  # get session cookies first
        op.open(urllib.request.Request("https://www.copart.com/", headers=hdr),
                timeout=30).read()
    except Exception:
        pass
    out, page, size = [], 0, 100
    while len(out) < max_items:
        body = json.dumps({
            "query": [query],
            "filter": {"YEAR": [f"lot_year:[{CONFIG['min_year']} TO 2030]"]},
            "sort": ["auction_date_type desc", "auction_date_utc asc"],
            "page": page, "size": size, "start": page * size,
            "watchListOnly": False, "freeFormSearch": True,
            "hideImages": False, "defaultSort": False, "specificRowProvided": False,
            "displayName": "", "searchName": "", "backUrl": "",
            "includeTagByField": {}, "rawParams": {},
        }).encode()
        req = urllib.request.Request(
            "https://www.copart.com/public/lots/search-results", data=body,
            headers={**hdr, "Content-Type": "application/json",
                     "Origin": "https://www.copart.com",
                     "Referer": "https://www.copart.com/lotSearchResults"})
        raw = op.open(req, timeout=40).read().decode("utf-8", "replace")
        if raw.lstrip().startswith("<"):
            raise RuntimeError("Copart blocked the request (got HTML, not JSON)")
        data = json.loads(raw)
        content = (((data.get("data") or {}).get("results") or {}).get("content")) or []
        if not content:
            break
        out.extend(content)
        if len(content) < size:
            break
        page += 1
        time.sleep(2)
    return out[:max_items]


def apify(source_cfg, query, max_items):
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN not set")
    inp = json.dumps(source_cfg["input"])
    inp = (inp.replace('"{max_items}"', str(max_items))
              .replace('"{min_year}"', str(CONFIG["min_year"]))
              .replace("{query}", query))
    actor = source_cfg["actor"].replace("/", "~")
    url = (f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
           f"?token={urllib.parse.quote(token)}&timeout=240")
    req = urllib.request.Request(url, data=inp.encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


# --------------------------------------------------------------- telegram
def tg(text):
    token = os.environ["TELEGRAM_TOKEN"]
    chat = os.environ["TELEGRAM_CHAT_ID"]
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "false"}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage",
                           data=data, timeout=30).read()
    time.sleep(1)


def fmt(c):
    k = costs(c)
    src = "Copart" if c["source"].startswith("copart") else "IAAI"
    date = c["sale_date"]
    if isinstance(date, (int, float)) and date > 1e11:
        date = dt.datetime.utcfromtimestamp(date / 1000).strftime("%Y-%m-%d")
    lines = [
        f"🚗 <b>{c['title']}</b>  ({src})",
        f"💥 დაზიანება: {c['damage'] or '?'}" + (f" / {c['damage2']}" if c['damage2'] else ""),
        f"🔑 მდგომარეობა: {c['condition'] or '?'}",
        f"🛣 გარბენი: {int(c['odometer']):,} mi" if c["odometer"] else None,
        f"📍 {c['location']}" if c["location"] else None,
        f"📅 აუქციონი: {date}" if date else None,
        f"💵 მიმდინარე ფსონი: ${int(c['bid']):,}",
        f"🎯 <b>მაქს. ფსონი ბიუჯეტში: ${k['max_bid']:,}</b>",
        f"🧾 სრული ფასი ახლანდელი ფსონით: ~${int(k['total_now']):,}"
        f"  (განბაჟება ~${int(k['customs']):,})",
        f"🔗 {c['url']}" if c["url"] else None,
    ]
    return "\n".join(l for l in lines if l)


# ------------------------------------------------------------------- main
def main():
    seen = set(json.load(open(SEEN_FILE))) if os.path.exists(SEEN_FILE) else set()
    found, errors, stats = [], [], {}
    for name, scfg in CONFIG["sources"].items():
        if not scfg.get("enabled"):
            continue
        for q in CONFIG["searches"]:
            try:
                if name == "copart_direct":
                    items = copart_direct(q, CONFIG["max_items_per_search"])
                else:
                    items = apify(scfg, q, CONFIG["max_items_per_search"])
            except Exception as e:
                errors.append(f"{name} / {q}: {e}")
                continue
            for raw in items:
                c = normalize(raw, name)
                ok, why = check(c)
                stats[why or "OK"] = stats.get(why or "OK", 0) + 1
                key = f"{name}:{c['lot']}"
                if ok and c["lot"] and key not in seen:
                    seen.add(key)
                    found.append(c)
            time.sleep(3)

    print("stats:", stats)
    if errors:
        print("errors:", *errors, sep="\n  ")

    found.sort(key=lambda c: costs(c)["total_now"])
    for c in found:
        tg(fmt(c))

    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    if errors and not stats and (manual or dt.datetime.utcnow().hour == 8):
        tg("⚠️ ბოტი ვერ იღებს მონაცემებს:\n" + "\n".join(errors[:5])[:3000])
    elif manual and not found:
        tg(f"✅ ბოტი მუშაობს. შემოწმდა {sum(stats.values())} ლოტი, "
           f"ახალი შესაფერისი ახლა არ არის.")

    json.dump(sorted(seen), open(SEEN_FILE, "w"), indent=0)
    print(f"sent {len(found)} new lots")


if __name__ == "__main__":
    main()
