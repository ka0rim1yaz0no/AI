"""Bind public international delivery charges to the exact priced offer."""
from decimal import Decimal
import re

from site_products import amount_key, boundary


FREIGHT = "exact-international-freight"
PREPAID = "seller-prepaid-import-charges"
DELIVERED = "merchant-delivered-landed-cost"
BEFORE_DUTIES = "merchant-price-and-international-delivery"
SPREAD = "merchant-delivered-gross-spread"
ROUTES = {"CN_US": ("CN", "US"), "US_CN": ("US", "CN")}
DDP = re.compile(r"\b(?:DDP|Delivered Duty Paid)\b", re.I)
BUYER_EXCEPTION = re.compile(r"\b(?:excluded|unpaid|may apply|may be charged|additional fees apply|"
                             r"personal use|customs deposit|no resale|excludes|except|unless|pay on delivery|D[AU]P|"
                             r"buyer (?:pays|is responsible|must pay)|[A-Z]{3} at checkout)\b", re.I)
SELLER_PAID = re.compile(r"(?:all import duties,? (?:and )?(?:applicable )?taxes,? and (?:customs )?"
                         r"(?:clearance|brokerage) (?:fees|charges) (?:are )?(?:included|paid by the seller)|"
                         r"no (?:additional )?(?:import )?duties,? (?:and )?taxes,? (?:or|and) (?:customs )?"
                         r"(?:clearance|brokerage) (?:fees|charges) (?:are )?(?:due|payable) on delivery)", re.I)
FIELDS = ("label", "value", "sourceName", "status", "recordUrl", "recordLocator", "checkedAt", "effectiveDate",
          "observationDate", "currency", "unit", "country", "variant", "quantity", "conditions")


def components(*rows):
    return [{k: row[k] for k in FIELDS if row.get(k) is not None} for row in rows]


def cash(currency, amount):
    digits = max(2, -amount.normalize().as_tuple().exponent)
    return f"{currency} {amount:,.{digits}f}"


def fresh(row, as_of):
    observed = boundary(row.get("checkedAt"))
    if not observed or not -300 <= (as_of - observed).total_seconds() <= 86400:
        return False
    for key in ("effectiveDate", "expiresAt"):
        if value := row.get(key):
            date = boundary(value, end=key == "expiresAt")
            if not date or (date < as_of if key == "expiresAt" else date > as_of):
                return False
    return True


def bind_delivery(records, direction):
    origin, target = ROUTES[direction]
    result = []
    for shipping in records:
        if (shipping.get("priceRole") != "merchant-buyer-shipping" or shipping.get("status") != "sourced"
                or shipping.get("offerAvailability") != "reported-available" or not shipping.get("shippingOption")
                or shipping.get("shipsFromCountry") != origin or shipping.get("country") != target
                or shipping.get("quantity") != 1 or not shipping.get("sku")):
            continue
        offer = shipping.get("offerRecordLocator")
        matching = [price for price in records
                    if price.get("priceRole") == "merchant-retail-ask" and price.get("status") == "sourced"
                    and price.get("availabilityStatus") == "reported-available" and offer
                    and price.get("recordLocator") in (offer, offer + ".price")
                    and all(price.get(k) == shipping.get(k) for k in ("recordUrl", "sku", "currency"))
                    and shipping.get("variant") in (price.get("sku"), price.get("variant"))]
        amount = amount_key(shipping.get("amount"))
        if len(matching) != 1 or amount is None:
            continue
        price = matching[0]
        value = amount_key(price.get("amount"))
        if value is None or value <= 0:
            continue
        description = shipping.get("deliveryDescription") or ""
        terms = shipping.get("shippingTerms") or ""
        freight = {**shipping, "priceRole": FREIGHT, "label": "Published international delivery for one unit",
                       "variant": price["variant"], "unit": shipping["currency"] + " per one-unit order",
                       "observationDate": shipping["checkedAt"][:10]}
        result.append(freight)
        locality = shipping.get("postalCode") or shipping.get("destinationRegion") or shipping.get("destinationPostalScope")
        if amount > 0 and re.search(r"\b(?:free shipping|shipping included)\b", description, re.I):
            continue
        currency = shipping["currency"]
        total = value + amount
        offered = {**freight, "value": cash(currency, total), "amount": str(total), "status": "calculated",
                   "unit": currency + " per delivered order", "route": direction, "conditional": True,
                   **{key: price[key] for key in ("gtin", "mpn", "brand", "packQuantity") if price.get(key)},
                   "formula": f"{cash(currency, value)} goods + {cash(currency, amount)} delivery = {cash(currency, total)}"}
        if (not locality or not DDP.search(terms) or not SELLER_PAID.search(description)
                or BUYER_EXCEPTION.search(terms + " " + description)):
            result.append({**offered, "label": "Goods and published international delivery", "priceRole": BEFORE_DUTIES,
                           "conditions": (f"One unit of SKU {price['sku']} to {locality or target}. "
                                          "Import duties, taxes and clearance are outside this subtotal."),
                           "calculationInputs": components(price, freight)})
            continue
        clearance = {**freight, "priceRole": PREPAID, "label": "Seller-paid import duties, taxes and clearance",
                     "value": "Included by seller", "unit": "one delivered offer",
                     "recordLocator": shipping["shippingOption"] + ".description and shipping label",
                     "amount": None, "conditions": description, "taxTreatment": "Seller-paid under the published terms"}
        result.extend([clearance, {**offered, "priceRole": DELIVERED, "label": "Landed cost at the published delivered price",
                      "calculationInputs": components(price, freight, clearance),
                      "conditions": (f"One unit of SKU {price['sku']} delivered to {locality}, {target}. "
                                     "Seller covers import duties, taxes and clearance under the quoted delivery option. "
                                     "Any local sales tax or selling costs are separate.")}])
    return result


def add_delivered_spread(report):
    """Compare the lowest verified delivered offer with an independent local resale reference."""
    state = report.get("investmentContext") or {}
    as_of = boundary(report.get("checkedAt"))
    if (not as_of or report.get("economicInputs", {}).get("quantity") != 1
            or set(state.get("fields") or {}) - {"quantity", "target", "budget"}
            or state.get("quoteBlocker") or state.get("shipmentChargeBlocks") or state.get("goal") == "landed-cost"):
        return report
    from investment_checks import market_offer

    rows = [row for section in report["sections"] for row in section["items"]]
    market = ROUTES[report["direction"]][1]
    currency = "USD" if market == "US" else "CNY"
    published = [r for r in rows if r.get("priceRole") == DELIVERED and r.get("status") == "calculated"
                 and r.get("route") == report["direction"] and r.get("currency") == currency and fresh(r, as_of)]
    for cost in sorted(published, key=lambda row: Decimal(row["amount"])):
        trades = [offer for row in rows
                  if row.get("priceRole") == "merchant-retail-ask" and row.get("variant") == cost["variant"]
                  and row.get("recordUrl") != cost.get("recordUrl")
                  and same_catalog_item(cost, row)
                  and (offer := market_offer(row, rows, currency, {market}, as_of))]
        if not trades:
            continue
        price = min(trades, key=lambda offer: offer[3])
        landed = Decimal(cost["amount"])
        difference = price[3] - landed
        spread = {**cost, "label": "Gross spread at the observed resale price", "priceRole": SPREAD,
                  "value": cash(currency, difference), "amount": str(difference),
                  "recordUrl": price[-1]["recordUrl"], "recordLocator": price[-1]["recordLocator"],
                  "formula": f"{cash(currency, price[3])} − {cash(currency, landed)} = {cash(currency, difference)}",
                  "conditions": "One unit sells at the independent local asking price. Selling fees, fulfillment, returns and local taxes still affect net profit.",
                  "calculationInputs": [*cost["calculationInputs"], *components(price[-1])]}
        report["sections"].append({"title": "Published delivered offer and resale scenario", "items": [spread]})
        break
    return report


def same_catalog_item(cost, resale):
    if (cost.get("packQuantity") or 1) != (resale.get("packQuantity") or 1):
        return False
    if cost.get("gtin") and resale.get("gtin"):
        return cost["gtin"] == resale["gtin"]
    return all(cost.get(key) and str(cost[key]).strip().casefold() == str(resale.get(key)).strip().casefold()
               for key in ("brand", "mpn"))
