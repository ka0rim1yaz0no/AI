"""Show the costs a name-only lookup can support without booking a shipment."""
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlsplit

from investment_checks import market_offer
from site_products import amount_key, boundary


PARTIAL = "Published-cost subtotal"
MINIMUM = "Resale needed to cover these costs"
POSTAGE = "USPS published small-parcel postage benchmark"
EXCISE = "us-distilled-spirits-excise"


def money(amount):
    return f"USD {amount:,.2f}"


def recent(row, checked):
    observed = boundary(row.get("checkedAt"))
    expires = boundary(row.get("expiresAt"), end=True)
    url = urlsplit(str(row.get("recordUrl") or ""))
    return (observed and -300 <= (checked - observed).total_seconds() <= 86400
            and (not row.get("expiresAt") or expires and checked <= expires)
            and url.scheme == "https" and url.hostname and row.get("recordLocator"))


def evidence_input(row):
    keys = ("label", "value", "recordUrl", "recordLocator", "sourceName", "status", "checkedAt", "observationDate",
            "effectiveDate", "variant", "currency", "unit", "country", "quantity", "conditions")
    return {key: row[key] for key in keys if row.get(key) is not None}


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
    if quantity == 1 and any(row.get("priceRole") in {"merchant-delivered-landed-cost", "merchant-price-and-international-delivery"}
           and row.get("route") == report["direction"]
           and row.get("status") == "calculated" and recent(row, checked) for row in rows):
        return report
    parts = []
    included = []

    if report["direction"] == "US_CN":
        # A foreign retail purchase is an example budget for goods, never a verified wholesale offer.
        offers = [offer for row in rows if row.get("priceRole") == "us-source-retail-ask" and row.get("standalonePurchase") is not False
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
    else:
        for row in rows:
            if row.get("priceRole") == "china-goods-scenario" and row.get("status") == "calculated" and recent(row, checked):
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
    if report["direction"] == "US_CN" or len(parts) > 1:
        figures.append({**base, "label": PARTIAL, "priceRole": "published-cost-subtotal", "formula": formula})
    if state.get("goal") != "landed-cost":
        per_unit = (subtotal / quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        figures.append({**base, "label": MINIMUM, "priceRole": "published-cost-resale-floor", "amount": str(per_unit),
                        "value": money(per_unit), "unit": "USD per unit sold",
                        "formula": f"{money(subtotal)} ÷ {quantity} units = {money(per_unit)} per unit",
                        "conditions": terms + " Assumes every ordered unit sells and applies before selling fees."})
    if figures:
        sections.append({"title": "Automatic import scenario", "items": figures})
    return report
