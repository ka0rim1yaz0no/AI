"""Parse a user's labeled AliExpress checkout capture without opening the listing."""

from datetime import timedelta, timezone
from decimal import Decimal
import re

from aliexpress_offers import item_url
from delivered_offers import BUYER_EXCEPTION, ROUTES
from delivery_scope import normalized_place, portland_applies, requested_delivery
from ebay_listings import CAPTURE_MONEY, capture_count
from site_products import amount_key, boundary


CAPTURE_MARKER = re.compile(r"^[ \t]*AliExpress checkout(?: (?:capture|record|evidence))?[ \t]*:?[ \t]*\r?$", re.I | re.M)
CAPTURE_END = re.compile(r"^[ \t]*end AliExpress checkout(?: (?:capture|record|evidence))?[ \t]*\r?$", re.I | re.M)
SOURCE = "User-provided AliExpress checkout"
MAX_QUANTITY = 100_000
FIELDS = {
    "listing url": "item url", "product url": "item url", "url": "item url",
    "captured at": "capture date", "store": "seller", "store name": "seller",
    "product name": "product", "title": "product", "selected variant": "variant",
    "upc": "gtin", "ean": "gtin", "manufacturer part number": "mpn",
    "pack size": "pack quantity", "order quantity": "quantity", "ship to": "destination",
    "delivery destination": "destination", "country": "ship-to country", "zip": "postal code",
    "product subtotal": "item subtotal", "item total": "item subtotal", "shipping cost": "shipping",
    "local tax": "sales tax", "import vat": "import tax", "taxes": "tax", "vat": "tax", "import duty": "duties", "duty": "duties",
    "other charges": "other fees", "checkout fees": "other fees", "checkout total": "total", "order total": "total",
    "shipping terms": "terms", "notes": "terms", "duties due at delivery": "due on delivery",
    "tax due at delivery": "due on delivery", "fees due at delivery": "due on delivery",
}
MONEY = {
    "item subtotal": ("item", "Captured item subtotal"), "shipping": ("shipping", "Captured shipping"),
    "tax": ("tax", "Captured tax"), "sales tax": ("sales-tax", "Captured sales tax"),
    "import tax": ("import-tax", "Captured import tax"), "duties": ("duty", "Captured import duties"),
    "other fees": ("fees", "Captured other fees"), "total": ("total", "Reconciled checkout total"),
}
COUNTRY = {
    "US": re.compile(r"\b(?:US|USA|United States(?: of America)?)\b|美国", re.I),
    "CN": re.compile(r"\b(?:CN|(?:mainland )?China)\b|中国(?:大陆)?", re.I),
}
POSTAL = {"US": r"\d{5}(?:-\d{4})?", "CN": r"\d{6}"}
UNSPECIFIED = {"unknown", "unspecified", "not provided", "select", "none", "n a", "n/a"}
SYMBOLS = {"USD":"(?:US\\s*)?\\$", "CNY":"[¥￥]", "EUR":"€", "GBP":"£", "JPY":"[¥￥]"}
DUTY_INCLUDED = {"included", "included in item subtotal", "included in item price", "included in price", "prepaid by seller"}


def without_capture(text):
    """Keep captured prices out of generic quote parsing."""
    parts = []
    while start := CAPTURE_MARKER.search(text):
        parts.append(text[:start.start()])
        end = CAPTURE_END.search(text, start.end())
        text = text[end.end():] if end else ""
    return "".join([*parts,text]).strip() if parts else text


def fields_in(text, marker):
    end = CAPTURE_END.search(text, marker.end())
    start_line = text[:marker.end()].count("\n") + 1
    fields, conflicts = {}, set()
    for line_no, line in enumerate(text[marker.end():end.start() if end else len(text)].splitlines(), start_line):
        key, separator, value = line.partition(":")
        key = " ".join(key.strip().casefold().split())
        key = FIELDS.get(key, key)
        value = value.strip()
        if not separator or not value:
            continue
        if key in fields and fields[key][0] != value:
            conflicts.add(key)
        else:
            fields[key] = value, line_no
    for key in conflicts:
        fields.pop(key, None)
    return fields, conflicts


def money_amount(value, currency, *, free=False):
    if not currency:
        return None
    if free and value.casefold() in {"free", "free shipping"}:
        return Decimal("0.00")
    if symbol := SYMBOLS.get(currency):
        value = re.sub(r"^" + symbol + r"\s*", "", value, flags=re.I)
    match = re.fullmatch(r"(?:([A-Z]{3})\s+)?" + CAPTURE_MONEY, value, re.I)
    if not match or (match[1] and match[1].upper() != currency):
        return None
    return Decimal(match[2].replace(",", "") + "." + (match[3] or "0"))


def market_day(clock, target):
    if target == "CN":
        return clock.astimezone(timezone(timedelta(hours=8))).date()
    from manufacturer_releases import local_day
    return local_day("USA", clock)


def observed_day(raw, clock, target):
    if not (clock and (stamp := boundary(raw))):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw if stamp.date() <= market_day(clock,target) else None
    return raw[:10] if re.match(r"\d{4}-\d{2}-\d{2}T", raw) and stamp <= clock else None


def current_capture_date(raw, clock, target):
    if not (date := observed_day(raw,clock,target)):
        return False
    return (clock - boundary(raw)).total_seconds() <= 86400 if "T" in raw else date == market_day(clock,target).isoformat()


def destination_scope(destination, country, postal, target):
    declared = {code for code, pattern in COUNTRY.items() if pattern.search(country+" "+destination)}
    if declared and declared != {target}:
        return "", True
    if declared != {target}:
        return "", False
    matches = set(re.findall(r"(?<!\d)" + POSTAL[target] + r"(?!\d)", destination))
    if postal:
        if not re.fullmatch(POSTAL[target], postal) or matches and matches != {postal}:
            return "", True
        matches.add(postal)
    if len(matches) == 1:
        return next(iter(matches)).split("-", 1)[0], False
    return "", len(matches)>1


def same_destination(requested, captured, postal):
    if not requested:
        return True
    request_postals = set(re.findall(r"(?<!\d)\d{5,6}(?!\d)", requested))
    if request_postals:
        return request_postals == {postal}
    if postal == "97201" and portland_applies(requested):
        return True
    # Require the same locality when the prompt gives a city and region instead of its ZIP.
    place = normalized_place(requested)
    return len(place.split()) >= 2 and normalized_place(captured).startswith(place + " ")


def capture_product_matches(subject, variant, url):
    from evidence_prices import acceptable_model, subject_name

    name = subject_name(subject).strip()
    pinned = item_url(subject.get("productUrl")) if isinstance(subject, dict) else None
    pinned = pinned or item_url(name)
    if pinned and pinned != url:
        return False
    if pinned and (item_url(name) or re.fullmatch(r"AliExpress item \d{8,22}",name,re.I)):
        return True
    if not name or (isinstance(subject, dict) and subject.get("kind") == "photo category"):
        return False
    # The selected variant must agree with the researched identity. A broad product title alone is insufficient.
    return acceptable_model(name, variant)


def parse_capture(query, subject, direction, *, as_of, quantity, order_text):
    """Return a display-only evidence block or None for a normal product prompt."""
    if not isinstance(query, str) or not (marker := CAPTURE_MARKER.search(query)):
        return None
    capture = {"records":[], "issues":[], "recordUrl":None, "checkedAt":as_of,
               "status":"Partial user-provided checkout", "displayOnly":True, "userProvided":True, "complete":False}
    issues = capture["issues"]
    if CAPTURE_MARKER.search(query, marker.end()):
        issues.append("Use one checkout capture for each comparison so the seller and figures stay together.")
        return capture
    if direction not in ROUTES or len(query) > 9000:
        issues.append("This checkout capture needs a supported trade direction and bounded text.")
        return capture
    _, target = ROUTES[direction]
    fields, conflicts = fields_in(query, marker)
    recognized = set(FIELDS.values()) | set(MONEY) | {"item url", "capture date", "seller", "brand", "condition", "pack quantity", "quantity", "currency", "destination", "product", "variant", "terms"}
    issues.extend(f"Conflicting values were supplied for {key}." for key in sorted(conflicts & recognized))

    def field(key, limit=220):
        value = fields.get(key, ("", 0))[0]
        return value if len(value) <= limit and normalized_place(value) not in UNSPECIFIED else ""

    url = item_url(field("item url",2500))
    clock = boundary(as_of)
    captured_at = field("capture date",45)
    date = observed_day(captured_at,clock,target)
    seller, product, variant = field("seller",120), field("product"), field("variant")
    condition = field("condition",55)
    count = capture_count(field("quantity",12),MAX_QUANTITY)
    pack = capture_count(field("pack quantity",12),MAX_QUANTITY)
    currency = field("currency",3).upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        currency = ""
    if not url or not date or not seller or normalized_place(seller) in {"aliexpress", "seller", "store"} or not variant:
        issues.append("Include the exact AliExpress item URL, capture date, actual seller name and selected variant.")
        return capture
    capture.update(recordUrl=url, seller=seller, product=product or variant, variant=variant, capturedAt=captured_at,
                   condition=condition or None, packQuantity=pack or None, quantity=count or None,
                   currency=currency or None, observationDate=date)
    from open_prices import sku_key

    if gtin := sku_key(field("gtin",30)):
        capture["gtin"] = gtin
    brand, mpn = field("brand",48), field("mpn",48)
    if brand and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,47}", mpn):
        capture.update(brand=brand, mpn=mpn)
    destination = field("destination",150)
    postal, mismatched_destination = destination_scope(destination, field("ship-to country",40), field("postal code",12),target)
    requested_place = requested_delivery(without_capture(order_text or ""))
    if mismatched_destination or (postal and not same_destination(requested_place,destination,postal)):
        issues.append("The captured destination does not match this shipment.")
        return capture
    if count and quantity is not None and amount_key(quantity) != count:
        issues.append("The captured order quantity does not match the requested quantity.")
        return capture
    if not capture_product_matches(subject,variant,url):
        issues.append("The capture's selected variant does not yet match the product identified for this report.")
        return capture
    if postal:
        capture.update(destination=f"{target} {postal}", postalCode=postal, country=target)
    if not all((condition,pack,count,currency,postal)):
        issues.append("Include condition, pieces per listing unit, order quantity, currency and ship-to country plus postal code to scope a complete checkout.")
    if BUYER_EXCEPTION.search(field("terms",800)):
        issues.append("The supplied terms leave charges due outside this checkout.")
    if "due on delivery" in fields and money_amount(field("due on delivery"),currency) != Decimal(0):
        issues.append("The capture lists an additional amount due on delivery.")
    duty_included = normalized_place(field("duties",40)) in DUTY_INCLUDED
    amounts = {key: money_amount(field(key,40),currency,free=key=="shipping") for key in MONEY
               if key in fields and not (key == "duties" and duty_included)}
    for key in ("item subtotal", "total"):
        if amounts.get(key) == 0:
            amounts[key] = None
    if any(amount is None for amount in amounts.values()):
        issues.append("Each stated amount needs one unambiguous value in the capture currency.")
    tax_type = set(amounts) & {"tax", "sales tax", "import tax"}
    required = {"item subtotal", "shipping", "total"}
    if not duty_included:
        required.add("duties")
    if "tax" in tax_type and len(tax_type)>1:
        issues.append("Use either the combined tax amount or its separate sales and import tax components.")
    if not tax_type or not all(amounts.get(key) is not None for key in required | tax_type):
        issues.append("A complete total needs the item subtotal, shipping, tax, duties or explicit duty coverage, and the stated total.")
    elif amounts["total"] != sum((amount for key,amount in amounts.items() if key!="total" and amount is not None),Decimal(0)):
        issues.append("The stated checkout total does not equal the displayed components.")
    if not current_capture_date(captured_at,clock,target):
        issues.append("This is an earlier checkout capture. Confirm the current amount and stock at the same destination.")
    capture["complete"] = not issues
    capture["status"] = "Reconciled user-provided checkout" if capture["complete"] else "Partial user-provided checkout"
    if capture["complete"]:
        capture["orderTotal"] = f"{amounts['total']:.2f}"
    for key, (role, label) in MONEY.items():
        amount = amounts.get(key)
        included = key == "duties" and duty_included and "duties" not in conflicts
        if amount is None and not included or key == "total" and not capture["complete"]:
            continue
        value = f"{currency} {amount:.2f}" if amount is not None else field("duties",40)
        capture["records"].append({"label":label,"value":value,"amount":f"{amount:.2f}" if amount is not None else None,"currency":currency,
            "priceRole":"aliexpress-capture-" + role,"recordUrl":url,"source":SOURCE,"sourceName":SOURCE,
            "recordLocator":f"User checkout capture · line {fields[key][1]} · {key}","checkedAt":as_of,
            "observationDate":date,"seller":seller,"variant":variant,"condition":condition or None,"packQuantity":pack or None,
            "quantity":count or None,"country":target if postal else None,"postalCode":postal or None,"unit":"per captured order",
            "status":"user-provided","displayOnly":True,"actionablePrice":False,"useForCost":False,
            "conditions":"Amount supplied by the user for this checkout. No publisher read or current seller ranking was established."})
    return capture
