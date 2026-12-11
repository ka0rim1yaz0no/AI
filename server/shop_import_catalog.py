"""Verify public seller offers found by a free, destination-filtered catalog search."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import re
import time

from checkout_merchants import fetch_record
from delivered_offers import cash
from domestic_delivery_lookup import EXTRA_CONDITION, name_words, normalized, package_count, variant_label
from open_prices import sku_key
from shop_catalog import GUIDE, discover_sellers
from site_crawl import Robots
from sources import SourceError, SourceHTTPError, clipped, now


EDITION = re.compile(r"\b(?:dsp|pro|max|ultra|mini|plus|explore)\b")
STOREFRONT = "Merchant Ajax catalog"
SHOP_CATALOG = "Shop catalog"


def _options_match(name, selected, variants):
    request = f" {normalized(name)} "
    values = selected.get("options")
    if not isinstance(values, list):
        return True
    for index, value in enumerate(values[:3]):
        actual = normalized(value)
        named = set()
        for variant in variants:
            options = variant.get("options") if isinstance(variant, dict) else None
            if isinstance(options, list) and index < len(options):
                option = normalized(options[index])
                if option and f" {option} " in request:
                    named.add(option)
        if named and actual not in named:
            return False
    return True


def _matching_variant(lead, name, document):
    if not isinstance(document, dict) or not isinstance(document.get("variants"), list):
        return None
    variants = [row for row in document["variants"][:250] if isinstance(row, dict)
                and type(row.get("id")) is int and str(row["id"]) == lead["variantId"]]
    if len(variants) != 1:
        return None
    variant = variants[0]
    price = variant.get("price")
    if (variant.get("available") is not True or variant.get("requires_shipping") is not True
            or variant.get("requires_selling_plan") is True or type(price) is not int or price <= 0
            or price != lead["catalogPriceCents"]):
        return None
    brand, title, option, sku = (clipped(value, 140) if isinstance(value, str) else "" for value in (
        document.get("vendor"), document.get("title"), variant.get("public_title") or variant.get("title"), variant.get("sku")))
    label = variant_label(title, option)
    if not name_words(brand) <= name_words(label):
        label = variant_label(brand, label)
    if not title or EXTRA_CONDITION.search(label) or not package_count(label):
        return None
    barcode = sku_key(str(variant.get("barcode") or ""))
    wanted_barcode = sku_key(name)
    if wanted_barcode:
        if wanted_barcode != barcode:
            return None
    elif not name_words(name) <= name_words(label + " " + sku) or not _options_match(name, variant, document["variants"][:250]):
        return None
    if set(EDITION.findall(normalized(label))) - set(EDITION.findall(normalized(name))) and not wanted_barcode:
        return None
    if package_count(name) != package_count(label):
        return None
    return label, brand, sku, barcode, price


def _merchant_filter_scope(lead, checked_at, country):
    if country != "CN":
        return {}
    return {"catalogMerchantCountry": country,
            "catalogMerchantCountryBasis": "Shop catalog merchant-origin filter",
            "catalogMerchantCountryEvidence": {"recordUrl": lead["listing"], "checkedAt": checked_at,
                                               "sourceName": SHOP_CATALOG,
                                               "recordLocator": f"Variant {lead['variantId']} · CN merchant-origin search result"}}


def _catalog_reference(lead, name, checked_at, merchant_scope):
    # The original catalog does not carry a confirmed barcode. A title match is
    # insufficient when the requested identity is a barcode.
    variant = variant_label(lead["title"], *lead["optionLabels"])
    query_words = name_words(name)
    pack = package_count(variant)
    if (sku_key(name) or not query_words or not query_words <= name_words(variant)
            or not pack or pack != package_count(name)):
        return None
    price = Decimal(lead["catalogPriceCents"]).scaleb(-2)
    url = lead["listing"]
    return {"label": "Shop catalog asking price", "value": cash("USD", price), "amount": str(price), "currency": "USD",
            "status": "sourced", "country": "US", "priceRole": "shop-catalog-price-reference", "unit": "USD per listed package",
            "sourceName": SHOP_CATALOG, "seller": lead["seller"], "variant": variant, "variantId": lead["variantId"],
            "source": url, "recordUrl": url, "recordLocator": f"Shop catalog · variants[id={lead['variantId']}] · USD asking price",
            "quantity": 1, "packQuantity": pack, "checkedAt": checked_at, "observationDate": checked_at[:10],
            "catalogAvailability": "listed-available", "priceBasis": "catalog-listed-ask",
            "displayOnly": True, "useForCost": False, "actionablePrice": False, "sourcingMethod": "shop-catalog-reference",
            "conditions": ("Shop returned this exact listing and USD asking price. The seller's current price, stock, "
                           "dispatch warehouse, shipping and import charges still need confirmation."), **merchant_scope}


def _verify(lead, name, deadline):
    item_url = lead["listing"]
    original = item_url.partition("?")[0] + ".js"
    source = {"sourceName": lead["seller"], "url": original, "checkedAt": now()}
    try:
        crawl_policy = fetch_record(lead["origin"] + "/robots.txt", deadline)
        if crawl_policy.strip() and (not re.search(r"^\s*User-agent\s*:", crawl_policy, re.I | re.M)
                                     or "<html" in crawl_policy[:300].lower()):
            raise SourceError("The storefront did not return a recognizable public crawl policy.")
        record = json.loads(fetch_record(original, deadline, robots=Robots(crawl_policy)))
        matched = _matching_variant(lead, name, record)
    except (SourceError, ValueError) as error:
        status = error.status if isinstance(error, SourceHTTPError) else None
        return None, {**source, "status": "blocked" if status in {401, 403, 429} else "unavailable",
                      "reason": clipped(error, 180), **({"httpStatus": status} if status else {})}
    if not matched:
        return None, {**source, "status": "opened-no-match",
                      "reason": "The seller record did not confirm the variant, orderability and asking price together."}
    label, brand, sku, barcode, cents = matched
    price = Decimal(cents).scaleb(-2)
    stamp = now()
    locator = f"Merchant Ajax product record · variants[id={lead['variantId']}]"
    conditions = ("The seller marks this variant available to order and its listed amount matches the USD Shop catalog. "
                  "The price is for one package. Stock on hand, dispatch warehouse, shipping, taxes and duties are separate.")
    row = {"label": "Current seller asking price", "value": cash("USD", price), "amount": str(price), "currency": "USD",
           "status": "sourced", "country": "US", "priceRole": "merchant-retail-ask", "unit": "USD per listed package",
           "sourceName": lead["seller"], "seller": lead["seller"], "variant": label, "variantId": lead["variantId"],
           "brand": brand, "sku": sku, "gtin": barcode, "source": item_url, "recordUrl": item_url, "recordLocator": locator,
           "availabilityStatus": "reported-orderable", "condition": "new", "quantity": 1, "packQuantity": package_count(label),
           "checkedAt": stamp, "observationDate": stamp[:10], "useForCost": False, "actionablePrice": False,
           "sourcingMethod": "shop-catalog", "conditions": conditions,
           "calculationInputs": [{"label": "Exact seller variant and price", "value": cash("USD", price), "status": "sourced",
                                  "sourceName": STOREFRONT, "recordUrl": original, "recordLocator": locator,
                                  "checkedAt": stamp, "observationDate": stamp[:10]}]}
    return row, {**source, "checkedAt": stamp, "status": "confirmed",
                 "reason": "The seller confirmed this variant's listed amount and marked it available to order."}


def lookup(name, search_term, deadline):
    """Bound discovery to one search and reopen a few distinct merchant records."""
    from evidence_prices import merchant_url

    deadline = min(deadline, time.monotonic() + 7)
    source = {"sourceName": "Shop catalog · China sellers", "url": GUIDE, "checkedAt": now()}
    try:
        leads, warnings = discover_sellers(search_term.replace('"', ''), deadline, merchant_country="CN", limit=10)
    except SourceError as error:
        return [], [{**source, "status": "unavailable", "reason": clipped(error, 180)}]
    source["checkedAt"] = now()
    attempts = [{**source, "status": "discovery-only",
                 "reason": ("Searched Shop's China merchant-origin filter with a US destination. The filter describes merchant "
                            "origin. Exact dispatch, checkout prices and charges require seller evidence.")}]
    attempts.extend({**source, "status": "unavailable", "reason": message} for message in warnings)
    requested, barcode = name_words(name), sku_key(name)
    unique = {}
    for lead in leads:
        title = variant_label(lead["title"], *lead["optionLabels"])
        if (not barcode and not requested <= name_words(title + " " + lead["seller"])
                or EXTRA_CONDITION.search(title) or not title or not merchant_url(lead["listing"], product_name=name)
                or not barcode and set(EDITION.findall(normalized(title))) - set(EDITION.findall(normalized(name)))):
            continue
        unique.setdefault(lead["merchantDomain"], lead)
    selected = list(unique.values())[:5]
    if not selected:
        return [], attempts
    if time.monotonic() < deadline:
        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(lambda lead: _verify(lead, name, deadline), selected))
    else:
        outcomes = [(None, {"sourceName": lead["seller"], "url": lead["listing"], "checkedAt": source["checkedAt"],
                            "status": "unavailable", "reason": "The seller lookup reached its time limit."}) for lead in selected]
    attempts.extend(check for _, check in outcomes)
    rows = []
    for lead, (row, _check) in zip(selected, outcomes):
        # The response exposes discovery warnings without machine-readable scope.
        # Leave the merchant-country attribution unset if a filter may have been ignored.
        merchant_scope = _merchant_filter_scope(lead, source["checkedAt"], "CN" if not warnings else None)
        if row:
            rows.append({**row, **merchant_scope})
        elif reference := _catalog_reference(lead, name, source["checkedAt"], merchant_scope):
            rows.append(reference)
    return rows, attempts
