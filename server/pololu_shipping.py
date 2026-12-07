"""Read exact Pololu offers and their product-specific US delivery terms."""
import os
import re
import time
import unicodedata
from urllib.parse import urljoin

from cn_market_charts import ChartPage
from site_crawl import Robots, pace
from site_products import Markup, amount_key, offer_quality, types
from sources import SourceError, now, read_public


ORIGIN = "https://www.pololu.com"
ORDERING = ORIGIN + "/ordering"
FREE_LINK = "/ordering/free-shipping-usa"
PRODUCT_URL = re.compile(re.escape(ORIGIN) + r"/product/([1-9]\d{0,5})")
PART_NUMBER = re.compile(r"Pololu\s+(?:(?:item|part|SKU|PID|product)(?:\s+number)?\s*)?#?\s*([1-9]\d{0,5})", re.I)
NAME = re.compile(r"Pololu [a-z0-9][a-z0-9 ,.+:()\-/×’']{3,145}", re.I)
CATALOGS = (
    (r"\b3pi\+.*\bOLED\b", "/category/280/3pi-plus-32u4-oled-robot"),
    (r"\b3pi\+.*\b32U4\b", "/category/285/original-3pi-plus-32u4-robot"),
    (r"\bZumo\s+32U4\s+OLED\b", "/category/170/zumo-32u4-oled-robot"),
    (r"\bRomi\b", "/category/202/romi-chassis-and-accessories"),
)


def subject_name(subject):
    return str(subject.get("name") or "" if isinstance(subject, dict) else subject or "").strip()


def catalog_path(name):
    return next((path for pattern, path in CATALOGS if re.search(pattern, name, re.I)), None)


def eligible(subject):
    name = subject_name(subject)
    return bool(PART_NUMBER.fullmatch(name) or NAME.fullmatch(name) and catalog_path(name))


def title_key(name):
    value = unicodedata.normalize("NFKC", name).casefold()
    value = re.sub(r"^pololu\s+", "", value)
    return tuple(re.findall(r"[a-z0-9]+|[+:]", value))


def same_title(requested, published):
    key = title_key(requested)
    # The store title may include a gear-ratio expansion of the edition name.
    # A request with its own ratio still has to match the full catalog title.
    compact = re.sub(r"\s*\(\d+:\d+ [A-Z]+ Motors\)", "", published)
    return key in (title_key(published), title_key(compact))


def allowed_body(url, policy, deadline, limit=450_000):
    if not policy.allows(url):
        raise SourceError("Pololu’s crawler policy excludes this record.")
    pace(ORIGIN, policy.delay, deadline)
    final, body = read_public(url, redirects=0, until=deadline, limit=limit, socket_timeout=3.5)
    if final != url:
        raise SourceError("Pololu redirected away from the original record.")
    return body


def listed_product(body, category, name):
    # Only exact catalog product titles can navigate to a candidate variant.
    links = {urljoin(category, a.attrs.get("href") or "")
             for a in ChartPage(body).root.elements("a") if same_title(name, a.text())}
    urls = [url for url in links if PRODUCT_URL.fullmatch(url)]
    return urls[0] if len(urls) == 1 else ""


def product_record(body, url, name, stamp, *, source_only=False):
    markup = Markup()
    markup.feed(body)
    markup.close()
    wanted = PRODUCT_URL.fullmatch(url)[1]
    matched = [(record, locator) for record, locator in markup.roots if isinstance(record, dict)
               and "Product" in types(record) and str(record.get("sku")) == wanted and record.get("brand") == "Pololu"]
    if len(matched) != 1:
        return None
    record, locator = matched[0]
    product_title = record.get("name")
    if not isinstance(product_title, str) or not product_title.strip():
        return None
    if not PART_NUMBER.fullmatch(name) and not same_title(name, product_title):
        return None
    if not any(title_key(h1) == title_key(product_title) for h1, _ in markup.headings["h1"]):
        return None
    offer = record.get("offers")
    if (not isinstance(offer, dict) or "Offer" not in types(offer) or
        (offer.get("url") or offer.get("URL")) != url or offer.get("priceCurrency") != "USD" or
        str(offer.get("availability", "")).split("/")[-1] != "InStock"):
        return None
    quality={}
    if source_only:
        seller=offer.get("seller")
        seller_name=seller.get("name") if isinstance(seller,dict) else seller
        if seller is not None and str(seller_name).strip().casefold()!="pololu":return None
        if offer.get("priceSpecification") or "AggregateOffer" in types(offer) or str(offer.get("sku",wanted))!=wanted:return None
        descriptions=[{"field":field,"value":offer[field]} for field in ("name","description") if offer.get(field)]
        quality=offer_quality({**offer,"currency":offer["priceCurrency"],"type":"Offer","fields":descriptions},stamp)
        if quality["conditionalPrice"] or quality["validityStatus"] not in ("unknown","within-window"):return None
    amount = amount_key(offer.get("price"))
    if amount is None or amount <= 0:
        return None

    # Require the offer's own short-order form so a badge on a related item cannot match.
    bins = [form for form in ChartPage(body).root.elements("form")
            if form.attrs.get("data-product-id") == wanted and form.attrs.get("data-product-ui") == "short_order_form"]
    order = bins[0] if len(bins) == 1 else None
    one_unit = order and any(i.attrs.get("name") == "product[quantity]" and i.attrs.get("value") == "1"
                             for i in order.elements("input"))
    free_shipping = one_unit and any(a.attrs.get("href") == FREE_LINK and a.attrs.get("title") == "Free shipping in USA"
                                     for a in order.elements("a", "shipping_info_popup_link"))
    base = {"sourceName": "Pololu", "source": url, "recordUrl": url, "checkedAt": stamp,
            "observationDate": stamp[:10], "variant": product_title, "sku": wanted, "seller": "Pololu",
            "currency": "USD", "country": "US", "status": "sourced", "actionablePrice": False,
            "displayOnly": True, "useForCost": False}
    row = {**base, **{key:quality[key] for key in ("availabilityStatus","effectiveDate","expiresAt") if key in quality},
           "label": "Observed Pololu asking price", "amount": str(amount), "value": f"USD {amount:,.2f}",
           "unit": "listed unit", "priceRole": "merchant-retail-ask", "recordLocator": locator+".offers.price",
           "conditions": "Retail asking price from the exact in-stock product offer. Check the order quantity and checkout charges."}
    return row, free_shipping


def shipping_policy(body):
    page = ChartPage(body).root
    text = page.text().casefold()
    return (any(h.text().casefold() == "free shipping within the united states" for h in page.elements("h3"))
            and "individual free shipping" in text and "orders containing only these items are eligible for free shipping" in text)


def observations(subject, direction, as_of=None):
    """Verify a public US retail offer and an optional standalone free-delivery term."""
    return us_retail(subject,as_of) if direction == "CN_US" else []


def us_retail(subject, as_of=None, *, source_only=False):
    if not eligible(subject) or os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        return []
    name = subject_name(subject)
    deadline = time.monotonic() + 8
    _, raw_policy = read_public(ORIGIN+"/robots.txt", redirects=0, until=deadline, limit=64_000, socket_timeout=3.5)
    if not re.search(r"(?im)^User-agent:\s*", raw_policy) or "<html" in raw_policy[:600].lower():
        raise SourceError("Pololu did not expose a usable crawler policy.")
    policy = Robots(raw_policy)
    if part := PART_NUMBER.fullmatch(name):
        url = ORIGIN + "/product/" + part[1]
    else:
        category = ORIGIN + catalog_path(name)
        url = listed_product(allowed_body(category, policy, deadline), category, name)
        if not url:
            return []
    record = product_record(allowed_body(url, policy, deadline), url, name, as_of or now(),source_only=source_only)
    if record is None:
        return []
    price, free = record
    if source_only:
        if not shipping_policy(allowed_body(ORDERING,policy,deadline)):
            return []
        return [{**price,"marketRecordUrl":ORDERING+"#freeshipping",
                 "marketRecordLocator":"Ordering policy · Free shipping within the United States"}]
    if not free:
        return [price]
    try:
        if not shipping_policy(allowed_body(ORDERING, policy, deadline)):
            return [price]
    except SourceError:
        return [price]
    delivery = {**price, "label": "Pololu standard US buyer shipping", "amount": "0", "value": "USD 0.00",
                "unit": "published shipping rate", "priceRole": "merchant-buyer-shipping", "quantity": 1,
                "guidanceUrl": ORDERING+"#freeshipping", "recordLocator": "Product SKU " + price["sku"] + " · order panel · Free shipping in USA",
                "shippingTerms": "United States, standard service selected by Pololu, single-item order",
                "conditions": "One listed unit ordered alone at Pololu and shipped within the United States qualifies for free buyer delivery. "
                              "The retailer selects the carrier and service. This describes a retail delivery option."}
    return [price, delivery]
