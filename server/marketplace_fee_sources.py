"""Manually reviewed U.S. marketplace fee schedules and their exact scope.

eBay and Mercari prohibit unauthorized automated extraction. These observations
retain their original review date and do not perform marketplace web requests.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


REVIEWED_AT = "2026-12-08T12:57:17+00:00"
REVIEWED_ON = date.fromisoformat(REVIEWED_AT[:10])
REVIEW_WINDOW = timedelta(days=7)
ROLE = "marketplace-fee-schedule"
EBAY_STANDARD = "https://www.ebay.com/help/selling/fees/fees-sellers?id=4822"
EBAY_STORE = "https://www.ebay.com/help/store-selling-fees/selling/store-selling-fees?id=4809"
EBAY_UPDATE = "https://www.ebay.com/sellercenter/resources/seller-updates/2025-january/final-value-fee"
MERCARI_FEES = "https://www.mercari.com/us/help_center/article/169/"
MERCARI_CHANGE = "https://www.mercari.com/us/help_center/article/2517/"
MERCARI_TAX = "https://www.mercari.com/us/help_center/article/467/"
NO_STORE = ("no-store", "starter")
STORE = ("basic", "premium", "anchor", "enterprise")

# Each ID identifies the publisher's row or the specific catalog category
# covered by that row. No default plan or category is assigned to a sale.
EBAY_CATEGORIES = {
    "20641": ("Peelers & Slicers", "Home & Garden > Kitchen, Dining & Bar > Kitchen Tools & Gadgets > Peelers & Slicers",
              "https://www.ebay.com/b/Peelers-Slicers/20641/bn_2710943", "Home & Garden", "12.7"),
    "36025": ("Décor Sculptures & Figurines", "Home & Garden > Home Décor > Sculptures & Figurines",
              "https://www.ebay.com/b/Handmade-Wooden-Decor-Sculptures-Figurines/36025/bn_7723764", "Home & Garden", "12.7"),
    "9355": ("Cell Phones & Smartphones", "Cell Phones & Accessories > Cell Phones & Smartphones",
             "https://www.developer.ebay.com/api-docs/sell/static/inventory/pbse-phase2-categories.html",
             "Most Cell Phones & Accessories categories", "9.35"),
    "183063": ("3D Printers", "Computers/Tablets & Networking > 3D Printers & Supplies > 3D Printers",
               "https://www.ebay.com/b/3D-Printers/183063/bn_55162971", "Most Computers/Tablets & Networking categories", "9.35"),
    "183066": ("3D Printer Parts", "Computers/Tablets & Networking > 3D Printers & Supplies > 3D Printer Parts",
               "https://www.ebay.com/b/3D-Printer-Parts/183066/bn_55161610", "3D Printers & Supplies > 3D Printer Parts", "12.7"),
}
EBAY_PLANS = {"no-store":"No Store", "starter":"Starter Store", "basic":"Basic Store", "premium":"Premium Store",
              "anchor":"Anchor Store", "enterprise":"Enterprise Store"}


def _date(as_of):
    if isinstance(as_of, datetime):
        return as_of.astimezone(timezone.utc).date() if as_of.tzinfo else None
    if isinstance(as_of, date):
        return as_of
    if not isinstance(as_of, str):
        return None
    try:
        return _date(datetime.fromisoformat(as_of)) if "T" in as_of else date.fromisoformat(as_of)
    except ValueError:
        return None


def _record(publisher, url, locator, label, value):
    return {"label":label, "value":value, "sourceName":publisher, "source":url, "recordUrl":url, "recordLocator":locator,
            "checkedAt":REVIEWED_AT, "observationDate":REVIEWED_ON.isoformat(), "evidenceMode":"reviewed-publisher-record",
            "status":"sourced", "country":"US", "currency":"USD", "displayOnly":True, "useForCost":False}


def _ebay_records():
    general = {"priceRole":ROLE, "marketplace":"ebay-us", "channel":"eBay.com", "plan":"no-store",
               "categoryId":None, "generalReference":True}
    yield {**_record("eBay", EBAY_STANDARD, "Final value fees > percentage basis and per-order fee", "eBay US · No Store · Fixed order fee",
                     "USD 0.30 through USD 10.00; USD 0.40 above USD 10.00"), **general,
           "unit":"USD per order", "conditions":"Published reference for standard orders. Some categories or programs have exceptions."}
    yield {**_record("eBay", EBAY_STANDARD, "Basic fees for most categories > Most categories", "eBay US · No Store · Most categories",
                     "13.6% through USD 7,500; 2.35% on the excess"), **general, "unit":"Percentage of fee basis per item",
           "rateTiers":[{"through":"7500","percent":"13.6"},{"through":None,"percent":"2.35"}],
           "orderFeeTiers":[{"through":"10.00","amount":"0.30"},{"through":None,"amount":"0.40"}],
           "conditions":"Published reference for most categories. A seller’s exact plan, listing category and fee basis determine applicability."}
    for category, (name, path, category_url, store_row, store_rate) in EBAY_CATEGORIES.items():
        category_record = _record("eBay", category_url, f"U.S. catalog · category {category}", "Listing category", path)
        for plan in (*NO_STORE,*STORE):
            standard = plan in NO_STORE
            url = EBAY_STANDARD if plan=="no-store" else EBAY_STORE
            threshold = "7500" if standard else "2500"
            rate = "13.6" if standard else store_rate
            fee_row = "Basic fees for most categories > Most categories" if plan=="no-store" else (
                "Starter Store subscribers > Most categories" if standard else f"Basic, Premium, Anchor and Enterprise Store subscribers > {store_row}")
            fixed_record = _record("eBay", url, "Final value fees > percentage basis and per-order fee",
                                   "Per-order charge and fee basis", "USD 0.30 through USD 10.00, then USD 0.40")
            yield {**_record("eBay", url, fee_row, f"eBay US · {name} · {EBAY_PLANS[plan]}",
                             f"{rate}% through USD {int(threshold):,}; 2.35% on the excess; USD 0.30 or USD 0.40 per order"),
                   "priceRole":ROLE, "marketplace":"ebay-us", "channel":"eBay.com", "plan":plan, "categoryId":category,
                   "categoryPath":path, "unit":"Percentage per item plus a fixed fee per order",
                   "feeBaseComponents":["item","buyerShipping","buyerTax"], "otherFeeBaseComponents":["handling","otherApplicableCharges"],
                   "rateTiers":[{"through":threshold,"percent":rate},{"through":None,"percent":"2.35"}],
                   "orderFeeTiers":[{"through":"10.00","amount":"0.30"},{"through":None,"amount":"0.40"}],
                   "calculationInputs":[category_record, fixed_record], "guidanceUrl":EBAY_UPDATE,
                   "conditions":"Published final value fee for this U.S. listing category and store plan. The fee base can include buyer sales tax, "
                                "handling and other applicable charges. Insertion, subscriptions, advertising, international and seller-performance charges "
                                "have separate terms. Confirm the actual seller account and order to apply these rates."}


def _mercari_records():
    change = _record("Mercari", MERCARI_CHANGE, "January 2025 update > Sellers", "Seller fee structure", "10% on item price and buyer-paid shipping")
    tax = _record("Mercari", MERCARI_TAX, "Sales Tax for Sellers > separate charge", "Buyer sales tax", "Collected separately")
    yield {**_record("Mercari", MERCARI_FEES, "Seller Fees > Selling Fee", "Mercari US · Standard listing seller fee",
                     "10% of item price and buyer-paid shipping"),
           "priceRole":ROLE,"marketplace":"mercari-us","channel":"Mercari US","plan":"standard","categoryId":None,
           "unit":"Percentage of the completed item and buyer-paid shipping", "effectiveDate":"2025-01-06",
           "feeBaseComponents":["item","buyerShipping"], "rateTiers":[{"through":None,"percent":"10"}],
           "orderFeeTiers":[{"through":None,"amount":"0"}],"calculationInputs":[change,tax],
           "conditions":"Applies to eligible U.S. listings created or updated under the current fee structure. "
                        "The seller pays the percentage on the item and buyer-paid shipping. Seller postage, returns, "
                        "payout choices and any unrelated charges are outside this fee."}
    yield {**_record("Mercari", MERCARI_FEES, "Balance Withdrawals > Direct Deposit and Instant Pay", "Mercari US · Withdrawal charges",
                     "USD 0 for completed direct deposit; USD 2 if it fails; USD 3 for an Instant Pay transfer"),
           "priceRole":"marketplace-withdrawal-fee-reference","marketplace":"mercari-us","channel":"Mercari US","plan":"standard",
           "unit":"USD per withdrawal","conditions":"Applies per payout request. Payout method and status determine the charge."}


def observations(as_of, marketplace="ebay-us"):
    """Keep publication observations for seven UTC dates, without redating them."""
    day = _date(as_of)
    if day is None or not REVIEWED_ON <= day < REVIEWED_ON + REVIEW_WINDOW:
        return []
    if marketplace == "ebay-us":
        return list(_ebay_records())
    return list(_mercari_records()) if marketplace == "mercari-us" else []


def _money(value):
    try:
        amount = Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None
    return amount if amount.is_finite() and 0 <= amount < 1_000_000_000 else None


def scheduled_fee(record, *, sale_basis, order_total):
    """Compute one item's scheduled fee once the caller verifies the input scope."""
    if (record.get("priceRole") != ROLE or record.get("currency") != "USD" or record.get("status") != "sourced"
            or record.get("generalReference")):
        return None
    basis, total = _money(sale_basis), _money(order_total)
    if not basis or total is None or total < basis:
        return None
    edge = fee = Decimal("0")
    try:
        for tier in record["rateTiers"]:
            upper = basis if tier["through"] is None else _money(tier["through"])
            percent = _money(tier["percent"])
            if upper is None or upper <= edge or percent is None or percent > 100:
                return None
            fee += (min(basis,upper) - edge) * percent / 100
            if upper >= basis:
                break
            edge = upper
        else:
            return None
        for tier in record["orderFeeTiers"]:
            if tier["through"] is None or total <= Decimal(tier["through"]):
                fixed = _money(tier["amount"])
                return (fee + fixed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if fixed is not None else None
    except (InvalidOperation, KeyError, TypeError):
        return None
