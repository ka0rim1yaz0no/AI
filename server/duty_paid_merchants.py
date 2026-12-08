"""Open DFRobot's public item and published China-direct U.S. delivery evidence."""
import json
import os
import re
import time
from datetime import timedelta
from decimal import Decimal, ROUND_CEILING
from html import unescape
from math import prod
from threading import Lock
from urllib.parse import parse_qsl, quote, urlsplit

from checkout_merchants import _page_text, _retry_delay, fetch_record
from cn_market_charts import ChartPage
from delivered_offers import cash, current_offer, valid_on
from site_crawl import Robots, pace
from site_products import amount_key, boundary
from sources import SourceError, SourceHTTPError, clipped, discover, now, products, read_public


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


BUYCN = "https://buycn.com"
BUYCN_DOCS = BUYCN + "/docs/api"
BUYCN_PACKING = BUYCN + "/en/blog/china-consolidation-shipping-cost"
BUYCN_TERMS = BUYCN + "/en/agents"
APPAREL = re.compile(r"\b(?:garment|shirt|blouse|sweater|dress|pants|trousers|shorts|scarf|jeans|socks|gloves|"
                     r"beanie|vest|jacket|cap|hat|apron)s?\b|衬衫|毛衣|长裤|围巾|袜子|手套|棒球帽|外套", re.I)
GENERAL_CARGO = re.compile(r"\b(?:bags?|handbags?|backpacks?|purses?|pouches?|wallets?|totes?|mugs?|tumblers?|"
                           r"water bottles?|cups?|peelers?|spatulas?|chopsticks|utensils?|cutting boards?|placemats?|"
                           r"brushes|combs|sponges|rulers?|measuring tapes?|tape measures?|pliers|wrenches|"
                           r"screwdrivers?|fasteners?|hinges?|clips?|clamps?|washers?|bolts?|screws?|hooks?|"
                           r"notebooks?|bookmarks?|pens?|pencils?|cushion covers?|lens caps?)\b|"
                           r"背包|手提包|钱包|马克杯|水杯|水壶|削皮器|砧板|抹布|发梳|笔记本|书签|卷尺|螺丝刀", re.I)
UNSUPPORTED_CARGO = re.compile(
    r"\b(?:battery|batteries|lithium|powered|electric|magnetic|magnet|aerosol|spray|"
    r"liquid|paint|powder|solvent|fuel|gasoline|acid|chemical|explosive|fireworks|matches|lighters?|"
    r"liquor|alcohol|wine|vodka|whisk(?:y|ey)|beer|food|supplement|cosmetics?|skincare|medicines?|medical|"
    r"plants?|seeds?|live animals?|ivory|exotic skin|counterfeit|replicas?|weapons?|guns?|firearms?|"
    r"knives|knife|swords?|pepper spray|furniture|appliances?|television|mattress|sofa|wardrobe|"
    r"wheels?|tires?|tyres?|trolley|full[- ]size|oversize|pallet|freight container)s?\b|"
    r"电池|锂电|磁铁|喷雾|液体|酒类|食品|药品|武器|枪械|刀具|家具|床垫|托盘", re.I,
)
BUYCN_CHANNELS = {
    "apparel": (17, "Global Special Line Small Packet - Apparel"),
    "general": (21, "US Commercial Small Packet - General Cargo"),
}
_buycn_lock = Lock()
_buycn_cache = {}
_buycn_backoff = 0.0


def _parcel(records, as_of, order_text):
    from postal_rates import DIMENSIONS, PACKAGES, WEIGHT, shipment_matches

    counts = {1 if m[1].casefold() == "one" else int(m[1]) for m in PACKAGES.finditer(order_text)}
    if counts - {1}:
        raise SourceError("BuyCN's weight request represents one parcel.")
    grams_per_unit = {"lb": Decimal("453.59237"), "oz": Decimal("28.349523125"), "kg": Decimal(1000), "g": Decimal(1)}
    user_weights = set()
    for weight, unit, rest in shipment_matches(WEIGHT, order_text):
        basis = "lb" if unit.casefold().startswith(("pound", "lb")) else "oz" if unit.casefold().startswith(("ounce", "oz")) else (
            "kg" if unit.casefold().startswith(("kilo", "kg")) else "g")
        if rest and basis != "lb":
            raise SourceError("More than one packed weight may apply.")
        user_weights.add(Decimal(weight)*grams_per_unit[basis] + Decimal(rest or 0)*grams_per_unit["oz"])
    user_sizes = {
        tuple(sorted(Decimal(entry) * (Decimal(1) if unit.casefold() == "cm" else Decimal("2.54"))
                     for entry in (length, width, height)))
        for length, width, height, unit in shipment_matches(DIMENSIONS, order_text)
    }
    if len(user_weights) > 1 or len(user_sizes) > 1:
        raise SourceError("The order includes conflicting parcel measurements.")
    verified = {}
    for row in records:
        if (row.get("priceRole") != "merchant-packaging-spec" or row.get("status") != "sourced"
                or row.get("shipsFromCountry") != "CN" or row.get("quantity") != 1
                or not row.get("recordUrl") or not row.get("recordLocator") or not current_offer(row, as_of)):
            continue
        weight = amount_key(row.get("packedWeightGrams"))
        dimensions = row.get("packageDimensionsCm")
        sizes = tuple(sorted(amount_key(item) or Decimal(0) for item in dimensions)) if (
            isinstance(dimensions, (list, tuple)) and len(dimensions) == 3) else ()
        if weight:
            verified[(weight, sizes)] = row
    package, proof = next(iter(verified.items())) if len(verified) == 1 else ((None, ()), None)
    weight = next(iter(user_weights)) if user_weights else package[0]
    size = next(iter(user_sizes)) if user_sizes else package[1] if not user_weights else ()
    if (weight is not None and not 50 <= weight <= 5000) or (
            size and (size[0] <= 0 or size[-1] > 60 or sum(size) > 100)):
        raise SourceError("The parcel is outside this small-packet comparison.")
    if len(verified) > 1 and not user_weights:
        raise SourceError("The matching sellers publish different parcel measurements.")
    return weight, size, proof if not user_weights and not user_sizes else None


def _buycn_quotes(url, deadline):
    """Call the publisher's documented public integration endpoint, not its shopping flow."""
    global _buycn_backoff
    with _buycn_lock:
        tick = time.monotonic()
        if cached := _buycn_cache.get(url):
            if tick - cached[0] < 300:
                return cached[1]
        if tick < _buycn_backoff:
            raise SourceError("BuyCN has temporarily rate-limited freight lookups.")

    def guard(target):
        if target != url:
            raise SourceError("BuyCN redirected away from its documented estimate.")
        pace(BUYCN, 2.1, deadline)

    try:
        _, body = read_public(url, json_data=True, guard=guard, until=deadline, limit=80_000, socket_timeout=3,
                              user_agent="Agent/AISSISTLY")
        data = json.loads(body)
    except SourceHTTPError as exc:
        if exc.status == 429:
            with _buycn_lock:
                _buycn_backoff = time.monotonic() + _retry_delay(exc.retry_after)
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise SourceError("BuyCN did not return a usable public freight record.") from exc
    with _buycn_lock:
        if len(_buycn_cache) >= 64:
            _buycn_cache.pop(next(iter(_buycn_cache)))
        _buycn_cache[url] = time.monotonic(), data
    return data


def _buycn_channel(payload, grams, category, clock):
    data = payload.get("data") if isinstance(payload, dict) and payload.get("code") == 1 else None
    if (not isinstance(data, dict) or data.get("country") != "US" or type(data.get("weight_g")) is not int
            or data["weight_g"] != grams or not isinstance(data.get("channels"), list)):
        raise SourceError("The provider did not echo the requested U.S. parcel weight and market.")
    number, label = BUYCN_CHANNELS[category]
    candidates = [row for row in data["channels"] if isinstance(row, dict) and row.get("channel") == number]
    if len(candidates) != 1 or candidates[0].get("name") != label:
        raise SourceError("There is no unambiguous quote for the applicable small-packet service.")
    channel = candidates[0]
    usd, cny = amount_key(channel.get("freight_usd")), amount_key(channel.get("freight_cny"))
    exchange = amount_key(data.get("rate_usd_per_cny"))
    published = boundary(channel.get("updated_at")) if channel.get("updated_at") else None
    transit = channel.get("days") or ""
    if (not published or not -timedelta(minutes=5) <= clock-published < timedelta(days=4)
            or not usd or not cny or not exchange or min(usd,cny,exchange) <= 0
            or abs(usd-cny*exchange) > Decimal("0.02") or not isinstance(transit,str)
            or not re.fullmatch(r"\d{1,2}(?:-\d{1,2})?d", transit)):
        raise SourceError("The service rate, date, currencies or transit range could not be reconciled.")
    return number, label, usd, cny, published, transit


def lookup_buycn_freight(subject, direction, records=(), *, as_of=None, order_text="", quantity=1):
    """Source one current freight-only comparison for an ordinary China-export parcel."""
    from evidence_prices import catalog_phrase

    result = {"rows": [], "attempts": []}
    if (direction != "CN_US" or type(quantity) is not int or quantity != 1 or not isinstance(subject,str)
            or not catalog_phrase(subject) or NONSTANDARD.search(order_text) or UNSUPPORTED_CARGO.search(f"{subject} {order_text}")
            or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}):
        return result
    category = "apparel" if APPAREL.search(subject) else "general" if GENERAL_CARGO.search(subject) else None
    if not category:
        return result
    stamp = as_of.isoformat() if hasattr(as_of, "isoformat") else as_of or now()
    clock = boundary(stamp)
    if not clock:
        return result
    url = BUYCN_DOCS
    attempt = {"sourceName": "BuyCN", "checkedAt": stamp}
    try:
        weight, size, proof = _parcel(records, clock, order_text)
        # For sourced cartons use the high chargeable-weight scenario from BuyCN's
        # documented divisor range. The public endpoint does not select a postcode.
        volumetric = prod(size)/5 if size else None  # cm³ / 5000 kg, expressed in grams
        grams = int(max(weight if weight is not None else Decimal(500),
                        volumetric or Decimal(0)).to_integral_value(rounding=ROUND_CEILING))
        if grams > 5000:
            return result
        url = f"{BUYCN}/api/public/quotes?country=US&weight={grams}"
        number, label, usd, cny, published, transit = _buycn_channel(
            _buycn_quotes(url, time.monotonic()+4), grams, category, clock)
    except SourceError as exc:
        http = exc.status if isinstance(exc, SourceHTTPError) else None
        result["attempts"].append({**attempt, "url": url, "status": "blocked" if http == 403 else "unavailable",
                                   "reason": clipped(exc, 180), **({"httpStatus": http} if http else {})})
        return result
    mass_basis = f"Packed mass {weight:g} g." if weight is not None else "Packed weight is unknown, so the estimate assumes 500 g."
    size_basis = ("Outer carton dimensions are unconfirmed." if not size else
                  f"Carton {' × '.join(format(side,'g') for side in sorted(size, reverse=True))} cm. "
                  "Uses the high-weight scenario of 5,000 cm³/kg because the exact carrier divisor is unpublished.")
    conditions = (f"{mass_basis} {size_basis} The provider priced a {grams} g input from a China warehouse to the U.S. "
                  f"Estimated transit {transit[:-1]} days. BuyCN rounds the billable weight by service. "
                  "The provider price excludes U.S. import duties, taxes, "
                  "supplier-to-warehouse delivery, and any separately charged fees. "
                  "Final packed dimensions, acceptance and the U.S. address can change the payable rate.")
    result["attempts"].append({**attempt, "url": url, "status": "opened",
                               "reason": f"Matched BuyCN channel {number} and its published {grams} g freight-only rate."})
    row = {**attempt, "recordUrl": url, "source": url, "sourceRecordUrl": BUYCN_DOCS,
           "recordLocator": f"data.channels[channel={number}].freight_usd, freight_cny, updated_at",
           "priceRole": "buycn-freight-estimate", "label": "BuyCN China warehouse freight estimate",
           "value": cash("USD", usd), "amount": str(usd), "currency": "USD", "unit": "USD per modeled parcel",
           "originCurrency": "CNY", "originAmount": str(cny), "variant": subject, "route": direction, "country": "US",
           "shipsFromCountry": "CN", "quantity": 1, "status": "sourced", "benchmark": True,
           "observationDate": published.date().isoformat(), "effectiveDate": published.isoformat(),
           "observationDateBasis": "Provider channel update date", "assumedWeightGrams": 500 if weight is None else None,
           "ratedWeightGrams": grams, "shippingOption": label, "importChargesPaidBy": "buyer",
           "destinationRegion": "United States country-level reference", "displayOnly": True, "useForCost": False,
           "conditions": conditions, "coverageRecordUrl": BUYCN_DOCS, "weightMethodRecordUrl": BUYCN_PACKING,
           "restrictedItemsRecordUrl": BUYCN_TERMS}
    if proof:
        row["calculationInputs"] = [{key: proof[key] for key in (
            "label", "value", "recordUrl", "recordLocator", "sourceName", "checkedAt", "conditions") if key in proof}]
    result["rows"].append(row)
    return result
