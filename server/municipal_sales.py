"""Read official completed sales for used City of Seattle fleet assets."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import os
import re
import time
from urllib.parse import urlencode

from sources import SourceError, now, read_public


API = "https://data.seattle.gov/resource/y6ef-jf2w.json"
CATALOG = "https://data.seattle.gov/City-Administration/Sold-Fleet-Equipment/y6ef-jf2w"
SOURCE = "City of Seattle Sold Fleet Equipment"
FIELDS = "equip_id,year,make,model,description,sale_price,sale_date,sold_by"
SUMMARY = "count(DISTINCT equip_id) as sale_count,max(sale_date) as latest_sale"
WINDOW_DAYS = 90
RECORD_LIMIT = 4
MAKES = {
    "CASE": ("CASE",), "CAT": ("CAT", "CATE"), "CATERPILLAR": ("CAT", "CATE"),
    "CHEVROLET": ("CHEV", "CHEVROLET"), "CHEVY": ("CHEV", "CHEVROLET"),
    "DODGE": ("DODG", "DODGE"), "FORD": ("FORD",), "FREIGHTLINER": ("FREI", "FRHT", "FRTL"),
    "GMC": ("GMC",), "HONDA": ("HOND", "HONDA"), "INTERNATIONAL": ("INTL", "INTE"),
    "JEEP": ("JEEP",), "JOHN DEERE": ("DEER", "JODE", "JODR"), "KUBOTA": ("KUBO", "KUBOTA"),
    "NISSAN": ("NISS", "NISSAN"), "RAM": ("RAM",), "TOYOTA": ("TOYO", "TOYT", "TOYOTA"),
    "VOLVO": ("VOLV", "VOLVO"),
}
MAKE_NAMES = "|".join(sorted(MAKES, key=len, reverse=True))
KNOWN_WORD_MODELS = {"CAMRY", "CARAVAN", "CHARGER", "CIVIC", "COLORADO", "COROLLA", "ESCAPE", "EXPLORER",
                     "MAVERICK", "ODYSSEY", "PILOT", "PRIUS", "RANGER", "SENTRA", "SIENNA", "SILVERADO",
                     "SUBURBAN", "TACOMA", "TAHOE", "TRANSIT", "TUNDRA", "WRANGLER"}
NAME = re.compile(
    rf"(?:(?:USED|PRE[- ]OWNED) )?(?:(?P<year_before>(?:19|20)\d\d) )?"
    rf"(?P<make>{MAKE_NAMES}) (?P<model>[A-Z\d][A-Z\d-]{{1,15}})"
    rf"(?: (?P<asset>BACKHOE LOADER|EXCAVATOR|FORKLIFT|LOADER|TRACTOR|TRUCK|VAN))?"
    rf"(?: (?P<year_after>(?:19|20)\d\d))?(?: USED)?",
    re.ASCII,
)


def identity(subject):
    """Accept a fleet make and exact model, with optional model year and asset type."""
    if isinstance(subject, dict):
        subject = subject.get("name")
    if not isinstance(subject, str) or "\n" in subject or len(subject) > 90:
        return None
    name = " ".join(subject.strip().upper().split())
    match = NAME.fullmatch(name)
    if not match or match["year_before"] and match["year_after"]:
        return None
    model = match["model"]
    if not any(c.isdigit() for c in model) and model not in KNOWN_WORD_MODELS:
        return None
    return match.groupdict()


def eligible(subject):
    return identity(subject) is not None


def query_url(**parameters):
    return API + "?" + urlencode(parameters)


def fetch(url, deadline):
    def read():
        return read_public(url, redirects=0, json_data=True, limit=30000, until=deadline, socket_timeout=5.5)

    try:
        final, body = read()
    except (TimeoutError, ConnectionResetError):
        if deadline-time.monotonic() < 1:
            raise
        final, body = read()
    if final != url:
        raise SourceError("Seattle's open-data service redirected away from the requested sale record.")
    try:
        rows = json.loads(body)
    except ValueError as exc:
        raise SourceError("Seattle's open-data service did not return valid sale data.") from exc
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise SourceError("Seattle's open-data service did not return the expected sale rows.")
    return rows


def code(value):
    return re.sub(r"[- ]", "", value or "")


def date_value(value):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?)?", value):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            pass
    return None


def amount_value(value):
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() and 0 < amount < 1_000_000_000 and amount == round(amount, 2) else None
    except InvalidOperation:
        return None


def query_scope(item, start, end):
    makes = ",".join(f"'{value}'" for value in MAKES[item["make"]])
    models = ",".join(f"'{value}'" for value in sorted({item["model"], code(item["model"])}))
    filters = [f"make in ({makes})", f"model in ({models})", "sale_price>0", "equip_id is not null",
               f"sale_date>='{start}T00:00:00'", f"sale_date<'{end + timedelta(days=1)}T00:00:00'"]
    if year := item["year_before"] or item["year_after"]:
        filters.append(f"year='{year}'")
    for word in (item["asset"] or "").split():
        filters.append(f"upper(description) like '%{word}%'")
    return " and ".join(filters)


def sale_record(row, item, start, end):
    required = ("equip_id", "year", "make", "model", "description", "sale_date", "sold_by")
    if any(not isinstance(row.get(key), str) or not row[key].strip() for key in required):
        return None
    if not re.fullmatch(r"[0-9]{1,12}", row["equip_id"]) or not re.fullmatch(r"(?:19|20)\d{2}", row["year"]):
        return None
    if row["make"] not in MAKES[item["make"]] or code(row["model"]) != code(item["model"]):
        return None
    if (year := item["year_before"] or item["year_after"]) and row["year"] != year:
        return None
    if not all(re.search(r"\b" + word + r"\b", row["description"].upper()) for word in (item["asset"] or "").split()):
        return None
    sold_date, amount = date_value(row["sale_date"]), amount_value(row.get("sale_price"))
    return (sold_date, amount) if sold_date and start <= sold_date <= end and amount else None


def observations(subject, direction, as_of=None):
    """Open exact individual sales, then cite the same-scope dataset count when published."""
    item = identity(subject)
    if not item or direction != "CN_US" or os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        return []
    checked = now()
    end = datetime.fromisoformat(as_of or checked).date()
    start = end - timedelta(days=WINDOW_DAYS - 1)
    deadline = time.monotonic() + 12
    scope = query_scope(item, start, end)
    matching = query_url(**{"$select": FIELDS, "$where": scope, "$order": "sale_date DESC,equip_id", "$limit": RECORD_LIMIT})
    aggregate = query_url(**{"$select": SUMMARY, "$where": scope})

    def verify(row):
        parsed = sale_record(row, item, start, end)
        if not parsed:
            return None
        identifier = row["equip_id"]
        record_url = query_url(equip_id=identifier, **{"$select": FIELDS, "$limit": 2})
        try:
            exact = fetch(record_url, deadline)
        except (TimeoutError, ConnectionResetError):
            # The first response is the city's own dataset, scoped to the requested product.
            record_url = matching
        except (OSError, SourceError):
            return None
        else:
            if len(exact) != 1 or any(exact[0].get(field) != row.get(field) for field in FIELDS.split(",")):
                return None
        sold_date, price = parsed
        variant = f"{row['year']} {item['make'].title()} {row['model']} · {row['description'].title()}"
        return {"label": "Completed Seattle fleet sale", "value": f"USD {price:,.2f}", "amount": str(price),
                "source": record_url, "sourceName": SOURCE, "recordUrl": record_url,
                "recordLocator": f"Sold Fleet Equipment y6ef-jf2w · equip_id {identifier} · sale_price and sale_date",
                "checkedAt": checked, "observationDate": sold_date.isoformat(), "country": "US", "currency": "USD",
                "unit": "fleet asset", "quantity": 1, "variant": variant, "condition": "Used municipal fleet equipment",
                "seller": row["sold_by"], "status": "sourced", "priceRole": "municipal-completed-sale",
                "displayOnly": True, "useForCost": False, "guidanceUrl": CATALOG,
                "conditions": "Recorded by the City of Seattle for a used municipal asset. Delivery and total fees are undisclosed."}

    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = pool.submit(fetch, aggregate, deadline)
        rows = fetch(matching, deadline)
        by_id, disputed = {}, set()
        for row in rows[:RECORD_LIMIT]:
            if not sale_record(row, item, start, end):
                continue
            key = row["equip_id"]
            if key in by_id and by_id[key] != row:
                disputed.add(key)
            by_id[key] = row
        variants = [row for key,row in by_id.items() if key not in disputed]
        verified = [row for row in pool.map(verify, variants) if row]
        try:
            totals = counts.result()
        except (OSError, SourceError):
            totals = []
    distinct = {row["recordLocator"]: row for row in verified}
    sales = list(distinct.values())[:2]
    if not sales:
        return sales
    if len(totals)==1:
        total = str(totals[0].get("sale_count", ""))
        latest = date_value(totals[0].get("latest_sale"))
        count_source = aggregate
        locator = "sale_count and latest_sale · exact model and dates"
    elif not totals and len(rows)<RECORD_LIMIT and len(verified)==len(distinct)==len(rows):
        # A result shorter than the requested limit contains the full matching scope.
        total = str(len(distinct))
        latest = max(date.fromisoformat(row["observationDate"]) for row in verified)
        count_source = matching
        locator = "distinct equipment IDs in the complete filtered result · exact model and dates"
    else:
        return sales
    if (not re.fullmatch(r"[1-9]\d{0,7}", total) or int(total) < len(sales) or not latest or not start <= latest <= end
        or latest.isoformat() < max(row["observationDate"] for row in sales)):
        return sales
    variant = " ".join(filter(None, [item["year_before"] or item["year_after"], item["make"].title(), item["model"], item["asset"]]))
    sales.append({"label": "Recorded Seattle fleet assets sold", "value": f"{int(total):,}", "quantity": int(total),
                  "source": count_source, "sourceName": SOURCE, "recordUrl": count_source,
                  "recordLocator": "Sold Fleet Equipment y6ef-jf2w · "+locator,
                  "checkedAt": checked, "observationDate": latest.isoformat(), "periodStart": start.isoformat(),
                  "periodEnd": end.isoformat(), "country": "US", "unit": "fleet assets sold", "variant": variant,
                  "status": "sourced", "priceRole": "municipal-sold-lots", "displayOnly": True, "useForCost": False,
                  "guidanceUrl": CATALOG, "conditions": ("Count of distinct matching fleet asset IDs with prices in Seattle's municipal resale data. "
                                                        f"Most recent matching sale in this scope: {latest}. Other sellers and markets are outside this dataset.")})
    return sales
