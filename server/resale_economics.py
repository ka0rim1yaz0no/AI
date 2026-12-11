"""Compare a published acquisition offer with a matching completed resale."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from urllib.parse import urlsplit

from delivery_scope import PORTLAND_ZIP, portland_applies, requested_delivery
from delivered_offers import DELIVERED, ROUTES, cash, components, current_offer, fresh, same_catalog_item, valid_on
from product_variants import VARIANT_FIELDS, normalized
from site_products import amount_key, boundary


COMPLETED_SPREAD = "completed-resale-item-spread"
TRANSACTION_FEE = "marketplace-completed-sale-fee"
PROJECTED_NET = "completed-resale-projected-net"
BENCHMARK_FEE = "benchmark-marketplace-fee"
BENCHMARK_POSTAGE = "benchmark-domestic-fulfillment"
BENCHMARK_CEILING = "benchmark-landed-cost-ceiling"
BENCHMARK_NET = "benchmark-one-unit-net"
BENCHMARK_RESALE_FLOOR = "benchmark-resale-floor-after-fees"
PRICE_PARITY_NET = "benchmark-price-parity-net"
ALTERNATE_PROCEEDS = "alternate-marketplace-net-proceeds"
DOCUMENTED_SALES = "documented-completed-sales"
AUCTION_PRICE_BASIS = "government auction hammer price"
SALE_WINDOW_DAYS = 90
OREGON_TAX = "https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx"
DELAWARE_TAX = "https://revenue.delaware.gov/business-tax-forms/exemption-certificates/"
CONTIGUOUS_US = {"contiguous united states", "contiguous united states street address",
                 "continental united states", "contiguous us", "lower 48 united states"}
ALTERNATE_MARKETS = {"mana-pool-us":"Mana Pool", "pangobooks-us":"PangoBooks"}


def ebay_scenario(fee_scope="Most Categories"):
    return (f"Models one sale to an Oregon buyer with seller-paid shipping under eBay’s {fee_scope} No Store "
            "schedule and within the free insertion allowance. It assumes no paid promotions, handling or account surcharges. "
            "Oregon has no general sales tax.")


def exact_record(row):
    try:
        url = urlsplit(row.get("recordUrl") or "")
    except ValueError:
        return False
    return bool(url.scheme == "https" and url.hostname and url.path.strip("/")
                and not url.username and not url.password and row.get("recordLocator"))


def observed_sale_time(row, as_of):
    """Return a recent transaction date, regardless of the later read date."""
    observed = boundary(row.get("observationDate"))
    checked = boundary(row.get("checkedAt"))
    if (observed and checked and observed <= min(checked, as_of)
            and (as_of.date() - observed.date()).days < SALE_WINDOW_DAYS):
        return observed
    return None


def usable_completed_sale(row, as_of):
    """Historical transaction records keep their original verification date."""
    return bool(observed_sale_time(row, as_of) and exact_record(row) and (
        fresh(row, as_of) or (row.get("evidenceMode") == "manually-reviewed-marketplace-record"
                             and valid_on(row, as_of))))


def documented_sale_counts(rows, as_of):
    """Count distinct, recent completed records within each published variant scope."""
    scope_fields = ("marketplace", "country", "market", "currency", "variant", "brand", "mpn", "gtin",
                    "sku", "isbn", "variantId", "marketplaceVariantId", "bundleKey", "packQuantity", "condition",
                    *VARIANT_FIELDS)
    transactions = {}
    for row in rows:
        amount = amount_key(row.get("amount"))
        if (row.get("priceRole") != "marketplace-completed-sale" or row.get("status") != "sourced"
                or row.get("saleState") != "completed" or row.get("saleMarketType") != "consumer-resale"
                or row.get("priceBasis") != "item-only" or amount is None or amount <= 0
                or not all(row.get(key) for key in ("marketplace", "variant", "condition", "packQuantity"))
                or not usable_completed_sale(row, as_of)):
            continue
        observed = observed_sale_time(row, as_of).date().isoformat()
        if row.get("transactionId"):
            record_key = ("transaction", str(row["transactionId"]))
        elif (row["marketplace"] == "mana-pool-us" and row.get("evidenceMode") == "publisher-api"
              and row.get("marketplaceVariantId") and (sold_at := boundary(row.get("soldAt")))
              and sold_at.date().isoformat() == observed and sold_at <= min(as_of, boundary(row["checkedAt"]))):
            # The publisher does not expose transaction IDs. Count distinct sale times
            # conservatively and suppress conflicting records for the same instant.
            record_key = ("publisher timestamp", row["marketplaceVariantId"], sold_at.isoformat())
        else:
            continue
        scope = tuple(normalized(row.get(key)) for key in scope_fields)
        key = scope[0], record_key
        signature = scope, observed, amount, row.get("quantity")
        transactions.setdefault(key, {}).setdefault(signature, row)
    groups = {}
    for records in transactions.values():
        if len(records) == 1:
            (scope, observed, _, _), row = next(iter(records.items()))
            groups.setdefault(scope, []).append((observed, row))
    results = []
    for records in groups.values():
        ordered = sorted(records, key=lambda entry: entry[0])
        end, last = ordered[-1]
        start = ordered[0][0]
        items = [row for _, row in ordered]
        count = len(items)
        result = {key:last[key] for key in (*scope_fields, "sourceName", "recordUrl", "matchedSubject") if last.get(key)}
        inputs = [{**proof, **{key: row[key] for key in ("transactionId", "marketplace", "soldAt") if row.get(key)}}
                  for row, proof in zip(items, components(*items))]
        results.append({**result, "label":"Completed sales documented", "priceRole":DOCUMENTED_SALES,
                        "value":f"{count} documented {'sale' if count == 1 else 'sales'}", "amount":str(count),
                        "unit":"completed transaction records", "checkedAt":as_of.isoformat(timespec="seconds"),
                        "observationDate":end, "periodStart":start, "periodEnd":end,
                        "recordLocator":f"Completed sale sample · {last['recordLocator']}",
                        "status":"calculated", "displayOnly":True, "useForCost":False,
                        "formula":f"Distinct matching completed-sale records = {count}",
                        "conditions":"Counts reviewed public sale records in this sample for the listed marketplace, variant, condition and pack. Total volume and later returns remain unpublished.",
                        "calculationInputs":inputs})
    return results


def add_documented_sale_counts(report):
    as_of = boundary(report.get("checkedAt"))
    if as_of:
        rows = [row for section in report.get("sections", []) for row in section.get("items", [])]
        if counts := documented_sale_counts(rows, as_of):
            report["sections"].append({"title":"Documented completed sales", "items":counts})
    return report


def applies_to_portland(offer):
    if postal := offer.get("postalCode"):
        return postal == PORTLAND_ZIP
    return any(str(offer.get(key) or "").strip().casefold() in CONTIGUOUS_US for key in
               ("destinationPostalScope", "destinationRegion"))


def eligible_sale(row, cost, market, as_of):
    condition = str(cost.get("condition") or "").strip().casefold()
    return (row.get("priceRole") == "marketplace-completed-sale" and row.get("status") == "sourced"
            and row.get("saleMarketType") == "consumer-resale" and row.get("saleState") == "completed"
            and row.get("priceBasis") == "item-only"
            and row.get("country") == market and row.get("currency") == cost.get("currency")
            and type(row.get("quantity")) is int and row["quantity"] == 1
            and type(row.get("packQuantity")) is int and row["packQuantity"] > 0
            and type(cost.get("packQuantity")) is int and cost["packQuantity"] > 0
            and row.get("marketplace") and row.get("transactionId")
            and usable_completed_sale(row, as_of) and row.get("recordUrl") != cost.get("recordUrl")
            and condition and condition == str(row.get("condition") or "").strip().casefold()
            and same_catalog_item(cost, row) and bool(amount_key(row.get("amount"))))


def sourced_amount(rows, role, parent, binding, as_of):
    """An explicit zero is allowed. Missing, conflicting or unrelated amounts are unavailable."""
    record_key = "transactionId" if binding == "marketplace" else "orderCostId"
    if not parent.get(record_key) or not parent.get(binding):
        return None
    candidates = [row for row in rows if row.get("priceRole") == role and row.get("status") == "sourced"
                  and row.get(record_key) == parent[record_key] and row.get(binding) == parent[binding]
                  and row.get("currency") == parent.get("currency") and row.get("country") == parent.get("country")
                  and type(row.get("quantity")) is int and row["quantity"] == 1 and fresh(row, as_of) and exact_record(row)]
    if len(candidates) == 1 and (amount := amount_key(candidates[0].get("amount"))) is not None:
        return amount, candidates[0]
    return None


def published_fee(rows, sale, item_price, freight, as_of):
    from marketplace_fee_sources import scheduled_fee

    if (sale.get("standardFeeScopeConfirmed") is not True or not sale.get("sellerPlan")
            or sale.get("marketplace") == "ebay-us" and not sale.get("categoryId")):
        return None
    buyer_tax = sourced_amount(rows, "marketplace-sale-buyer-tax", sale, "marketplace", as_of)
    if buyer_tax is None:
        return None
    order_total = item_price + freight[0] + buyer_tax[0]
    bases = {"item": item_price, "buyerShipping": freight[0], "buyerTax": buyer_tax[0]}
    schedules = [row for row in rows if row.get("priceRole") == "marketplace-fee-schedule"
                 and row.get("marketplace") == sale["marketplace"] and row.get("currency") == sale["currency"]
                 and row.get("categoryId") == sale.get("categoryId") and row.get("plan") == sale["sellerPlan"]
                 and exact_record(row)]
    if len(schedules) != 1:
        return None
    schedule = schedules[0]
    recorded = boundary(schedule.get("checkedAt"))
    if (not recorded or recorded > as_of or (as_of.date() - recorded.date()).days > 30
            or not valid_on(schedule, as_of)):
        return None
    names = schedule.get("feeBaseComponents")
    if schedule.get("otherFeeBaseComponents") and sale.get("otherFeeBaseChargesExcluded") is not True:
        return None
    if not isinstance(names, list) or not names or not all(isinstance(name, str) and name in bases for name in names) or len(set(names)) != len(names):
        return None
    amount = scheduled_fee(schedule, sale_basis=sum(bases[name] for name in names), order_total=order_total)
    if amount is None:
        return None
    return amount, {**schedule, "label": "Selling fee at the completed sale price", "value": cash(sale["currency"], amount),
                    "priceRole":BENCHMARK_FEE, "transactionId":sale["transactionId"], "variant":sale.get("variant"),
                    "saleRecordUrl":sale.get("recordUrl"), "saleRecordLocator":sale.get("recordLocator"),
                    "amount":str(amount), "unit":f"{sale['currency']} per completed order", "quantity":1,
                    "status":"calculated", "conditional":True, "marketBasis":"completed sale",
                    "conditions":"Calculated from the published fee schedule for the sale’s category, seller plan and recorded fee basis. The seller’s invoice amount is private.",
                    "calculationInputs": [*components(schedule, sale, freight[1], buyer_tax[1]),
                                           *schedule.get("calculationInputs", [])]}


def documented_pairs(rows, direction, channel, as_of):
    """Keep distinct lots and prevent conflicting observations from feeding economics."""
    market = ROUTES[direction][1]
    requested = str(channel or "").casefold()
    completed = [row for row in rows if row.get("priceRole") == "marketplace-completed-sale" and row.get("status") == "sourced"
                 and (not requested or str(row.get("marketplace") or "").casefold().partition("-")[0] == requested)]
    amounts = {}
    for row in completed:
        key = row.get("marketplace"), row.get("transactionId")
        amounts.setdefault(key, set()).add((row.get("currency"), amount_key(row.get("amount"))))
    return [(sale, offer) for offer in available_delivered_orders(rows, direction, as_of)
            for sale in completed if eligible_sale(sale, offer, market, as_of)
            and len(amounts[(sale["marketplace"], sale["transactionId"])]) == 1]


def available_delivered_orders(rows, direction, as_of):
    market = ROUTES[direction][1]
    origin = ROUTES[direction][0]
    offers = [row for row in rows if row.get("priceRole") == DELIVERED and row.get("status") == "calculated"
              and row.get("route") == direction and row.get("country") == market and current_offer(row, as_of)
              and row.get("shipsFromCountry", origin) == origin
              and exact_record(row) and amount_key(row.get("quantity")) == 1
              and amount_key(row.get("amount")) and row.get("calculationInputs")]
    offer_amounts = {}
    for offer in offers:
        key = offer["recordUrl"], offer["recordLocator"]
        offer_amounts.setdefault(key, set()).add(amount_key(offer["amount"]))
    return [offer for offer in offers if len(offer_amounts[(offer["recordUrl"], offer["recordLocator"])]) == 1]


def pair_priority(pair, as_of):
    sale, offer = pair
    observed = observed_sale_time(sale, as_of)
    return observed, -amount_key(offer["amount"])


def verified_order_charges(rows, sale, cost, as_of):
    shipping = sourced_amount(rows, "marketplace-sale-buyer-shipping", sale, "marketplace", as_of)
    outbound = sourced_amount(rows, "marketplace-sale-fulfillment", sale, "marketplace", as_of)
    tax = sourced_amount(rows, "merchant-purchase-local-tax", cost, "seller", as_of)
    if shipping is None or outbound is None or tax is None:
        return None
    fee = sale_fee(rows, sale, as_of, shipping)
    return (shipping, outbound, tax, fee) if fee is not None else None


def sale_fee(rows, sale, as_of, shipping=None):
    if fee := sourced_amount(rows, TRANSACTION_FEE, sale, "marketplace", as_of):
        return fee
    if shipping or (shipping := sourced_amount(rows, "marketplace-sale-buyer-shipping", sale, "marketplace", as_of)):
        return published_fee(rows, sale, amount_key(sale["amount"]), shipping, as_of)
    return None


def add_completed_resale(report):
    state = report.get("investmentContext") or {}
    as_of = boundary(report.get("checkedAt"))
    if (not as_of or report.get("economicInputs", {}).get("quantity") != 1
            or set(state.get("fields") or {}) - {"quantity", "target", "budget"}
            or state.get("quoteBlocker") or state.get("shipmentChargeBlocks") or state.get("goal") == "landed-cost"):
        return report
    direction = report["direction"]
    rows = [row for section in report["sections"] for row in section["items"]]
    pairs = documented_pairs(rows, direction, state.get("channel"), as_of)
    if not pairs:
        return report
    ranked = sorted(pairs, key=lambda pair: pair_priority(pair, as_of), reverse=True)
    sale, cost = ranked[0]
    charges = None
    for candidate, offer in ranked:
        if charges := verified_order_charges(rows, candidate, offer, as_of):
            sale, cost = candidate, offer
            break
    revenue, landed = (amount_key(row["amount"]) for row in (sale, cost))
    currency = sale["currency"]
    evidence = [*cost["calculationInputs"], *components(sale), *sale.get("calculationInputs", [])]
    spread = revenue - landed
    scenario = {**sale, "label": "Item-price spread at a completed sale", "priceRole": COMPLETED_SPREAD,
                "checkedAt":report["checkedAt"], "acquisitionRecordUrl":cost["recordUrl"], "acquisitionRecordLocator":cost["recordLocator"],
                "status": "calculated", "useForCost": False, "displayOnly": True, "conditional": True,
                "amount": str(spread), "value": cash(currency, spread), "unit": currency + " per unit sold",
                "formula": f"{cash(currency, revenue)} sold item price − {cash(currency, landed)} acquisition = {cash(currency, spread)}",
                "conditions": "Uses a completed sale of the same product, variant, condition and pack. Seller charges, any buyer shipping revenue, acquisition tax and fulfillment need separate evidence.",
                "calculationInputs": evidence}
    figures = [scenario]
    if charges:
        shipping, outbound, tax, fee = charges
        net = spread + shipping[0] - fee[0] - outbound[0] - tax[0]
        figures.append({**scenario, "label": "Projected net per order from a completed sale", "priceRole": PROJECTED_NET,
                        "amount": str(net), "value": cash(currency, net),
                        "formula": (f"{cash(currency, revenue)} item + {cash(currency, shipping[0])} buyer shipping "
                                    f"− {cash(currency, landed)} landed − {cash(currency, tax[0])} purchase tax "
                                    f"− {cash(currency, fee[0])} selling fees − {cash(currency, outbound[0])} fulfillment = {cash(currency, net)}"),
                        "conditions": "Uses the latest equivalent completed sale with all applicable charges documented. The projection is per order before company overhead and income tax.",
                        "calculationInputs": [*evidence, *components(shipping[1], outbound[1], tax[1], fee[1]),
                                              *fee[1].get("calculationInputs", [])]})
    fee = charges[3] if charges else sale_fee(rows, sale, as_of)
    if fee and fee[1]["priceRole"] == BENCHMARK_FEE:
        figures.append({**fee[1], "acquisitionRecordUrl":cost["recordUrl"], "acquisitionRecordLocator":cost["recordLocator"]})
    report["sections"].append({"title": "Completed resale and order economics", "items": figures})
    return report


def public_resale_basis(rows, state, as_of):
    """Prefer a single documented sold price, then clearly scoped asking prices."""
    from investment_checks import MARKETS, market_offer

    candidate_rows = {"merchant-photo-candidate-ask", "merchant-comparable-ask"}
    sales = {}
    for row in rows:
        if (row.get("priceRole") == "marketplace-completed-sale" and row.get("status") == "sourced"
                and row.get("marketplace") == "ebay-us" and row.get("country") == "US"
                and row.get("currency") == "USD" and row.get("quantity") == 1
                and row.get("saleState") == "completed" and row.get("saleMarketType") == "consumer-resale"
                and row.get("priceBasis") == "item-only" and row.get("transactionId") and row.get("variant")
                and usable_completed_sale(row, as_of)
                and amount_key(row.get("amount"))):
            sales.setdefault(row["transactionId"], {})[amount_key(row["amount"])] = row
    if sales and not state.get("photoIdentification"):
        matched = [next(iter(offers.values())) for offers in sales.values() if len(offers) == 1]
        if matched:
            return max(matched, key=lambda row: (observed_sale_time(row, as_of), -amount_key(row["amount"]))), "completed sale"
    currency, countries = MARKETS["USA"]
    offers = [(item, row) for row in rows if row.get("priceRole") != "county-catalog-price"
              and (item := market_offer(row, rows, currency, countries, as_of)) and item[4] in countries]
    if offers:
        offer, row = max(offers, key=lambda entry: (
            entry[1].get("priceRole") not in candidate_rows,
            entry[1].get("priceRole") == "merchant-photo-candidate-ask",
            entry[0][1], -entry[0][3]))
        basis = {"merchant-photo-candidate-ask":"possible photo match’s asking price",
                 "merchant-comparable-ask":"comparable item’s asking price"}.get(row["priceRole"], "asking price")
        return {**row, "amount":str(offer[3])}, basis
    examples = [(item, row) for row in rows if row.get("priceRole") == "merchant-retail-ask"
                and (item := market_offer(row, rows, currency, countries, as_of, allow_unscoped_usd=True))
                and not item[4]]
    if examples:
        offer, row = max(examples, key=lambda entry:(entry[0][1], -entry[0][3]))
        return {**row, "amount":str(offer[3])}, "USD asking price with buyer market unspecified"
    return None


def minimum_item_price(cost, schedule, margin=Decimal(0)):
    """Find the lowest cent on the published fee schedule that covers the stated costs."""
    from marketplace_fee_sources import scheduled_fee

    def proceeds(cents):
        price = Decimal(cents) / 100
        fee = scheduled_fee(schedule, sale_basis=price, order_total=price)
        return price * (1 - margin / 100) - fee if fee is not None else Decimal(0)

    start = max(1, int((cost * 100).to_integral_value(rounding=ROUND_CEILING)))
    for tier in schedule["orderFeeTiers"]:
        upper = amount_key(tier["through"])
        end = int(upper * 100) if upper is not None else 99_999_999_999
        if start <= end and proceeds(end) >= cost:
            while start < end:
                mid = (start + end) // 2
                if proceeds(mid) >= cost:
                    end = mid
                else:
                    start = mid + 1
            return Decimal(start).scaleb(-2)
        start = max(start, end + 1)
    return None


def postage_input(*rows):
    for field, proof in (("packagedWeightLb", "packagedWeightRecord"),
                         ("postageScenarioWeightLb", "postageScenarioEvidence")):
        candidates = [(weight, row.get(proof) or []) for row in rows
                      if (weight := amount_key(row.get(field))) and 0 < weight <= 70]
        if candidates:
            weight, evidence = max(candidates, key=lambda candidate: candidate[0])
            if isinstance(evidence, dict):
                evidence = components(evidence)
            if not evidence:
                evidence = [entry for row in rows if amount_key(row.get(field)) == weight
                            for entry in row.get("calculationInputs", []) if entry.get("label") == "Retail package weight"]
            return weight, evidence, field == "postageScenarioWeightLb"
    return None, [], False


def register_record_source(report, record):
    sources = report.setdefault("sources", [])
    if not any(source.get("url") == record["recordUrl"] and source.get("recordLocator") == record["recordLocator"]
               for source in sources):
        sources.append({"url":record["recordUrl"], "title":record.get("sourceName") or record["label"],
                        "evidenceRole":"record", "recordLocator":record["recordLocator"], "checkedAt":record.get("checkedAt")})


def delivered_resale_floor(report, rows, as_of, schedule, target):
    """Show the sale price needed even when there is no public transaction or firm parcel rate."""
    from marketplace_fee_sources import scheduled_fee
    from postal_rates import us_domestic_postage

    offers = [row for row in available_delivered_orders(rows, "CN_US", as_of)
              if row.get("currency") == "USD" and applies_to_portland(row) and row.get("variant")]
    if not offers or not schedule:
        return
    offer = min(offers, key=lambda row: amount_key(row["amount"]))
    acquisition = amount_key(offer["amount"])
    scoped = {**schedule, "generalReference": False}
    note = "at your target margin" if target else "at break-even"
    reserve = f" − {target:f}% target margin" if target else ""
    weight, weight_proof, assumed_weight = postage_input(offer)
    zone_rates = [(zone, rate) for zone in (1, 8)
                  if weight and (rate := us_domestic_postage(weight, zone=zone)) and amount_key(rate.get("amount"))]
    figures = []
    for zone, rate in zone_rates or [(None, None)]:
        postage = amount_key(rate["amount"]) if rate else Decimal(0)
        price = minimum_item_price(acquisition + postage, scoped, target)
        if price is None:
            continue
        fee = scheduled_fee(scoped, sale_basis=price, order_total=price)
        tax_scope = ebay_scenario(schedule.get("categoryPath") or "Most Categories")
        tax_record = []
        postage_text = "before US postage"
        postage_formula = ""
        parcel_scope = "US postage still needs a packed parcel rate."
        if rate:
            register_record_source(report, rate)
            postage_text = f"with US Zone {zone} postage"
            postage_formula = f" − {cash('USD', postage)} USPS postage"
            parcel_scope = (f"{rate['conditions']} " + ("The parcel weight is a scenario based on comparable packages. "
                            if assumed_weight else "") + "Use the actual packed parcel and ZIP codes for your order.")
            if zone == 8:
                tax_scope = tax_scope.replace("an Oregon buyer", "a Delaware buyer").replace("Oregon has", "Delaware has")
                tax_record = [{"label":"Delaware consumer sales tax", "value":"No state or local consumer sales tax",
                               "recordUrl":DELAWARE_TAX, "recordLocator":"Exemption Certificates > Lack of Sales Tax",
                               "sourceName":"Delaware Division of Revenue", "status":"sourced", "country":"US"}]
            figures.append({**rate, "label":f"USPS outbound postage · Zone {zone}", "priceRole":BENCHMARK_POSTAGE,
                            "variant":offer["variant"], "displayOnly":True, "useForCost":False,
                            "conditions":parcel_scope, "calculationInputs":weight_proof})
        proof = [*offer["calculationInputs"], *components(schedule), *tax_record,
                 *(components(rate) if rate else []), *(weight_proof if rate else [])]
        if zone == 1:
            parity_fee = scheduled_fee(scoped, sale_basis=acquisition, order_total=acquisition)
            if parity_fee is not None:
                price_at_parity = cash("USD", acquisition)
                net = -parity_fee - postage
                figures.append({**offer, "label":f"Modeled net at a {price_at_parity} resale price",
                                "priceRole":PRICE_PARITY_NET, "amount":str(net), "value":cash("USD", net),
                                "marketBasis":"Resale at landed-cost parity · illustrative",
                                "acquisitionRecordUrl":offer["recordUrl"], "acquisitionRecordLocator":offer["recordLocator"],
                                "formula":f"{price_at_parity} resale − {price_at_parity} landed − {cash('USD', parity_fee)} eBay fee − {cash('USD', postage)} US postage = {cash('USD', net)}",
                                "conditions":f"The resale price is set equal to this offer’s landed cost for illustration. A completed sale at that price is unconfirmed. {tax_scope} {parcel_scope}",
                                "calculationInputs":proof[:]})
        if target:
            proof.append({"label":"Your target margin", "value":f"{target:f}%", "unit":"% of item revenue",
                          "status":"user-provided", "recordLocator":"Scenario input · target margin"})
        if fee is not None:
            fee_label = f"eBay fee at the Zone {zone} resale threshold" if zone else "eBay fee at the resale threshold before postage"
            figures.append({**schedule, "label":fee_label, "priceRole":BENCHMARK_FEE,
                            "amount":str(fee), "value":cash("USD", fee), "unit":"USD per item sold",
                            "status":"calculated", "conditional":True, "displayOnly":True, "useForCost":False,
                            "variant":offer["variant"], "conditions":f"{tax_scope} Based on a {cash('USD', price)} sale.",
                            "marketBasis":f"{cash('USD', price)} resale threshold", "postageZone":zone,
                            "acquisitionRecordUrl":offer["recordUrl"], "acquisitionRecordLocator":offer["recordLocator"],
                            "calculationInputs":proof[:]})
        figures.append({**offer, "label":f"Resale price needed {note} {postage_text}", "priceRole":BENCHMARK_RESALE_FLOOR,
                        "amount":str(price), "value":cash("USD", price), "unit":"USD per item sold",
                        "formula":f"{cash('USD', price)} item price − {cash('USD', fee)} eBay fee{postage_formula}{reserve} covers {cash('USD', acquisition)} landed cost",
                        "conditions":f"{tax_scope} {parcel_scope} Packing materials, returns and overhead are outside this floor.",
                        "postageZone":zone, "calculationInputs":proof})
    if figures:
        report["sections"].append({"title":"Minimum resale price after selling fees", "items":figures})


def local_asking_pair(rows, as_of):
    """Use a reopened, in-stock U.S. price for the exact delivered variant as a scenario input."""
    from investment_checks import MARKETS, market_offer

    currency, countries = MARKETS["USA"]
    candidates = [row for row in rows if row.get("priceRole") == "merchant-retail-ask"
                  and row.get("availabilityStatus") == "reported-available" and current_offer(row, as_of)
                  and type(row.get("packQuantity")) is int and row.get("condition")
                  and (basis := market_offer(row, rows, currency, countries, as_of)) and basis[4] in countries]
    pairs = [(ask, offer) for offer in available_delivered_orders(rows, "CN_US", as_of) if applies_to_portland(offer)
             and type(offer.get("packQuantity")) is int for ask in candidates
             if ask["recordUrl"] != offer["recordUrl"] and ask["currency"] == offer["currency"]
             and str(ask["condition"]).casefold() == str(offer.get("condition") or "").casefold()
             and same_catalog_item(ask, offer) and amount_key(ask.get("amount"))]
    return min(pairs, key=lambda pair: (amount_key(pair[0]["amount"]), amount_key(pair[1]["amount"])), default=None)


def auction_benchmark_pair(rows, as_of):
    """Use a checked single-unit auction as the price in a separate retail selling scenario."""
    auctions = [sale for sale in rows if sale.get("priceRole") == "auction-archive-hammer"
                and sale.get("singleAuctionUnitConfirmed") is True and sale.get("status") == "sourced"
                and sale.get("country") == "US" and sale.get("currency") == "USD" and sale.get("condition")
                and sale.get("sourceName") and sale.get("variant") and sale.get("conditions")
                and type(sale.get("quantity")) is int and sale["quantity"] == 1 and sale.get("packQuantity") == 1
                and usable_completed_sale(sale, as_of) and (amount := amount_key(sale.get("amount"))) and amount > 0]
    pairs = [(sale, offer) for offer in available_delivered_orders(rows, "CN_US", as_of)
             if offer.get("currency") == "USD" and applies_to_portland(offer) and offer.get("condition")
             and type(offer.get("packQuantity")) is int and offer["packQuantity"] == 1
             for sale in auctions if same_catalog_item(offer, sale)]
    return max(pairs, key=lambda pair:pair_priority(pair, as_of), default=None)


def alternate_fulfillment(as_of, marketplace, revenue):
    from marketplace_fee_sources import MANA_POOL, mana_pool_single_shipping, pango_buyer_paid_postage
    from postal_rates import us_domestic_nonmachinable_letter, us_domestic_postage

    if marketplace != MANA_POOL:
        shipping = pango_buyer_paid_postage(as_of)
        return (Decimal(0), shipping, shipping) if shipping else None
    # High-value cards have an additional authentication shipment and different terms.
    if revenue >= 1000 or not (shipping := mana_pool_single_shipping(as_of, revenue)):
        return None
    postage = (us_domestic_nonmachinable_letter() if shipping["shippingMethod"] == "letter"
               else us_domestic_postage(Decimal(1)))
    return amount_key(shipping["amount"]), shipping, postage


def add_alternate_resale(report, rows, as_of, channel):
    """Use the alternate marketplace's own charges for a matching one-unit U.S. sale scenario."""
    from marketplace_fee_sources import PANGO_BOOKS

    sales = [sale for sale in rows if (market := sale.get("marketplace")) in ALTERNATE_MARKETS
             and (channel in (None, "eBay") or channel == ALTERNATE_MARKETS[market])
             and sale.get("priceRole") == "marketplace-completed-sale" and sale.get("status") == "sourced"
             and sale.get("saleState") == "completed" and sale.get("saleMarketType") == "consumer-resale"
             and sale.get("priceBasis") == "item-only" and sale.get("currency") == "USD"
             and (market != PANGO_BOOKS or sale.get("standardCopyConfirmed") is True)
             and type(sale.get("quantity")) is int and sale["quantity"] == 1
             and type(sale.get("packQuantity")) is int and sale["packQuantity"] == 1
             and sale.get("variant") and sale.get("condition") and usable_completed_sale(sale, as_of)
             and (amount := amount_key(sale.get("amount"))) and amount > 0]
    if not sales:
        return False
    offers = [offer for offer in available_delivered_orders(rows, "CN_US", as_of)
              if offer.get("currency") == "USD" and applies_to_portland(offer) and offer.get("condition")
              and type(offer.get("packQuantity")) is int and offer["packQuantity"] == 1]
    # Try matched acquisitions first. Rank by the publisher's sell time and the lower documented cost.
    def sold(sale):
        return boundary(sale.get("soldAt")) or observed_sale_time(sale, as_of)

    paired = [(sale, cost) for sale in sales for cost in offers
              if sale["recordUrl"] != cost["recordUrl"] and same_catalog_item(cost, sale)]
    paired.sort(key=lambda pair:(sold(pair[0]), -amount_key(pair[1]["amount"]), -amount_key(pair[0]["amount"])), reverse=True)
    sales.sort(key=lambda sale:(sold(sale), -amount_key(sale["amount"])), reverse=True)
    tried = set()
    for sale, cost in [*paired, *((sale, None) for sale in sales)]:
        key = sale["recordUrl"], sale["recordLocator"]
        if key not in tried:
            tried.add(key)
            if add_alternate_sale(report, sale, cost, as_of):
                return True
    return False


def add_alternate_sale(report, sale, cost, as_of):
    from marketplace_fee_sources import observations, scheduled_fee

    marketplace = sale["marketplace"]
    name = ALTERNATE_MARKETS[marketplace]
    revenue = amount_key(sale["amount"])
    schedule = next((row for row in observations(as_of, marketplace) if row.get("priceRole") == "marketplace-fee-schedule"
                     and row.get("plan") == "standard" and exact_record(row) and valid_on(row, as_of)), None)
    fulfillment = alternate_fulfillment(as_of, marketplace, revenue) if schedule else None
    if not fulfillment:
        return False
    buyer_shipping, shipping, postage = fulfillment
    if buyer_shipping is None or not postage or (outbound := amount_key(postage.get("amount"))) is None:
        return False
    fee = scheduled_fee(schedule, sale_basis=revenue, order_total=revenue + buyer_shipping)
    if fee is None:
        return False

    proceeds = revenue + buyer_shipping - fee - outbound
    tax = {"label":"Oregon general sales tax", "value":"No general sales tax", "recordUrl":OREGON_TAX,
           "recordLocator":"Sales Tax in Oregon > Sales tax", "sourceName":"Oregon Department of Revenue", "country":"US"}
    proof = [*components(sale, schedule, shipping, tax), *sale.get("calculationInputs", []),
             *schedule.get("calculationInputs", []), *shipping.get("calculationInputs", [])]
    if postage is not shipping:
        proof.extend(components(postage))
    for record in (schedule, shipping, postage):
        register_record_source(report, record)
    assumptions = (f"One equivalent domestic {name} sale to an Oregon buyer. {shipping['conditions']} "
                   f"{postage['conditions']} Published fee, shipping and tax terms model a future sale. "
                   "Packing materials, returns, overhead and income tax are outside this calculation.")
    common = {"status":"calculated", "currency":"USD", "country":"US", "quantity":1, "unit":"USD per one-unit order",
              "checkedAt":report["checkedAt"], "variant":sale["variant"], "observationDate":sale["observationDate"],
              "marketBasis":"completed sale", "marketplace":marketplace, "marketplaceName":name,
              "conditional":True, "displayOnly":True, "useForCost":False, "conditions":assumptions}

    def figure(role, label, amount, source, evidence, formula=None):
        return {**common, "priceRole":role, "label":label, "amount":str(amount), "value":cash("USD", amount),
                **{key:source[key] for key in ("recordUrl", "recordLocator", "sourceName", "effectiveDate") if source.get(key)},
                "calculationInputs":evidence, **({"formula":formula} if formula else {})}

    calculation = (f"{cash('USD', revenue)} completed item price + {cash('USD', buyer_shipping)} buyer shipping credited "
                   f"− {cash('USD', fee)} {name} fees − {cash('USD', outbound)} seller postage")
    figures = [figure(BENCHMARK_FEE, f"Modeled {name} selling fee", fee, schedule, proof),
               figure(BENCHMARK_POSTAGE, f"{name} seller-paid US postage", outbound, postage, proof)]
    if cost:
        landed = amount_key(cost["amount"])
        net = proceeds - landed
        figures.append({**figure(BENCHMARK_NET, f"Modeled net after landed cost, {name} fees and shipping", net, sale,
                                  [*cost["calculationInputs"], *proof],
                                  f"{calculation} − {cash('USD', landed)} duty-paid acquisition = {cash('USD', net)}"),
                        "acquisitionRecordUrl":cost["recordUrl"], "acquisitionRecordLocator":cost["recordLocator"]})
    else:
        target = ((report.get("investmentContext") or {}).get("fields") or {}).get("target") or {}
        margin = amount_key(target.get("amount")) if target.get("currency") == "%" else None
        max_landed, limit_label, limit_formula, cap_proof = proceeds, "Maximum full landed cost at break-even", calculation, proof
        if margin and 0 < margin < 100:
            max_landed = (proceeds - revenue * margin / 100).quantize(Decimal(".01"), rounding=ROUND_FLOOR)
            limit_label = "Maximum full landed cost at your target margin"
            limit_formula = f"{calculation} − {margin:f}% of item revenue"
            cap_proof = [*proof, {"label":"Your target margin", "value":f"{margin:f}%", "unit":"% of item revenue",
                                  "status":"user-provided", "recordLocator":"Scenario input · target margin"}]
        figures.extend([figure(ALTERNATE_PROCEEDS, f"{name} proceeds after fees and shipping, before acquisition",
                               proceeds, sale, proof, f"{calculation} = {cash('USD', proceeds)}"),
                        figure(BENCHMARK_CEILING, limit_label, max_landed, sale, cap_proof,
                               f"{limit_formula} = {cash('USD', max_landed)}")])
    report["sections"].append({"title":f"One-unit {name} resale scenario", "items":figures})
    return True


def add_public_resale_scenario(report):
    """Calculate a decision threshold from observed prices without claiming missing transaction amounts."""
    from marketplace_fee_sources import scheduled_fee
    from postal_rates import us_domestic_postage

    state = report.get("investmentContext") or {}
    fields = state.get("fields") or {}
    channel = state.get("channel")
    as_of = boundary(report.get("checkedAt"))
    if (not as_of or report.get("direction") != "CN_US" or state.get("goal") == "landed-cost"
            or channel not in (None, "eBay", *ALTERNATE_MARKETS.values()) or report.get("economicInputs", {}).get("quantity") != 1
            or set(fields) - {"quantity", "target", "budget"} or state.get("quoteBlocker") or state.get("shipmentChargeBlocks")
            or not portland_applies(state.get("deliveryDestination") or requested_delivery(report.get("query")))):
        return report
    rows = [row for section in report["sections"] for row in section["items"]]
    if any(row.get("priceRole") == PROJECTED_NET for row in rows):
        return report
    # A newer sale without a matching delivered offer must not hide a matched earlier sale.
    ebay = channel in (None, "eBay")
    portland_pairs = [(sale, offer) for sale, offer in documented_pairs(rows, "CN_US", "eBay", as_of)
                      if applies_to_portland(offer)] if ebay and not state.get("photoIdentification") else []
    paired = max(portland_pairs, key=lambda pair: pair_priority(pair, as_of)) if portland_pairs else None
    basis = (paired[0], "completed sale") if paired else public_resale_basis(rows, state, as_of) if ebay else None
    if (not state.get("photoIdentification") and (not basis or basis[1] != "completed sale")
            and add_alternate_resale(report, rows, as_of, channel)):
        return report
    if not ebay:
        return report
    if not paired and not state.get("photoIdentification") and (not basis or basis[1] != "completed sale"):
        if auction_pair := auction_benchmark_pair(rows, as_of):
            paired = auction_pair
            basis = (auction_pair[0], AUCTION_PRICE_BASIS)
        elif asking_pair := local_asking_pair(rows, as_of):
            paired = asking_pair
            basis = (asking_pair[0], "matching U.S. asking price")
    rates = [row for row in rows if row.get("priceRole") == "marketplace-fee-schedule"
             and row.get("marketplace") == "ebay-us" and row.get("plan") == "no-store"
             and row.get("rateTiers") and row.get("orderFeeTiers") and exact_record(row) and valid_on(row, as_of)]
    general = next((row for row in rates if row.get("generalReference") is True), None)
    target = fields.get("target") or {}
    margin = amount_key(target.get("amount")) if target.get("currency") == "%" else None
    margin = margin if margin is not None and 0 < margin < 100 else Decimal(0)
    if not basis:
        if not state.get("photoIdentification"):
            delivered_resale_floor(report, rows, as_of, general, margin)
        return report
    price, basis_label = basis
    auction = basis_label == AUCTION_PRICE_BASIS
    category = price.get("categoryId")
    schedule = next((row for row in rates if category and row.get("categoryId") == category), None)
    schedule = schedule or general
    if not schedule:
        return report
    revenue = amount_key(price["amount"])
    fee = scheduled_fee({**schedule, "generalReference":False}, sale_basis=revenue, order_total=revenue)
    if fee is None:
        return report
    assumptions = ebay_scenario(schedule.get("categoryPath") or "Most Categories")
    if auction:
        assumptions += (f" The eBay scenario uses the prior {price['sourceName']} hammer price as its item price. "
                        "That auction’s tested condition, accessories and pickup terms can differ from a shipped retail sale. "
                        f"{price['conditions']}")
    state_tax = {"label":"Oregon general sales tax", "value":"No general sales tax", "recordUrl":OREGON_TAX,
                 "recordLocator":"Sales Tax in Oregon > Sales tax", "sourceName":"Oregon Department of Revenue", "country":"US"}
    sources = [*components(price, schedule, state_tax), *price.get("calculationInputs", []),
               *schedule.get("calculationInputs", [])]
    common = {"status":"calculated", "currency":"USD", "country":"US", "quantity":1,
              "unit":"USD per one-unit order", "checkedAt":report["checkedAt"], "variant":price["variant"],
              "marketBasis":basis_label, "conditional":True, "displayOnly":True, "useForCost":False,
              "recordUrl":price["recordUrl"], "recordLocator":price["recordLocator"],
              **({"observationDate":price["observationDate"], "sourceName":price["sourceName"]} if auction else {})}

    def figure(role, label, amount, terms, proof, formula=None, publisher=None):
        return {**common, "priceRole":role, "label":label, "amount":str(amount), "value":cash("USD", amount),
                **({key:publisher[key] for key in ("recordUrl", "recordLocator", "sourceName") if key in publisher}
                   if publisher else {}),
                "conditions":terms, "calculationInputs":proof, **({"formula":formula} if formula else {})}

    figures = [figure(BENCHMARK_FEE, "Modeled eBay selling fee", fee, assumptions, sources[:], publisher=schedule)]
    cap = revenue - fee
    deduction = f"{cash('USD', revenue)} {basis_label} − {cash('USD', fee)} eBay fee"
    tail = "Domestic shipping, packing, returns and overhead must fit within this amount along with acquisition."
    weight, weight_proof, assumed_weight = postage_input(price, *([paired[1]] if paired else []))
    postage = us_domestic_postage(weight) if weight or basis_label != "completed sale" else None
    if postage and (amount := amount_key(postage.get("amount"))):
        register_record_source(report, postage)
        sources.extend([*components(postage), *weight_proof])
        scope = postage["conditions"] + (" The weight band is a scenario based on comparable packages." if assumed_weight
                                         else " The default one-pound band is illustrative." if not weight else "")
        figures.append({**figure(BENCHMARK_POSTAGE, "Modeled US outbound postage", amount, scope,
                                  [*components(postage), *weight_proof], publisher=postage),
                        **{key: postage[key] for key in ("effectiveDate", "checkedAt") if postage.get(key)}})
        cap -= amount
        deduction += f" − {cash('USD', amount)} local postage"
        tail = ("Uses the published local USPS rate. " + scope +
                " Packing, returns and overhead reduce the amount available for acquisition.")
    net_before_acquisition = cap
    net_formula = deduction
    net_sources = list(sources)
    margin_reserve = revenue * margin / 100
    if margin_reserve:
        cap = (cap - margin_reserve).quantize(Decimal(".01"), rounding=ROUND_FLOOR)
        deduction += f" − {margin:f}% of item revenue"
        sources.append({"label":"Your target margin", "value":f"{margin:f}%", "status":"user-provided",
                        "recordLocator":"Scenario input · target margin", "unit":"% of item revenue"})
    has_postage = len(figures) > 1
    label = ("Maximum landed cost at your target margin" if margin_reserve else "Maximum landed cost at break-even") if has_postage else "Cost limit after modeled selling fees"
    terms = (f"Price basis: {basis_label} for {price['variant']}. The scenario assumes one sale at that price. "
             f"{assumptions} {tail}")
    figures.append(figure(BENCHMARK_CEILING, label, cap, terms, sources,
                          f"{deduction} = {cash('USD', cap)}"))
    if has_postage and paired and weight:
        _, cost = paired
        acquisition = amount_key(cost["amount"])
        net = net_before_acquisition - acquisition
        label = (f"Modeled eBay net at the {price['sourceName']} hammer price" if auction else
                 "Modeled net after landed cost, eBay fees and postage" if basis_label == "completed sale"
                 else "Modeled net if it sells at the matching asking price")
        profit = figure(BENCHMARK_NET, label, net, terms,
                        [*cost["calculationInputs"], *net_sources],
                        f"{net_formula} − {cash('USD', acquisition)} duty-paid acquisition = {cash('USD', net)}")
        figures.append({**profit, "acquisitionRecordUrl":cost["recordUrl"], "acquisitionRecordLocator":cost["recordLocator"]})
    report["sections"].append({"title":"One-unit US resale scenario", "items":figures})
    if not state.get("photoIdentification") and not any(row["priceRole"] == BENCHMARK_NET for row in figures):
        delivered_resale_floor(report, rows, as_of, schedule if paired else general, margin)
    return report
