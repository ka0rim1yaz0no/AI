"""Dated, one-unit US retail quotes confirmed through an anonymous cart or listing."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

from delivered_offers import cash, components
from resale_economics import OREGON_TAX, PORTLAND_ZIP
from site_crawl import Robots
from site_products import boundary
from sources import SourceError, SourceHTTPError, clipped


CHECKOUT_DELIVERED = "merchant-checkout-delivered-price"
PORTLAND = "Portland, OR 97201"
REVIEW_PERIOD = timedelta(hours=12)
POSTAL = re.compile(r"\b(?:zip(?:\s*code)?|postal code|(?:ship(?:ping)?|deliver(?:y|ed)?)\s+to)\s*[:#]?\s*(\d{5})\b", re.I)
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


def checkout_product(subject):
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
    scope = {"sourceName": seller, "seller": seller, "marketplace": quote.get("marketplace") or seller, "status": "sourced",
             "country": "US", "currency": "USD", "variant": name, "brand": product["brand"], "mpn": model,
             "packQuantity": 1, "quantity": 1, "condition": "new", "availabilityStatus": "reported-available",
             "checkedAt": stamp, "observationDate": stamp[:10], "expiresAt": (boundary(stamp) + REVIEW_PERIOD).isoformat(),
             "evidenceMode": "reviewed-us-retail-quote", "displayOnly": True, "useForCost": False,
             **({"gtin": product["gtin"]} if product.get("gtin") else {}),
             **({"couponConditions": quote["promotion"]} if quote.get("promotion") else {}),
             **({"shipsFromCountry": "US"} if quote.get("usDispatchConfirmed") else {})}
    item = {**scope, "priceRole": "merchant-retail-ask", "label": f"{seller} one-unit retail price",
            "recordUrl": listing, "recordLocator": quote["priceLocator"], "amount": str(price), "value": cash("USD", price),
            "unit": "USD per retail kit", "conditions": quote["itemTerms"]}
    if not include_delivery:
        return [item]
    delivery = {**scope, "priceRole": "merchant-buyer-shipping", "label": f"{seller} shipping to {PORTLAND}",
                "recordUrl": shipping_url, "recordLocator": quote["shippingLocator"], "amount": str(freight), "value": cash("USD", freight),
                "offerRecordUrl": listing, "offerRecordLocator": item["recordLocator"], "postalCode": PORTLAND_ZIP,
                "destinationRegion": PORTLAND, "unit": "USD per one-unit order", "conditions": quote["shippingTerms"]}
    sales_tax = {"label": "Oregon general sales tax", "status": "sourced", "value": "USD 0.00", "amount": "0.00",
                 "currency": "USD", "country": "US", "quantity": 1, "unit": "USD per one-unit order", "variant": name,
                 "sourceName": "Oregon Department of Revenue", "recordUrl": OREGON_TAX,
                 "recordLocator": "Sales Tax in Oregon · No general sales or use tax", "checkedAt": stamp,
                 "conditions": "Oregon has no general sales or use tax on this purchase delivered to Portland."}
    total = price + freight
    policy = ([{"label": "Seller shipping policy", "status": "sourced", "value": "Public shipping terms",
                "sourceName": seller, "recordUrl": quote["policyUrl"], "recordLocator": "U.S. shipping policy",
                "checkedAt": stamp}] if quote.get("policyUrl") else [])
    if quote.get("promotionUrl"):
        policy.append({"label": "Seller’s automatic promotion", "status": "sourced", "value": quote["promotion"], "sourceName": seller,
                       "recordUrl": quote["promotionUrl"], "recordLocator": "Holiday sale · AeroPress Original 85A01", "checkedAt": stamp})
    return [item, delivery, {**delivery, "label": f"{seller} delivered total to {PORTLAND}",
            "recordLocator": quote["shippingLocator"] + " · item, shipping and Oregon sales tax", "status": "calculated",
            "priceRole": CHECKOUT_DELIVERED, "amount": str(total), "value": cash("USD", total),
            "salesTax": sales_tax["value"], "taxTreatment": "Oregon has no general sales tax",
            "formula": f"{item['value']} item + {delivery['value']} shipping + {sales_tax['value']} sales tax = {cash('USD', total)}",
            "conditions": "One new unit delivered to the checked ZIP. Price, stock and shipping can change.",
            "calculationInputs": components(item, delivery, sales_tax, *policy)}]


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
    requested_postal = set(POSTAL.findall(order_text or ""))
    include_delivery = quantity == 1 and requested_postal in (set(), {PORTLAND_ZIP})
    pending = []
    for quote in CHECKOUTS[product_id]:
        checked = boundary(quote["checkedAt"])
        if not checked <= clock < checked + REVIEW_PERIOD:
            if checked <= clock and not quote.get("promotion"):
                pending.append(quote)
            continue
        item, *facts = quote_rows(PRODUCTS[product_id], quote, include_delivery=include_delivery)
        result["observations"].append(item)
        result["facts"].extend(facts)
        result["attempts"].append({"sourceName": quote["seller"], "url": quote["listing"], "checkedAt": quote["checkedAt"],
                                   "status": "confirmed", "reason": f"Verified a current offer for {PRODUCTS[product_id]['mpn']}."})
    if (pending and abs((datetime.now(timezone.utc) - clock).total_seconds()) <= 300
            and os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"1", "true", "yes"}):
        with ThreadPoolExecutor(max_workers=min(4, len(pending))) as pool:
            for row, attempt in pool.map(lambda quote: refresh_catalog_item(PRODUCTS[product_id], quote, as_of), pending):
                if row:
                    result["observations"].append(row)
                result["attempts"].append(attempt)
    return result
