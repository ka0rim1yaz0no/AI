"""Join a live delivered package to dated resales without transferring costs between listings."""
from datetime import timedelta
from decimal import Decimal
import re

from completed_sale_records import COMPARISON, REVIEWED, ROLE, exact_match
from marketplace_fee_sources import scheduled_fee, standard_scenario
from open_prices import sku_key
from product_variants import VARIANT_FIELDS, normalized
from resale_economics import (eligible_sale, exact_record, minimum_item_price, observed_sale_time, sale_fee,
                              sourced_amount, usable_completed_sale)
from site_products import amount_key, boundary
from sources import now


def _positive_price(row):
    value = amount_key(row.get("amount"))
    return value and value < 1_000_000_000 and value == value.quantize(Decimal("0.01"))


def _eligible(row, clock):
    return (row.get("priceRole") == ROLE and row.get("status") == "sourced"
            and row.get("country") == "US" and row.get("currency") == "USD"
            and row.get("saleMarketType") == "consumer-resale" and row.get("saleState") == "completed"
            and row.get("priceBasis") == "item-only" and type(row.get("quantity")) is int and row["quantity"] == 1
            and type(row.get("packQuantity")) is int and row["packQuantity"] > 0
            and row.get("transactionId") and row.get("marketplace") and row.get("variant") and row.get("condition")
            and not any(row.get(k) for k in ("comparisonOnly", "conflict", "disputed", "alternativeBundle", "refunded"))
            and _positive_price(row) and usable_completed_sale(row, clock) and boundary(row["checkedAt"]) <= clock)


def _term_matches(term, row):
    from product_prices import matches
    if row.get("marketplace") == "pangobooks-us":
        from pango_sales import key, subject_scope
        scope = subject_scope(term, "CN_US")
        if not scope:
            return False
        # The publisher checks the author when resolving a "title by author" query.
        return (scope["isbn"] == row.get("isbn") if scope["isbn"] else
                key(term).split(" by ", 1)[0] == key(row.get("bookTitle")))
    if re.search(r"\bnew\b", term, re.I) and normalized(row["condition"]) not in {"new", "new with box"}:
        return False
    if row.get("_aliases") and exact_match({"name":term}, row):
        return True
    # Transaction quantity counts orders. The listing matcher needs the
    # package's own count instead (one sale can be a six-pack).
    return matches(term, row["variant"], {**row, "quantity":row["packQuantity"]})


def _candidates(term, rows, clock):
    found = {}
    for row in [*rows, *REVIEWED]:
        if row.get("priceRole") != ROLE or not row.get("transactionId") or not row.get("marketplace"):
            continue
        key = row["marketplace"], str(row["transactionId"])
        # A contradictory record (including a later cancellation) must
        # disqualify the ID, even when that row itself fails the sale filter.
        if not _eligible(row, clock):
            found[key] = None
            continue
        if key in found:
            old = found[key]
            if (old is None or amount_key(old["amount"]) != amount_key(row["amount"])
                    or any(old.get(f) != row.get(f) for f in
                           ("variant", "condition", "observationDate", "packQuantity", "countBasis",
                            "gtin", "mpn", "brand", "bundleKey", "standardCopyConfirmed", *VARIANT_FIELDS))):
                found[key] = None
            continue
        found[key] = row
    return sorted([{k:v for k,v in r.items() if not k.startswith("_")}
                   for r in found.values() if r and _term_matches(term, r)],
                  key=lambda r:observed_sale_time(r, clock), reverse=True)


def _specialist_references(term, rows, clock):
    """Display dated, like-item evidence that cannot support a U.S. retail net."""
    found = {}
    for row in [*rows, *REVIEWED]:
        role = row.get("priceRole")
        if role == COMPARISON:
            if not row.get("_aliases") or not exact_match({"name":term}, row):
                continue
            key = (row["marketplace"], row["transactionId"])
        elif role == ROLE and row.get("marketplace") == "mana-pool-us":
            # No order ID or buyer country. Keep the marketplace's own scope.
            from mana_pool_sales import key as card_key, subject_scope
            scope = subject_scope(term, "CN_US")
            sale_time = boundary(row.get("soldAt"))
            if (not scope or card_key(scope["name"]) != card_key(str(row.get("variant")).split(" · ")[0])
                    or row.get("evidenceMode") != "publisher-api" or row.get("saleState") != "completed"
                    or not row.get("marketplaceVariantId") or not sale_time or not boundary(row.get("checkedAt"))
                    or sale_time > boundary(row["checkedAt"]) or sale_time.date().isoformat() != row.get("observationDate")):
                continue
            key = (row["marketplaceVariantId"], sale_time)
        elif role in ("auction-archive-hammer", "camera-archive-completed-sale"):
            from cameraworth_sales import identity
            from auction_sale_sources import KNOWN_RECORDS
            title = str(row.get("variant")).split(" · ")[0]
            if identity(title) != identity(term) and KNOWN_RECORDS.get(identity(term)) != row.get("recordUrl"):
                continue
            key = (row.get("recordUrl"), row.get("recordLocator"))
        else:
            continue
        if (row.get("status") != "sourced" or not exact_record(row) or not observed_sale_time(row, clock)
                or boundary(row["checkedAt"]) > clock or not row.get("variant") or not _positive_price(row)
                or row.get("conflict") or row.get("disputed") or row.get("refunded")):
            continue
        if key in found:
            prior = found[key]
            if prior is None or any(prior.get(k) != row.get(k) for k in
                                    ("amount", "currency", "variant", "condition", "observationDate")):
                found[key] = None
            continue
        found[key] = {**{k:v for k,v in row.items() if not k.startswith("_")},
                      "market":row.get("market") or row.get("location") or row.get("country"),
                      "comparisonOnly":True, "useForCost":False, "specialistSale":True}
    return sorted((row for row in found.values() if row), key=lambda row:observed_sale_time(row,clock),
                  reverse=True)[:5]


def _match(store, sale, clock):
    # Title resemblance, the query and an offer being in the same category
    # cannot identify a salable unit. Require matching identifier and condition.
    cost = {**store, "recordUrl":store["url"], "currency":"USD"}
    if sale["marketplace"] == "pangobooks-us" and not sale.get("standardCopyConfirmed"):
        return False
    if cost.get("gtin") and sale.get("gtin"):
        code = sku_key(cost["gtin"])
        if not code or code == "0"*14 or code != sku_key(sale["gtin"]):
            return False
        # UPC and its zero-padded EAN/GTIN-14 identify the same package.
        cost["gtin"] = sale["gtin"]
    elif any(normalized(cost.get(field)) in {"", "-", "unknown", "none", "n/a", "na", "does not apply",
                                             "generic", "unbranded", "not applicable"} for field in ("brand","mpn")):
        return False
    if not eligible_sale(sale, cost, "US", clock):
        return False
    if "component" in (store.get("countBasis"), sale.get("countBasis")):
        return False
    if store["packQuantity"] > 1 and (not store.get("countBasis") or store.get("countBasis") != sale.get("countBasis")):
        return False
    return all(normalized(sale.get(f)) == normalized(store.get(f)) for f in VARIANT_FIELDS)


def _delivered(store, sample, clock):
    if (store.get("currency", "USD") != "USD" or store.get("conflict") or store.get("disputed") or not store.get("url")
            or store.get("dutyTreatment") != "included" or not store.get("shippingLocator")
            or not store.get("shippingPostalCode") or store["shippingPostalCode"] != sample.get("postalCode")
            or not (store.get("dutyEvidence") or {}).get("recordUrl") or not (store.get("taxEvidence") or {}).get("recordUrl")
            or not store.get("expiresAt") or not boundary(store["expiresAt"]) or boundary(store["expiresAt"]) <= clock):
        return None
    numbers = [amount_key(store.get(k)) for k in ("price","shippingEstimate","salesTax","deliveredEstimate")]
    if (any(n is None or n >= 1_000_000_000 or n != n.quantize(Decimal("0.01")) for n in numbers)
            or not numbers[0] or sum(numbers[:3]) != numbers[-1]):
        return None
    return numbers[-1]


def _transaction(sale, landed, rows, clock):
    result = {"sale": sale}
    item = amount_key(sale["amount"])
    buyer = sourced_amount(rows, "marketplace-sale-buyer-shipping", sale, "marketplace", clock)
    postage = sourced_amount(rows, "marketplace-sale-fulfillment", sale, "marketplace", clock)
    fee = sale_fee(rows, sale, clock, buyer)
    if buyer and postage and fee and min(buyer[0], postage[0], fee[0]) >= 0:
        result.update(buyerShipping=buyer[1], postage=postage[1], fee=fee[1],
                      projectedNet=str(item + buyer[0] - landed - postage[0] - fee[0]))
    return result


def _screen(landed, schedule, rate, sale, clock, store=None):
    # Use the smallest published band covering a documented packed weight.
    # Never offer a lighter alternative or borrow postage from a different date.
    if rate:
        weight = max((amount_key((row or {}).get("packagedWeightLb")) or 0) for row in (sale, store))
        options = [r for r in (rate, *rate.get("alternatives", [])) if
                   (amount_key(r.get("weightLb",1)) or 0) >= weight and r.get("zone",1)==1 and
                   all(rate.get(k)==r.get(k) for k in ("checkedAt","effectiveDate","recordUrl","sourceName","status","currency","country"))
                   and exact_record(r) and _positive_price(r)]
        rate = {**options[0],"alternatives":options[1:]} if options else None
    if (not schedule or not rate or rate.get("currency") != "USD" or not exact_record(rate)
            or rate.get("sourceName") != "USPS" or rate.get("country") != "US"
            or rate.get("status") != "sourced" or not _positive_price(rate)
            or rate.get("effectiveDate") and (not boundary(rate["effectiveDate"]) or boundary(rate["effectiveDate"]) > clock)
            or not boundary(rate.get("checkedAt")) or not timedelta(0) <= clock-boundary(rate["checkedAt"]) < timedelta(hours=2)):
        return {}
    if sale and sale["marketplace"] != "ebay-us":
        return {}
    # Same fee and rate assumptions for every eligible offer. Never use a
    # mixed-category median or an auction bid as the projected selling price.
    model = {**schedule, "generalReference":False}
    postage = amount_key(rate["amount"])
    floor = minimum_item_price(landed+postage, model)
    if floor is None:
        return {}
    screen = {"breakEven":str(floor), "postage":rate, "schedule":schedule,
              "feeAtBreakEven":str(scheduled_fee(model, sale_basis=floor, order_total=floor))}
    if sale and sale["marketplace"] == "ebay-us":
        revenue = amount_key(sale["amount"])
        fee = scheduled_fee(model, sale_basis=revenue, order_total=revenue)
        if fee is not None:
            screen.update(modeledNet=str(revenue-landed-postage-fee), modeledFee=str(fee))
    return screen


def sales_for_offers(result, archive, quantity, postage=None, *, stamp=None):
    clock = boundary(stamp or now())
    rows = archive.get("rows", [])
    sales = _candidates(result["translatedQuery"], rows, clock)
    sample = result.get("chinaStores") or {}
    evidence = {"attempts":archive.get("attempts", []), "sales":sales[:5], "byOffer":{},
                "references":[row for row in rows if row.get("priceRole") in
                              ("category-sold-benchmark", "auction-closed-high-bid")]}
    evidence["references"].extend(_specialist_references(result["translatedQuery"], rows, clock))
    if ((quantity is not None and (type(quantity) is not int or quantity != 1))
            or type(sample.get("quantity")) is not int or sample["quantity"] != 1):
        return evidence
    schedule = standard_scenario(clock) if sample.get("postalCode") == "97201" else None
    for store in sample.get("listings", []):
        landed = _delivered(store, sample, clock)
        if not landed:
            continue
        matching = [s for s in sales if _match(store, s, clock)]
        matched = matching[0] if matching else None
        item = _transaction(matched, landed, rows, clock) if matched else {}
        if matched:
            item["sampleSales"] = [s for s in matching if s["marketplace"] == matched["marketplace"]]
        if "projectedNet" not in item:
            screen = _screen(landed, schedule, postage, matched, clock, store)
            if screen:
                item["screen"] = screen
        if item:
            evidence["byOffer"][store["url"]] = {**item, "landed":str(landed), "postalCode":sample["postalCode"]}
    return evidence
