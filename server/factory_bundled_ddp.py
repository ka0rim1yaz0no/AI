"""Read an exact all-in order total from a factory's own shipping description."""

import re

from delivered_offers import BUYER_EXCEPTION, SELLER_PAID
from site_products import amount_key, exact_count, exact_text, human, types


BUNDLED_LABEL = r"(?:duty[- ]paid delivered(?: order)? total|delivered duty paid(?: order)? total|ddp(?: delivered)?(?: order)? total)"
BUNDLED_AMOUNT = re.compile(rf"\b{BUNDLED_LABEL}\s*:\s*USD\s*\$?\s*"
                            r"(\d{1,10}(?:\.\d{1,4})?|\d{1,3}(?:,\d{3}){1,3}(?:\.\d{1,4})?)"
                            r"(?=[.;](?:\s|$)|$)", re.I)
POSTCODE = re.compile(r"[0-9]{5}")
SHIPPING_INCLUDED = re.compile(r"\b(?:all )?(?:international )?(?:freight|shipping)(?: charges| fees)? (?:is |are )?included\b", re.I)
SALES_TAX_INCLUDED = re.compile(r"\b(?:all applicable )?(?:U\.?S\.? |state and local )?(?:sales|purchase) tax(?:es)? (?:are |is )?included\b", re.I)
CONDITIONAL = re.compile(r"\b(?:estimate(?:d)?|indicative|starts? (?:at|from)|as low as|excluding|subject to (?:a |final )?quote|"
                         r"quote required|additional (?:taxes|fees|charges)|per (?:unit|piece|item)|only|outside the (?:U\.?S\.?|United States)|"
                         r"(?:FOB|EXW|CIF) price|either)\b", re.I)


def _country(region, code):
    return isinstance(region, dict) and human(region.get("addressCountry")).upper() == code


def bundled_ddp_option(graph, offer, details, clock, current):
    """Accept one unitemized order total tied to a priced Offer and one exact route."""
    if (types(offer) != {"Offer"} or types(details) != {"OfferShippingDetails"}
            or not any(details is linked for linked in graph.related(offer.get("shippingDetails")))
            or not current(offer, clock) or not current(details, clock)
            or any(key in details for key in ("shippingRate", "purchaseTax", "shippingSettingsLink", "validForMemberTier"))
            or details.get("doesNotShip") or not _country(details.get("shippingOrigin"), "CN")):
        return None
    region = details.get("shippingDestination")
    quantity = exact_count(details.get("orderQuantity"))
    if (not _country(region, "US") or not quantity or "postalCodeRange" in region
            or not POSTCODE.fullmatch(str(region.get("postalCode", "")))):
        return None
    terms = human(details.get("shippingTerms")).lower()
    description = exact_text(details.get("description"))
    if (terms not in {"ddp", "delivered duty paid"} or BUYER_EXCEPTION.search(description) or CONDITIONAL.search(description)
            or not SHIPPING_INCLUDED.search(description) or not SELLER_PAID.search(description)
            or not SALES_TAX_INCLUDED.search(description)):
        return None
    totals = BUNDLED_AMOUNT.findall(description)
    if len(totals) != 1:
        return None
    total = amount_key(totals[0].replace(",", ""))
    if total is None or not 0 < total <= 10**9:
        return None
    details_path = graph.loc[id(details)] + ".description"
    # A bundled total doesn't imply that the underlying freight or tax was zero.
    return {"originCountry":"CN", "destinationCountry":"US", "destinationPostalCode":str(region["postalCode"]),
            "quantity":quantity, "shippingAmount":None, "shippingIncluded":True, "bundledTotalAmount":str(total),
            "currency":"USD", "shippingName":exact_text(details.get("name") or details.get("shippingLabel")) or "Published DDP shipment",
            "checkedAt":graph.stamp, "importChargesIncluded":True, "purchaseTaxIncluded":True,
            "totalRecordUrl":graph.page, "totalLocator":details_path,
            "freightRecordUrl":graph.page, "freightLocator":details_path,
            "importRecordUrl":graph.page, "importLocator":details_path,
            "taxRecordUrl":graph.page, "taxLocator":details_path}
