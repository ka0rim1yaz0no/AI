"""Summarize the decision supported by documented offers and order assumptions."""
import re
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, localcontext

from automatic_economics import (
    DELIVERED_MINIMUM, GOODS_TARGET_MINIMUM, TARGET_MINIMUM, evidence_input, is_exact_single_piece_goods,
)
from delivered_offers import BEFORE_DUTIES, DELIVERED, ROUTES, cash, current_offer, fresh
from resale_economics import (
    AUCTION_PRICE_BASIS, BENCHMARK_CEILING, BENCHMARK_NET, BENCHMARK_RESALE_FLOOR, COMPLETED_SPREAD, PROJECTED_NET, exact_record, observed_sale_time,
    usable_completed_sale,
)
from site_products import amount_key, boundary


TRADE_FIELDS = {"quantity", "target", "budget"}
PRICE_SCENARIO_FIELDS = TRADE_FIELDS | {"sellingPrice", "sellable", "allSold", "sellingFee", "flatFee", "fulfillment"}
MODELED_ROWS = ("Projected landed cash cost", "Projected order contribution")
MONEY = re.compile(r"(USD|CNY) (-?\d+(?:,\d{3})*(?:\.\d+)?)\Z")


def calculated_amount(row):
    match = MONEY.fullmatch(str(row.get("value") or ""))
    return Decimal(match[2].replace(",", "")) if match else None


def scope_matches(row, product):
    identity = {key for key in ("sku", "variantId", "gtin", "mpn") if product.get(key)}
    shared = {key for key in identity if row.get(key)}
    if identity and not shared:
        return False
    scope = shared | {key for key in ("packQuantity", "condition", "color", "size", "capacity")
                      if product.get(key) and row.get(key)}
    return all(str(row[key]).strip().casefold() == str(product[key]).strip().casefold() for key in scope)


def usable_evidence(row, *, allow_comparison=False):
    """A derived value cannot lift restrictions on its underlying records."""
    quality=(row.get("quality") or {}).get("status")
    return (quality not in {"unverified","expired","future","stale","directory","missing","conflicting","disputed"}
            and row.get("status") not in {"unverified","missing","expired","conflicting"}
            and not any(row.get(key) for key in ("conflict","disputed","priceConflict","previousVersion","alternativeBundle"))
            and (allow_comparison or not (row.get("comparisonOnly") or row.get("comparableExample"))))


def supported_figure(row, *, allow_comparison=False):
    return usable_evidence(row,allow_comparison=allow_comparison) and all(
        isinstance(item,dict) and usable_evidence(item) for item in row.get("calculationInputs") or [])


def unique(rows):
    """Collapse identical observations and avoid choosing among conflicting offers."""
    variants = {}
    for row in rows:
        key = (row.get("recordUrl"), row.get("recordLocator"), row.get("variant"), row.get("currency"), row.get("amount"))
        variants[key] = row
    return next(iter(variants.values())) if len(variants) == 1 else None


def checkpoint(name, label, detail):
    return {"id": name, "label": label, "detail": detail}


def decision(status, headline, next_step, checkpoints=(), figures=()):
    return {"status": status, "headline": headline, "nextStep": next_step,
            "checkpoints": list(checkpoints), "figures": list(figures)}


def outcome(amount):
    if amount > 0:
        return "modeled-profit"
    if amount < 0:
        return "modeled-loss"
    return "break-even"


def country_matches(row, market):
    return row.get("country") in ({"US", "USA", "United States"} if market == "US" else {"CN", "China"})


def exact_amount(row, checked):
    amount = calculated_amount(row)
    try:
        raw = Decimal(str(row.get("amount")))
    except InvalidOperation:
        return False
    current = usable_completed_sale(row, checked) if row.get("priceRole") == "marketplace-completed-sale" else fresh(row, checked)
    return (amount is not None and raw.is_finite() and amount == raw and current
            and exact_record(row) and row["value"].startswith(str(row.get("currency")) + " "))


def current_delivery(rows, role, route, product, checked):
    market = ROUTES[route][1]
    return unique(row for row in rows if row.get("priceRole") == role and row.get("status") == "calculated"
                  and row.get("route") == route and country_matches(row, market) and amount_key(row.get("quantity")) == 1
                  and scope_matches(row, product) and current_offer(row, checked)
                  and exact_amount(row, checked) and amount_key(row.get("amount"))
                  and row.get("calculationInputs"))


def bound_acquisition(rows, figure, route, product, checked):
    key = figure.get("acquisitionRecordUrl"), figure.get("acquisitionRecordLocator")
    if not all(key):
        return None
    acquisition=current_delivery((row for row in rows if (row.get("recordUrl"), row.get("recordLocator")) == key
                                  and row.get("currency") == figure.get("currency")), DELIVERED, route, product, checked)
    if not acquisition:
        return None
    # A benchmark may omit identifiers, but any identifiers present must agree.
    for field in ("sku","mpn","gtin","packQuantity","size","color","capacity","condition"):
        actual=figure.get(field)
        expected=acquisition.get(field)
        if actual and expected and str(actual).strip().casefold()!=str(expected).strip().casefold():
            return None
    return acquisition


def resale_records(rows, market, channel, product, checked):
    """Keep scoped completed transactions distinct from current asking prices."""
    requested = (channel or "").casefold()
    valid = [row for row in rows if row.get("priceRole") in {PROJECTED_NET, COMPLETED_SPREAD, "marketplace-completed-sale"}
             and country_matches(row, market) and amount_key(row.get("quantity")) == 1
             and row.get("saleState") == "completed" and row.get("saleMarketType") == "consumer-resale"
             and row.get("priceBasis") == "item-only" and row.get("transactionId") and row.get("marketplace")
             and observed_sale_time(row, checked)
             and scope_matches(row, product) and exact_amount(row, checked)
             and (not requested or str(row["marketplace"]).casefold().partition("-")[0] == requested)]
    modeled = [row for row in valid if row.get("status") == "calculated" and row.get("calculationInputs")]
    sale = unique(row for row in valid if row.get("priceRole") == "marketplace-completed-sale"
                  and row.get("status") == "sourced" and amount_key(row.get("amount")))
    return (unique(row for row in modeled if row["priceRole"] == PROJECTED_NET),
            unique(row for row in modeled if row["priceRole"] == COMPLETED_SPREAD), sale)


def modeled_user_order(report, rows, checked):
    """Surface complete user-input calculations already reconciled by the order calculator."""
    def figure(row):
        return {**row, "currency": "USD", "calculationInputs": evidence}

    evidence = [evidence_input(row) for row in rows if row.get("status") == "user-provided" and row.get("value")]
    for row in (report.get("inputSources") or {}).values():
        if row.get("status") == "user-provided" and row.get("value"):
            item = evidence_input(row)
            if item not in evidence:
                evidence.append(item)
    priced = [figure(row) for row in rows if row.get("label") in MODELED_ROWS
              and row.get("status") == "calculated" and row.get("source") == "Scenario calculation"
              and boundary(row.get("checkedAt")) == checked and row.get("unit") == "USD"
              and calculated_amount(row) is not None and evidence]
    return tuple(unique({**row, "amount": str(calculated_amount(row))} for row in priced if row["label"] == label)
                 for label in MODELED_ROWS)


def user_price_headroom(cost, fields, goal, *, delivered):
    sale = fields.get("sellingPrice") or {}
    target = fields.get("target") or {}
    currency = cost["currency"]
    price = amount_key(sale.get("amount"))
    percent = amount_key(target.get("amount")) if target else Decimal(0)
    known = amount_key(cost.get("amount"))
    if (goal == "landed-cost" or not price or sale.get("currency") != currency or not known
            or percent is None or percent >= 100 or (target and target.get("currency") != "%")
            or ("sellable" in fields and amount_key(fields["sellable"].get("amount")) != 1)):
        return None
    deductions=[]
    for field,name in (("sellingFee","Selling fee"),("fulfillment","Fulfillment"),("flatFee","Flat selling fee")):
        if field not in fields:continue
        entry=fields[field]
        value=amount_key(entry.get("amount"))
        rate=field=="sellingFee"
        if value is None or entry.get("currency")!=("%" if rate else currency) or rate and value>=100:
            return None
        deductions.append((name,value,rate))
    with localcontext() as context:
        context.prec = max(64, len(percent.as_tuple().digits) + len(price.as_tuple().digits) + 8)
        stated=sum(price*value/100 if rate else value for _,value,rate in deductions)
        room = (price * (1 - percent / 100) - known - stated).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    label = "Remaining cost allowance at your target margin" if target else "Remaining cost allowance before break-even"
    freight_known = cost.get("priceRole")==BEFORE_DUTIES
    basis = "delivered purchase" if delivered else "goods and freight" if freight_known else "goods"
    charges = ("selling fees, outbound fulfillment, local purchase tax, and other selling charges" if delivered else
               "import duty, tax, clearance, selling fees, and fulfillment" if freight_known else
               "freight, import duty, tax, clearance, selling fees, and fulfillment")
    inputs = [*cost.get("calculationInputs", [evidence_input(cost)]),
              {"label": "Your expected sale price", "value": cash(currency, price), "currency": currency,
               "unit": "per unit sold", "status": "user-provided", "recordLocator": "Scenario input · selling price"}]
    if target:
        inputs.append({"label": "Your target margin", "value": f"{percent:f}%", "unit": "% of item revenue",
                       "status": "user-provided", "recordLocator": "Scenario input · target margin"})
    result = cash(currency, room)
    cap = f"{cash(currency, price)} × (1 − {percent:f}%)" if target else cash(currency, price)
    for name,value,rate in deductions:
        display=f"{value:f}%" if rate else cash(currency,value)
        inputs.append({"label":name,"value":display,"unit":"% of item revenue" if rate else "per unit sold",
                       "status":"user-provided","recordLocator":"Scenario input · "+name.lower()})
        cap+=f" − ({cash(currency,price)} × {display})" if rate else f" − {display}"
    if deductions:
        charges="any remaining costs after the stated selling charges, including applicable " + (
            "local purchase tax" if delivered else "import charges" if freight_known else "freight and import charges")
    return {**evidence_input(cost), "label": label, "priceRole": "one-unit-remaining-cost-allowance", "status": "calculated",
            "amount": str(room), "value": result, "unit": currency + " per unit sold", "calculationInputs": inputs,
            "formula": f"{cap} − {cash(currency, known)} {basis} = {result}",
            "conditions": (f"Assumes the stated price for one sale. The allowance covers {charges} together. "
                           "A negative allowance means the known cost alone exceeds the scenario's cost limit."),
            "conditional": True, "displayOnly": True, "useForCost": False}


def build_import_decision(report):
    """Return a decision card without binding published offers to scenario inputs."""
    state = report.get("investmentContext") or {}
    fields = state.get("fields") or {}
    inputs = report.get("economicInputs") or {}
    route = report.get("direction")
    checked = boundary(report.get("checkedAt"))
    selected = state.get("selected")
    products = state.get("candidates") or []
    quantity = amount_key(inputs.get("quantity"))
    if (report.get("categoryShortlist") or state.get("awaitingProduct") or type(selected) is not int
            or not 0 <= selected < len(products) or not quantity or quantity != quantity.to_integral_value()
            or route not in ROUTES or not checked):
        return None
    blocked = {row.get("field") for row in (report.get("sourceQuality") or {}).get("excludedInputs", [])}
    blocked.update(row.get("field") for row in report.get("evidenceConflicts", []) if row.get("material") is True)
    if state.get("quoteBlocker") or state.get("shipmentChargeBlocks"):
        return decision("pending", "The order costs need a scope check.",
                        state.get("quoteBlocker") or "Confirm the shipment charges for this order quantity.")
    if blocked - {None, "budget"}:
        return decision("pending", "The evidence needs reconciliation before a decision.",
                        "Review the flagged inputs in the product data and confirm the amount, unit, and applicable terms.")

    product = products[selected]
    rows = [row for group in report.get("sections", []) for row in group.get("items", []) if supported_figure(row)]
    goal = state.get("goal")
    user_landed, user_net = modeled_user_order(report, rows, checked)
    if user_net and goal != "landed-cost":
        status = outcome(calculated_amount(user_net))
        return decision(status, "Order contribution under your stated assumptions",
                        "Check the purchase terms and actual resale costs before committing.",
                        (checkpoint("scenario", "Your inputs", "The model uses the purchase and sale assumptions you supplied."),),
                        [row for row in (user_landed, user_net) if row])
    if user_landed:
        return decision("priced-acquisition", "Landed cost calculated from the charges you supplied.",
                        ("Confirm those charges apply to your entry date and delivery address." if goal == "landed-cost" else
                         "Confirm the achievable resale price, applicable selling fees, and outbound fulfillment."),
                        figures=[user_landed])

    if quantity != 1:
        return decision("pending", "The order-size costs are still unresolved.",
                        f"Confirm the supplier’s price tier and the delivery and entry charges for {quantity:f} units.")
    if set(fields) - PRICE_SCENARIO_FIELDS or ("sellingPrice" not in fields and set(fields) & {"sellingFee","fulfillment","flatFee"}):
        return decision("pending", "The entered order terms leave cost or profit unresolved.",
                        "Reconcile the missing or conflicting charges for this exact one-unit order.")
    market = ROUTES[route][1]
    landed = current_delivery(rows, DELIVERED, route, product, checked)
    before_duties = current_delivery(rows, BEFORE_DUTIES, route, product, checked)
    goods = before_duties or (unique(row for row in rows if is_exact_single_piece_goods(row, checked)
                                   and scope_matches(row, product)) if route == "CN_US" else None)
    benchmark = unique(row for row in rows if row.get("priceRole") == BENCHMARK_CEILING and row.get("conditional")
                       and row.get("calculationInputs") and exact_amount(row, checked) and country_matches(row,market))
    resale_floor = unique(row for row in rows if row.get("priceRole") == BENCHMARK_RESALE_FLOOR
                          and row.get("calculationInputs") and exact_amount(row, checked) and scope_matches(row, product))
    sale = None
    if goal != "landed-cost" and not set(fields) - TRADE_FIELDS:
        net, spread, sale = resale_records(rows, market, state.get("channel"), product, checked)
        if net and bound_acquisition(rows, net, route, product, checked):
            status = outcome(calculated_amount(net))
            return decision(status, "One-unit outcome modeled from a matching completed sale.",
                            "Check that the purchase terms and selling costs still apply to your order.",
                            (checkpoint("resale", "Completed sale", "The comparison uses the matched condition, pack, and payment records."),),
                            [net])
        scenario_net = unique(row for row in rows
            if row.get("priceRole") == BENCHMARK_NET and row.get("conditional") and row.get("calculationInputs")
            and country_matches(row,market) and exact_amount(row, checked) and bound_acquisition(rows, row, route, product, checked))
        if scenario_net:
            scenario_landed=bound_acquisition(rows, scenario_net, route, product, checked)
            asking = scenario_net.get("marketBasis") == "matching U.S. asking price"
            auction = scenario_net.get("marketBasis") == AUCTION_PRICE_BASIS
            channel_name = scenario_net.get("marketplaceName")
            headline = ("One-unit eBay resale modeled at the same-model auction hammer price." if auction else
                        f"One-unit resale modeled from a matching {channel_name} sale." if channel_name else
                        "One-unit resale modeled at a matching U.S. asking price." if asking else
                        "One-unit resale modeled from a matching completed sale.")
            scope = ("The auction price is a resale benchmark. The example applies eBay fees and modeled US postage." if auction else
                     "Assumes the item sells at the asking price and applies published selling fees and postage." if asking else
                     "Uses the completed item price and published selling fees and postage.")
            return decision(outcome(calculated_amount(scenario_net)), headline,
                            "Check the packed weight, listing plan and delivery address for your order.",
                            (checkpoint("scope", "Modeled sale", scope),),
                            [scenario_landed, scenario_net])
        if spread and bound_acquisition(rows, spread, route, product, checked):
            return decision("pending", "A comparable sale establishes the item-price spread.",
                            "Verify the seller fee, local purchase tax, buyer shipping charge, and outbound fulfillment for the matched sale.",
                            (checkpoint("resale", "Completed sale", "The spread compares item price with delivered acquisition."),),
                            [spread, *([resale_floor] if resale_floor else []), *([benchmark] if benchmark else [])])
    if landed:
        figures = [landed]
        details = [checkpoint("cost", "Published delivered acquisition", "The seller includes import charges for the cited delivery scope.")]
        next_step = ("Confirm the published option and any local purchase tax for your address." if goal == "landed-cost" else
                     "Verify the destination resale price, selling fees, outbound fulfillment, and any local purchase tax.")
        headline = "A one-unit delivered cost is available."
        status = "priced-acquisition"
        if room := user_price_headroom(landed, fields, goal, delivered=True):
            figures.append(room)
            if calculated_amount(room) < 0:
                status, headline = "over-cost-limit", "The delivered purchase exceeds your scenario’s cost limit."
            else:
                next_step = "Check whether selling fees, fulfillment, and local purchase tax fit the remaining allowance."
        elif goal != "landed-cost":
            if resale_floor and (resale_floor["recordUrl"], resale_floor["recordLocator"]) == (landed["recordUrl"], landed["recordLocator"]):
                figures.append(resale_floor)
                next_step = ("Compare the break-even price with a completed sale of the same kit and confirm your parcel fits the postage band."
                             if resale_floor.get("postageZone") else
                             "Compare the required resale price with a matching completed sale and the postage for the packed item.")
            if sale:
                figures.append(sale)
                details.append(checkpoint("sales", "Completed sale", "The sale records a transaction for comparison. Check its variant and condition."))
                next_step = "Verify that the sale is comparable and confirm the selling fees, fulfillment, and local purchase tax."
            for row in rows:
                if (row.get("label") in {DELIVERED_MINIMUM, TARGET_MINIMUM} and row.get("recordUrl") == landed["recordUrl"]
                        and row.get("recordLocator") == landed["recordLocator"]
                        and current_offer(row, checked) and exact_amount(row, checked)):
                    figures.append(row)
        return decision(status, headline, next_step, details, figures)
    if goods:
        figures = [goods]
        details = [checkpoint("cost", "Partial acquisition cost", "The seller record covers only part of the landed amount.")]
        headline = "Goods are priced. The full import cost still needs verification."
        next_step = ("Verify duties, taxes, and clearance for the exact shipment." if before_duties else
                     "Get the seller’s delivery charge for one unit to your address and verify the import charges for that shipment.")
        status = "pending"
        if before_duties:
            headline = "Goods and freight are priced. Import charges still need verification."
        room = user_price_headroom(goods, fields, goal, delivered=False)
        if room:
            figures.append(room)
            if calculated_amount(room) < 0:
                status = "over-cost-limit"
                headline = ("Goods and freight exceed your scenario’s cost limit." if before_duties else
                            "The goods price alone exceeds your scenario’s cost limit.")
            else:
                next_step = ("Check whether import charges and selling expenses fit the remaining allowance." if before_duties else
                             "Check whether delivery, import charges, and selling expenses together fit the remaining allowance.")
        if not before_duties:
            if not room and goal != "landed-cost":
                figures.extend(row for row in rows if row.get("label") == GOODS_TARGET_MINIMUM
                               and row.get("recordUrl") == goods["recordUrl"]
                               and row.get("recordLocator") == goods["recordLocator"]
                               and current_offer(row, checked) and exact_amount(row, checked))
        if (material := goods.get("materialConflict")) and material.get("conditions"):
            details.append(checkpoint("material", "Conflicting material descriptions", material["conditions"]))
            next_step += " Verify the outer material before applying a tariff classification."
        return decision(status, headline, next_step, details, figures)

    if sale:
        return decision("pending", "A completed sale provides a price benchmark.",
                        "Confirm the seller’s one-unit acquisition offer, freight, and import charges before comparing costs.",
                        (checkpoint("sales", "Completed sale", "Check the documented variant and condition against the purchase option."),),
                        [sale, *([benchmark] if benchmark else [])])
    if benchmark:
        if calculated_amount(benchmark) < 0:
            return decision("over-cost-limit", "The scenario price falls short before buying any inventory.",
                            "Check the actual sale price and outbound shipping before using this result for the product.",
                            figures=[benchmark])
        return decision("scenario", "The observed price gives this order a cost limit.",
                        "Compare the limit with the delivered cost for the exact product. An asking price shows what a seller requests.",
                        figures=[benchmark])
    return decision("pending", "The records checked leave the one-unit import decision unresolved.",
                    "Confirm the exact variant and a seller’s deliverable one-unit price for your destination.")
