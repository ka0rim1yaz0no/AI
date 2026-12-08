"""Compare a published acquisition offer with a matching completed resale."""
from urllib.parse import urlsplit

from delivered_offers import DELIVERED, ROUTES, cash, components, current_offer, fresh, same_catalog_item, valid_on
from site_products import amount_key, boundary


COMPLETED_SPREAD = "completed-resale-item-spread"
TRANSACTION_FEE = "marketplace-completed-sale-fee"
PROJECTED_NET = "completed-resale-projected-net"
SALE_WINDOW_DAYS = 90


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
            and observed_sale_time(row, as_of)
            and fresh(row, as_of) and row.get("recordUrl") != cost.get("recordUrl") and exact_record(row)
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
    return amount, {**schedule, "label": "Modeled fee for this sale", "value": cash(sale["currency"], amount),
                    "calculationInputs": components(schedule, buyer_tax[1])}


def add_completed_resale(report):
    state = report.get("investmentContext") or {}
    as_of = boundary(report.get("checkedAt"))
    if (not as_of or report.get("economicInputs", {}).get("quantity") != 1
            or set(state.get("fields") or {}) - {"quantity", "target", "budget"}
            or state.get("quoteBlocker") or state.get("shipmentChargeBlocks") or state.get("goal") == "landed-cost"):
        return report
    direction = report["direction"]
    market = ROUTES[direction][1]
    rows = [row for section in report["sections"] for row in section["items"]]
    completed = [row for row in rows if row.get("priceRole") == "marketplace-completed-sale" and row.get("status") == "sourced"]
    amounts = {}
    for sale in completed:
        key = sale.get("marketplace"), sale.get("transactionId")
        amounts.setdefault(key, set()).add((sale.get("currency"), amount_key(sale.get("amount"))))
    pairs = [(sale, cost) for cost in rows if cost.get("priceRole") == DELIVERED and cost.get("status") == "calculated"
             and cost.get("route") == direction and cost.get("country") == market and current_offer(cost, as_of) and exact_record(cost)
             and amount_key(cost.get("amount")) and cost.get("calculationInputs")
             for sale in completed if eligible_sale(sale, cost, market, as_of)
             and len(amounts[(sale["marketplace"], sale["transactionId"])]) == 1]
    if not pairs:
        return report
    sale, cost = max(pairs, key=lambda pair: (observed_sale_time(pair[0], as_of), -amount_key(pair[1]["amount"])))
    revenue, landed = (amount_key(row["amount"]) for row in (sale, cost))
    currency = sale["currency"]
    evidence = [*cost["calculationInputs"], *components(sale)]
    spread = revenue - landed
    scenario = {**sale, "label": "Item-price spread at a completed sale", "priceRole": COMPLETED_SPREAD,
                "status": "calculated", "useForCost": False, "displayOnly": True, "conditional": True,
                "amount": str(spread), "value": cash(currency, spread), "unit": currency + " per unit sold",
                "formula": f"{cash(currency, revenue)} sold item price − {cash(currency, landed)} acquisition = {cash(currency, spread)}",
                "conditions": "Uses a completed sale of the same product, condition and pack. Seller charges, any buyer shipping revenue, acquisition tax and fulfillment need separate evidence.",
                "calculationInputs": evidence}
    figures = [scenario]
    shipping = sourced_amount(rows, "marketplace-sale-buyer-shipping", sale, "marketplace", as_of)
    outbound = sourced_amount(rows, "marketplace-sale-fulfillment", sale, "marketplace", as_of)
    tax = sourced_amount(rows, "merchant-purchase-local-tax", cost, "seller", as_of)
    if shipping is not None and outbound is not None and tax is not None:
        fee = sourced_amount(rows, TRANSACTION_FEE, sale, "marketplace", as_of)
        fee = fee if fee is not None else published_fee(rows, sale, revenue, shipping, as_of)
        if fee is not None:
            net = spread + shipping[0] - fee[0] - outbound[0] - tax[0]
            figures.append({**scenario, "label": "Projected net per order from a completed sale", "priceRole": PROJECTED_NET,
                            "amount": str(net), "value": cash(currency, net),
                            "formula": (f"{cash(currency, revenue)} item + {cash(currency, shipping[0])} buyer shipping "
                                        f"− {cash(currency, landed)} landed − {cash(currency, tax[0])} purchase tax "
                                        f"− {cash(currency, fee[0])} selling fees − {cash(currency, outbound[0])} fulfillment = {cash(currency, net)}"),
                            "conditions": "One equivalent resale at the recorded item price. Uses the cited transaction amounts or applicable fee schedule, before company overhead and income tax.",
                            "calculationInputs": [*evidence, *components(shipping[1], outbound[1], tax[1], fee[1]),
                                                  *fee[1].get("calculationInputs", [])]})
    report["sections"].append({"title": "Completed resale and order economics", "items": figures})
    return report
