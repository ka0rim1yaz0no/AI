"""Compare one-unit public merchant offers and their precise delivery terms."""
import http.client
import json
import os
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.parse import parse_qsl, urlsplit

from site_crawl import BOT, Robots, WALL, pace
from sources import Page, SourceError, SourceHTTPError, clipped, now, products, read_public


LIFE_HOST = "https://lifeeasysupply.com"
MOVE_HOST = "https://www.9spacex.com"
LIFE_POLICY = LIFE_HOST + "/policies/shipping-policy"
LIFE_TERMS = LIFE_HOST + "/policies/terms-of-service"
LIFE_ORIGIN = LIFE_HOST + "/pages/contact-us"
MOVE_POLICY = MOVE_HOST + "/pages/shipping-policy"
MOVE_ORIGIN = MOVE_HOST + "/pages/preorder"
MOVE_TERMS = MOVE_HOST + "/policies/terms-of-service"

# Merchants use unrelated fulfillment terms for other items. Each checked item
# must match its current seller handle and its exact variant/part number.
CATALOG = (
    ("Life Easy Supply", LIFE_HOST,
     "4-pin-4-core-sync-cord-replacement-for-adjustable-bases-and-lift-desks-compatible-with-tempur-pedic-serta-sealy-ease-ergomotion-keeson",
     68508593455337, "LES-XC-1145", "4-pin 4-core sync cord, 2.5 m, 68001027-compatible",
     r"\b(?:LES-XC-1145|68001027|4.pin 4.core sync cord)\b"),
    ("Life Easy Supply", LIFE_HOST, "5-way-4-splitter-cord-for-linear-actuator-19-5-inch",
     45001936634089, "ML1.09.2.20.00.09-5", "Four-plug linear actuator motor cable, 19.5 in",
     r"\b(?:ML1\.09\.2\.20\.00\.09-5|four.plug linear actuator motor cable)\b"),
    ("Life Easy Supply", LIFE_HOST, "emomo-remop40la-control-switch-3-button-with-usb",
     46080539689193, "RemoP40LA", "eMoMo RemoP40LA three-button USB control switch", r"\bRemoP40LA\b"),
    ("9spaceX", MOVE_HOST, "wavecrest-whale", 50419237847397, "",
     "MoveArtly Wavecrest wooden whale automaton", r"\b(?:MoveArtly\s+Wavecrest|Wavecrest\s+(?:wooden\s+)?whale)\b"),
)

MONEY = r"\$(\d+(?:\.\d{2})?)"
LIFE_HEAD = "For China direct shipments (DDP delivery - no additional tariffs):"
LIFE_CONFLICT = ("You are responsible for any applicable taxes, duties, customs fees, or import charges "
                 "levied by your country or region.")
MOVE_COVERAGE = "Duties: to US addresses, import duties and customs fees are prepaid (DDP), so nothing is charged at your door."
MOVE_DESTINATION = "Shopping from United States, prices in USD."
US_REGION = "Contiguous United States street address"
USER_AGENT = f"Agent/{BOT.upper()}"
LINKS = re.compile(r"https?://[^\s<>()]+", re.I)
ITEM_SELECTOR = re.compile(r"\b(?:sku|mpn|part number|variant(?: id| number)?)\s*[:=#]\s*([a-z0-9][a-z0-9.-]{0,40})\b", re.I)
US_TERRITORIES = re.compile(r"\b(?:Puerto Rico|Guam|U\.?S\.? Virgin Islands|American Samoa|Northern Mariana Islands)\b", re.I)
_backoff = {}
_merchant_locks = {urlsplit(url).hostname: Lock() for url in (LIFE_HOST, MOVE_HOST)}


def _variant_url(url, base, variant_id):
    try:
        parts = urlsplit(url)
        options = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=20)
    except (TypeError, ValueError):
        return False
    prefix = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
    variants = [(key, value) for key, value in options if key.casefold() == "variant"]
    return (prefix == base and not parts.fragment
            and (not variants or variants == [("variant", str(variant_id))]))


def _known_candidates(query, links):
    candidates = []
    for item in CATALOG:
        _, host, handle, variant_id, _, _, alias = item
        matched = any(_variant_url(link.rstrip(".,"), f"{host}/products/{handle}", variant_id)
                      for link in links) if links else re.search(alias, query, re.I)
        if matched:
            candidates.append(item)
    return candidates


def _candidate(query, direction):
    if direction != "CN_US" or not isinstance(query, str):
        return None
    links = LINKS.findall(query)
    candidates = _known_candidates(query, links)
    if not candidates and len(links) == 1:
        try:
            target = urlsplit(links[0].rstrip(".,"))
        except ValueError:
            return None
        handle = re.fullmatch(r"/products/([a-z0-9][a-z0-9-]{2,175})/?", target.path)
        if (target.scheme == "https" and target.netloc == urlsplit(LIFE_HOST).netloc and handle
                and not target.query and not target.fragment and handle[1] not in {item[2] for item in CATALOG}):
            candidates.append(("Life Easy Supply", LIFE_HOST, handle[1], None, "", "", ""))
    return candidates[0] if len(candidates) == 1 else None


def _matches_request(candidate, variant, order_text, *, selected=None):
    _, host, handle, known_id, known_sku, title, _ = candidate
    option, sku = selected or (known_id, known_sku)
    base = f"{host}/products/{handle}"
    identifiers = {str(option).casefold(), sku.casefold()} if option else set()
    if variant and not (isinstance(variant, str) and (
            variant.strip().casefold() in identifiers | {title.casefold()}
            or bool(candidate[-1] and re.fullmatch(candidate[-1], variant.strip(), re.I))
            or _variant_url(variant.strip(), base, option))):
        return False
    links = LINKS.findall(order_text)
    for url in links:
        url = url.rstrip(".,")
        if url.split("?")[0].rstrip("/") == base and not _variant_url(url, base, option):
            return False
    if not option:
        # An exact dynamic SKU can only be checked after the single offer is opened.
        return True
    explicit = {match[1].casefold() for match in ITEM_SELECTOR.finditer(order_text)}
    linked = _known_candidates(order_text, links)
    named = _known_candidates(LINKS.sub("", order_text), []) if links else []
    return explicit <= identifiers and all(item[1:3] == candidate[1:3] for item in (*linked, *named))


def eligible(name, direction):
    return _candidate(name, direction) is not None


def publisher_host(name, direction):
    candidate = _candidate(name, direction)
    return urlsplit(candidate[1]).hostname if candidate else ""


def _page_text(html):
    page = Page()
    page.feed(html)
    if WALL.search(page.title):
        raise SourceError("The merchant requested access verification before showing the record.")
    return page, " ".join(" ".join(page.parts).split())


def _product(merchant, page, data, record, handle, variant_id, sku):
    if data.get("handle") != handle or data.get("available") is not True:
        raise SourceError("The product was unavailable or did not match the merchant record.")
    selected = [item for item in data.get("variants", ()) if isinstance(item, dict) and item.get("id") == variant_id]
    if len(selected) != 1 or len(data["variants"]) != 1:
        raise SourceError("The public listing did not identify a single current matching variant.")
    option = selected[0]
    if (option.get("available") is not True or option.get("requires_shipping") is not True
            or (option.get("sku") or "") != sku or type(option.get("price")) is not int or option["price"] <= 0):
        raise SourceError("The exact available shippable variant and price could not be verified.")
    amount = Decimal(option["price"]) / 100
    if merchant == "Life Easy Supply":
        matching = [offer for product in products(page.structured)
                    for offer in (product["offers"] if isinstance(product.get("offers"), list)
                                  else [product.get("offers")])
                    if isinstance(offer, dict) and offer.get("priceCurrency") == "USD"
                    and _variant_url(offer.get("url", ""), record.split("?")[0], variant_id)
                    and offer.get("availability", "").endswith("/InStock")
                    and re.fullmatch(r"\d+(?:\.\d+)?", str(offer.get("price", "")))
                    and Decimal(str(offer["price"])) == amount]
        if len(matching) != 1 or "Ship from China" not in page.parts:
            raise SourceError("The product page did not confirm mainland dispatch and the current USD offer.")
    return amount


def _life_delivery(price, policy, terms, origin, query):
    _, policy_text = _page_text(policy)
    _, term_text = _page_text(terms)
    _, origin_text = _page_text(origin)
    rates = re.search(r"Other products:\s*\$0-\$19\.99:\s*\$(\d+(?:\.\d{2})?)\s*"
                      r"\$20\+:\s*\$(\d+(?:\.\d{2})?)\s*"
                      r"Note: Alaska, Hawaii, and military addresses incur a \$(\d+(?:\.\d{2})?) surcharge",
                      policy_text)
    if (not rates or LIFE_HEAD not in policy_text or "For United States customers:" not in policy_text
            or not re.search(r"Warehouse & Operation center:.{0,150}Shenzhen, China", origin_text)
            or US_TERRITORIES.search(query) or re.search(r"\bP\.?\s*O\.?\s+box\b", query, re.I)):
        raise SourceError("The seller's fixed China-direct USD schedule or Shenzhen origin could not be verified.")
    locality = US_REGION
    freight = Decimal(rates[1 if price < 20 else 2])
    if re.search(r"\b(?:Alaska|Hawaii|military address|APO|FPO|DPO)\b", query, re.I):
        locality = "Alaska, Hawaii or U.S. military address, where service is offered"
        freight += Decimal(rates[3])
    coverage = {}
    conflict = ""
    if LIFE_CONFLICT in term_text:
        conflict = ("The U.S. shipping policy describes DDP with no additional tariffs. The general terms "
                    "assign applicable import duties, taxes and customs fees to the buyer. "
                    "Confirm coverage in the seller's checkout or a written quote.")
    return (price, freight, LIFE_POLICY, "United States > China direct shipments > Other products",
            LIFE_HEAD, coverage, conflict, locality, "")


def _move_delivery(price, detail, policy, origin, terms, stamp, query):
    _, policy_text = _page_text(policy)
    _, origin_text = _page_text(origin)
    _, terms_text = _page_text(terms)
    partner_item = ("Made in our partner workshop in China" in detail or
                    "Made in our partner workshop." in detail and "MoveArtly is the automata line from 9spaceX" in detail)
    if (MOVE_DESTINATION not in detail or MOVE_COVERAGE not in policy_text
            or "ships under our Shipping Policy" not in origin_text or "partner workshops in China" not in origin_text
            or not partner_item
            or US_TERRITORIES.search(query)
            or re.search(r"\b(?:Alaska|Hawaii|Puerto Rico|APO|FPO|DPO|P\.?O\.? box)\b", query, re.I)):
        raise SourceError("The exact merchandise and domestic address scope were not supported for this import option.")
    if ("These policies are part of these terms:" not in terms_text or
            re.search(r"\b(?:you|buyers?|customers?|recipients?) (?:must pay|are responsible for) "
                      r"(?:all |any |applicable )?(?:import |customs )?duties", terms_text, re.I)):
        raise SourceError("The merchant's terms do not confirm the current policy coverage without qualification.")
    cart = re.search(fr"Add to cart\s*·\s*{MONEY}", detail)
    sale = re.search(fr"Christmas Sale price\s+{MONEY}\s+Was\s+{MONEY}\b", detail)
    freight = re.search(fr"Shipping was\s+{MONEY}\s+now\s+{MONEY}", detail)
    standard_shipping = re.search(fr"Standard US shipping is {MONEY} per order\.", policy_text)
    if not cart or not standard_shipping:
        raise SourceError("The exact product did not publish one U.S. cart price and an applicable standard rate.")
    offer, shipping = Decimal(cart[1]), Decimal(standard_shipping[1])
    expiry = ""
    if sale and Decimal(sale[1]) == offer:
        regular = Decimal(sale[2])
        if ("Christmas Sale price · until Dec 25" not in detail or "ends Fri, Dec 25" not in detail
                or not "2026-12-01" <= stamp[:10] < "2026-12-25"
                or not offer < regular or price not in {offer, regular}):
            raise SourceError("The discounted listing price could not be reconciled with the exact current variant.")
        expiry = "2026-12-25"
    elif offer != price:
        raise SourceError("The visible cart price does not match the current structured product offer.")
    if freight and Decimal(freight[2]) != shipping:
        raise SourceError("The item shipping rate conflicts with the seller's standard U.S. rate.")
    coverage = {"recordUrl": MOVE_POLICY, "recordLocator": "MoveArtly pieces > Duties",
                "checkedAt": stamp, "conditions": MOVE_COVERAGE}
    return (offer, shipping, MOVE_POLICY, "Shipping cost > Standard US shipping",
            MOVE_COVERAGE, coverage, "", US_REGION, expiry)


def fetch_record(url, deadline, *, robots=None):
    host = urlsplit(url).hostname
    if time.monotonic() < _backoff.get(host, 0):
        raise SourceError("The seller asked automated requests to back off. Try a dated seller export or quote.")

    def guard(target):
        if urlsplit(target) != urlsplit(url):
            raise SourceError("The seller document did not stay on its verified public path.")
        if robots is not None and not robots.allows(target):
            raise SourceError("The seller's robots.txt disallows automated access to this record.")
        pace(f"https://{host}", max(.4, robots.delay if robots else .4), deadline)

    try:
        catalog_json = url.endswith(".js")
        # Shopify's documented catalog endpoint can label its JSON as JavaScript.
        # The caller still requires a plain JSON object and never executes the body.
        return read_public(url, guard=guard, limit=1_800_000, until=deadline, json_data=catalog_json,
                           user_agent=USER_AGENT, json_media_types=("text/javascript", "application/javascript") if catalog_json else ())[1]
    except SourceHTTPError as exc:
        if exc.status == 429:
            _backoff[host] = time.monotonic() + _retry_delay(exc.retry_after)
        raise
    except (OSError, UnicodeError, ValueError, LookupError, http.client.HTTPException) as exc:
        raise SourceError("The seller's public record could not be opened.") from exc


def _retry_delay(value):
    if value and value.isdigit() and len(value) <= 12:
        return max(60, int(value))
    if value:
        try:
            end = parsedate_to_datetime(value)
            return max(60, (end - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    return 300


def lookup_public_merchant_offer(query, direction, variant=None, *, as_of=None, order_text=""):
    """Read an exact seller listing and finite policy records without starting a checkout."""
    candidate = _candidate(query, direction) or (_candidate(variant, direction) if variant and "http" not in query else None)
    if candidate is None or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return None
    merchant, host, handle, variant_id, sku, variant_name, _ = candidate
    base = f"{host}/products/{handle}"
    data_url = base + ".js"
    life = host == LIFE_HOST
    policy_urls = (LIFE_POLICY, LIFE_TERMS, LIFE_ORIGIN) if life else (MOVE_POLICY, MOVE_ORIGIN, MOVE_TERMS)
    attempts = []
    result = {"rows": [], "attempts": attempts, "reason": ""}
    stamp = as_of.isoformat() if isinstance(as_of, datetime) else as_of or now()
    relevant_order = f"{query}\n{order_text}" if order_text else query
    if variant_id is not None and not _matches_request(candidate, variant, relevant_order):
        result["reason"] = "The seller record does not verify the requested SKU or variant."
        return result
    deadline = time.monotonic() + 8
    records = {}
    robots = None
    robots_url = host + "/robots.txt"
    lock = _merchant_locks[urlsplit(host).hostname]
    if not lock.acquire(timeout=0.25):
        result["reason"] = f"{merchant} is already being checked in another chat. Retry shortly or use a dated seller quote."
        return result
    try:
        for url in (robots_url, base, data_url, *policy_urls):
            try:
                body = fetch_record(url, deadline, robots=robots)
                if url == robots_url:
                    if not re.search(r"^\s*User-agent\s*:", body, re.I | re.M) or re.search(r"<!DOCTYPE\s+html", body, re.I):
                        raise SourceError("The merchant did not return a recognizable public robots.txt.")
                    robots = Robots(body)
                records[url] = body
                attempts.append({"sourceName": merchant, "url": url, "checkedAt": stamp,
                                 "status": "opened", "reason": "Opened the exact public merchant record."})
            except SourceError as exc:
                attempts.append({"sourceName": merchant, "url": url, "checkedAt": stamp,
                                 "status": "unavailable", "reason": clipped(exc, 200)})
                break
    finally:
        lock.release()
    if len(records) != 3 + len(policy_urls):
        result["reason"] = f"{merchant} could not verify the current item and its delivery records."
        return result
    try:
        page, detail = _page_text(records[base])
        data = json.loads(records[data_url])
        if variant_id is None:
            name = data.get("title", "")
            variants = data.get("variants", ())
            if (not re.search(r"\b(?:cable|cord|control switch|switch/controller)\b", name, re.I)
                    or len(variants) != 1 or not isinstance(variants[0], dict)
                    or type(variants[0].get("id")) is not int or not variants[0].get("sku")):
                raise SourceError("The linked SKU could not be matched to the seller's fixed non-actuator shipping category.")
            variant_id, sku, variant_name = variants[0]["id"], variants[0]["sku"], clipped(name, 180)
        product_url = base + f"?variant={variant_id}"
        if not _matches_request(candidate, variant, relevant_order, selected=(variant_id, sku)):
            raise SourceError("The seller record does not verify the requested SKU or variant.")
        item_price = _product(merchant, page, data, product_url, handle, variant_id, sku)
        route_details = order_text or query
        observed = (_life_delivery(item_price, *(records[url] for url in policy_urls), route_details) if life else
                    _move_delivery(item_price, detail, *(records[url] for url in policy_urls), stamp, route_details))
    except (SourceError, AttributeError, TypeError, ValueError, ArithmeticError) as exc:
        result["reason"] = clipped(exc, 220)
        attempts.append({"sourceName": merchant, "url": base, "checkedAt": stamp,
                         "status": "unavailable", "reason": result["reason"]})
        return result
    item_price, freight, freight_url, shipping_locator, description, coverage, conflict, locality, expiry = observed
    offer_locator = ("Product offer" if life else "Wavecrest one-item Add to cart offer") + f" > variant {variant_id}"
    identity = {"sourceName": merchant, "seller": merchant, "currency": "USD", "checkedAt": stamp,
                "observationDate": stamp[:10], "variant": variant_name, "sku": sku, "variantId": str(variant_id),
                "quantity": 1, "packQuantity": 1, "country": "US", "shipsFromCountry": "CN", "status": "sourced",
                "shippingOrigin": "China", "destinationRegion": locality, "offerRecordUrl": product_url,
                "expiresAt": expiry}
    if life:
        identity["fulfillmentOriginUrl"] = LIFE_ORIGIN
    result["rows"] = [
        {**identity, "label": f"{merchant} published product price", "unit": "USD per item",
         "value": f"USD {item_price:.2f}", "amount": f"{item_price:.2f}", "recordUrl": product_url,
         "source": product_url, "sourceRecordUrl": data_url, "recordLocator": offer_locator + ".price",
         "priceRole": "merchant-retail-ask", "availabilityStatus": "reported-available",
         "conditions": "One available item at the merchant's public USD retail price."},
        {**identity, "label": f"{merchant} published international delivery", "unit": "USD per one-item order",
         "value": f"USD {freight:.2f}", "amount": f"{freight:.2f}", "recordUrl": freight_url or product_url,
         "source": freight_url or product_url, "freightRecordUrl": freight_url or product_url,
         "recordLocator": shipping_locator, "offerRecordLocator": offer_locator, "shippingOption": shipping_locator,
         "priceRole": "merchant-buyer-shipping", "offerAvailability": "reported-available", "shippingTerms": "DDP",
         "deliveryDescription": description, "conditions": conflict or description,
         **({"importCoverage": coverage} if coverage else {}),
         **({"importConflict": {"recordUrl": LIFE_TERMS, "recordLocator": "Section 4 > Pricing & Payment",
                                "checkedAt": stamp, "conditions": LIFE_CONFLICT}} if conflict else {})},
    ]
    result["reason"] = (f"{merchant} publishes USD {item_price:.2f} for one {variant_name} plus "
                        f"USD {freight:.2f} delivery to a {locality.lower()}, totaling USD {item_price + freight:.2f}. "
                        + (conflict or ("Seller-paid import taxes and clearance still need confirmation from the exact checkout."
                                        if life else "The seller prepays import duties and customs fees under the stated U.S. option. "
                                        "Address-specific U.S. sales tax is calculated at checkout.")))
    return result
