"""Open DFRobot's public item and published China-direct U.S. delivery evidence."""
import os
import re
import time
from decimal import Decimal
from html import unescape
from urllib.parse import parse_qsl, quote, urlsplit

from checkout_merchants import _page_text, fetch_record
from cn_market_charts import ChartPage
from delivered_offers import cash, valid_on
from site_crawl import Robots
from site_products import amount_key, boundary
from sources import SourceError, SourceHTTPError, clipped, discover, now, products


DFROBOT = "https://www.dfrobot.com"
POLICY = DFROBOT + "/shipping"
SELLER = "DFRobot"
US_STREET = "Contiguous United States street address"
ITEM_PATH = re.compile(r"/product-[1-9]\d{1,7}\.html/?")
PRODUCT_HINT = re.compile(r"\b(?:dfrobot|firebeetle|unihiker|huskylens|DFPlayer|fermion|(?:DFR|SEN|ROB|FIT|TEL|KIT)\d{4}(?:-[A-Z0-9]+)?)\b", re.I)
SKU = re.compile(r"[A-Z]{2,5}\d{3,6}(?:-[A-Z0-9]{1,8})?", re.I)
FAMILY = {
    "huskylens 2": re.compile(r"Gravity:\s*HUSKYLENS 2\s*-\s*6 TOPS LLM MCP AI Vision Sensor\s*\(20\+ Models,", re.I),
    "unihiker k10": re.compile(r"UNIHIKER K10 AI Agent Coding Board for STEM & Maker\b", re.I),
}
NONSTANDARD = re.compile(r"\b(?:Alaska|Hawaii|Puerto Rico|Guam|American Samoa|(?:U\.S\.)? Virgin Islands|APO|FPO|DPO|P\.?\s*O\.?\s*box)\b", re.I)
POLICY_OPTION = re.compile(r"Partial or all products that are out of stock in US warehouse\s+"
                           r"CN warehouse\s+US Direct Line \(DDP\)\s+Pre-paid by DFRobot \(No additional fees\)\s+"
                           r"Contiguous U\.S\.\s+10\s*[-–]\s*17\s+www\.17track\.net/en\s*<\s*3\s*KG\s*<\s*300\s*USD", re.I)
LOCATOR = "Product structured data › exact SKU › Offer"
TERMS_LOCATOR = "USA Site Shipping Method › CN warehouse › US Direct Line (DDP)"


def _link(value):
    try:
        parsed = urlsplit(value)
        fields = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=10)
        if (parsed.scheme == "https" and parsed.hostname in ("dfrobot.com", "www.dfrobot.com")
                and parsed.port is None and parsed.username is None and parsed.password is None
                and ITEM_PATH.fullmatch(parsed.path)
                and all(key in {"tracking", "marketing"} for key, _ in fields)):
            return DFROBOT + parsed.path.rstrip("/")
    except (AttributeError, TypeError, ValueError):
        return None
    return None


def eligible(subject, direction):
    return (direction == "CN_US" and isinstance(subject, str) and len(subject) <= 200
            and bool(_link(subject) or PRODUCT_HINT.search(subject)))


def _same_item(subject, title, sku, brand):
    from evidence_prices import acceptable_model

    if _link(subject):
        return True
    family = FAMILY.get(re.sub(r"^dfrobot\s+", "", subject.casefold()))
    if family:
        return bool(family.match(title))
    named_codes = {part.upper() for part in re.findall(r"[A-Z0-9-]+", subject, re.I) if SKU.fullmatch(part)}
    if named_codes:
        return named_codes == {sku.upper()} and (
            bool(re.fullmatch(r"(?:DFRobot\s+)?"+re.escape(sku), subject, re.I))
            or acceptable_model(subject, title, published_brand=brand, published_codes=[sku])
            or bool(re.search(r"\bDFRobot\b", subject, re.I)) and
            set(re.findall(r"\w+", subject.casefold())) <= set(re.findall(r"\w+", f"{brand} {title} {sku}".casefold()))
        )
    return acceptable_model(subject, title, published_brand=brand, published_codes=[sku])


def _offer(html, record, subject, stamp):
    page, _ = _page_text(html)
    matches = []
    for item in products(page.structured):
        sku = clipped(item.get("sku"), 35)
        title = unescape(clipped(item.get("name"), 200))
        brand = (item.get("brand") or {}).get("name", "") if isinstance(item.get("brand"), dict) else ""
        offer = item.get("offers")
        if (not SKU.fullmatch(sku) or brand.casefold() != "dfrobot" or not title or not isinstance(offer, dict)
                or offer.get("@type") != "Offer" or offer.get("priceCurrency") != "USD"
                or _link(offer.get("url")) != record or not str(offer.get("availability")).endswith("/InStock")
                or not _same_item(subject, title, sku, brand)):
            continue
        amount = amount_key(offer.get("price"))
        expiration = offer.get("priceValidUntil")
        if amount and amount > 0 and valid_on({"priceValidUntil":expiration}, boundary(stamp)):
            matches.append((title, brand, sku, amount, expiration, offer))
    if len(matches) != 1:
        raise SourceError("No single recent in-stock USD listing matched the requested DFRobot part.")
    return matches[0]


def _priced_delivery(offer, price):
    """Require a one-unit U.S. service on the exact listing before binding the general policy."""
    details = offer.get("shippingDetails")
    if not isinstance(details, dict):
        return None
    delivery = details.get("shippingRate")
    target = details.get("shippingDestination")
    origin = details.get("shippingOrigin")
    weight = details.get("weight")
    condition = str(offer.get("itemCondition"))
    if (details.get("name") != "US Direct Line (DDP)" or details.get("shippingTerms") != "DDP"
            or not isinstance(target, dict) or target.get("addressCountry") != "US"
            or target.get("name") != "Contiguous United States"
            or not isinstance(origin, dict) or origin.get("addressCountry") != "CN"
            or type(details.get("orderQuantity")) is not int or details["orderQuantity"] != 1
            or not isinstance(delivery, dict) or delivery.get("currency") != "USD"
            or not isinstance(weight, dict) or weight.get("unitCode") != "KGM"
            or not condition.endswith("/NewCondition")):
        return None
    mass, cost = amount_key(weight.get("value")), amount_key(delivery.get("value"))
    if mass is None or not 0 < mass < 3 or price >= 300 or cost is None or cost < 0:
        return None
    return cost


def _rows(record, item, policy, stamp):
    title, brand, sku, price, expiration, offer = item
    common = {"sourceName": SELLER, "seller": SELLER, "variant": title, "brand": brand, "sku": sku,
              "mpn": sku, "checkedAt": stamp, "observationDate": stamp[:10], "currency": "USD", "status": "sourced",
              "quantity": 1, "recordUrl": record, "source": record}
    price_row = {**common, "label": "DFRobot current catalog price", "priceRole": "merchant-retail-ask",
                 "recordLocator": LOCATOR+".price", "amount": str(price), "value": cash("USD", price), "unit": "USD per listed unit",
                 "availabilityStatus": "reported-available", "displayOnly": True, "actionablePrice": False,
                 "conditions": "USD storefront offer. Warehouse and delivery charge need product-level U.S. evidence."}
    if expiration:
        price_row["priceValidUntil"] = expiration
    rows = [price_row]
    if not POLICY_OPTION.search(policy):
        return rows
    coverage = "All import duties, taxes and customs clearance fees are included in the specified DFRobot U.S. Direct Line DDP option."
    description = "Seller’s U.S. Direct Line DDP service from its China warehouse to the contiguous U.S., with a 10–17 business day transit range."
    freight = _priced_delivery(offer, price)
    if freight is None:
        rows.append({**common, "recordUrl": POLICY, "source": POLICY, "recordLocator": TERMS_LOCATOR,
                     "label": "DFRobot China-direct U.S. duty-paid service", "priceRole": "alternate-seller-delivery-policy",
                     "value": "Product-level service and freight not published", "unit": "published policy",
                     "conditions": (f"{description} The policy requires out-of-stock status in the U.S. warehouse, "
                                    "a shipment under 3 kg and goods below USD 300. The public listing does not select the "
                                    "service or establish its freight charge. The global storefront has separate FOB terms."),
                     "displayOnly": True, "actionablePrice": False})
        return rows
    route = {"country": "US", "shipsFromCountry": "CN", "destinationPostalScope": US_STREET, "condition": "new",
             "packQuantity": 1, "offerRecordUrl": record, "fulfillmentOriginUrl": POLICY}
    price_row.update({**route, "displayOnly": False, "actionablePrice": True, "crossBorderOffer": True,
                      "conditions": "One new item under the exact seller SKU’s U.S. Direct Line duty-paid offer."})
    rows.append({**common, **route, "label": "DFRobot U.S. Direct Line shipping", "priceRole": "merchant-buyer-shipping",
                 "recordLocator": LOCATOR + ".shippingDetails", "offerRecordLocator": LOCATOR,
                 "shippingOption": "US Direct Line (DDP)", "shippingTerms": "DDP",
                 "offerAvailability": "reported-available", "amount": str(freight), "value": cash("USD", freight),
                 "unit": "USD per one-unit order", "freightRecordUrl": record, "deliveryDescription": description,
                 "conditions": description, "importCoverage": {"recordUrl": POLICY, "recordLocator": TERMS_LOCATOR,
                 "conditions": coverage, "checkedAt": stamp, "observationDate": stamp[:10]}})
    return rows


def _search_path(name):
    codes = [part for part in re.findall(r"[A-Z0-9-]+", name, re.I) if SKU.fullmatch(part)]
    term = codes[0] if len(codes) == 1 else re.sub(r"^dfrobot\s+", "", name, flags=re.I)
    return f"{DFROBOT}/search-{quote(term.casefold(), safe='')}.html"


def _catalog_links(body, name):
    path = re.findall(r'href="(/product-[1-9]\d{1,7}\.html)"', body)
    family = FAMILY.get(re.sub(r"^dfrobot\s+", "", name.casefold()))
    if not family:
        return [DFROBOT + url for url in path]
    return [DFROBOT + anchor.attrs["href"] for anchor in ChartPage(body).root.elements("a")
            if anchor.attrs.get("href") in path and family.match(anchor.text())]


def lookup_duty_paid_offer(subject, direction, *, as_of=None, order_text=""):
    """Start with the exact named item and check the seller's duty-paid route."""
    from evidence_prices import catalog_phrase

    results = {"rows": [], "attempts": []}
    if (not eligible(subject, direction) or NONSTANDARD.search(order_text)
            or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}):
        return results
    name = subject.strip()
    direct = _link(name)
    if not direct and not catalog_phrase(name):
        return results
    stamp = as_of.isoformat() if hasattr(as_of, "isoformat") else as_of or now()
    deadline = time.monotonic() + 7
    robots = None

    def read(url):
        try:
            body = fetch_record(url, deadline, robots=robots)
        except SourceError as exc:
            code = exc.status if isinstance(exc, SourceHTTPError) else None
            status = "blocked" if code == 403 else "unavailable"
            results["attempts"].append({"sourceName": SELLER, "url": url, "checkedAt": stamp, "status": status,
                                        "reason": clipped(exc, 180), **({"httpStatus": code} if code else {})})
            raise
        results["attempts"].append({"sourceName": SELLER, "url": url, "checkedAt": stamp, "status": "opened",
                                    "reason": "Opened the seller's underlying public record."})
        return body

    try:
        directives = read(DFROBOT + "/robots.txt")
        if not re.search(r"^\s*User-agent\s*:", directives, re.M|re.I):
            return results
        robots = Robots(directives)
        candidates = [direct] if direct else []
        if not direct:
            try:
                search = read(_search_path(name))
            except SourceHTTPError as exc:
                if exc.status != 404:
                    raise
            else:
                candidates = _catalog_links(search, name)
            if not candidates:
                candidates = [record for url in discover(f"site:www.dfrobot.com {name}", "en-US", limit=4) if (record := _link(url))]
        for record in list(dict.fromkeys(candidates))[:2]:
            try:
                item = _offer(read(record), record, name, stamp)
            except SourceHTTPError:
                break
            except (SourceError, TypeError, ValueError, AttributeError) as exc:
                results["attempts"].append({"sourceName": SELLER, "url": record, "checkedAt": stamp,
                                            "status": "opened-no-match", "reason": clipped(exc, 180)})
                continue
            try:
                policy = _page_text(read(POLICY))[1]
            except SourceError:
                policy = ""
            results["rows"] = _rows(record, item, policy, stamp)
            break
    except (SourceError, OSError):
        pass
    return results
