"""Verify exact BEELLE merchandise asks and separately identify delivery terms."""
import http.client
import os
import re
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.parse import urlencode

from cn_market_charts import ChartPage
from site_crawl import Robots, WALL, pace
from sources import Page, SourceError, SourceHTTPError, now, products, read_public


ORIGIN = "https://shop.beelle.cn"
ROBOTS_URL = ORIGIN + "/robots.txt"
SHIPPING_URL = ORIGIN + "/shipping-policy/"
TERMS_URL = ORIGIN + "/terms-of-service/"
SOURCE = "BEELLE"
USER_AGENT = "Agent/AISSISTLY"
MODELS = {
    "B-455": ("lightweight travel commuter laptop bag", "nylon commuter laptop backpack"),
    "B-76": ("woven bento box bag", "woven bento crossbody bag"),
    "B-171": ("canvas braided chain tote bag", "canvas braided-chain tote"),
    "B-440": ("minimal anti-theft travel bag", "anti-theft travel backpack"),
}
COLORS_BY_SKU = {
    "WHT": {"white"}, "BLK": {"black"}, "GRY": {"grey", "gray"}, "IVR": {"ivory"},
    "BRN": {"brown"}, "RED": {"red"}, "BLU": {"blue"}, "GRN": {"green"},
}
COLLECTIONS = (
    ("phone-bags", re.compile(r"\bphone\s+bags?\b", re.I)),
    ("tote-bags", re.compile(r"\btotes?\b", re.I)),
    ("backpacks", re.compile(r"\b(?:backpacks?|rucksacks?)\b", re.I)),
    ("crossbody-bags", re.compile(r"\b(?:crossbody|cross[- ]body|sling)\b", re.I)),
    ("handbags", re.compile(r"\b(?:handbags?|purses?)\b", re.I)),
)
COLOR_WORD = r"off[- ]white|white|black|grey|gray|ivory|apricot|burgundy|coffee|pink|purple|khaki|brown|navy|yellow|blue|red|green|silver|gold"
COLOR_PATTERN = re.compile(rf"\b(?:{COLOR_WORD})\b", re.I)
ORDER_COLOR = re.compile(rf"\b(?:colou?r|variant|option)\s*[:=]\s*({COLOR_WORD})\b|"
                         rf"\b({COLOR_WORD})\s+(?:one|version|variant|option|sku|instead)\b|"
                         rf"\b(?:switch to|change to|make it|choose|select|in)\s+(?:the\s+)?({COLOR_WORD})\b"
                         r"(?=\s*(?:[.!?,;]|$|instead\b|please\b|one\b|for\b))", re.I)
URL_PATTERN = re.compile(r"https?://[^\s<>()]+", re.I)
MODEL_PATTERN = re.compile(r"(?<![\w-])B[ -]?([1-9][0-9]{0,3})(?:-([A-Z]{2,8}))?(?![\w-])", re.I)
PUBLISHED_PATH = re.compile(r"/products/beelle-(b-[1-9][0-9]{0,3}|lx-[0-9]{8}-ae-[1-9][0-9]{0,4})/")
PUBLISHED_MODEL = re.compile(r"\bLX-[0-9]{8}-AE-[1-9][0-9]{0,4}\b", re.I)
PRICE_PATTERN = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,2})?")
DIMENSIONS_PATTERN = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*([0-9]+(?:\.[0-9]+)?)\s*[x×]\s*"
                                r"([0-9]+(?:\.[0-9]+)?)\s*cm(?:\s*\(L\s*[x×]\s*W\s*[x×]\s*H\))?", re.I)
REQUIRE_ORIGIN = "we ship worldwide from guangzhou, china."
REQUIRE_SHIPPING = "shipping is calculated by destination, weight, and volumetric size."
REQUIRE_UNPAID = "orders are shipped ddu (delivered duty unpaid) by default."
REQUIRE_IMPORT = "any import duties, vat, or handling fees charged by your country are the buyer’s responsibility."
REQUIRE_CURRENCY = "all prices are listed in us dollars (usd) and are exclusive of any import duties, taxes, or customs charges"
AUTOMATION_REFUSAL = re.compile(r"\b(?:must not|may not|prohibited from|do not allow|forbid)\b[^.!?]{0,160}"
                                r"\b(?:robots?|automated access|automated means|scrap(?:e|ing)|crawl(?:er|ing)?)\b", re.I)
_FETCH_ERRORS = (SourceError, OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, ArithmeticError)
_LOCK = Lock()
_FRESH_SECONDS = 90
_POLICY_CACHE = {}
_PRODUCT_CACHE = {}
_CATALOG_CACHE = {}
_MAX_CACHED_PRODUCTS = 48
_backoff_until = 0.0


def _url(model):
    return f"{ORIGIN}/products/beelle-{model.lower()}/"


def _page_model(url):
    if isinstance(url, str) and url.startswith(ORIGIN + "/"):
        hit = PUBLISHED_PATH.fullmatch(url[len(ORIGIN):])
        if hit:
            return hit[1].upper()
    return None


def _plain_name(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def _branded_name(subject, direction):
    if direction != "CN_US" or not isinstance(subject, str) or not 14 <= len(subject.strip()) <= 200:
        return None
    hit = re.fullmatch(r"BEELLE\s+([^\r\n<>]+)", subject.strip().rstrip(".?!"), re.I)
    if (not hit or URL_PATTERN.search(hit[1]) or MODEL_PATTERN.search(hit[1]) or PUBLISHED_MODEL.search(hit[1])
            or len(_plain_name(hit[1]).split()) < 3):
        return None
    for collection, pattern in COLLECTIONS:
        if pattern.search(hit[1]):
            return hit[1], collection
    return None


def _find_model(subject, direction):
    if (direction != "CN_US" or not isinstance(subject, str) or not subject.strip()
            or len(subject) > 400 or any(ord(c) < 32 for c in subject)):
        return None
    links = [value.rstrip(".,?!") for value in URL_PATTERN.findall(subject)]
    names = URL_PATTERN.sub("", subject)
    matches = {"B-" + value.group(1) for value in MODEL_PATTERN.finditer(names)}
    matches.update(value[0].upper() for value in PUBLISHED_MODEL.finditer(names))
    if links:
        linked = _page_model(links[0]) if len(links) == 1 else None
        return linked if linked and (not matches or matches == {linked}) else None
    if matches - MODELS.keys() and not re.search(r"\bBEELLE\b", names, re.I):
        return None
    if not matches:
        name = " ".join(subject.strip(" .?!").casefold().split()).removeprefix("beelle ")
        matches = {model for model, aliases in MODELS.items() if name in aliases}
    return next(iter(matches)) if len(matches) == 1 else None


def eligible_beelle_subject(subject, direction):
    return _find_model(subject, direction) is not None or _branded_name(subject, direction) is not None


def _variant_request(subject, variant, model, order_text):
    subject_text = URL_PATTERN.sub("", subject)
    if variant and not isinstance(variant, str):
        raise SourceError("The requested BEELLE variant could not be identified.")
    matched_variant_model = _find_model(f"BEELLE {variant}", "CN_US") if variant else None
    if matched_variant_model not in (None, model):
        raise SourceError("The requested BEELLE variant belongs to a different model.")
    text = " ".join((subject_text, variant or ""))
    selected_parts = tuple(MODEL_PATTERN.finditer(text + " " + URL_PATTERN.sub("", order_text)))
    if any(f"B-{part[1]}" != model for part in selected_parts) or any(
            part[0].upper() != model for part in PUBLISHED_MODEL.finditer(order_text)):
        raise SourceError("The requested BEELLE SKU belongs to a different model.")
    skus = {f"B-{part[1]}-{part[2].upper()}" for part in selected_parts if part[2]}
    colours = {m[0].casefold().replace(" ", "-") for m in COLOR_PATTERN.finditer(text)}
    colours.update(next(group for group in match.groups() if group).casefold().replace(" ", "-")
                   for match in ORDER_COLOR.finditer(order_text))
    colours = {"grey" if colour == "gray" else colour for colour in colours}
    if len(skus) > 1 or len(colours) > 1:
        raise SourceError("The prompt identifies multiple BEELLE variants. Select a single color or SKU.")
    if variant and not (skus or colours or matched_variant_model == model or _find_model(variant, "CN_US") == model):
        raise SourceError("The requested BEELLE variant could not be matched to an exact color or SKU.")
    return next(iter(skus), ""), next(iter(colours), "")


def _one(nodes, label):
    matches = list(nodes)
    if len(matches) != 1:
        raise SourceError(f"The merchant page does not identify one {label}.")
    return matches[0]


def _merchant_page(body):
    page = Page()
    page.feed(body)
    if WALL.search(page.title):
        raise SourceError("The BEELLE storefront requested access verification.")
    main = _one(ChartPage(body).root.elements("main"), "merchant page body")
    return page, main


def _policy(body, terms, stamp):
    _, shipping = _merchant_page(body)
    _, seller_terms = _merchant_page(terms)
    paragraphs = " ".join(p.text().casefold() for p in shipping.elements("p"))
    clauses = " ".join(p.text().casefold() for p in seller_terms.elements("p"))
    if AUTOMATION_REFUSAL.search(clauses):
        raise SourceError("BEELLE's seller terms disallow automated access.")
    if not all(phrase in paragraphs for phrase in (REQUIRE_ORIGIN, REQUIRE_SHIPPING, REQUIRE_UNPAID, REQUIRE_IMPORT)):
        raise SourceError("BEELLE did not confirm current Guangzhou dispatch, address-based freight and buyer-paid import terms.")
    if REQUIRE_CURRENCY not in clauses or "those charges are the buyer’s responsibility" not in clauses:
        raise SourceError("BEELLE's current seller terms did not confirm USD merchandise and buyer-paid import charges.")
    updated = _one((p.text().removeprefix("Last updated: ") for p in shipping.elements("p")
                    if p.text().startswith("Last updated: ")), "shipping policy update date")
    published = datetime.strptime(updated, "%d %B %Y").date()
    if published > date.fromisoformat(stamp[:10]):
        raise SourceError("The merchant shipping policy date is later than the evidence check.")
    return published.isoformat()


def _checking_url(url, deadline, robots=None):
    def guard(target):
        if target != url:
            raise SourceError("The BEELLE record redirected outside its verified public page.")
        if robots is not None and not robots.allows(target):
            raise SourceError("BEELLE's public robots policy disallows automated reads of this page.")
        pace(ORIGIN, max(0.55, robots.delay if robots else 0), deadline)

    return read_public(url, redirects=0, guard=guard, limit=350_000, until=deadline,
                       socket_timeout=5, user_agent=USER_AGENT)[1]


def _retry_delay(value):
    if isinstance(value, str) and re.fullmatch(r"\d{1,12}", value):
        return max(60, int(value))
    try:
        return max(60, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()) if value else 300
    except (ValueError, TypeError, OverflowError):
        return 300


def _stop_access(exc):
    global _backoff_until
    if not isinstance(exc, SourceHTTPError) or exc.status not in {401, 403, 429}:
        return False
    _backoff_until = time.monotonic() + _retry_delay(exc.retry_after)
    _POLICY_CACHE.clear()
    _PRODUCT_CACHE.clear()
    _CATALOG_CACHE.clear()
    return True


def _specifications(main):
    group = _one(main.elements("dl", "tp-specs"), "product specification block")
    labels = [x.text() for x in group.elements("dt")]
    values = [x.text() for x in group.elements("dd")]
    if len(labels) != len(values) or len(labels) != len(set(labels)):
        raise SourceError("The BEELLE listing has conflicting product specifications.")
    return dict(zip(labels, values, strict=True))


def _parse_dimensions(value):
    parsed = DIMENSIONS_PATTERN.fullmatch(value or "")
    if not parsed:
        return None
    dimensions = [Decimal(item) for item in parsed.groups()]
    if any(not 0 < item <= 500 for item in dimensions):
        return None
    return [float(item) for item in dimensions]


def _weight_grams(value):
    parsed = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(g|kg)", value or "", re.I)
    if not parsed:
        return None
    grams = Decimal(parsed[1]) * (1000 if parsed[2].casefold() == "kg" else 1)
    return float(grams) if 0 < grams <= 100_000 else None


def _purchase_offer(model, body):
    url = _url(model)
    page, main = _merchant_page(body)
    title = _one(main.elements("h1"), "product heading").text()
    if not 3 <= len(title) <= 260 or model in MODELS and not any(alias in title.casefold() for alias in MODELS[model]):
        raise SourceError("The opened BEELLE page does not match this model's product name.")
    specs = _specifications(main)
    product = _one((item for item in products(page.structured) if item.get("@type") == "Product"), "structured product")
    sku = specs.get("SKU", "")
    cart = _one((node for node in main.elements() if "data-product_sku" in node.attrs), "offer purchase control")
    expected = f"AE-{model.rsplit('-', 1)[-1]}" if model.startswith("LX-") else model
    if (not re.fullmatch(re.escape(expected) + r"(?:-[A-Z]{2,8})?", sku)
            or product.get("sku") != sku or cart.attrs.get("data-product_sku") != sku):
        raise SourceError("BEELLE does not publish a consistent SKU for this exact model.")
    offer = product.get("offers")
    if (not isinstance(offer, dict) or offer.get("@type") != "Offer" or offer.get("url") != url
            or (offer.get("seller") or {}).get("name") != SOURCE or offer.get("priceCurrency") != "USD"
            or offer.get("availability") not in {"http://schema.org/InStock", "https://schema.org/InStock"}
            or offer.get("itemCondition") not in {"NewCondition", "http://schema.org/NewCondition", "https://schema.org/NewCondition"}):
        raise SourceError("BEELLE did not confirm a new, in-stock USD offer on the same product record.")
    raw_price = str(offer.get("price", ""))
    visible_price = _one(main.elements(css="tp-price"), "visible product price").text()
    note = _one(main.elements(css="tp-price-note"), "price scope").text().casefold()
    stock = _one(main.elements(css="tp-stock"), "product stock statement").text().casefold()
    moq = _one(main.elements(css="tp-qty-hint"), "minimum order").text().casefold()
    specification = offer.get("priceSpecification") or {}
    spec_price = str(specification.get("price", ""))
    if (not PRICE_PATTERN.fullmatch(raw_price) or not visible_price.startswith("$")
            or not PRICE_PATTERN.fullmatch(visible_price[1:]) or not PRICE_PATTERN.fullmatch(spec_price)
            or specification.get("priceCurrency") != "USD"
            or not Decimal(raw_price) == Decimal(visible_price[1:]) == Decimal(spec_price) > 0
            or "per piece" not in note or "shipping calculated per item at checkout" not in note
            or stock != "in stock — ready to ship" or moq != "1 piece minimum"):
        raise SourceError("A current, available, one-piece USD price could not be reconciled with the public offer.")
    description = " ".join(p.text().casefold() for p in main.elements("p"))
    if "ships from our guangzhou warehouse" not in description or "worldwide delivery" not in description:
        raise SourceError("The exact BEELLE product did not confirm the same worldwide dispatch from Guangzhou.")
    colour = _one((node for node in main.elements("button", "tp-color")
                   if node.attrs.get("aria-pressed") == "true" and "active" in node.classes), "selected color")
    selected = colour.text()
    if not selected or selected != colour.attrs.get("data-name") or len(selected) > 45:
        raise SourceError("BEELLE's selected color is ambiguous.")
    exact = selected.casefold() in COLORS_BY_SKU.get(sku.rsplit("-", 1)[-1], ())
    return title, Decimal(raw_price), specs, ((sku, selected) if exact else ("", ""))


def _require_variant(offer, requested_sku, requested_colour):
    sku, colour = offer[-1]
    seen = colour.casefold().replace(" ", "-")
    if seen == "gray":
        seen = "grey"
    if ((requested_sku and requested_sku != sku)
            or (requested_colour and requested_colour != seen)):
        raise SourceError("The selected color and recorded SKU do not verify the exact requested variant.")


def _rows(model, offer, policy_date, policy_stamp, stamp):
    title, amount, specs, (sku, colour) = offer
    url = _url(model)
    variant = f"{title} · {sku}, {colour}" if sku else f"{title} · {model}"
    base = {"sourceName": SOURCE, "seller": SOURCE, "country": "CN", "shipsFromCountry": "CN",
            "dispatchCity": "Guangzhou", "destinationCountry": "US", "destinationEligibility": "address-not-verified",
            "checkedAt": stamp, "observationDate": stamp[:10], "model": model, "variant": variant,
            "quantity": 1, "packQuantity": 1, "minimumOrderQuantity": 1, "offerRecordUrl": url,
            "recordUrl": url, "source": url, "status": "sourced", "crossBorderOffer": True,
            "offerBasis": "exact-sku" if sku else "listing-model", "purchaseVariantVerified": bool(sku),
            **({"sku": sku, "colour": colour} if sku else {})}
    offer_locator = "Product page > visible per-piece price, stock and MOQ; Product JSON-LD > exact offer"
    precision = "The color and SKU agree." if sku else "The page does not establish a color-specific SKU."
    material = specs.get("Material", "")
    title_material = re.search(r"\b(?:Oxford Fabric|Genuine Leather)\b", title, re.I)
    material_conflict = (f" The listing title says {title_material[0]}, while its Material field says {material}. "
                         "Confirm the outer material before classifying the item."
                         if title_material and material.casefold() == "pu leather" else "")
    rows = [
        {**base, "priceRole": "merchant-retail-ask", "label": "BEELLE published merchandise ask",
         "recordLocator": offer_locator, "offerRecordLocator": offer_locator, "value": f"USD {amount:.2f}",
         "amount": f"{amount:.2f}", "currency": "USD", "unit": "USD per piece", "condition": "New",
         "availabilityStatus": "reported-available", "displayOnly": not sku, "useForCost": bool(sku),
         "conditions": f"Seller reports this listing in stock at a one-piece minimum. {precision} Freight and import charges are additional.{material_conflict}",
         **({"materialConflict": {"recordUrl": url, "checkedAt": stamp, "recordLocator": "Product heading and Specifications > Material",
                                   "conditions": material_conflict.strip()}} if material_conflict else {})},
        {**base, "priceRole": "merchant-dispatch-terms", "label": "BEELLE dispatch and import terms",
         "recordUrl": SHIPPING_URL, "source": SHIPPING_URL, "sellerTermsUrl": TERMS_URL,
         "recordLocator": "Shipping Policy > Where we ship; Shipping cost; Customs, duties, and taxes",
         "checkedAt": policy_stamp, "observationDate": policy_stamp[:10],
         "effectiveDate": policy_date, "effectiveDateBasis": "seller policy last updated",
         "value": "Guangzhou dispatch; freight pending; buyer pays applicable import charges",
         "unit": "shipment terms", "sellerShippingTerm": "DDU", "importChargesPaidBy": "buyer",
         "freightStatus": "pending-verification", "shippingEligibilityScope": "Worldwide per seller policy; address acceptance at checkout",
         "displayOnly": True, "useForCost": False,
         "conditions": "Seller calculates freight by destination, weight and volume. Verify U.S. address acceptance and the final rate at checkout or by written quote."},
        {**base, "priceRole": "merchant-minimum-order", "label": "BEELLE published minimum order",
         "recordLocator": "Product page > Quantity > 1 piece minimum", "value": "1 piece", "unit": "piece",
         "displayOnly": True, "useForCost": False,
         "conditions": "Applies to the published single-piece retail offer. Bulk pricing and stock require an order-specific quote."},
    ]
    dimensions = _parse_dimensions(specs.get("Dimensions"))
    package_dimensions = _parse_dimensions(specs.get("Packaging"))
    product_weight = _weight_grams(specs.get("Weight"))
    packed_weights = {_weight_grams(value) for key, value in specs.items()
                      if key.casefold() in {"packed weight", "packaged weight", "gross weight", "shipping weight"}}
    packed_weight = next(iter(packed_weights)) if len(packed_weights) == 1 else None
    if packed_weight and product_weight and packed_weight < product_weight:
        packed_weight = None
    summaries = []
    extras = {}
    if dimensions:
        extras["productDimensionsCm"] = dimensions
        summaries.append(f"Product {specs['Dimensions']}")
    if package_dimensions:
        extras["packageDimensionsCm"] = package_dimensions
        summaries.append(f"One-piece packaging {specs['Packaging']}")
    if product_weight:
        extras["productWeightGrams"] = product_weight
        summaries.append(f"Product weight {product_weight:g} g")
    if packed_weight:
        extras["packedWeightGrams"] = packed_weight
        summaries.append(f"Packed weight {packed_weight:g} g")
    if extras:
        weight_scope = ("The seller labels the packed weight separately." if packed_weight
                        else "Packed weight is unpublished. Product weight cannot establish the chargeable parcel weight.")
        rows.append({**base, **extras, "priceRole": "merchant-packaging-spec", "label": "BEELLE size and weight",
                     "recordLocator": "Product page > Specifications > Dimensions; Weight; Packaging",
                     "value": "; ".join(summaries), "unit": "per piece", "displayOnly": True, "useForCost": False,
                     "conditions": weight_scope + " Confirm the outer carton dimensions and gross weight for the intended quantity."})
    return rows


def _attempt(url, stamp, status, reason):
    return {"sourceName": SOURCE, "url": url, "checkedAt": stamp, "status": status, "reason": reason}


def _unavailable(url, stamp, attempts, exc):
    if isinstance(exc, SourceError):
        reason = str(exc)[:220]
    elif isinstance(exc, TimeoutError):
        reason = "The public BEELLE record did not answer before the read timeout."
    else:
        reason = "The public BEELLE record could not be verified."
    return {"rows": [], "attempts": [*(row.copy() for row in attempts), _attempt(url, stamp, "unavailable", reason)],
            "reason": reason}


def _offline():
    return os.getenv("AISSISTLY_OFFLINE", "").casefold() in {"1", "true", "yes"}


def _stamp(as_of):
    return as_of.isoformat() if isinstance(as_of, datetime) else as_of or now()


def _fresh(entry, stamp, requested_after):
    current = time.monotonic()
    return bool(entry and entry["stamp"][:10] == stamp[:10]
                and requested_after < entry["openedAt"] <= current < entry["openedAt"] + _FRESH_SECONDS)


def _collection_match(subject, stamp, deadline, robots, requested_after):
    search, collection = _branded_name(subject, "CN_US")
    url = ORIGIN + "/products/?" + urlencode({"collection": collection})
    cache = _CATALOG_CACHE.get(collection)
    if not _fresh(cache, stamp, requested_after):
        _, main = _merchant_page(_checking_url(url, deadline, robots))
        links = {}
        for anchor in main.elements("a"):
            candidate = _page_model(anchor.attrs.get("href"))
            title = anchor.text()
            if candidate and 3 <= len(title) <= 260:
                links.setdefault(candidate, set()).add(title)
            if len(links) > 60:
                raise SourceError("The BEELLE collection exceeds the bounded exact-name search scope.")
        cache = {"links": links, "stamp": stamp, "openedAt": time.monotonic()}
        _CATALOG_CACHE[collection] = cache
    requested = _plain_name(search)
    matching = []
    for model, titles in cache["links"].items():
        # The store appends descriptive subtitles after an em dash. The title before it is also a public name.
        for title in titles:
            if requested in {_plain_name(title), _plain_name(title.partition(" — ")[0])}:
                matching.append((model, title))
    if len(matching) != 1:
        raise SourceError("The opened BEELLE collection did not publish one exact matching product title. Use a seller model or product link.")
    model, title = matching[0]
    return model, title, _attempt(url, cache["stamp"], "opened", "Matched the exact title and product link on the seller's collection.")


def _save_product(model, offer, stamp):
    cached = {"offer": offer, "stamp": stamp, "openedAt": time.monotonic()}
    _PRODUCT_CACHE.pop(model, None)
    if len(_PRODUCT_CACHE) >= _MAX_CACHED_PRODUCTS:
        _PRODUCT_CACHE.pop(next(iter(_PRODUCT_CACHE)))
    _PRODUCT_CACHE[model] = cached
    return cached


def _lookup(queries, stamp, *, refresh=False):
    result = {}
    controls = []
    policies = {}
    target = ROBOTS_URL
    requested_after = time.monotonic() if refresh else 0
    if not _LOCK.acquire(timeout=14):
        reason = SourceError("BEELLE is already being checked in another chat. Retry shortly.")
        return {subject: _unavailable(target, stamp, controls, reason) for subject, _, _, _ in queries}
    try:
        deadline = time.monotonic() + (14 if len(queries) > 1 or any(not model for _, model, _, _ in queries) else 11)
        try:
            if time.monotonic() < _backoff_until:
                raise SourceError("BEELLE requested a pause before further public reads.")
            if not _fresh(_POLICY_CACHE, stamp, requested_after):
                policy = _checking_url(ROBOTS_URL, deadline)
                if not re.search(r"^\s*User-agent\s*:", policy, re.I | re.M) or "<html" in policy.casefold():
                    raise SourceError("BEELLE's public robots policy could not be verified.")
                robots = Robots(policy)
                controls.append(_attempt(ROBOTS_URL, stamp, "opened", "Opened the merchant's public access policy."))
                for target in (SHIPPING_URL, TERMS_URL):
                    policies[target] = _checking_url(target, deadline, robots)
                    controls.append(_attempt(target, stamp, "opened", "Opened the merchant's public terms."))
                target = SHIPPING_URL
                policy_date = _policy(policies[SHIPPING_URL], policies[TERMS_URL], stamp)
                _POLICY_CACHE.update(stamp=stamp, openedAt=time.monotonic(),
                                     robots=robots, policyDate=policy_date, attempts=tuple(controls))
            robots = _POLICY_CACHE["robots"]
            controls = _POLICY_CACHE["attempts"]
            policy_date = _POLICY_CACHE["policyDate"]
            policy_stamp = _POLICY_CACHE["stamp"]
        except _FETCH_ERRORS as exc:
            _stop_access(exc)
            return {subject: _unavailable(target, stamp, controls, exc) for subject, _, _, _ in queries}
        for subject, model, request, order_text in queries:
            title = None
            attempts = controls
            target = _url(model) if model else ORIGIN + "/products/?" + urlencode({"collection": _branded_name(subject, "CN_US")[1]})
            try:
                if time.monotonic() < _backoff_until:
                    raise SourceError("BEELLE requested a pause before further public reads.")
                if model is None:
                    model, title, discovery = _collection_match(subject, stamp, deadline, robots, requested_after)
                    attempts = (*controls, discovery)
                    target = _url(model)
                requested_sku, requested_colour = _variant_request(subject, request, model, order_text)
                cached = _PRODUCT_CACHE.get(model)
                if not _fresh(cached, stamp, requested_after):
                    body = _checking_url(target, deadline, robots)
                    cached = _save_product(model, _purchase_offer(model, body), stamp)
                if title and _plain_name(cached["offer"][0]) != _plain_name(title):
                    raise SourceError("The seller's collection title disagrees with the linked product record.")
                _require_variant(cached["offer"], requested_sku, requested_colour)
                rows = _rows(model, cached["offer"], policy_date, policy_stamp, cached["stamp"])
                reason = (f"BEELLE publishes {rows[0]['value']} per piece for {model}. The seller ships from Guangzhou. "
                          "U.S. address-specific freight and import charges are pending.")
                result[subject] = {"rows": rows, "attempts": [*(row.copy() for row in attempts),
                                                            _attempt(target, cached["stamp"], "opened", reason)],
                                   "reason": reason}
            except _FETCH_ERRORS as exc:
                _stop_access(exc)
                result[subject] = _unavailable(target, stamp, attempts, exc)
    finally:
        _LOCK.release()
    return result


def lookup_beelle_offer(subject, direction, variant=None, *, as_of=None, order_text="", refresh=False):
    """Check a public exact model or SKU for the China-to-US sourcing route."""
    model = _find_model(subject, direction)
    if _offline() or not (model or _branded_name(subject, direction)):
        return None
    return _lookup([(subject, model, variant, order_text or "")], _stamp(as_of), refresh=refresh)[subject]


def lookup_beelle_shortlist(subjects, direction, *, as_of=None, refresh=False):
    """Check at most three distinct models against one shared merchant policy read."""
    if _offline() or not isinstance(subjects, (list, tuple)) or direction != "CN_US":
        return {}
    queries = []
    seen = set()
    for subject in subjects[:12]:
        model = _find_model(subject, direction)
        key = model or (_plain_name(subject) if _branded_name(subject, direction) else None)
        if key and key not in seen:
            queries.append((subject, model, None, ""))
            seen.add(key)
            if len(queries) == 3:
                break
    return _lookup(queries, _stamp(as_of), refresh=refresh) if queries else {}
