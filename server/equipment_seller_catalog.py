"""Dated publisher observations for equipment bundles with restricted catalog access."""
from datetime import timedelta
from decimal import Decimal
import re

from delivered_offers import cash, components
from site_products import boundary
from sources import now


REVIEWED_AT = "2026-12-08T17:41:00+00:00"
REVIEW_PERIOD = timedelta(hours=12)
FNIRSI = "https://www.fnirsi.com"
PHONEFIX = "https://www.diyfixtool.com"
FNIRSI_VARIANTS = FNIRSI + "/products/hs-02?variant="
PORTLAND = "Portland, OR 97201"
OREGON_TAX = "https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx"
MODEL = re.compile(r"\bHS[- ]?02A\b", re.I)
OTHER_ITEM = re.compile(r"\b(?:HS[- ]?02B|HS[- ]?03|accessories|tips? only|stand only|charger only|replacement)\b", re.I)
ZIP = re.compile(r"\b(?:zip(?:\s*code)?|postal code)\s*[:#]?\s*(\d{5})\b", re.I)

# Explicit commercial variants. The identifier describes the bundle, independently of the iron's model number.
OFFER_RECORDS = (
    {
        "seller": "FNIRSI", "url": FNIRSI_VARIANTS + "45192934654170", "amount": "35.99",
        "locator": "Selected HS-02A (Blue) · 1 Tip with Bag · None Adapter · price and Package Lists",
        "variant": "FNIRSI HS-02A Blue with I tip, DC-to-USB-C adapter cable, stand and tool bag",
        "bundle": "fnirsi-hs02a-i-dc-adapter-stand-bag-blue",
        "terms": FNIRSI + "/policies/terms-of-service",
        "shipping": FNIRSI + "/policies/shipping-policy",
        "shippingLocator": "Shipping Rates and International Shipping · U.S. local shipping",
        "shippingConditions": "The merchant publishes a U.S. local shipping policy with destination-specific checkout rates.",
        "checkout": {"cost": "0.00", "locator": "Cart · variant 45192934654170 × 1 · OR 97201 · Express Shipping · 3–7 days"},
        "checkedAt": "2026-12-08T17:42:52+00:00",
        "availability": "reported-available", "capture": "Selected variant and its one-unit domestic shipping option individually reviewed",
    },
    {
        "seller": "PHONEFIX", "url": PHONEFIX + "/products/fnirsi-hs-02-100w-soldering-iron-adjustable-constant-temperature",
        "amount": "29.99", "locator": "SKU HS-02A · selected HS-02A-B standard option · price and Packing List",
        "variant": "FNIRSI HS-02A with C245 tip, adapter cable, stand and tool bag (PHONEFIX standard)",
        "bundle": "fnirsi-hs02a-c245-phonefix-adapter-stand-bag",
        "terms": PHONEFIX + "/policies/terms-of-service",
        "shipping": PHONEFIX + "/pages/shipping-policy",
        "shippingLocator": "Shipping Policy · How to know Shipping Cost",
        "shippingFinding": "Delivery price shown at checkout",
        "shippingConditions": ("The shipping policy directs buyers to checkout for the freight charge. The merchant's "
                               "Duties & Taxes policy assigns applicable U.S. import charges to the buyer."),
        "duties": PHONEFIX + "/pages/duties-taxes",
        "availability": "not-reconfirmed", "capture": "Publisher listing copy indexed the previous week. Exact capture day unpublished",
    },
    {
        "seller": "FNIRSI", "url": FNIRSI_VARIANTS + "45192934785242", "amount": "55.99",
        "locator": "Variant 45192934785242 · HS-02A (Blue) · 6 Tips with Bag · None Adapter",
        "variant": "FNIRSI HS-02A Blue with six tips, DC-to-USB-C adapter cable, stand and tool bag",
        "bundle": "fnirsi-hs02a-six-tips-dc-adapter-stand-bag-blue",
        "terms": FNIRSI + "/policies/terms-of-service",
        "shipping": FNIRSI + "/policies/shipping-policy",
        "shippingLocator": "Shipping Rates and International Shipping · U.S. local shipping",
        "shippingFinding": "U.S. warehouse ships to Portland",
        "shippingConditions": "Domestic Express Shipping from a U.S. warehouse to one Portland destination.",
        "checkout": {"cost": "0.00", "locator": "Cart · variant 45192934785242 × 1 · OR 97201 · Express Shipping · 3–7 days"},
        "checkedAt": "2026-12-08T17:42:55+00:00",
        "availability": "reported-available", "capture": "Selected variant and its one-unit domestic shipping option individually reviewed",
    },
)


def eligible_equipment_sellers(subject, direction):
    name = subject.get("name", "") if isinstance(subject, dict) else subject
    return (direction == "CN_US" and isinstance(name, str) and 0 < len(name) <= 180
            and bool(MODEL.search(name)) and not OTHER_ITEM.search(name))


def domestic_rows(record, scope, offer, date):
    checkout = record["checkout"]
    freight_cost = Decimal(checkout["cost"])
    purchase_cost = Decimal(offer["amount"])
    total = purchase_cost + freight_cost
    link = {**scope, **date, "recordUrl": record["url"], "source": record["url"], "postalCode": "97201",
            "destinationRegion": PORTLAND, "offerRecordUrl": record["url"], "offerRecordLocator": record["locator"]}
    policy = {"recordUrl": record["shipping"], "recordLocator": record["shippingLocator"], "sourceName": record["seller"],
              "checkedAt": scope["checkedAt"], "status": "sourced", "label": "Published delivery terms",
              "value": record["shippingConditions"]}
    tax = {"recordUrl": OREGON_TAX, "recordLocator": "Sales Tax in Oregon · About sales tax in Oregon", "status": "sourced",
           "sourceName": "Oregon Department of Revenue", "checkedAt": "2026-12-08T17:44:00+00:00",
           "country": "US", "label": "Oregon general sales tax", "value": "No general sales or use tax"}
    freight = {**link, "recordLocator": checkout["locator"], "priceRole": "alternate-seller-shipping-rate",
               "label": f"{record['seller']} domestic shipping to {PORTLAND}", "amount": str(freight_cost),
               "value": cash("USD", freight_cost), "unit": "USD per one-unit order",
               "conditions": (f"A manually reviewed cart offered Express Shipping from a U.S. warehouse to {PORTLAND} in 3–7 days. "
                              "The rate applies to the selected alternate kit and ZIP."),
               "calculationInputs": components(policy)}
    delivered = {**link, "recordLocator": checkout["locator"] + " · item price, freight and state tax treatment",
                 "priceRole": "alternate-domestic-delivered-price", "status": "calculated", "amount": str(total),
                 "label": f"{record['seller']} domestic delivered purchase to {PORTLAND}",
                 "value": cash("USD", total), "unit": "USD per one-unit order",
                 "formula": f"{cash('USD', purchase_cost)} item + {cash('USD', freight_cost)} freight = {cash('USD', total)}",
                 "conditions": (f"Domestic U.S. warehouse purchase of the selected alternate kit to {PORTLAND}, where Oregon has no "
                                "general sales tax. Reviewed quote depends on stock, destination and quantity."),
                 "taxTreatment": "Oregon has no general sales tax", "calculationInputs": components(offer, freight, policy, tax)}
    return [freight, delivered]


def lookup_equipment_sellers(subject, direction, *, as_of=None, order_text=""):
    """Return alternative asking prices and delivery terms with independent expiry and provenance."""
    result = {"rows": [], "attempts": []}
    stamp = as_of.isoformat() if hasattr(as_of, "isoformat") else as_of or now()
    checked_at = boundary(stamp)
    if not eligible_equipment_sellers(subject, direction) or checked_at is None or checked_at < boundary(REVIEWED_AT):
        return result

    explicit_zips = set(ZIP.findall(order_text or ""))
    for record in OFFER_RECORDS:
        seller = record["seller"]
        if not any(attempt["url"] == record["terms"] for attempt in result["attempts"]):
            result["attempts"].append({"sourceName": seller, "url": record["terms"], "checkedAt": REVIEWED_AT,
                                       "status": "link-only", "reason": "Section 12 restricts automated catalog access. The product link remains available for a direct check."})
        review_stamp = record.get("checkedAt", REVIEWED_AT)
        reviewed = boundary(review_stamp)
        expires = reviewed + REVIEW_PERIOD
        if not reviewed <= checked_at < expires:
            continue
        scope = {"sourceName": seller, "seller": seller, "brand": "FNIRSI", "mpn": "HS-02A",
                 "variant": record["variant"], "bundleKey": record["bundle"], "packQuantity": 1, "quantity": 1,
                 "condition": "new", "checkedAt": review_stamp, "expiresAt": expires.isoformat(), "currency": "USD",
                 "status": "sourced", "displayOnly": True, "useForCost": False, "actionablePrice": False,
                 "alternativeBundle": True, "evidenceMode": "manually-reviewed-equipment-listing"}
        domestic = record.get("checkout")
        if domestic:
            scope.update(country="US", shipsFromCountry="US", shippingOrigin="U.S. warehouse")
        date = {"observationDate": reviewed.date().isoformat()} if record["availability"] == "reported-available" else {}
        offer = {**scope, **date, "recordUrl": record["url"], "source": record["url"], "recordLocator": record["locator"],
                 "label": f"{seller} alternative bundle asking price", "priceRole": "merchant-comparable-ask",
                 "amount": record["amount"], "unit": "USD per retail kit", "value": cash("USD", Decimal(record["amount"])),
                 "availabilityStatus": record["availability"], "observationDateBasis": record["capture"],
                 "conditions": (f"{record['capture']}. One {record['variant']} at its displayed asking price. "
                                "Contents differ from the KU-tip USB-C cable kit. Destination charges remain separate.")}
        result["rows"].append(offer)
        if domestic and (not explicit_zips or explicit_zips == {"97201"}):
            result["rows"].extend(domestic_rows(record, scope, offer, date))
        if domestic:
            continue
        duties = ([{"recordUrl": record["duties"], "recordLocator": "Duties & Taxes · Who will be responsible for my import duty?",
                    "sourceName": seller, "checkedAt": REVIEWED_AT, "status": "sourced", "label": "Import fees",
                    "value": "Applicable U.S. import charges are paid by the buyer"}] if record.get("duties") else [])
        result["rows"].append({**scope, "recordUrl": record["shipping"], "source": record["shipping"],
                               "recordLocator": record["shippingLocator"], "priceRole": "alternate-seller-delivery-policy",
                               "label": f"{seller} delivery terms", "value": record["shippingFinding"],
                               "conditions": record["shippingConditions"], "unit": "published policy",
                               "calculationInputs": duties})
    return result
