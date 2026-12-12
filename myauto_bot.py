import json, os, sys, time
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode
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
MAX_KM = 180_000
MAX_PRICE_USD = 10_000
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
    year, km, price = _num(item.get("prod_year")), _num(item.get("car_run_km")), _num(item.get("price_usd"))
    if year is not None and year
