"""Read recent US package prices from the public Open Food Facts Open Prices API."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import http.client
import json
import os
import re
import time
import unicodedata
from urllib.parse import urlencode

from sources import SourceError, now, read_public


API = "https://prices.openfoodfacts.org/api/v1"
LICENSE = "https://openfoodfacts.github.io/open-prices/guides/data/"
MAX_RECORD_AGE = timedelta(days=30)
UNITS = {
    "floz": "floz", "fluidounce": "floz", "fluidounces": "floz",
    "oz": "oz", "ounce": "oz", "ounces": "oz", "lb": "lb", "lbs": "lb",
    "pound": "lb", "pounds": "lb", "kg": "kg", "kilogram": "kg", "kilograms": "kg",
    "g": "g", "gram": "g", "grams": "g", "ml": "ml", "milliliter": "ml", "milliliters": "ml",
    "l": "l", "liter": "l", "liters": "l", "qt": "qt", "ct": "count", "count": "count", "pack": "count",
}
UNIT_PATTERN = r"fl\s*oz|fluid\s*ounces?|" + "|".join(sorted(UNITS, key=len, reverse=True))
MEASURE = rf"\d+(?:\.\d+)?\s*(?:{UNIT_PATTERN})"
PACKAGE = re.compile(rf"\s+\(?({MEASURE})\)?$", re.I)
PACK_SIZE = re.compile(rf"({MEASURE})(?:\s*\(({MEASURE})\))?", re.I)
MEASURE_PARTS = re.compile(rf"(\d+(?:\.\d+)?)\s*({UNIT_PATTERN})", re.I)
GTIN = re.compile(r"(?:(?:UPC(?:-A)?|EAN(?:-13)?|GTIN)\s+)?(\d{8}|\d{12,14})", re.I)
PUBLIC_NAME = re.compile(r"[\w][\w\s'&.(),+-]{2,109}")
PACKAGED_FOOD = re.compile(
    r"\b(?:soup|stew|broth|sauce|dressing|pasta|noodles?|macaroni|rice|"
    r"chips|crisps|crackers|cookies?|ice cream|candy|chocolate|granola|cereal|"
    r"oats|bars?|coffee|tea|juice|soda|yogurt|milk|kefir|cheese|bread|"
    r"butter|jam|honey|pickles|olives|tuna|beans|flour|baking|extract|"
    r"seasoning|vinegar|oil|popcorn|snacks?|raisins|fruit|(?:blue|black|rasp|straw)?berr(?:y|ies)|nuts?)\b",
    re.I,
)
FOOD_BRAND = re.compile(
    r"^(?:Progresso|Tillamook|Stouffer's|Campbell's|Kellogg's|Nestl[eé]|"
    r"Nabisco|McCormick|Heinz|Kraft|Lay's|Hershey's|Nutella|Trader Joe's)\b",
    re.I,
)
PRIVATE_OR_OFF_TOPIC = re.compile(
    r"\b(?:i|my|mine|me|our|your|yours|here|supplier|quote|email|address|"
    r"order|invest|shipment|shipping|freight|invoice|password|credential|token|"
    r"phone|contact|customer|wholesale|ebay|amazon|seller|cost|profit|machinery|"
    r"maker|printer|grinder|machine)\b",
    re.I,
)
READ_ERRORS = (SourceError, OSError, UnicodeError, http.client.HTTPException)


def text(value):
    return " ".join(unicodedata.normalize("NFKC", value).replace("’", "'").split()) if isinstance(value, str) else ""


def name_key(value):
    return text(value).casefold()


def sku_key(value):
    match = GTIN.fullmatch(text(value))
    if not match:
        return ""
    code = match[1]
    weighted = sum(int(n) * (3 if i % 2 else 1) for i, n in enumerate(reversed(code)))
    return code.zfill(14) if weighted % 10 == 0 else ""


def subject_name(subject):
    return text(subject.get("name") or subject.get("sku") if isinstance(subject, dict) else subject)


def eligible(subject):
    """Keep unrelated requests and private business details out of the public food API."""
    name = subject_name(subject)
    if sku_key(name):
        return True
    if not PUBLIC_NAME.fullmatch(name) or "_" in name or PRIVATE_OR_OFF_TOPIC.search(name):
        return False
    return len(name.split()) >= 3 and bool(PACKAGED_FOOD.search(name) or FOOD_BRAND.match(name))


def branded_names(product):
    name = text(product.get("product_name"))
    brands = tuple(brand.strip() for brand in text(product.get("brands")).split(",")
                   if brand.strip() and "\ufffd" not in brand)
    if not name or not brands:
        return []
    return [name if name_key(name).startswith(name_key(brand) + " ") else f"{brand} {name}" for brand in brands]


def packages(value):
    match = PACK_SIZE.fullmatch(text(value))
    if not match:
        return frozenset()
    sizes = set()
    for size in filter(None, match.groups()):
        amount, unit = MEASURE_PARTS.fullmatch(size).groups()
        sizes.add(format(Decimal(amount).normalize(), "f") + UNITS[re.sub(r"\s+", "", unit.lower())])
    return frozenset(sizes)


def open_json(path, deadline, **params):
    url = API + path
    if params:
        url += "?" + urlencode(params)
    for attempt in range(2):
        try:
            final_url, body = read_public(url, redirects=0, json_data=True, until=deadline, limit=192_000, socket_timeout=6.5)
            break
        except TimeoutError:
            if attempt or deadline - time.monotonic() < 1:
                raise
    if final_url != url:
        raise SourceError("Open Prices changed the evidence endpoint.")
    result = json.loads(body, parse_float=Decimal)
    return result if isinstance(result, dict) else {}


def identity_queries(name, barcode):
    if barcode:
        variants = {barcode, barcode.lstrip("0")}
        if barcode.startswith("00"):
            variants.add(barcode[-12:])
        if barcode.startswith("0"):
            variants.add(barcode[-13:])
        widths = {8, 12, 13, 14}
        return [dict(code=code) for code in sorted(variants) if len(code) in widths]
    words = name.split()
    # Search by a brand prefix and name suffix, then require the full branded identity.
    suffix = " ".join(words[-min(3, len(words) - 1):])
    return [{"brands__like": words[0], "product_name__like": suffix}]


def exact_product(name, barcode, pack, deadline):
    searches = identity_queries(name, barcode)
    with ThreadPoolExecutor(max_workers=3) as workers:
        requests = [workers.submit(open_json, "/products", deadline, size=12, **query) for query in searches]
        matches = {}
        for request in requests:
            result = request.result()
            items = result.get("items")
            if not isinstance(items, list) or type(result.get("total")) is not int or result["total"] != len(items):
                return None
            for item in items:
                if not isinstance(item, dict):
                    continue
                code = item.get("code")
                if item.get("source") != "off" or not sku_key(code):
                    continue
                if barcode and sku_key(code) != barcode or name and name_key(name) not in map(name_key, branded_names(item)):
                    continue
                if pack and not pack.intersection(packages(item.get("quantity"))):
                    continue
                # UPC-A and its leading-zero EAN representation identify the same SKU.
                existing = matches.get(sku_key(code))
                if existing and (name_key(item.get("product_name")), packages(item.get("quantity"))) != (
                    name_key(existing.get("product_name")), packages(existing.get("quantity"))
                ):
                    return None
                if not existing or (item.get("price_count") or 0) > (existing.get("price_count") or 0):
                    matches[sku_key(code)] = item
        return next(iter(matches.values())) if len(matches) == 1 else None


def positive_amount(value):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and 0 < amount < 1_000_000:
            return amount
    except InvalidOperation:
        pass
    return None


def price_observation(record, item, stamp, first_day, last_day):
    if not isinstance(record, dict):
        return None
    market, proof, product = (record.get(key) for key in ("location", "proof", "product"))
    if not all(isinstance(value, dict) for value in (market, proof, product)):
        return None
    record_id, proof_id = record.get("id"), proof.get("id")
    if type(record_id) is not int or type(proof_id) is not int or min(record_id, proof_id) <= 0:
        return None
    currency, published = record.get("currency"), record.get("date")
    proof_type = proof.get("type")
    try:
        if not isinstance(published, str) or date.fromisoformat(published).isoformat() != published:
            return None
    except ValueError:
        return None
    if (
        record.get("type") != "PRODUCT" or record.get("duplicate_of") is not None
        or not first_day <= published <= last_day or proof.get("date") != published
        or proof_type not in ("PRICE_TAG", "RECEIPT") or proof.get("draft") is not False
        or market.get("type") != "OSM" or market.get("osm_address_country_code") != "US"
        or currency != "USD" or proof.get("currency") != currency
        or record.get("price_per") not in (None, "UNIT")
        or record.get("product_code") != item["code"] or product.get("code") != item["code"]
        or name_key(product.get("product_name")) != name_key(item.get("product_name"))
        or name_key(product.get("quantity")) != name_key(item.get("quantity"))
    ):
        return None
    names = branded_names(item)
    seller, pack = text(market.get("osm_name")), text(item.get("quantity"))
    amount = positive_amount(record.get("price"))
    if not seller or not packages(pack) or not amount or not names:
        return None
    receipt = proof_type == "RECEIPT"
    quantity = positive_amount(record.get("receipt_quantity")) if receipt else None
    if quantity is not None and quantity != quantity.to_integral_value():
        return None
    kind = "receipt" if receipt else "shelf price tag"
    url = f"{API}/prices/{record_id}"
    conditions = [
        f"Open Food Facts Open Prices contributor's {kind} at {seller}, United States on {published}.",
        f"Exact barcode {item['code']}, package {pack}.",
    ]
    if quantity is not None:
        unit = "package" if quantity == 1 else "packages"
        conditions.append(f"Receipt recorded {int(quantity)} {unit} purchased in this one transaction.")
    if record.get("price_is_discounted") is True:
        discount = record.get("discount_type")
        terms = f" ({discount.lower().replace('_', ' ')})" if isinstance(discount, str) and re.fullmatch(r"[A-Z_]+", discount) else ""
        conditions.append(f"This record shows a discount{terms}.")
    conditions.append("One retail purchase. Delivery, fees, taxes and market-wide sales are outside this record." if receipt else
                      "Retail shelf price at the time of observation.")
    row = {
        "label": "U.S. retail purchase price · receipt" if receipt else "Observed grocery shelf price",
        "value": f"USD {amount:f}",
        "amount": str(amount),
        "currency": currency,
        "country": "US",
        "unit": "package",
        "variant": names[0],
        "packSize": pack,
        "sku": item["code"],
        "seller": seller,
        "source": url,
        "sourceName": "Open Food Facts Open Prices",
        "recordUrl": url,
        "recordLocator": f"Price record {record_id}, $.price, proof {proof_id} ({proof_type})",
        "checkedAt": stamp,
        "observationDate": published,
        "status": "sourced",
        "priceRole": "open-prices-receipt" if receipt else "open-prices-shelf-tag",
        "displayOnly": True,
        "useForCost": False,
        "actionablePrice": False,
        "conditions": " ".join(conditions),
        "sourceLicense": "ODbL",
        "sourceLicenseUrl": LICENSE,
    }
    if quantity is not None:
        row["receiptQuantity"] = int(quantity)
        row["quantity"] = int(quantity)
    if receipt:
        row["saleMarketType"] = "consumer-retail"
        row["evidenceMode"] = "receipt-backed-retail-price"
    return row


def verified_price_records(items, item, stamp, first_day, last_day, deadline, *, proof_type=None):
    rows, proof_ids, unavailable = [], set(), None
    if not isinstance(items, list):
        return rows, unavailable
    for entry in items:
        if not isinstance(entry, dict):
            continue
        candidate = price_observation(entry, item, stamp, first_day, last_day)
        if not candidate:
            continue
        proof = entry["proof"]
        if proof["id"] in proof_ids or (proof_type and proof["type"] != proof_type):
            continue
        try:
            record = open_json(f"/prices/{entry['id']}", deadline)
        except READ_ERRORS as exc:
            unavailable = exc
            continue
        verified = price_observation(record, item, stamp, first_day, last_day)
        if verified == candidate:
            rows.append(verified)
            proof_ids.add(proof["id"])
        if len(rows) == 2:
            break
    return rows, unavailable


def observations(subject, direction, as_of=None):
    """Use the exact branded name or barcode to locate a recent retail observation."""
    if direction != "CN_US" or os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes") or not eligible(subject):
        return []
    name = subject_name(subject)
    barcode = sku_key(name)
    if barcode:
        name = ""
    given_pack = PACKAGE.search(name)
    pack = packages(given_pack[1]) if given_pack else frozenset()
    if given_pack:
        name = name[:given_pack.start()].rstrip(" ,-")
    deadline = time.monotonic() + 12
    stamp = now()
    rows = []
    try:
        day = datetime.fromisoformat(as_of or stamp).date()
        first_day, last_day = (day - MAX_RECORD_AGE).isoformat(), day.isoformat()
        item = exact_product(name, barcode, pack, deadline)
        if not item or not packages(item.get("quantity")):
            return []
        params = {"product_code": item["code"], "currency": "USD", "date__gte": first_day,
                  "date__lte": last_day, "order_by": "-date,-id", "size": 12, "duplicate_of__isnull": "true"}
        try:
            result = open_json("/prices", deadline, **params)
            rows, unavailable = verified_price_records(result.get("items"), item, stamp, first_day, last_day, deadline)
        except READ_ERRORS as exc:
            unavailable = exc
        receipts = [row for row in rows if row["priceRole"] == "open-prices-receipt"]
        if not receipts and time.monotonic() < deadline:
            try:
                result = open_json("/prices", deadline, proof__type="RECEIPT", **params)
                receipts, receipt_error = verified_price_records(result.get("items"), item, stamp, first_day, last_day,
                                                                  deadline, proof_type="RECEIPT")
                unavailable = receipt_error or unavailable
            except READ_ERRORS as exc:
                unavailable = exc
        if not rows and not receipts and unavailable:
            raise unavailable
        shelf_tags = [row for row in rows if row["priceRole"] == "open-prices-shelf-tag"]
        return [*receipts, *shelf_tags][:2]
    except READ_ERRORS as exc:
        if not rows:
            raise SourceError("Open Prices could not verify the price record. " + str(exc)) from exc
        return rows
    except (TypeError, ValueError):
        return rows
