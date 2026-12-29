"""Dated, one-unit US retail quotes confirmed through an anonymous cart or listing."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

from delivery_scope import allows_portland
from delivered_offers import cash, components
from resale_economics import OREGON_TAX, PORTLAND_ZIP
from site_crawl import Robots
from site_products import amount_key, boundary
from sources import SourceError, SourceHTTPError, clipped


CHECKOUT_DELIVERED = "merchant-checkout-delivered-price"
PORTLAND = "Portland, OR 97201"
REVIEW_PERIOD = timedelta(hours=12)
LIVE_WINDOW = timedelta(minutes=15)
LIVE_MODE = "live-merchant-cart-quote"
PRODUCTS = {
    "aeropress-original-85a01": {
        "variant": "AeroPress Original Coffee Maker (85A01)", "brand": "AeroPress", "mpn": "85A01", "gtin": "085276000855",
        "aliases": ("AeroPress", "AeroPress Original", "AeroPress Original Coffee Maker", "AeroPress Coffee Maker Original",
                    "AeroPress Original Coffee Press", "AeroPress 85A01", "085276000855"),
    },
    "ifixit-mako-if145-299-4": {
        "variant": "iFixit Mako Driver Kit, 64 precision bits (IF145-299-4)", "brand": "iFixit", "mpn": "IF145-299-4",
        "gtin": "856235006283",
        "aliases": ("iFixit Mako Driver Kit", "Mako Driver Kit", "iFixit Mako", "iFixit IF145-299-4", "IF145-299-4",
                    "iFixit Mako 64 Bit Driver Kit", "iFixit Mako Driver Kit 64 Precision Bits"),
    },
}

# Merchant variant IDs previously matched to the listed UPC or manufacturer model.
LIVE_STORES = {
    "aeropress-original-85a01": (
        ("AeroPress", "https://aeropress.com/products/aeropress-coffee-maker?variant=43833842598131", "43833842598131"),
        ("Nossa Familia Coffee", "https://www.nossacoffee.com/products/aeropress-coffee-maker-original?variant=43228814639279", "43228814639279"),
        ("AKAR Design", "https://www.akardesign.com/products/aeropress-original-coffee-maker?variant=51454614208801", "51454614208801"),
    ),
    "ifixit-mako-if145-299-4": (
        ("iFixit", "https://www.ifixit.com/products/mako-driver-kit-64-precision-bits", "39371675467879"),
        ("Altex Computers & Electronics", "https://altex.com/products/ifixit-64-bit-driver-kit", "41534266376348"),
        ("Coastal Tool", "https://www.coastaltool.com/products/ifixit-if145-299-4-mako-driver-kit", "44820447396057"),
        ("A & M Digital Technologies", "https://shop.amdigitaltechnologies.com/products/mako-driver-kit-64-precision-bits?variant=43054881046717", "43054881046717"),
    ),
}

# Retail quotes expire rather than becoming a current offer after their check window.
CHECKOUTS = {
    "aeropress-original-85a01": (
        {"seller": "AeroPress", "listing": "https://aeropress.com/products/aeropress-coffee-maker?variant=43833842598131",
         "shippingUrl": "https://aeropress.com/cart", "policyUrl": "https://aeropress.com/pages/shipping-policy",
         "checkedAt": "2026-12-08T18:12:00+00:00", "price": "39.95", "shipping": "7.95",
         "priceLocator": "Variant 43833842598131 · SKU 85A01 · one-unit signed-out cart item price",
         "shippingLocator": "Anonymous cart · variant 43833842598131 × 1 · 97201 · Standard, 3–5 business days",
         "itemTerms": "New AeroPress Original, UPC 085276000855. This cart quoted the standard price. The holiday promotion appeared through a separate entry and is excluded from these standard totals.",
         "shippingTerms": "The anonymous US cart quoted Standard shipping to Portland for one 85A01 with no membership or shipping discount."},
        {"seller": "AeroPress", "listing": "https://aeropress.com/products/aeropress-coffee-maker?variant=43833842598131",
         "shippingUrl": "https://aeropress.com/cart", "policyUrl": "https://aeropress.com/pages/shipping-policy",
         "promotionUrl": "https://aeropress.com/collections/holiday-sale", "promotion": "Automatic 20% holiday sale when shown in cart",
         "checkedAt": "2026-12-08T18:12:46+00:00", "price": "31.96", "shipping": "7.95",
         "priceLocator": "Variant 43833842598131 · SKU 85A01 · signed-out cart after storefront holiday sale entry",
         "shippingLocator": "Anonymous holiday sale cart · variant 43833842598131 × 1 · 97201 · Standard, 3–5 business days",
         "itemTerms": "Two signed-out storefront sessions applied the public 20% holiday discount without a code. The cart also showed a standard price through a separate entry path.",
         "shippingTerms": "The holiday sale cart quoted Standard shipping to Portland for one 85A01."},
        {"seller": "Equator Coffees", "listing": "https://www.equatorcoffees.com/products/aeropress-coffee-maker?variant=32800682803282",
         "shippingUrl": "https://www.equatorcoffees.com/cart", "checkedAt": "2026-12-08T18:12:45+00:00",
         "price": "40.00", "shipping": "7.18", "priceLocator": "Variant 32800682803282 · UPC 085276000855 · one-unit signed-out cart item price",
         "shippingLocator": "Anonymous cart · variant 32800682803282 × 1 · 97201 · USPS Ground Advantage",
         "itemTerms": "New AeroPress Original with UPC 085276000855 and 100 paper filters. The retailer uses its own SKU.",
         "shippingTerms": "The US cart quoted USPS Ground Advantage to Portland for one unit."},
        {"seller": "Home Outlet Direct", "listing": "https://homeoutletdirect.com/products/aeropress-coffee-maker-original?variant=46710272917678",
         "shippingUrl": "https://homeoutletdirect.com/cart", "policyUrl": "https://homeoutletdirect.com/policies/shipping-policy",
         "checkedAt": "2026-12-08T18:12:00+00:00", "price": "39.95", "shipping": "7.95",
         "priceLocator": "Variant 46710272917678 · SKU 85A01 · one-unit signed-out cart item price",
         "shippingLocator": "Anonymous cart · variant 46710272917678 × 1 · 97201 · Standard, 3–5 business days",
         "itemTerms": "New AeroPress Original, UPC 085276000855, one unit in the signed-out cart.",
         "shippingTerms": "The anonymous US cart quoted Standard shipping to Portland for one 85A01."},
        {"seller": "Moto Camp Nerd", "listing": "https://motocampnerd.com/products/aeropress-coffee-maker-original?variant=46653155836143",
         "shippingUrl": "https://motocampnerd.com/cart", "policyUrl": "https://support.motocampnerd.com/en-US/what-is-your-shipping-policy-478993",
         "checkedAt": "2026-12-08T18:12:00+00:00", "price": "39.95", "shipping": "10.34",
         "priceLocator": "Variant 46653155836143 · SKU 85A01 · one-unit signed-out cart item price",
         "shippingLocator": "Anonymous cart · variant 46653155836143 × 1 · 97201 · Standard, 3–5 business days",
         "itemTerms": "New AeroPress Original, UPC 085276000855, one unit in the signed-out cart.",
         "shippingTerms": "The anonymous US cart quoted Standard shipping to Portland for one 85A01."},
    ),
    "ifixit-mako-if145-299-4": (
        {"seller": "iFixit", "listing": "https://www.ifixit.com/products/mako-driver-kit-64-precision-bits",
         "catalogUrl": "https://store.ifixit.com/products/mako-driver-kit-64-precision-bits.js",
         "shippingUrl": "https://www.ifixit.com/Info/US_Domestic_Shipping_Options", "policyUrl": "https://www.ifixit.com/Info/US_Shipping_Policy",
         "checkedAt": "2026-12-08T18:15:18+00:00", "price": "33.96", "shipping": "6.99",
         "priceLocator": "US guest checkout · IF145-299-4 · 64 precision bits · one-unit item subtotal",
         "shippingLocator": "US guest checkout · IF145-299-4 × 1 · Portland street address 97201 · Saver",
         "itemTerms": "New iFixit Mako Driver Kit with 64 precision bits, part IF145-299-4. Signed-out US checkout showed a one-unit subtotal of USD 33.96.",
         "shippingTerms": "The signed-out checkout quoted USD 6.99 for Saver and a USD 40.95 total using an example Portland street address in 97201. The linked policy describes the service. The guest quote is session-specific.",
         "usDispatchConfirmed": True},
        {"seller": "Altex Computers & Electronics", "listing": "https://altex.com/products/ifixit-64-bit-driver-kit",
         "shippingUrl": "https://altex.com/cart", "checkedAt": "2026-12-08T18:16:15+00:00", "price": "39.95", "shipping": "16.07",
         "priceLocator": "Product part IF145-299-4 · signed-out US checkout · one-unit item subtotal",
         "shippingLocator": "Altex guest checkout · IF145-299-4 × 1 · Portland street address 97201 · UPS Ground",
         "itemTerms": "New iFixit Mako Driver Kit with 64 precision bits, part IF145-299-4. Signed-out checkout showed a one-unit subtotal of USD 39.95.",
         "shippingTerms": "The signed-out checkout quoted USD 16.07 UPS Ground and USD 56.02 total using an example Portland street address in 97201."},
    ),
}


def identity(value):
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def catalog_label(name, listing, title):
    """Allow a model omitted from a title only for a previously bound seller variant."""
    if not listing or not isinstance(listing, str):
        return name
    try:
        url = urlsplit(listing)
        variants = parse_qs(url.query, keep_blank_values=True, max_num_fields=40).get("variant")
        if url.scheme != "https" or not variants or len(variants) != 1:
            return name
    except ValueError:
        return name
    for key, product in PRODUCTS.items():
        code = re.compile(r"(?<!\w)" + re.escape(product["mpn"]) + r"(?!\w)", re.I)
        if not code.search(name):
            continue
        label = code.sub(" ", name).strip()
        aliases = {identity(alias) for alias in product["aliases"]}
        if identity(label) not in aliases or identity(title) not in aliases:
            continue
        for _, link, variant in LIVE_STORES[key]:
            known = urlsplit(link)
            if variants == [variant] and (url.netloc, url.path) == (known.netloc, known.path):
                return label
    return name


def checkout_product(subject):
    if isinstance(subject, dict) and subject.get("kind") == "photo category":
        return None
    name = subject.get("name") if isinstance(subject, dict) else subject
    key = identity(name)
    for product_id, product in PRODUCTS.items():
        if key not in {identity(alias) for alias in product["aliases"]}:
            continue
        if isinstance(subject, dict) and any(
            subject.get(field) and identity(subject[field]) != identity(product[field])
            for field in ("brand", "mpn")
        ):
            continue
        return product_id
    return None


def quote_rows(product, quote, *, include_delivery):
    seller, listing, shipping_url = quote["seller"], quote["listing"], quote["shippingUrl"]
    stamp, price, freight = quote["checkedAt"], Decimal(quote["price"]), Decimal(quote["shipping"])
    name, model = product["variant"], product["mpn"]
    expires = boundary(stamp) + (LIVE_WINDOW if quote.get("mode") == LIVE_MODE else REVIEW_PERIOD)
    if provider_expiry := boundary(quote.get("expiresAt")):
        expires = min(expires, provider_expiry)
    scope = {"sourceName": seller, "seller": seller, "marketplace": quote.get("marketplace") or seller, "status": "sourced",
             "country": "US", "currency": "USD", "variant": name, "brand": product["brand"], "mpn": model,
             "packQuantity": 1, "quantity": 1, "condition": "new", "availabilityStatus": "reported-available",
             "checkedAt": stamp, "observationDate": stamp[:10], "expiresAt": expires.isoformat(),
             "evidenceMode": quote.get("mode", "reviewed-us-retail-quote"), "displayOnly": True, "useForCost": False,
             **({"appliedDiscount": quote["appliedDiscount"]} if quote.get("appliedDiscount") else {}),
             **({"gtin": product["gtin"]} if product.get("gtin") else {}),
             **({"couponConditions": quote["promotion"]} if quote.get("promotion") else {}),
             **({"shipsFromCountry": "US"} if quote.get("usDispatchConfirmed") else {})}
    item = {**scope, "priceRole": "merchant-retail-ask", "label": f"{seller} one-unit retail price",
            "recordUrl": listing, "recordLocator": quote["priceLocator"], "amount": str(price), "value": cash("USD", price),
            "unit": "USD per retail package", "conditions": quote["itemTerms"]}
    if not include_delivery:
        return [item]
    delivery = {**scope, "priceRole": "merchant-buyer-shipping", "label": f"{seller} shipping to {PORTLAND}",
                "recordUrl": shipping_url, "recordLocator": quote["shippingLocator"], "amount": str(freight), "value": cash("USD", freight),
                "offerRecordUrl": listing, "offerRecordLocator": item["recordLocator"], "postalCode": PORTLAND_ZIP,
                "destinationRegion": PORTLAND, "unit": "USD per one-unit order", "conditions": quote["shippingTerms"]}
    if quote.get("mode") == LIVE_MODE:
        delivery["cartItemPrice"] = item["value"]
        if quote.get("appliedDiscount") and (discount := amount_key(quote.get("discount"))):
            delivery["cartDiscount"] = cash("USD", discount)
    tax = Decimal(quote.get("tax", "0.00"))
    sales_tax = {"label": "Oregon general sales tax", "status": "sourced", "value": cash("USD", tax), "amount": str(tax),
                 "currency": "USD", "country": "US", "quantity": 1, "unit": "USD per one-unit order", "variant": name,
                 "sourceName": "Oregon Department of Revenue", "recordUrl": OREGON_TAX,
                 "recordLocator": "Sales Tax in Oregon · No general sales or use tax", "checkedAt": stamp,
                 "conditions": "Oregon has no general sales or use tax on this purchase delivered to Portland."}
    if quote.get("taxLocator"):
        sales_tax.update(sourceName=seller, recordUrl=shipping_url, recordLocator=quote["taxLocator"],
                         conditions="The merchant's one-unit cart reported the tax for the checked Portland address.")
    total = price + freight + tax
    policy = ([{"label": "Seller shipping policy", "status": "sourced", "value": "Public shipping terms",
                "sourceName": seller, "recordUrl": quote["policyUrl"], "recordLocator": "U.S. shipping policy",
                "checkedAt": stamp}] if quote.get("policyUrl") else [])
    if quote.get("promotionUrl"):
        policy.append({"label": "Seller’s automatic promotion", "status": "sourced", "value": quote["promotion"], "sourceName": seller,
                       "recordUrl": quote["promotionUrl"], "recordLocator": "Holiday sale · AeroPress Original 85A01", "checkedAt": stamp})
    if quote.get("discoveryUrl"):
        policy.append({"label": "Merchant quote interface", "status": "sourced", "value": "Advertised shipping and cart capabilities",
                       "sourceName": seller, "recordUrl": quote["discoveryUrl"], "recordLocator": "UCP shopping service and fulfillment extension",
                       "checkedAt": stamp})
        policy.append({**item, "label": "Merchant cart item price", "recordUrl": shipping_url})
    if quote.get("taxRule") and quote.get("taxLocator"):
        policy.append({**quote["taxRule"], "label": "Oregon tax rule"})
    if quote.get("taxRule") and not quote.get("taxLocator"):
        sales_tax.update(quote["taxRule"])
    return [item, delivery, {**delivery, "label": f"{seller} delivered total to {PORTLAND}",
            "recordLocator": quote.get("totalLocator") or quote["shippingLocator"] + " · item, shipping and Oregon sales tax", "status": "calculated",
            "priceRole": CHECKOUT_DELIVERED, "amount": str(total), "value": cash("USD", total),
            "salesTax": sales_tax["value"], "taxTreatment": "Oregon has no general sales tax",
            "formula": f"{item['value']} item + {delivery['value']} shipping + {sales_tax['value']} sales tax = {cash('USD', total)}",
            "conditions": "One new unit delivered to the checked ZIP. Price, stock and shipping can change.",
            "calculationInputs": components(item, delivery, sales_tax, *policy)}]


def oregon_tax_rule(stamp, deadline):
    from checkout_merchants import fetch_record
    from cn_market_charts import ChartPage

    source = {"sourceName": "Oregon Department of Revenue", "url": OREGON_TAX, "checkedAt": stamp}
    try:
        rules = Robots(fetch_record("https://www.oregon.gov/robots.txt", deadline))
        page = " ".join(ChartPage(fetch_record(OREGON_TAX, deadline, robots=rules)).root.text().split())
    except (SourceError, ValueError) as exc:
        return None, {**source, "status": "unavailable", "reason": clipped(exc, 180)}
    if not re.search(r"Oregon (?:does not|doesn['’]t) have a general sales or use/transaction tax\.", page, re.I):
        return None, {**source, "status": "opened-no-match", "reason": "The state page did not confirm the expected general sales tax treatment."}
    proof = {"sourceName": source["sourceName"], "status": "sourced", "value": "USD 0.00", "recordUrl": OREGON_TAX,
             "recordLocator": "About sales tax in Oregon · General sales or use/transaction tax", "checkedAt": stamp,
             "conditions": "The destination state has no general sales or use tax. The merchant cart total also reconciled with no tax charge."}
    return proof, {**source, "status": "confirmed", "reason": "Reopened Oregon’s rule for general sales and use tax."}


def live_seller_rows(product, store, stamp, deadline, tax_lookup):
    from domestic_ucp import lookup_domestic_ucp

    seller, listing, variant = store
    url = urlsplit(listing)
    result = lookup_domestic_ucp(f"{url.scheme}://{url.netloc}", listing, variant, expected_gtin=product["gtin"],
                                expected_mpn=product["mpn"], as_of=stamp, postal_code=PORTLAND_ZIP, deadline=deadline)
    return verified_quote_rows(product, store, result, tax_lookup.result()[0])


def verified_quote_rows(product, store, result, tax_rule):
    seller, listing, variant = store
    attempts = [{**row, "sourceName": seller} for row in result["attempts"]]
    quote = result["quote"]
    if not quote:
        return [], attempts
    price, shipping, tax, duty, total = (amount_key(quote.get(field)) for field in ("price", "shipping", "tax", "duty", "total"))
    tax_verified = tax == 0 or quote.get("tax") is None and tax_rule is not None
    if (not price or shipping is None or not tax_verified or (duty != 0 and quote.get("duty") is not None) or total != price + shipping or
            (quote.get("country"), quote.get("currency"), quote.get("quantity"), quote.get("postalCode"), quote.get("variantId")) !=
            ("US", "USD", 1, PORTLAND_ZIP, variant)):
        attempts.append({"sourceName": seller, "url": listing, "checkedAt": quote.get("checkedAt"), "status": "opened-no-match",
                         "reason": "The merchant totals did not reconcile for one exact unit delivered to Portland."})
        return [], attempts
    discount = amount_key(quote.get("discount"))
    applied = f"{cash('USD', discount)} automatic discount applied" if discount else None
    record = {**quote, "seller": seller, "listing": listing, "shippingUrl": quote["recordUrl"], "mode": LIVE_MODE,
              "tax": "0.00", "taxRule": tax_rule,
              "appliedDiscount": applied,
              "itemTerms": "Merchant cart amount for one new unit of this exact variant." + (f" {applied}." if applied else "")}
    return quote_rows(product, record, include_delivery=True), attempts


def catalog_item(product, quote, data, stamp):
    """Use the US storefront's price and stock for the previously verified exact variant."""
    if not isinstance(data, dict) or not isinstance(data.get("variants"), list):
        return None
    variant_id = parse_qs(urlsplit(quote["listing"]).query).get("variant", [None])[0]
    variants = [row for row in data["variants"] if isinstance(row, dict)
                and (variant_id is None or str(row.get("id")) == variant_id)
                and ((str(row.get("barcode", "")).lstrip("0") == product["gtin"].lstrip("0"))
                     or identity(row.get("sku")) == identity(product["mpn"]))]
    if len(variants) != 1:
        return None
    variant = variants[0]
    cents = variant.get("price")
    if (variant.get("available") is not True or type(variant.get("id")) is not int or variant["id"] <= 0
            or type(cents) is not int or not 0 < cents <= 10_000_000):
        return None
    item, = quote_rows(product, {**quote, "checkedAt": stamp, "price": str(Decimal(cents) / 100)}, include_delivery=False)
    return {**item, "evidenceMode": "public-us-product-catalog", "recordLocator": f"Product catalog · variant {variant['id']} · price and availability",
            "conditions": "Current one-unit price and availability from the same US storefront. Delivery charges come from a separate checkout record."}


def refresh_catalog_item(product, quote, stamp):
    from checkout_merchants import fetch_record

    listing = urlsplit(quote["listing"])
    url = quote.get("catalogUrl") or f"{listing.scheme}://{listing.netloc}{listing.path}.js"
    storefront = urlsplit(url)
    attempt = {"sourceName": quote["seller"], "url": url, "checkedAt": stamp}
    deadline = time.monotonic() + 4
    try:
        rules = fetch_record(f"{storefront.scheme}://{storefront.netloc}/robots.txt", deadline)
        if not re.search(r"^\s*User-agent\s*:", rules, re.I | re.M) or "<html" in rules[:300].lower():
            raise SourceError("The storefront did not return a recognizable robots.txt.")
        row = catalog_item(product, quote, json.loads(fetch_record(url, deadline, robots=Robots(rules))), stamp)
    except (SourceError, ValueError) as exc:
        blocked = isinstance(exc, SourceHTTPError) and exc.status == 403
        return None, {**attempt, "status": "blocked" if blocked else "unavailable", "reason": clipped(exc, 180)}
    if row:
        row["recordUrl"] = url
    return row, {**attempt, "status": "confirmed" if row else "opened-no-match",
                 "reason": "Opened the current one-unit catalog price." if row else "No available exact variant with a published price."}


def checkout_evidence(subject, direction, *, as_of, quantity=1, order_text=""):
    result = {"observations": [], "facts": [], "attempts": []}
    product_id = checkout_product(subject)
    clock = boundary(as_of)
    if direction != "CN_US" or not product_id or not clock:
        return result
    include_delivery = quantity == 1 and allows_portland(order_text)
    online = (abs((datetime.now(timezone.utc) - clock).total_seconds()) <= 300
              and os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"1", "true", "yes"})
    product = PRODUCTS[product_id]
    refreshed = set()
    if online and include_delivery:
        deadline = time.monotonic() + 10
        with ThreadPoolExecutor(max_workers=len(LIVE_STORES[product_id]) + 1) as pool:
            tax_check = pool.submit(oregon_tax_rule, as_of, min(deadline, time.monotonic() + 4))
            stores = (pool.submit(live_seller_rows, product, store, as_of, deadline, tax_check) for store in LIVE_STORES[product_id])
            for future in list(stores):
                rows, attempts = future.result()
                result["attempts"].extend(attempts)
                if rows:
                    result["observations"].append(rows[0])
                    result["facts"].extend(rows[1:])
                    refreshed.add(rows[0]["seller"])
            result["attempts"].append(tax_check.result()[1])
    pending = []
    for quote in CHECKOUTS[product_id]:
        if quote["seller"] in refreshed:
            continue
        checked = boundary(quote["checkedAt"])
        if not checked <= clock < checked + REVIEW_PERIOD:
            if checked <= clock and not quote.get("promotion"):
                pending.append(quote)
            continue
        item, *facts = quote_rows(product, quote, include_delivery=include_delivery)
        result["observations"].append(item)
        result["facts"].extend(facts)
        result["attempts"].append({"sourceName": quote["seller"], "url": quote["listing"], "checkedAt": quote["checkedAt"],
                                   "status": "confirmed", "reason": f"Verified a current offer for {PRODUCTS[product_id]['mpn']}."})
    if pending and online:
        with ThreadPoolExecutor(max_workers=min(4, len(pending))) as pool:
            for row, attempt in pool.map(lambda quote: refresh_catalog_item(product, quote, as_of), pending):
                if row:
                    result["observations"].append(row)
                result["attempts"].append(attempt)
    return result
