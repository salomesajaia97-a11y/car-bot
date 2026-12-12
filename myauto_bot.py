import json, os, sys, time
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode
from operator import lt, gt
import requests

ROOT = Path(__file__).parent
SEARCHES_FILE = ROOT / "searches.txt"
SEEN_FILE = ROOT / "myauto_seen.json"
MAX_SEEN = 5000

API = "https://api2.myauto.ge/ka/products"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.myauto.ge",
    "Referer": "https://www.myauto.ge/",
}

MIN_YEAR = 2017
MAX_KM = 180000
MAX_PRICE_USD = 10000
HYBRID_FUEL_ID = "6"
STAR_WORDS = ("niro", "ნირო")
STAR_MODEL_IDS = {"2139"}

TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

PARAM_MAP = {
    "vehicleType": "TypeID", "bargainType": "ForRent", "mansNModels": "Mans",
    "yearFrom": "ProdYearFrom", "yearTo": "ProdYearTo",
    "priceFrom": "PriceFrom", "priceTo": "PriceTo", "currId": "CurrencyID",
    "mileageFrom": "MileageFrom", "mileageTo": "MileageTo", "mileageType": "MileageType",
    "fuelTypes": "FuelTypes", "locations": "Locs", "customs": "Customs",
}
PAGES = 3


def load_searches():
    lines = SEARCHES_FILE.read_text(encoding="utf-8").splitlines()
    return [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]


def load_seen():
    if SEEN_FILE.exists():
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    return None


def save_seen(ids):
    SEEN_FILE.write_text(json.dumps(ids[-MAX_SEEN:]), encoding="utf-8")


def fetch(search_url):
    site = dict(parse_qsl(urlsplit(search_url).query))
    params = {PARAM_MAP.get(k, k): v for k, v in site.items()
              if k not in ("page", "layoutId", "mansByIds", "modelsByIds") and v != ""}
    params["SortOrder"] = "1"
    items = []
    for page in range(1, PAGES + 1):
        params["Page"] = str(page)
        r = requests.get(f"{API}?{urlencode(params)}", headers=HEADERS, timeout=30)
        r.raise_for_status()
        data = r.json()
        got = (data.get("data") or {}).get("items") if isinstance(data.get("data"), dict) else None
        if got is None:
            got = data.get("items") or []
        if not got:
            if page == 1:
                print("No items. Response keys:", list(data.keys()))
            break
        items.extend(got)
        time.sleep(1)
    return items


def car_id(item):
    return str(item.get("car_id") or item.get("id") or "")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def passes(item):
    year = _num(item.get("prod_year"))
    km = _num(item.get("car_run_km"))
    price = _num(item.get("price_usd"))
    if year is not None and lt(year, MIN_YEAR):
        return False
    if km is not None and gt(km, MAX_KM):
        return False
    if price and gt(price, MAX_PRICE_USD):
        return False
    fuel = item.get("fuel_type_id")
    if fuel is not None and str(fuel) != HYBRID_FUEL_ID:
        return False
    if item.get("customs_passed") is False:
        return False
    return True


def describe(item):
    year = item.get("prod_year", "")
    name = (item.get("car_model") or item.get("model_name")
            or ("Kia Niro" if str(item.get("model_id")) == "2139" else "ჰიბრიდი"))
    price = item.get("price_usd") or item.get("price_value") or item.get("price")
    km = item.get("car_run_km")
    customs = item.get("customs_passed")
    is_star = (str(item.get("model_id")) in STAR_MODEL_IDS
               or any(w in json.dumps(item, ensure_ascii=False).lower() for w in STAR_WORDS))
    star = "⭐ " if is_star else ""
    lines = [f"{star}🚗 {year} {name}".strip()]
    if price:
        lines.append(f"💵 ${int(float(price)):,}")
    if km is not None:
        lines.append(f"🛣 {int(km):,} კმ")
    if customs is not None:
        lines.append("✅ განბაჟებული" if customs else "⚠️ განუბაჟებელი")
    lines.append(f"🔗 https://www.myauto.ge/ka/pr/{car_id(item)}")
    return "\n".join(lines)


def photo_url(item):
    photo, ver = item.get("photo"), item.get("photo_ver")
    if not photo:
        return None
    url = f"https://static.my.ge/myauto/photos/{photo}/large/{car_id(item)}_1.jpg"
    return f"{url}?v={ver}" if ver else url


def send(text, photo=None):
    base = f"https://api.telegram.org/bot{TOKEN}"
    if photo:
        r = requests.post(f"{base}/sendPhoto",
                          data={"chat_id": CHAT_ID, "photo": photo, "caption": text}, timeout=30)
        if r.ok:
            return
    requests.post(f"{base}/sendMessage",
                  data={"chat_id": CHAT_ID, "text": text}, timeout=30).raise_for_status()


def main():
    if not TOKEN or not CHAT_ID:
        sys.exit("Set TELEGRAM_TOKEN and TELEGRAM_CHAT_ID")
    seen = load_seen()
    first_run = seen is None
    seen = seen or []
    seen_set = set(seen)
    new_items = []
    for url in load_searches():
        try:
            for item in fetch(url):
                cid = car_id(item)
                if cid and cid not in seen_set and passes(item):
                    seen_set.add(cid)
                    seen.append(cid)
                    new_items.append(item)
        except Exception as e:
            print(f"Search failed: {url}\n{e}")
        time.sleep(2)
    if first_run:
        send(f"✅ ბოტი ჩაირთო. ახლა {len(new_items)} განცხადებაა შენს ფილტრებში. "
             "ამიერიდან მხოლოდ ახალ განცხადებებს გამოგიგზავნი.")
    else:
        for item in new_items:
            send(describe(item), photo_url(item))
            time.sleep(1)
    print(f"New: {len(new_items)}")
    save_seen(seen)


if __name__ == "__main__":
    main()
