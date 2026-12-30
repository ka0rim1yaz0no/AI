"""Compare public factory delivery offers without imputing missing charges."""

import re
from collections import defaultdict
from decimal import Decimal

from delivered_offers import BUYER_EXCEPTION, DDP, SELLER_PAID, current_offer, same_publisher
from delivery_scope import PORTLAND_ZIP, portland_applies
from factory_bundled_ddp import bundled_ddp_option
from site_products import END_FIELDS, START_FIELDS, amount_key, boundary, exact_count, exact_text, human, types, values
from sources import now


ZIP_CODE = re.compile(r"[0-9]{5}")
ZIP_PREFIX = re.compile(r"[0-9]{3,4}")
PREFIX_FIELDS = {"@type", "@id", "addressCountry", "postalCodePrefix", *START_FIELDS, *END_FIELDS}
ORDER_ZIP = re.compile(r"\b([0-9]{5})(?:-[0-9]{4})?\b")
SALES_TAX_INCLUDED = re.compile(r"\b(?:all applicable )?(?:U\.?S\.? |state and local )?(?:sales|purchase) tax(?:es)? (?:are |is )?included\b", re.I)
QUOTE_ONLY_SHIPPING = re.compile(r"\b(?:subject to (?:a )?quot(?:e|ation)|quot(?:e|ation) (?:required|only)|"
                                 r"(?:estimated|indicative) (?:DDP|order total|(?:shipping|freight|delivery) (?:rate|charge|fee)))\b", re.I)
UNBOUND_SHIPPING_CONSTRAINTS = {"orderValue", "seasonalOverride", "weight", "height", "width", "depth"}
UNIT_CODES = {"C62":"unit", "H87":"piece", "EA":"each", "XBG":"bag", "XPK":"pack", "XCT":"carton",
              "XBX":"box", "XST":"set", "SET":"set", "KGM":"kg"}


def destination_zip(destination):
    if not destination or portland_applies(destination):
        return PORTLAND_ZIP
    codes = set(ORDER_ZIP.findall(destination))
    return next(iter(codes)) if len(codes) == 1 else None


def _postal_ranges(graph, destinations):
    """Resolve exact ZIPs, explicit textual prefixes and bounded ZIP ranges."""
    result = set()
    regions = list(graph.related(destinations))
    if any("postalCodePrefix" in r for r in regions):
        # A postalCodePrefix denotes a common text prefix. Keep leading
        # zeros and disjoint zones intact, and never infer one from a ZIP,
        # a state, a wildcard or a nationwide shipping policy.
        from manufacturer_public import _current
        if len(regions) != 1 or len(values(destinations)) != 1:
            return []
        region = regions[0]
        prefixes = values(region["postalCodePrefix"])
        clock = boundary(graph.stamp)
        if (region.keys() - PREFIX_FIELDS or exact_text(region.get("addressCountry")).upper() != "US"
                or "@type" in region and types(region) != {"DefinedRegion"}
                or not clock or not _current(region, clock) or not 1 <= len(prefixes) <= 8
                or not all(isinstance(p, str) and ZIP_PREFIX.fullmatch(p) for p in prefixes)):
            return []
        return sorted({(prefix.ljust(5, "0"), prefix.ljust(5, "9")) for prefix in prefixes})
    for region in regions:
        if human(region.get("addressCountry")).upper() not in {"US", "USA", "UNITED STATES"}:
            continue
        if "postalCode" in region and "postalCodeRange" in region:
            continue
        # An enumerated set of ZIP codes is not a range. Preserve the
        # gaps, including in exclusions, and reject mixed wildcard lists.
        if "postalCode" in region:
            raw=region["postalCode"]
            codes=raw if isinstance(raw,list) else [raw]
            if not 1<=len(codes)<=32 or not all(ZIP_CODE.fullmatch(exact_text(code)) for code in codes):
                continue
            result.update((exact_text(code),exact_text(code)) for code in codes)
        for limits in graph.related(region.get("postalCodeRange")):
            start = exact_text(limits.get("postalCodeBegin"))
            end = exact_text(limits.get("postalCodeEnd"))
            if ZIP_CODE.fullmatch(start) and ZIP_CODE.fullmatch(end) and start <= end:
                result.add((start, end))
    return sorted(result)


def _shipping_scopes(graph, offer, clock, current):
    for details in graph.related(offer.get("shippingDetails")):
        if (types(details) != {"OfferShippingDetails"} or not current(details, clock)
                or details.get("validForMemberTier") or details.get("shippingSettingsLink")):
            continue
        if details.get("doesNotShip") or not details.get("hasShippingService"):
            if details.get("doesNotShip") or not UNBOUND_SHIPPING_CONSTRAINTS.intersection(details):
                yield details, (details,)
            continue
        # ShippingConditions can carry real order quantity and postal scope. A rate
        # with additional unverified constraints is intentionally not considered.
        if details.get("shippingRate") or UNBOUND_SHIPPING_CONSTRAINTS.intersection(details) - {"weight", "height", "depth", "width"}:
            continue
        for service in graph.related(details["hasShippingService"]):
            kind = human(service.get("fulfillmentType")).rsplit("/", 1)[-1]
            if (types(service) != {"ShippingService"} or not current(service, clock)
                    or service.get("validForMemberTier") or kind not in {"", "FulfillmentTypeDelivery"}):
                continue
            for conditions in graph.related(service.get("shippingConditions")):
                if (types(conditions) == {"ShippingConditions"} and current(conditions, clock)
                        and not UNBOUND_SHIPPING_CONSTRAINTS.intersection(conditions)):
                    yield conditions, (details, service, conditions)


def _field(scopes, name):
    found = [record for record in scopes if name in record]
    if found and all(record[name] == found[0][name] for record in found):
        return found[-1][name], found[-1]
    return None, None


def _exact_quantity(value):
    if not isinstance(value, dict):
        return exact_count(value)
    # An open-ended or genuine interval is a threshold, not a shipment count.
    if "value" in value:
        return exact_count(value["value"]) if "minValue" not in value and "maxValue" not in value else None
    lower = exact_count(value.get("minValue"))
    return lower if lower == exact_count(value.get("maxValue")) else None


def _shipping_option(graph, quote, scopes, clock, current, order_unit):
    origin, _ = _field(scopes, "shippingOrigin")
    if not isinstance(origin, dict) or human(origin.get("addressCountry")).upper() not in {"CN", "CHN", "CHINA"}:
        return None
    quantity_scopes = [record[field] for record in scopes for field in ("orderQuantity", "numItems", "eligibleQuantity") if field in record]
    quantities = {_exact_quantity(value) for value in quantity_scopes}
    unit = order_unit or "listed unit"
    for scope in quantity_scopes:
        if isinstance(scope, dict):
            explicit_unit = human(scope.get("unitText")).casefold()
            code = human(scope.get("unitCode")).upper()
            if (code and not UNIT_CODES.get(code) or explicit_unit and code and UNIT_CODES.get(code) != explicit_unit
                    or (explicit_unit or UNIT_CODES.get(code)) not in {None, "", unit}):
                return None
    if len(quantities) != 1 or not (units := next(iter(quantities))):
        return None
    rate = quote.get("shippingRate")
    if not isinstance(rate, dict):
        return None
    freight = amount_key(rate.get("value"))
    currency = human(rate.get("currency"))
    if (freight is None or not 0 <= freight <= 10**9 or "minValue" in rate or "maxValue" in rate
            or not re.fullmatch(r"[A-Z]{3}", currency) or not current(rate, clock)):
        return None
    description, description_source = _field(scopes, "description")
    all_terms = " ".join(human(row.get(field)) for row in scopes for field in ("shippingTerms", "description"))
    terms, _ = _field(scopes, "shippingTerms")
    buyer_charge = BUYER_EXCEPTION.search(all_terms)
    covered = bool(not buyer_charge and DDP.search(human(terms)) and SELLER_PAID.search(exact_text(description)))
    tax_bundled = bool(not buyer_charge and SALES_TAX_INCLUDED.search(exact_text(description)))
    if tax_bundled and any("purchaseTax" in row for row in scopes):
        # A separate charge alongside an inclusive claim is ambiguous.
        return None
    name = next((n for row in reversed(scopes) if (n := exact_text(row.get("name") or row.get("shippingLabel")))),
                "Published shipment")
    option = {"originCountry":"CN", "destinationCountry":"US", "quantity":units, "shippingAmount":str(freight),
              "currency":currency, "shippingName":name, "freightRecordUrl":graph.page,
              "freightLocator":graph.loc[id(quote)] + ".shippingRate.value", "checkedAt":graph.stamp,
              "importChargesIncluded":covered}
    if tax_bundled:
        option.update(purchaseTaxIncluded=True, taxRecordUrl=graph.page,
                      taxLocator=graph.loc[id(description_source)] + ".description")
    elif tax := quote.get("purchaseTax"):
        if isinstance(tax, dict) and human(tax.get("currency")) == currency and current(tax, clock):
            value = amount_key(tax.get("value"))
            if value is not None and 0 <= value <= 10**9 and "minValue" not in tax and "maxValue" not in tax:
                option.update(purchaseTaxAmount=str(value), taxRecordUrl=graph.page,
                              taxLocator=graph.loc[id(quote)] + ".purchaseTax.value")
    if covered:
        option.update(importRecordUrl=graph.page, importLocator=graph.loc[id(description_source)] + ".description")
    return option


def published_delivery(graph, offer, clock, current, *, order_unit=None):
    """Read shipment-bound rates or bundled totals attached to the priced offer."""
    result = []
    excluded = []
    for quote, scopes in _shipping_scopes(graph, offer, clock, current):
        destinations, _ = _field(scopes, "shippingDestination")
        ranges = _postal_ranges(graph, destinations)
        if any(scope.get("doesNotShip") for scope in scopes):
            # An explicit delivery exception is never overridden by a wider offer.
            excluded.extend(ranges or [("00000", "99999")])
            continue
        if not ranges:
            continue
        if any(QUOTE_ONLY_SHIPPING.search(human(scope.get(field))) for scope in scopes for field in ("name", "description", "shippingTerms")):
            continue
        option = _shipping_option(graph, quote, scopes, clock, current, order_unit)
        if option is None and len(scopes) == 1 and "shippingRate" not in quote:
            option = bundled_ddp_option(graph, offer, quote, clock, current)
        if option:
            result.extend({**option, **({"destinationPostalCode":start} if start == end else
                                        {"destinationPostalStart":start, "destinationPostalEnd":end})}
                          for start, end in ranges)
    return [{**option, "excludedPostalRanges":excluded} if excluded else option for option in result]


def _source(option, offer, role, clock):
    record = option.get(role + "RecordUrl")
    locator = option.get(role + "Locator")
    if (same_publisher(record, offer["url"]) and isinstance(locator, str) and locator.strip()
            and current_offer(option, clock)):
        return {"url":record, "locator":locator, "checkedAt":option["checkedAt"]}
    return None


def _quotable(offer, quantity):
    if offer.get("appliesToQuantity") is True:
        return True
    # A standard in-stock Offer without wholesale terms can quote one sale unit.
    return (quantity == 1 and offer.get("standardUnitOffer") is True
            and not any(offer.get(k) is not None for k in ("minOrderQuantity", "tierMinQuantity", "tierMaxQuantity")))


def _variant_key(offer):
    identity = offer.get("gtin") or str(offer.get("modelKey") or "").casefold()
    return (identity or offer["url"], offer.get("packQuantity"), offer.get("unit"))


def _listing_key(offer):
    return (offer["url"], offer.get("supplier"), offer.get("title"), *_variant_key(offer))


def _tier_bound(offer, side):
    fields = (f"tier{side.title()}Quantity", f"{side}Quantity")
    counts = {exact_count(offer[field]) for field in fields if offer.get(field) is not None}
    return next(iter(counts)) if len(counts) == 1 and None not in counts else None


def _minimum_candidate(rows):
    declared = {exact_count(row["minOrderQuantity"]) for row in rows if row.get("minOrderQuantity") is not None}
    if len(declared) > 1 or None in declared or 0 in declared:
        return None, None
    if declared:
        return next(iter(declared)), "merchant-minimum"
    tiers = [_tier_bound(row, "min") for row in rows]
    # An unscoped parallel offer prevents a claim about the lowest published tier.
    return (min(tiers), "lowest-published-tier") if all(tiers) else (None, None)


def _tier_covers(row, quantity):
    low, high = _tier_bound(row, "min"), _tier_bound(row, "max")
    if ((low is None and any(row.get(field) is not None for field in ("tierMinQuantity", "minQuantity")))
            or (high is None and any(row.get(field) is not None for field in ("tierMaxQuantity", "maxQuantity")))):
        return False
    return (low or 1) <= quantity and (high is None or quantity <= high)


def _minimum_record(offer, quantity, basis):
    return {**{key:offer[key] for key in ("title", "supplier", "url", "checkedAt", "recordLocator", "unit",
                                         "packQuantity", "manufacturerStatus", "terms", "minOrderEvidence")
               if offer.get(key) is not None},
            "quantity":quantity, "minOrderQuantity":quantity, "minimumBasis":basis}


def _minimum_scope(offers, guides, clock):
    listings = defaultdict(list)
    for offer in offers:
        listings[_listing_key(offer)].append(offer)
    minimums, eligible = {}, []
    for key, rows in listings.items():
        minimum, basis = _minimum_candidate(rows)
        if minimum is None:
            continue
        covered = [row for row in rows if _tier_covers(row, minimum)]
        # Multiple different item prices at the same MOQ are contradictory offers.
        if len({amount_key(row.get("price")) for row in covered}) == 1:
            eligible.extend((row, minimum, basis) for row in covered)
        minimums[key] = _minimum_record(next(iter(covered), rows[0]), minimum, basis)
    for guide in guides:
        minimum = exact_count(guide.get("minOrderQuantity"))
        if (not minimum or not guide.get("url") or guide.get("manufacturerStatus") not in
                (None, "manufacturer-declared", "factory-owner-declared")
                or not current_offer(guide, clock)):
            continue
        key = _listing_key(guide)
        previous = minimums.get(key)
        if previous is None or previous["minimumBasis"] == "published-guide" and minimum < previous["quantity"]:
            minimums[key] = _minimum_record(guide, minimum, "published-guide")
    return eligible, list(minimums.values())[:8]


def _covers_destination(option, postal_code):
    if any(start <= postal_code <= end for start, end in option.get("excludedPostalRanges", ())):
        return False
    if option.get("destinationPostalCode"):
        return option["destinationPostalCode"] == postal_code
    start = option.get("destinationPostalStart", "")
    end = option.get("destinationPostalEnd", "")
    return ZIP_CODE.fullmatch(start) and ZIP_CODE.fullmatch(end) and start <= postal_code <= end


def _shipment_rows(offer, postal_code, quantity, basis, clock):
    item = amount_key(offer.get("price"))
    goods = item * quantity if item and item > 0 else None
    routes = defaultdict(dict)
    for option in offer.get("deliveryOptions", ()):
        if (option.get("originCountry") != "CN" or option.get("destinationCountry") != "US"
                or not _covers_destination(option, postal_code) or option.get("quantity") != quantity
                or option.get("currency") != "USD"):
            continue
        freight = amount_key(option.get("shippingAmount"))
        freight_evidence = _source(option, offer, "freight", clock)
        import_evidence = _source(option, offer, "import", clock) if option.get("importChargesIncluded") is True else None
        tax_evidence = _source(option, offer, "tax", clock)
        tax_bundled = option.get("purchaseTaxIncluded") is True and bool(tax_evidence)
        sales_tax = Decimal(0) if tax_bundled else amount_key(option.get("purchaseTaxAmount")) if tax_evidence else None
        if sales_tax is not None and not 0 <= sales_tax <= 10**9:
            continue
        total_evidence = _source(option, offer, "total", clock)
        bundled = amount_key(option.get("bundledTotalAmount")) if total_evidence else None
        shipping_included = option.get("shippingIncluded") is True and bundled is not None and bool(freight_evidence)
        if shipping_included and tax_bundled and import_evidence and (goods is None or bundled >= goods) and 0 < bundled <= 10**12:
            total = bundled
            freight = None
        elif goods is not None and freight is not None and 0 <= freight <= 10**9 and freight_evidence:
            total = goods + freight + sales_tax if import_evidence and sales_tax is not None else None
            shipping_included = False
        else:
            continue
        method = option.get("shippingName") or "Published shipment"
        amounts = (freight, bool(import_evidence), sales_tax, tax_bundled, total)
        row = {"title":offer["title"], "supplier":offer["supplier"], "url":offer["url"], "checkedAt":offer["checkedAt"],
               "currency":"USD", "goodsAmount":str(goods) if goods is not None else None,
               "shippingAmount":str(freight) if freight is not None else None, "shippingName":method,
               "shippingIncluded":shipping_included, "purchaseTaxAmount":str(sales_tax) if sales_tax is not None else None,
               "purchaseTaxIncluded":tax_bundled, "packQuantity":offer.get("packQuantity"), "quantity":quantity,
               "unit":offer.get("unit"), "freightEvidence":freight_evidence, "importEvidence":import_evidence, "taxEvidence":tax_evidence}
        for key in ("manufacturerStatus", "manufacturerAddressCountry", "manufacturerUrl", "countryOfOrigin",
                    "gtin", "modelKey", "minOrderQuantity", "tierMinQuantity", "tierMaxQuantity", "promotion",
                    "condition", "expiresAt", "variant", "marketplaceUrl"):
            if offer.get(key) is not None:
                row[key] = offer[key]
        if basis:
            row.update(minOrderQuantity=quantity, minimumBasis=basis)
        if locator := offer.get("recordLocator"):
            row["goodsEvidence"] = {"url":offer["url"], "locator":locator, "checkedAt":offer["checkedAt"]}
        if total is not None:
            row["totalAmount"] = str(total)
        if shipping_included:
            row["totalEvidence"] = total_evidence
        routes[method][amounts] = row
    return routes


def _total_order(row):
    return Decimal(row["totalAmount"]), row["quantity"], row["url"], row["shippingName"]


def summarize_delivery(offers, postal_code, quantity, *, at_minimum=False, minimum_guides=()):
    mode = "minimum-order" if at_minimum else "requested-quantity"
    summary = {"mode":mode, "postalCode":postal_code, "quantity":None if at_minimum else quantity,
               "matches":[], "partial":[], "comparableGroups":0, "lowest":None}
    clock = boundary(now())
    factory_offers = [row for row in offers if row.get("manufacturerStatus") == "manufacturer-declared"
                      and row.get("currency") == "USD" and current_offer(row, clock)]
    if at_minimum:
        selected, summary["minimumOrders"] = _minimum_scope(factory_offers, minimum_guides, clock)
    else:
        selected = [(offer, quantity, None) for offer in factory_offers if _quotable(offer, quantity)]
    if not postal_code:
        return summary

    observations = defaultdict(dict)
    for offer, units, basis in selected:
        identity = (_listing_key(offer), _variant_key(offer), units)
        for method, options in _shipment_rows(offer, postal_code, units, basis, clock).items():
            observations[(identity, method)].update(options)
    groups, partial = defaultdict(list), []
    for ((_, variant, units), _), observed in observations.items():
        if len(observed) != 1:
            continue
        row = next(iter(observed.values()))
        if "totalAmount" in row:
            # Product, pack, sale unit and order quantity all have to agree.
            groups[(*variant, units)].append(row)
        else:
            partial.append(row)
    matches = [{**min(rows, key=_total_order), "comparedOffers":len({row["url"] for row in rows})}
               for rows in groups.values()]
    summary["matches"] = sorted(matches, key=_total_order)
    summary["lowest"] = next(iter(summary["matches"]), None)
    summary["comparableGroups"] = len(groups)
    summary["partial"] = partial[:4]
    return summary
