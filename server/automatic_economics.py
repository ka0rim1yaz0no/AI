"""Show the costs a name-only lookup can support without booking a shipment."""
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP, localcontext
from urllib.parse import urlsplit

from delivered_offers import DELIVERED, cash, current_offer, fresh
from investment_checks import market_offer
from site_products import amount_key, boundary


PARTIAL = "Published-cost subtotal"
MINIMUM = "Resale needed to cover these costs"
DELIVERED_MINIMUM = "Resale needed to recover the delivered purchase"
TARGET_MINIMUM = "Minimum resale price at your target margin"
GOODS_TARGET_MINIMUM = "Goods-only resale floor at your target margin"
POSTAGE = "USPS published small-parcel postage benchmark"
EXCISE = "us-distilled-spirits-excise"
FREIGHT_SHORTFALL = "Published freight alone exceeds the resale price"


def money(amount):
    return f"USD {amount:,.2f}"


def recent(row, checked):
    try:
        url = urlsplit(str(row.get("recordUrl") or ""))
        return bool(url.scheme == "https" and url.hostname and not url.username and not url.password
                    and row.get("recordLocator") and fresh(row, checked))
    except ValueError:
        return False


def evidence_input(row):
    keys = ("label", "value", "recordUrl", "recordLocator", "sourceName", "status", "checkedAt", "observationDate",
            "effectiveDate", "variant", "currency", "unit", "country", "quantity", "conditions")
    return {key: row[key] for key in keys if row.get(key) is not None}


def margin_floor(row, target, *, goods_only=False):
    """Calculate the minimum resale price supported by the known acquisition costs."""
    percent = amount_key(target.get("amount"))
    cost = amount_key(row.get("amount"))
    currency = row.get("currency")
    sources = [evidence_input(row)] if goods_only else row.get("calculationInputs")
    if (target.get("currency") != "%" or percent is None
            or not 0 < percent < 100 or not cost or currency not in {"USD", "CNY"} or not sources):
        return None
    with localcontext() as context:
        context.prec = max(context.prec, len(percent.as_tuple().digits) + len(cost.as_tuple().digits) + 8)
        price = (cost / (1 - percent / 100)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    target_value = f"{percent:f}%"
    result = cash(currency, price)
    if goods_only:
        label = GOODS_TARGET_MINIMUM
        scope = ("Uses only the listed purchase price and assumes one unit sells. US delivery eligibility still "
                 "needs an address check. The calculation excludes international freight, duties, taxes, "
                 "clearance, fulfillment and selling fees.")
    else:
        label = TARGET_MINIMUM
        scope = ("Assumes one unit sells. This is a lower bound before selling fees, outbound fulfillment, "
                 "any local purchase tax and other selling expenses. Compare it with completed sales of "
                 "this variant to assess whether the target is realistic.")
    return {**row, "label": label, "priceRole": "published-cost-resale-floor", "status": "calculated",
            "amount": str(price), "value": result, "unit": currency + " per order unit sold",
            "conditional": True, "displayOnly": True, "useForCost": False,
            "formula": f"{cash(currency, cost)} ÷ (1 − {target_value}) = {result}, rounded upward to two decimal places",
            "conditions": f"{row['conditions']} {scope}",
            "calculationInputs": [*sources, {"label": "Your target margin", "value": target_value,
                                             "status": "user-provided", "unit": "% of item revenue",
                                             "recordLocator": "Scenario input · target margin"}]}


def is_exact_single_piece_goods(row, checked):
    """Require a reopened exact variant on the direct seller's one-piece offer."""
    return (
        row.get("priceRole") == "merchant-retail-ask" and row.get("status") == "sourced"
        and row.get("offerBasis") == "exact-sku" and row.get("purchaseVariantVerified") is True
        and row.get("crossBorderOffer") is True and row.get("country") == row.get("shipsFromCountry") == "CN"
        and row.get("destinationCountry") == "US" and row.get("currency") == "USD"
        and row.get("availabilityStatus") == "reported-available" and row.get("sku") and row.get("variant")
        and all(type(row.get(key)) is int and row[key] == 1 for key in ("quantity", "packQuantity", "minimumOrderQuantity"))
        and row.get("recordUrl") == row.get("offerRecordUrl") and row.get("conditions")
        and recent(row, checked) and current_offer(row, checked)
        and row.get("observationDate") == boundary(row["checkedAt"]).date().isoformat()
        and bool(urlsplit(row["recordUrl"]).path.strip("/"))
    )


def add_published_costs(report):
    """Keep published-price scenarios separate from the order's economic inputs."""
    state = report.get("investmentContext", {})
    inputs = report.get("economicInputs", {})
    fields = state.get("fields") or {}
    checked = boundary(report.get("checkedAt"))
    quantity = amount_key(inputs.get("quantity"))
    if (not checked or not quantity or quantity != quantity.to_integral_value() or state.get("quoteBlocker")
            or state.get("shipmentChargeBlocks") or set(fields) - {"quantity", "target", "budget"}):
        return report
    sections = report["sections"]
    rows = [row for section in sections for row in section["items"]]
    target = fields.get("target")
    direct_goods = []
    if quantity == 1:
        delivered_offers = [row for row in rows if row.get("priceRole") in {
            DELIVERED, "merchant-price-and-international-delivery"}
            and row.get("route") == report["direction"] and row.get("status") == "calculated"
            and recent(row, checked) and current_offer(row, checked)]
        if delivered_offers:
            if state.get("goal") != "landed-cost":
                thresholds = []
                for row in delivered_offers:
                    landed = row["priceRole"] == DELIVERED
                    label = DELIVERED_MINIMUM if landed else MINIMUM
                    expenses = "selling fees, outbound fulfillment and any local sales tax" if landed else (
                        "any buyer-paid import charges, local sales tax and selling expenses")
                    thresholds.append({**row, "label": label, "priceRole": "published-cost-resale-floor",
                                       "unit": row["currency"] + " per order unit sold", "displayOnly": True, "useForCost": False,
                                       "formula": f"{row['value']} ÷ 1 order unit sold = {row['value']} per order unit",
                                       "conditions": f"{row['conditions']} This is the minimum resale before {expenses}."})
                    if landed and target and (minimum := margin_floor(row, target)):
                        thresholds.append(minimum)
                if thresholds:
                    sections.append({"title": "Delivered purchase and resale threshold", "items": thresholds})
            return report
        if report["direction"] == "CN_US":
            direct_goods = [row for row in rows if is_exact_single_piece_goods(row, checked)]
    parts = []
    included = []

    if report["direction"] == "US_CN":
        # A foreign retail purchase is an example budget for goods, never a verified wholesale offer.
        offers = [offer for row in rows if row.get("priceRole") == "us-source-retail-ask" and row.get("standalonePurchase") is not False
                  and current_offer(row, checked)
                  and (offer := market_offer({**row, "priceRole": "merchant-retail-ask"}, [], "USD", {"US"}, checked))]
        if not offers:
            return report
        # The retail listing establishes the one-unit price only.
        if quantity != 1:
            return report
        price = min(offers, key=lambda offer: (offer[3], -offer[2].timestamp()))
        parts.append(price[3])
        included.append(price[-1])
        for row in rows:
            if row.get("label") == POSTAGE and row.get("status") == "sourced" and recent(row, checked):
                if (postage := amount_key(row.get("amount"))) is not None and postage > 0:
                    parts.append(postage)
                    included.append(row)
                    break
        terms = ("Uses the lowest reopened one-unit US retail offer for the exact variant. " +
                 ("Postage assumes the parcel meets the cited weight, size and service conditions. " if len(parts) > 1 else "") +
                 "Entry charges, optional services and other transport costs are outside this subtotal.")
    elif len(direct_goods) == 1:
        offer = direct_goods[0]
        goods = amount_key(offer.get("amount"))
        if goods is None or goods <= 0:
            return report
        parts.append(goods)
        included.append(offer)
        terms = ("Uses the published one-piece China seller price for this exact variant. International delivery to "
                 "the buyer, duty, tax and entry fees remain separate.")
    else:
        for row in rows:
            if (row.get("priceRole") == "china-goods-scenario" and row.get("status") == "calculated"
                    and recent(row, checked) and current_offer(row, checked)):
                if (goods := amount_key(row.get("amount"))) is not None and goods > 0:
                    parts.append(goods)
                    included.append(row)
                    break
        if not parts:
            return report
        for row in rows:
            if (row.get("priceRole") == EXCISE and row.get("status") in ("sourced", "calculated")
                    and amount_key(row.get("quantity")) == quantity and recent(row, checked)):
                if (tax := amount_key(row.get("amount"))) is not None and tax > 0:
                    parts.append(tax)
                    included.append(row)
                    break
        terms = ("Uses the observed mainland China retail price at the cited reference exchange rate. " +
                 ("Includes standard federal excise if the purchase matches the cited bottle size and strength. " if len(parts) > 1 else "") +
                 "International freight and any remaining duty, tax and entry fees are outside this subtotal.")
    subtotal = sum(parts).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if len(parts) > 1:
        formula = " + ".join(money(part) for part in parts) + " = " + money(subtotal)
    else:
        formula = money(subtotal) + " in product acquisition"
    components = [evidence_input(row) for row in included]
    for row in included:
        for item in row.get("calculationInputs", []):
            components.append(evidence_input(item))
    exchange = next((row for row in rows if row.get("rawRate") and row.get("recordUrl") == included[0].get("guidanceUrl")), None)
    if exchange:
        components.append(evidence_input(exchange))
    base = {"value": money(subtotal), "amount": str(subtotal), "currency": "USD", "quantity": str(quantity),
            "unit": "USD per order", "variant": report.get("description"), "checkedAt": report["checkedAt"],
            "country": "China" if report["direction"] == "US_CN" else "USA", "status": "calculated",
            "source": "Calculation from published records", "recordLocator": "Published records below",
            "conditions": terms, "calculationInputs": components, "conditional": True,
            "displayOnly": True, "useForCost": False}
    figures = []
    # The existing China goods row already displays the acquisition-only figure.
    if report["direction"] == "US_CN" or len(parts) > 1 or len(direct_goods) == 1:
        figures.append({**base, "label": PARTIAL, "priceRole": "published-cost-subtotal", "formula": formula})
    if state.get("goal") != "landed-cost":
        per_unit = (subtotal / quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        figures.append({**base, "label": MINIMUM, "priceRole": "published-cost-resale-floor", "amount": str(per_unit),
                        "value": money(per_unit), "unit": "USD per unit sold",
                        "formula": f"{money(subtotal)} ÷ {quantity} units = {money(per_unit)} per unit",
                        "conditions": terms + " Assumes every ordered unit sells and applies before selling fees."})
        if len(direct_goods) == 1 and target and (floor := margin_floor(direct_goods[0], target, goods_only=True)):
            figures.append(floor)
    if figures:
        sections.append({"title": "Automatic import scenario", "items": figures})
    return report


def add_freight_screen(report):
    """Show when a named carrier's published charge alone rules out an asking-price scenario."""
    inputs = report.get("economicInputs", {})
    state = report.get("investmentContext") or {}
    checked = boundary(report.get("checkedAt"))
    if (not checked or inputs.get("quantity") != 1 or state.get("goal") == "landed-cost"
            or set(state.get("fields") or {}) - {"quantity", "budget", "target"}):
        return report
    dossier = report.get("productEvidence") or {}
    records = [*dossier.get("observations", []), *dossier.get("facts", [])]
    market, currency = ("US", "USD") if report["direction"] == "CN_US" else ("CN", "CNY")
    comparisons = [offer for row in records if row.get("priceRole") == "merchant-retail-ask" and current_offer(row, checked)
                   and (offer := market_offer(row, records, currency, {market}, checked))]
    if not comparisons:
        return report
    # Compare against the highest verified asking price in the checked destination sample.
    price = max(comparisons, key=lambda offer: offer[3])
    rows = [row for section in report["sections"] for row in section["items"]]
    rates = [row for row in rows if row.get("shippingRole") in {"carrier-base-tariff", "carrier-shipping-benchmark"}
             and row.get("status") in {"sourced", "calculated"} and recent(row, checked) and row.get("shippingTerms")
             and row.get("currency") in {"USD", "CNY"} and amount_key(row.get("amount"))]
    # If both base and base plus fuel are available for a service, compare its base only.
    services = {}
    for rate in rates:
        key = rate["shippingTerms"]
        if key not in services or rate["shippingRole"] == "carrier-base-tariff":
            services[key] = rate
    figures = []
    for rate in services.values():
        cost = amount_key(rate["amount"])
        evidence = [rate, price[-1]]
        if rate["currency"] != currency:
            exchange = next((row for row in rows if amount_key(row.get("rawRate")) and recent(row, checked)
                             and (day := boundary(row.get("observationDate"))) and 0 <= (checked.date() - day.date()).days <= 7), None)
            if not exchange:
                continue
            fx = Decimal(exchange["rawRate"])
            cost = cost / fx if currency == "USD" else cost * fx
            evidence.append(exchange)
        cost = cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        shortfall = (cost - price[3]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if shortfall <= 0:
            continue
        scope = ("If the parcel qualifies for and uses the cited service and one unit sells at the observed "
                 "destination asking price, freight alone exceeds those proceeds. Goods, import charges and selling fees "
                 "would increase the loss. Other services and resale prices can change the result.")
        figures.append({**price[-1], "label": FREIGHT_SHORTFALL, "priceRole": "published-freight-shortfall",
                        "amount": str(shortfall), "value": cash(currency, shortfall) + " shortfall", "status": "calculated",
                        "unit": currency + " shortfall per one-unit order", "conditional": True,
                        "formula": f"{cash(currency, cost)} freight − {cash(currency, price[3])} observed resale = {cash(currency, shortfall)} shortfall",
                        "conditions": scope, "shippingTerms": rate["shippingTerms"], "calculationInputs": [evidence_input(row) for row in evidence],
                        "displayOnly": True, "useForCost": False})
    if figures:
        report["sections"].append({"title": "Freight and resale price comparison", "items": figures})
    return report
