"""Bind public international delivery charges to the exact priced offer."""
from decimal import Decimal
import re
from urllib.parse import urlsplit

from product_variants import VARIANT_FIELDS, same_variant_details
from site_products import amount_key, boundary
from sources import now


FREIGHT = "exact-international-freight"
PREPAID = "seller-prepaid-import-charges"
DELIVERED = "merchant-delivered-landed-cost"
BEFORE_DUTIES = "merchant-price-and-international-delivery"
SPREAD = "merchant-delivered-gross-spread"
ROUTES = {"CN_US": ("CN", "US"), "US_CN": ("US", "CN")}
DDP = re.compile(r"\b(?:DDP|Delivered Duty Paid)\b", re.I)
BUYER_EXCEPTION = re.compile(r"\b(?:excluded|unpaid|not (?:covered|included|prepaid)|may apply|may be charged|additional fees apply|"
                             r"personal use|customs deposit|no resale|excludes|except|unless|pay on delivery|DAP|DDU|DPU|"
                             r"buyer (?:pays|is responsible|must pay)|[A-Z]{3} at checkout)\b", re.I)
SELLER_PAID = re.compile(r"(?:all import duties,? (?:and )?(?:applicable )?taxes,? and (?:customs )?"
                         r"(?:clearance|brokerage) (?:fees|charges) (?:are )?(?:included|paid by the seller)|"
                         r"no (?:additional )?(?:import )?duties,? (?:and )?taxes,? (?:or|and) (?:customs )?"
                         r"(?:clearance|brokerage) (?:fees|charges) (?:are )?(?:due|payable) on delivery)", re.I)
PREPAID_AT_DOOR = re.compile(r"\bto US addresses, import duties and customs fees are prepaid \(DDP\), so nothing is charged at your door\b", re.I)
FIELDS = ("label", "value", "sourceName", "status", "recordUrl", "recordLocator", "checkedAt", "effectiveDate",
          "observationDate", "observationDateBasis", "currency", "unit", "country", "variant", "quantity", "conditions")


def components(*rows):
    return [{k: row[k] for k in FIELDS if row.get(k) is not None} for row in rows]


def cash(currency, amount):
    digits = max(2, -amount.normalize().as_tuple().exponent)
    return f"{currency} {amount:,.{digits}f}"


def valid_on(row, as_of):
    if row.get("validityStatus") in {"expired", "future", "not-yet-valid", "conflicting", "conflicting-or-invalid"}:
        return False
    when_ends = {"expiresAt", "priceValidUntil", "validUntil", "validThrough"}
    for key in ("effectiveDate", "validFrom", *when_ends):
        if value := row.get(key):
            expires = key in when_ends
            date = boundary(value, end=expires)
            if not date or (date < as_of if expires else date > as_of):
                return False
    return True


def fresh(row, as_of):
    checked = boundary(row.get("checkedAt"))
    return bool(checked and -300 <= (as_of - checked).total_seconds() <= 86400 and valid_on(row, as_of))


def current_offer(row, as_of):
    """Keep a live offer read separate from an explicitly dated older observation."""
    if (not fresh(row, as_of) or row.get("previousVersion") or row.get("conditionalPrice") is True
            or row.get("availabilityStatus") in {"out-of-stock", "not-reconfirmed", "reported-unavailable"}):
        return False
    observed = row.get("observationDate")
    if not observed:
        # Some publisher offer records are undated and are observed when reopened.
        return True
    observation = boundary(observed)
    checked = boundary(row["checkedAt"])
    if not observation:
        return False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(observed)):
        return observation.date() == checked.date()
    return -300 <= (checked - observation).total_seconds() <= 86400


def same_publisher(left, right):
    try:
        first, second = urlsplit(left or ""), urlsplit(right or "")
        return (first.scheme == second.scheme == "https" and first.hostname and second.hostname
                and first.hostname.removeprefix("www.") == second.hostname.removeprefix("www."))
    except (TypeError, ValueError):
        return False


def import_coverage(shipping, price, as_of):
    """Only accept a distinct policy when the exact service cites that seller's scope."""
    coverage = shipping.get("importCoverage") or {}
    if not isinstance(coverage, dict):
        return None
    description = shipping.get("deliveryDescription") or ""
    documented = coverage.get("conditions") or ""
    terms = shipping.get("shippingTerms") or ""
    if (shipping.get("importConflict") or not DDP.search(terms) or BUYER_EXCEPTION.search(terms+" "+description+" "+documented)
            or not (SELLER_PAID.search(description+" "+documented)
                    or coverage and shipping.get("country")=="US" and PREPAID_AT_DOOR.search(documented))):
        return None
    if coverage and (not coverage.get("recordLocator") or not fresh(coverage,as_of)
                     or not same_publisher(coverage.get("recordUrl"), price.get("recordUrl"))
                     or not documented):
        return None
    if coverage:
        return {key: coverage[key] for key in ("recordUrl", "recordLocator", "checkedAt", "conditions",
                                               "observationDate", "effectiveDate", "validUntil") if coverage.get(key)}
    if shipping["recordUrl"] == price["recordUrl"]:
        return {"recordUrl":shipping["recordUrl"], "recordLocator":shipping["shippingOption"]+".description and shipping label",
                "checkedAt":shipping["checkedAt"], "conditions":description}
    return None


def bind_delivery(records, direction):
    origin, target = ROUTES[direction]
    as_of = boundary(now())
    result = []
    for shipping in records:
        identity_key = "sku" if shipping.get("sku") else "variantId"
        identity = shipping.get(identity_key)
        if (shipping.get("priceRole") != "merchant-buyer-shipping" or shipping.get("status") != "sourced"
                or shipping.get("offerAvailability") != "reported-available" or not shipping.get("shippingOption") or not shipping.get("recordLocator")
                or shipping.get("shipsFromCountry") != origin or shipping.get("country") != target
                or type(shipping.get("quantity")) is not int or shipping["quantity"] != 1 or not identity
                or not shipping.get("currency") or not current_offer(shipping, as_of)):
            continue
        offer = shipping.get("offerRecordLocator")
        record_url = shipping.get("offerRecordUrl") or shipping.get("recordUrl")
        split = record_url != shipping.get("recordUrl")
        if not same_publisher(record_url,shipping.get("recordUrl")) or split and not shipping.get("seller"):
            continue
        matching = [price for price in records
                    if price.get("priceRole") == "merchant-retail-ask" and price.get("status") == "sourced"
                    and price.get("availabilityStatus") == "reported-available" and offer
                    and price.get("recordLocator") in (offer, offer + ".price")
                    and price.get("recordUrl") == record_url
                    and all(price.get(k) == shipping.get(k) for k in (identity_key, "currency"))
                    and (not split or price.get("seller") == shipping["seller"])
                    and shipping.get("variant") and shipping["variant"] in (identity, price.get("variant"))
                    and current_offer(price, as_of)]
        amount = amount_key(shipping.get("amount"))
        if len(matching) != 1 or amount is None:
            continue
        price = matching[0]
        value = amount_key(price.get("amount"))
        if value is None or value <= 0:
            continue
        description = shipping.get("deliveryDescription") or ""
        locality = shipping.get("postalCode") or shipping.get("destinationRegion") or shipping.get("destinationPostalScope")
        if amount > 0 and re.search(r"\b(?:free shipping|shipping included)\b", description, re.I):
            continue
        freight = {**shipping, "priceRole": FREIGHT, "label": "Published international delivery for one unit",
                   "variant": price["variant"], "unit": shipping["currency"] + " per one-unit order"}
        if not freight.get("observationDate"):
            freight.update(observationDate=boundary(shipping["checkedAt"]).date().isoformat(),
                           observationDateBasis="Live record read date")
        result.append(freight)
        currency = shipping["currency"]
        total = value + amount
        package = price.get("packagedWeightRecord") or {}
        pounds = amount_key(price.get("packagedWeightLb"))
        weight = (pounds and isinstance(package, dict) and package.get("status") == "sourced"
                  and package.get("recordUrl") == record_url and package.get("recordLocator")
                  and package.get("variant") == price.get("variant") and type(package.get("quantity")) is int
                  and package["quantity"] == 1 and amount_key(package.get("packagedWeightLb")) == pounds and fresh(package, as_of))
        package_evidence = [package] if weight else []
        offered = {**freight, "value": cash(currency, total), "amount": str(total), "status": "calculated",
                   "unit": currency + " per delivered order", "route": direction, "conditional": True,
                   **{key: price[key] for key in ("gtin", "mpn", "brand", "packQuantity", "bundleKey", "condition", "orderCostId", *VARIANT_FIELDS) if price.get(key)},
                   **({"packagedWeightLb": price["packagedWeightLb"], "packagedWeightRecord": package} if weight else {}),
                   "formula": f"{cash(currency, value)} goods + {cash(currency, amount)} delivery = {cash(currency, total)}"}
        identity_label = "SKU" if identity_key=="sku" else "seller variant"
        coverage = import_coverage(shipping,price,as_of) if locality else None
        if not coverage:
            terms = []
            for key,label in (("importCoverage","Seller’s delivery terms"),("importConflict","Seller’s conflicting payment terms")):
                evidence = shipping.get(key) or {}
                if (isinstance(evidence,dict) and evidence.get("recordLocator") and evidence.get("conditions")
                        and same_publisher(evidence.get("recordUrl"),record_url) and fresh(evidence,as_of)):
                    terms.append({**evidence,"label":label,"sourceName":shipping.get("sourceName"),"status":"sourced"})
            reason = ("The seller’s delivery and payment terms disagree about who pays import charges."
                      if len(terms)==2 else "Final import duty, tax and clearance treatment needs confirmation for this option.")
            result.append({**offered, "label": "Goods and published international delivery", "priceRole": BEFORE_DUTIES,
                           "conditions": f"One unit of {identity_label} {identity} to {locality or target}. {reason}",
                           "calculationInputs": components(price, freight, *terms, *package_evidence)})
            continue
        clearance = {**freight, **coverage, "source":coverage["recordUrl"], "priceRole": PREPAID,
                     "label": "Seller-paid import duties, taxes and clearance",
                     "value": "Included by seller", "unit": "one delivered offer",
                     "observationDate": coverage.get("observationDate"), "observationDateBasis": None, "amount": None,
                     "taxTreatment": "Seller-paid under the published DDP terms"}
        result.extend([clearance, {**offered, "priceRole": DELIVERED, "label": "Landed cost at the published delivered price",
                      "taxTreatment": clearance["taxTreatment"],
                      "calculationInputs": components(price, freight, clearance, *package_evidence),
                      "conditions": (f"One unit of {identity_label} {identity} delivered to {locality}, {target}. "
                                     "The seller lists this delivery option as duty paid. Import charges are bundled. "
                                     "Use the published total before any local sales tax or selling costs. "
                                     "Final checkout can depend on the address and order terms.")}])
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
                 and r.get("route") == report["direction"] and r.get("currency") == currency and current_offer(r, as_of)]
    for cost in sorted(published, key=lambda row: Decimal(row["amount"])):
        trades = [offer for row in rows
                  if row.get("priceRole") == "merchant-retail-ask" and row.get("variant") == cost["variant"]
                  and row.get("recordUrl") != cost.get("recordUrl")
                  and same_catalog_item(cost, row) and current_offer(row, as_of)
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
    if ((cost.get("packQuantity") or 1) != (resale.get("packQuantity") or 1)
            or cost.get("bundleKey") != resale.get("bundleKey")):
        return False
    if any(cost.get(key) and resale.get(key) and str(cost[key]).strip().casefold() != str(resale[key]).strip().casefold()
           for key in ("gtin", "brand", "mpn")):
        return False
    conditions = [str(row.get("condition") or "").strip().casefold() for row in (cost, resale)]
    if all(conditions) and conditions[0] != conditions[1]:
        return False
    same_gtin = bool(cost.get("gtin") and resale.get("gtin"))
    if not same_variant_details(cost, resale, require_sizing=not same_gtin):
        return False
    return same_gtin or all(cost.get(key) and str(cost[key]).strip().casefold() == str(resale.get(key)).strip().casefold()
                            for key in ("brand", "mpn"))
