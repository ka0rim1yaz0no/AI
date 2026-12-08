"""Screen a shortlist product using the product analyst's scoped order evidence."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR

from automatic_economics import (
    DELIVERED_MINIMUM, GOODS_TARGET_MINIMUM, MINIMUM, TARGET_MINIMUM, evidence_input, is_exact_single_piece_goods, margin_floor,
)
from delivered_offers import DELIVERED, ROUTES, cash, components, current_offer, fresh
from import_decision import (
    PRICE_SCENARIO_FIELDS, TRADE_FIELDS, build_import_decision, calculated_amount, current_delivery, exact_amount,
    modeled_user_order, resale_records, scope_matches, unique, user_price_headroom,
)
from resale_economics import COMPLETED_SPREAD, PROJECTED_NET, TRANSACTION_FEE, eligible_sale, observed_sale_time, published_fee, sourced_amount
from site_products import amount_key, boundary


def screen(status, blocker, figures=(), **values):
    return {"status": status, "blocker": blocker, "figures": list(figures), **values}


def selected_product(report, state, candidate):
    selection = state.get("selected")
    products = state.get("candidates") or []
    if type(selection) is not int or not 0 <= selection < len(products):
        return None
    product = products[selection]
    if not isinstance(product, dict) or not product.get("name"):
        return None
    if candidate is None:
        return product
    left, right = (str(item.get("name") or "").strip().casefold() for item in (product, candidate))
    shared = {key for key in ("sku", "variantId", "gtin", "mpn") if product.get(key) and candidate.get(key)}
    if (not shared and left != right
            or (shared and not scope_matches(product, candidate))
            or any(str(product[key]).strip().casefold() != str(candidate[key]).strip().casefold()
                   for key in ("packQuantity", "condition") if product.get(key) and candidate.get(key))):
        return None
    return {**product, **{key: candidate[key] for key in ("sku", "variantId", "gtin", "mpn", "packQuantity", "condition")
                           if candidate.get(key)}}


def unresolved_gate(report, state, groups):
    if state.get("quoteBlocker") or state.get("shipmentChargeBlocks"):
        return state.get("quoteBlocker") or "Confirm the shipment charges for the selected quantity."
    if any(row.get("material") is True for row in report.get("evidenceConflicts", [])) or any(
        item.get("field") for item in (report.get("sourceQuality") or {}).get("excludedInputs", [])
    ):
        return "Reconcile the conflicting or excluded evidence before comparing profitability."
    if (report.get("regulatoryBlocker") or any(
        group.get("title") == "Model and shipment checks" and any(row.get("status") == "unverified" for row in group.get("items", []))
        for group in groups
    )):
        return "Verify the model’s import and carrier eligibility before comparing profitability."
    return None


def transaction_economics(rows, landed, net, market, checked):
    """Rebind the vetted net result to the same purchase and the documented sale charges."""
    matches = [row for row in rows if row.get("marketplace") == net.get("marketplace")
               and row.get("transactionId") == net.get("transactionId") and eligible_sale(row, landed, market, checked)]
    if len({amount_key(row.get("amount")) for row in matches}) != 1:
        return None
    sale = unique(row for row in matches if row.get("recordUrl") == net.get("recordUrl")
                  and row.get("recordLocator") == net.get("recordLocator") and row.get("observationDate") == net.get("observationDate"))
    if not sale:
        return None
    outbound = sourced_amount(rows, "marketplace-sale-fulfillment", sale, "marketplace", checked)
    shipping = sourced_amount(rows, "marketplace-sale-buyer-shipping", sale, "marketplace", checked)
    purchase_tax = sourced_amount(rows, "merchant-purchase-local-tax", landed, "seller", checked)
    price = amount_key(sale.get("amount"))
    if not price or None in (outbound, shipping, purchase_tax):
        return None
    fee = sourced_amount(rows, TRANSACTION_FEE, sale, "marketplace", checked)
    if fee is None:
        fee = published_fee(rows, sale, price, shipping, checked)
    if fee is None:
        return None
    revenue = price + shipping[0]
    upfront = amount_key(landed["amount"]) + purchase_tax[0]
    result = revenue - upfront - fee[0] - outbound[0]
    if result != calculated_amount(net):
        return None
    return sale, revenue, upfront, result, purchase_tax[1]


def cost_threshold(report, rows, product, fields, checked, *, goods_only=False):
    if (amount_key((report.get("economicInputs") or {}).get("quantity")) != 1
            or set(fields) - PRICE_SCENARIO_FIELDS):
        return None
    direction = report["direction"]
    landed = None if goods_only else current_delivery(rows, DELIVERED, direction, product, checked)
    if landed and not exact_candidate_purchase(landed, product):
        landed = None
    goods = None if direction != "CN_US" or landed else unique(
        row for row in rows if scope_matches(row, product) and is_exact_single_piece_goods(row, checked)
    )
    if not (cost := landed or goods):
        return None
    if room := user_price_headroom(cost, fields, "profit", delivered=bool(landed)):
        return room
    if (target := fields.get("target")) and (floor := margin_floor(cost, target, goods_only=bool(goods))):
        return {key: value for key, value in floor.items() if key not in {"evidence", "quality"}}
    if landed:
        return {**evidence_input(landed), "label": DELIVERED_MINIMUM, "priceRole": "published-cost-resale-floor",
                "amount": landed["amount"], "unit": landed["currency"] + " per unit sold",
                "useForCost": False, "displayOnly": True, "calculationInputs": landed["calculationInputs"],
                "formula": f"{landed['value']} delivered purchase ÷ 1 unit sold",
                "conditions": ("One unit sells. This resale threshold covers the published delivered purchase "
                               "before applicable selling fees, outbound fulfillment, and local purchase tax.")}
    return None


def pending_evidence(report, rows, product, fields, checked, blocker=None):
    decision = build_import_decision(report) or {}
    figures = []
    for row in decision.get("figures", []):
        role = row.get("priceRole")
        if row.get("label") == "Projected order contribution" or role == PROJECTED_NET or not scope_matches(row, product):
            continue
        if role in {COMPLETED_SPREAD, "marketplace-completed-sale"}:
            if fresh(row, checked) and observed_sale_time(row, checked):
                figures.append(row)
        elif current_offer(row, checked):
            figures.append(row)
    if not figures:
        thresholds = [row for row in rows if row.get("priceRole") == "published-cost-resale-floor"
                      and row.get("label") in {DELIVERED_MINIMUM, GOODS_TARGET_MINIMUM, MINIMUM, TARGET_MINIMUM}
                      and row.get("status") == "calculated" and row.get("calculationInputs")
                      and scope_matches(row, product) and current_offer(row, checked) and exact_amount(row, checked)]
        figures = thresholds[:2]
    if (floor := cost_threshold(report, rows, product, fields, checked)) and not any(
        row.get("label") == floor["label"] for row in figures
    ):
        figures.append(floor)
    return screen("pending", blocker or decision.get("nextStep") or
                  "Verify the delivered purchase cost and a matching completed resale with transaction charges.", figures)


def exact_candidate_purchase(landed, product):
    if any(product.get(key) for key in ("sku", "variantId", "gtin", "mpn")):
        return scope_matches(landed, product)
    publisher_url = product.get("productUrl") or product.get("recordUrl")
    return bool(publisher_url and landed.get("offerRecordUrl") == publisher_url
                and any(landed.get(key) for key in ("sku", "variantId", "gtin", "mpn")))


def build_profit_screen(report, *, candidate=None, target=None, budget=None, as_of=None):
    """A positive result describes a matched one-unit model, never a promise of sales."""
    state = report.get("investmentContext") or {}
    route = report.get("direction")
    checked = boundary(as_of) if as_of is not None else datetime.now(timezone.utc)
    product = selected_product(report, state, candidate)
    if not checked or not product or route not in ROUTES or report.get("categoryShortlist"):
        return screen("pending", "Open an evidence report for this exact product and trade direction.")
    if not fresh(report, checked):
        return screen("pending", "Refresh this product’s seller and transaction records.")
    groups = report.get("sections") or []
    if blocker := unresolved_gate(report, state, groups):
        return screen("pending", blocker)
    rows = [row for group in groups for row in group.get("items", [])]
    report_time = boundary(report.get("checkedAt"))
    fields = state.get("fields") or {}
    active_fields = fields if target is None else {**fields, "target": target}
    if any(row.get("materialConflict") for row in rows if scope_matches(row, product)):
        figure = cost_threshold(report, rows, product, active_fields, checked, goods_only=True)
        return screen("pending", "Resolve the supplier’s material description before applying the landed-cost scenario.",
                      [figure] if figure else [])
    user_landed, user_net = modeled_user_order(report, rows, report_time)
    if user_landed and user_net:
        return screen("scenario-only", "The contribution comes from your supplied assumptions. Verify the actual resale and order terms.",
                      [user_landed, user_net], amount=user_net["amount"], currency=user_net["currency"], basis="user-scenario")
    if amount_key((report.get("economicInputs") or {}).get("quantity")) != 1 or set(fields) - TRADE_FIELDS:
        return pending_evidence(report, rows, product, active_fields, checked,
                                "Verify acquisition and sale terms for the stated quantity and scenario.")

    market = ROUTES[route][1]
    landed = current_delivery(rows, DELIVERED, route, product, checked)
    net, _, _ = resale_records(rows, market, state.get("channel"), product, checked)
    if not landed or not net:
        return pending_evidence(report, rows, product, active_fields, checked)
    if not exact_candidate_purchase(landed, product):
        return pending_evidence(report, rows, product, active_fields, checked,
                                "Match the shortlist product to the exact seller SKU or variant before ranking it.")
    match = transaction_economics(rows, landed, net, market, checked)
    if not match:
        return pending_evidence(report, rows, product, active_fields, checked,
                                "Verify which purchase, sale, and charges belong to the same scenario.")
    sale, revenue, upfront, amount, tax_record = match
    currency = landed["currency"]
    margin = 100 * amount / revenue
    figures = [landed, sale, net]
    values = {"amount": str(amount), "currency": currency, "basis": "completed-sale-model",
              "marginPercent": str(margin.quantize(Decimal("0.01"), rounding=ROUND_FLOOR))}
    if amount <= 0:
        return screen("supported-nonpositive", "The matched completed-sale scenario has no positive contribution.", figures, **values)
    target = fields.get("target") if target is None else target
    if target:
        percent = amount_key(target.get("amount"))
        if target.get("currency") != "%" or percent is None or percent > 100:
            return screen("pending", "Confirm the target margin percentage.", figures)
        values["targetPercent"] = str(percent)
        if margin < percent:
            return screen("below-target", "The matched contribution falls below the requested margin.", figures, **values)
    budget = fields.get("budget") if budget is None else budget
    if budget:
        maximum = amount_key(budget.get("amount"))
        if maximum is None or budget.get("currency") != currency:
            return screen("pending", "Confirm the budget in the purchase currency or supply a verified conversion.", figures)
        values["budget"] = str(maximum)
        values["upfrontCash"] = str(upfront)
        figures.append({"label": "Acquisition cash including local purchase tax", "value": cash(currency, upfront),
                        "status": "calculated", "currency": currency, "unit": "per one-unit order",
                        "conditions": "Uses the matched delivered purchase and local purchase tax before resale expenses.",
                        "formula": f"{landed['value']} + {tax_record['value']} = {cash(currency, upfront)}",
                        "calculationInputs": [evidence_input(landed), *landed["calculationInputs"], *components(tax_record),
                                              {"label": "Your budget", "value": cash(currency, maximum),
                                               "currency": currency, "unit": "per order", "status": "user-provided",
                                               "recordLocator": "Scenario input · budget"}]})
        if upfront > maximum:
            return screen("over-budget", "The matched acquisition needs more cash than the stated budget.", figures, **values)
    return screen("supported-positive", "Recheck the seller’s checkout and the recorded resale expenses before ordering.", figures, **values)
