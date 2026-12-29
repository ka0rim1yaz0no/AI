"""Verify public seller offers found by a free, destination-filtered catalog search."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import re
import time

from checkout_merchants import fetch_record
from catalog_scope import (merchant_check, option_conflict, same_seller_variant, storefront_currency_html,
                           uncertain_new_condition, us_storefront_url)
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


def _matching_variant(lead, name, document, *, check=None):
    if not isinstance(document, dict) or not isinstance(document.get("variants"), list):
        return None
    variants = [row for row in document["variants"][:250] if isinstance(row, dict)
                and type(row.get("id")) is int and str(row["id"]) == lead["variantId"]]
    if len(variants) != 1:
        return None
    variant = variants[0]
    price = variant.get("price")
    check = check or merchant_check(document, lead["variantId"], lead["catalogPriceCents"])
    if (check["issue"] and check["reasonCode"] != "amount-differs"
            or check["orderabilityIssue"] or variant.get("requires_shipping") is not True or price <= 0):
        return None
    brand, title, option, sku = (clipped(value, 140) if isinstance(value, str) else "" for value in (
        document.get("vendor"), document.get("title"), variant.get("public_title") or variant.get("title"), variant.get("sku")))
    label = variant_label(title, option)
    if option_conflict(name,label,option) or uncertain_new_condition(label,lead.get("seller"),document.get("description")):
        return None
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
    if option_conflict(name,variant," ".join(lead["optionLabels"])) or uncertain_new_condition(variant,lead.get("seller")):
        return None
    from domestic_checkout_records import catalog_label
    label = catalog_label(name, lead["listing"], variant)
    query_words = name_words(label)
    pack = package_count(variant)
    if (sku_key(name) or not query_words or not query_words <= name_words(variant)
            or not pack or pack != package_count(name)):
        return None
    price = Decimal(lead["catalogPriceCents"]).scaleb(-2)
    url = lead["listing"]
    return {"label": "Shop catalog asking price", "value": cash("USD", price), "amount": str(price), "currency": "USD",
            "status": "sourced", "country": "US", "priceRole": "shop-catalog-price-reference", "unit": "USD per listed package",
            "sourceName": SHOP_CATALOG, "seller": lead["seller"], "variant": variant, "variantId": lead["variantId"],
            "matchedProduct": name,
            "source": url, "recordUrl": url, "recordLocator": f"Shop catalog · variants[id={lead['variantId']}] · USD asking price",
            "quantity": 1, "packQuantity": pack, "checkedAt": checked_at, "observationDate": checked_at[:10],
            "catalogAvailability": "listed-available", "priceBasis": "catalog-listed-ask",
            "displayOnly": True, "comparisonOnly": True, "useForCost": False, "actionablePrice": False, "sourcingMethod": "shop-catalog-reference",
            "conditions": ("Shop returned this exact listing and USD asking price. The seller's current price, stock, "
                           "dispatch warehouse, shipping and import charges still need confirmation."), **merchant_scope}


def _market_record(lead, record, policy, deadline):
    """Identify a differing amount in its seller market before comparing it with USD."""
    url, variant, expected = lead["listing"], lead["variantId"], lead["catalogPriceCents"]
    check = merchant_check(record, variant, expected)
    if check["orderabilityIssue"] or check["sellerCurrency"] == "USD" or check["reasonCode"] not in {
            "amount-matched", "currency-differs", "currency-unconfirmed"}:
        return url, record, check

    cart = lead["origin"] + "/cart.js"
    html = None
    try:
        if not check["sellerCurrency"] and time.monotonic() + .45 < deadline:
            # This anonymous request reads only the current market currency.
            # Never create or modify a cart or retain cart data.
            if check["priceConflict"] and policy.allows(cart):
                currency_url = cart
                info = json.loads(fetch_record(cart, deadline, robots=policy))
                currency = info.get("currency") if isinstance(info, dict) else None
            elif policy.allows(url):
                currency_url = url
                html = fetch_record(url, deadline, robots=policy)
                currency = storefront_currency_html(html)
            else:
                return url, record, check
            if currency:
                check = merchant_check(record, variant, expected, storefront_currency=currency)
                check["currencyRecordUrl"] = currency_url

        if check["reasonCode"] != "currency-differs" or time.monotonic() + .9 >= deadline or not policy.allows(url):
            return url, record, check
        html = html or fetch_record(url, deadline, robots=policy)
        local = us_storefront_url(url, html)
        if not local or not policy.allows(local) or time.monotonic() + .85 >= deadline:
            return url, record, check
        local_js = local.partition("?")[0].rstrip("/") + ".js"
        if not policy.allows(local_js):
            return url, record, check
        if storefront_currency_html(fetch_record(local, deadline, robots=policy)) != "USD":
            return url, record, check
        scoped = json.loads(fetch_record(local_js, deadline, robots=policy))
        if same_seller_variant(record, scoped, variant):
            current = merchant_check(scoped, variant, expected, storefront_currency="USD")
            current.update(currencyRecordUrl=local, originalSellerCurrency=check["sellerCurrency"],
                           originalSellerAmount=check["sellerAmount"])
            return local, scoped, current
    except (SourceError, OSError, ValueError, RecursionError):
        # An unavailable market check cannot resolve the earlier mismatch.
        pass
    return url, record, check


def _verify(lead, name, deadline):
    item_url = lead["listing"]
    original = item_url.partition("?")[0] + ".js"
    source = {"sourceName": lead["seller"], "url": original, "checkedAt": now()}
    try:
        crawl_policy = fetch_record(lead["origin"] + "/robots.txt", deadline)
        if crawl_policy.strip() and (not re.search(r"^\s*User-agent\s*:", crawl_policy, re.I | re.M)
                                     or "<html" in crawl_policy[:300].lower()):
            raise SourceError("The storefront did not return a recognizable public crawl policy.")
        policy = Robots(crawl_policy)
        if not policy.allows(original) or not policy.allows(item_url):
            return None, {**source, "status": "blocked", "reason": "The seller's crawl policy restricts this listing."}
        record = json.loads(fetch_record(original, deadline, robots=policy))
        item_url, record, check = _market_record(lead, record, policy, deadline)
        original = item_url.partition("?")[0].rstrip("/") + ".js"
        source.update(url=original, **check)
        matched = _matching_variant(lead, name, record, check=check)
        if matched and check["sellerCurrency"] is None:
            return None, {**source, "issue": "unconfirmed", "variantCheck": "currency-unconfirmed",
                          "reasonCode": "currency-unconfirmed", "status": "opened-no-match",
                          "reason": "The seller and catalog amounts agree numerically. The seller's currency is unconfirmed."}
    except (SourceError, ValueError, RecursionError) as error:
        status = error.status if isinstance(error, SourceHTTPError) else None
        return None, {**source, "status": "blocked" if status in {401, 403, 429, 451} else "unavailable",
                      "reason": clipped(error, 180), **({"httpStatus": status} if status else {})}
    if not matched:
        issue = check["issue"]
        if not issue or check["reasonCode"] == "amount-differs" and not check["orderabilityIssue"]:
            issue = "variant-unconfirmed"
        reason = {"amount-unconfirmed":"The storefront and USD catalog amounts could not be reconciled. Check the market, currency and selected option.",
                  "condition-unconfirmed":"The seller record did not support new condition.",
                  "unavailable":"The seller did not offer this option as a one-time purchase for shipment."}
        if check["reasonCode"] == "currency-differs":
            reason["amount-unconfirmed"] = (f"The storefront uses {check['sellerCurrency']} for this option. "
                                            "The US catalog lists a USD reference. The seller's US price is unconfirmed.")
        return None, {**source, "status": "opened-no-match","variantCheck":issue,
                      "reason":reason.get(issue,"The seller record did not confirm the variant, orderability and asking price together.")}
    label, brand, sku, barcode, cents = matched
    price = Decimal(cents).scaleb(-2)
    stamp = now()
    locator = f"Merchant Ajax product record · variants[id={lead['variantId']}]"
    if check["reasonCode"] == "amount-differs":
        basis = "The seller displays a different USD price for this exact option. The seller amount is shown."
    else:
        basis = "The seller's listed amount matches the USD Shop catalog."
    conditions = basis + " The price is for one package. Stock on hand, dispatch warehouse, shipping, taxes and duties are separate."
    row = {"label": "Current seller asking price", "value": cash("USD", price), "amount": str(price), "currency": "USD",
           "status": "sourced", "country": "US", "priceRole": "merchant-retail-ask", "unit": "USD per listed package",
           "sourceName": lead["seller"], "seller": lead["seller"], "variant": label, "variantId": lead["variantId"],
           "brand": brand, "sku": sku, "gtin": barcode, "source": item_url, "recordUrl": item_url, "recordLocator": locator,
           "availabilityStatus": "reported-orderable", "condition": "new", "quantity": 1, "packQuantity": package_count(label),
           "checkedAt": stamp, "observationDate": stamp[:10], "useForCost": False, "actionablePrice": False,
           "sourcingMethod": "shop-catalog", "conditions": conditions, "catalogPrice": lead["catalogPriceCents"]/100,
           "sellerCurrency": check["sellerCurrency"], "priceBasis": "seller-variant-ask",
           "calculationInputs": [{"label": "Exact seller variant and price", "value": cash("USD", price), "status": "sourced",
                                  "sourceName": STOREFRONT, "recordUrl": original, "recordLocator": locator,
                                  "checkedAt": stamp, "observationDate": stamp[:10]}]}
    if check.get("currencyRecordUrl"):
        row["calculationInputs"].append({"label": "Storefront currency", "value": "USD", "status": "sourced",
                                         "sourceName": STOREFRONT, "recordUrl": check["currencyRecordUrl"],
                                         "recordLocator": "Active storefront currency", "checkedAt": stamp,
                                         "observationDate": stamp[:10]})
    return row, {**source, "checkedAt": stamp, "status": "confirmed", "reason": basis}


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
    for lead in sorted(leads, key=lambda entry: entry["catalogPriceCents"]):
        title = variant_label(lead["title"], *lead["optionLabels"])
        if option_conflict(name,title," ".join(lead["optionLabels"])):
            continue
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
    for lead, (row, check) in zip(selected, outcomes):
        # The response exposes discovery warnings without machine-readable scope.
        # Leave the merchant-country attribution unset if a filter may have been ignored.
        merchant_scope = _merchant_filter_scope(lead, source["checkedAt"], "CN" if not warnings else None)
        if row:
            rows.append({**row, **merchant_scope})
        elif check.get("variantCheck") in ("unavailable","condition-unconfirmed","variant-unconfirmed") or check.get("orderabilityIssue"):
            continue
        elif reference := _catalog_reference(lead, name, source["checkedAt"], merchant_scope):
            if check.get("variantCheck") in {"amount-unconfirmed", "currency-unconfirmed"}:
                reference.update(priceConflict=check["priceConflict"], conditions=check["reason"],
                                 sellerCurrency=check["sellerCurrency"], sellerAmount=check["sellerAmount"],
                                 reasonCode=check["reasonCode"])
            rows.append(reference)
    return rows, attempts
