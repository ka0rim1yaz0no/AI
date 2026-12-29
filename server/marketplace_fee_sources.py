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
EBAY_SNEAKERS_REVIEWED_AT = "2026-12-08T20:02:59+00:00"
MERCARI_FEES = "https://www.mercari.com/us/help_center/article/169/"
MERCARI_CHANGE = "https://www.mercari.com/us/help_center/article/2517/"
MERCARI_TAX = "https://www.mercari.com/us/help_center/article/467/"
MANA_POOL = "mana-pool-us"
MANA_POOL_FEES = "https://support.manapool.com/hc/en-us/articles/21779686206615-Fees-Mana-Pool-and-Credit-Card-Fees"
MANA_POOL_CAP = "https://support.manapool.com/hc/en-us/articles/35309385124503-Cap-on-Fees"
MANA_POOL_PAYOUTS = "https://support.manapool.com/hc/en-us/articles/20936439203095-Payouts"
MANA_POOL_BUYER_FEES = "https://support.manapool.com/hc/en-us/articles/31270101309719-Marketplace-Fees"
MANA_POOL_SHIPPING = "https://manapool.com/shipping-rates"
MANA_POOL_SHIPPING_RULES = "https://support.manapool.com/hc/en-us/articles/20931944865559-Shipping-Rates-and-Methods"
MANA_POOL_LETTER_PACKING = "https://support.manapool.com/hc/en-us/articles/40087492839703-Recommended-Packing-Process-for-USPS-First-Class-Envelope"
MANA_POOL_REVIEWED_AT = "2026-12-08T16:53:11+00:00"
PANGO_BOOKS = "pangobooks-us"
PANGO_FEES = "https://help.pangobooks.com/en/articles/5834514-what-are-the-costs-associated-with-selling-on-pangobooks"
PANGO_SHIPPING = "https://help.pangobooks.com/en/articles/5847710-when-i-sell-a-book-do-i-have-to-pay-for-shipping"
PANGO_SHIPPING_RATES = "https://help.pangobooks.com/en/articles/5834528-how-much-does-shipping-cost-on-pangobooks"
PANGO_PAYOUTS = "https://help.pangobooks.com/en/articles/5834517-how-do-i-get-paid-when-i-sell"
PANGO_REVIEWED_AT = "2026-12-08T16:55:04+00:00"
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
EBAY_ATHLETIC_SHOES = {
    "15709": ("Men > Men's Shoes > Athletic Shoes", "https://www.ebay.com/b/Mens-Sneakers/15709/bn_57918"),
    "95672": ("Women > Women's Shoes > Athletic Shoes", "https://www.ebay.com/b/Womens-Sneakers/95672/bn_739133"),
}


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


def _record(publisher, url, locator, label, value, *, checked_at=REVIEWED_AT):
    return {"label":label, "value":value, "sourceName":publisher, "source":url, "recordUrl":url, "recordLocator":locator,
            "checkedAt":checked_at, "observationDate":checked_at[:10], "evidenceMode":"reviewed-publisher-record",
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


def standard_scenario(as_of):
    """Only the US most-categories row and per-order fee were rechecked.

    Other categories, plans and old observations keep their own dates.
    This row is for explicitly labeled fee scenarios only.
    """
    reviewed = "2026-12-14T23:58:00+00:00"
    if not _current(as_of, reviewed):
        return None
    row = next(row for row in _ebay_records() if row.get("generalReference") and row.get("rateTiers"))
    return {**row, "checkedAt": reviewed, "observationDate": reviewed[:10],
            "recordUrl": "https://www.ebay.com/help/selling/fees-credit-invoices/selling-fees?id=4822",
            "recordLocator": "Final value fees · order fee and Basic fees for most categories · Most categories"}


def _ebay_athletic_shoes_records():
    reviewed = EBAY_SNEAKERS_REVIEWED_AT
    terms = _record("eBay", EBAY_STANDARD, "Final value fees > fee basis and exceptions for shipping", "Final value fee basis",
                    "Item, applicable shipping, tax and other included charges", checked_at=reviewed)
    for category, (path, category_url) in EBAY_ATHLETIC_SHOES.items():
        category_record = _record("eBay", category_url, f"U.S. catalog · category {category}", "Listing category", path,
                                  checked_at=reviewed)
        yield {**_record("eBay", EBAY_STANDARD, f"Basic fees > Select Clothing, Shoes & Accessories > {path}",
                         "eBay US · Athletic Shoes · No Store", "13.6% below USD 150, plus a per-order fee. 8% from USD 150, with no per-order fee.",
                         checked_at=reviewed),
               "priceRole":ROLE, "marketplace":"ebay-us", "channel":"eBay.com", "plan":"no-store", "categoryId":category,
               "categoryPath":path, "unit":"Percentage of applicable sale amount plus any fixed order fee",
               "feeBaseComponents":["item","buyerShipping","buyerTax"], "otherFeeBaseComponents":["handling","otherApplicableCharges"],
               "rateTiers":[{"through":None,"percent":"13.6"}],
               "orderFeeTiers":[{"through":"10.00","amount":"0.30"},{"through":None,"amount":"0.40"}],
               "orderTotalOverride":{"minimum":"150.00","percent":"8","orderFee":"0.00"},
               "conditions":"Applies to U.S. no-store orders in this category. Include buyer tax and any applicable shipping in the fee basis. "
                            "eBay excludes shipping from its final value fee for authenticated sneakers with a free label supplied to the seller. "
                            "Insertion, advertising and account-specific charges have separate terms.",
               "calculationInputs":[category_record, terms]}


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


def _mana_pool_record(url, locator, label, value):
    return _record("Mana Pool", url, locator, label, value, checked_at=MANA_POOL_REVIEWED_AT)


def _mana_pool_records():
    cap = _mana_pool_record(MANA_POOL_CAP, "Cap on Fees, Per Item", "Mana Pool · per-item marketplace fee cap", "USD 50.00")
    payout = _mana_pool_record(MANA_POOL_PAYOUTS, "Payouts > timing and banking instructions", "Mana Pool · standard payouts", "Bank deposit")
    buyer = _mana_pool_record(MANA_POOL_BUYER_FEES, "Purchase Fees > Single cards", "Mana Pool · separate buyer fee", "4.2% of single-card merchandise")
    yield {**_mana_pool_record(MANA_POOL_FEES, "Marketplace Fee and Credit Card Processing Fee", "Mana Pool US · standard seller fees",
                               "5% of merchandise capped at USD 50.00 per item, plus 2.9% of the order and USD 0.30"),
           "priceRole":ROLE, "marketplace":MANA_POOL, "channel":"Mana Pool", "plan":"standard", "categoryId":"mtg-single",
           "unit":"Per item plus payment processing per order", "effectiveDate":"2026-10-06",
           "feeBaseComponents":["item"], "rateTiers":[{"through":"1000","percent":"5"},{"through":None,"percent":"0"}],
           "orderRatePercent":"2.9", "orderFeeTiers":[{"through":None,"amount":"0.30"}],
           "calculationInputs":[cap,payout,buyer],
           "conditions":"The marketplace percentage applies to the merchandise. Payment processing applies to the entire order, including buyer-paid shipping. The separately charged buyer purchase fee is outside seller proceeds."}


def _pango_record(url, locator, label, value):
    return _record("PangoBooks", url, locator, label, value, checked_at=PANGO_REVIEWED_AT)


def _pango_records():
    payout = _pango_record(PANGO_PAYOUTS, "How to Transfer Your Earnings > Bank Direct Deposit",
                           "PangoBooks · standard bank payout", "Bank deposit")
    yield {**_pango_record(PANGO_FEES, "What are the costs associated with selling on PangoBooks? > sales fee",
                           "PangoBooks US · standard seller fee", "20% of the item price, at least USD 0.40"),
           "priceRole":ROLE, "marketplace":PANGO_BOOKS, "channel":"PangoBooks", "plan":"standard", "categoryId":"books",
           "unit":"Percentage of the completed item price", "feeBaseComponents":["item"],
           "rateTiers":[{"through":None,"percent":"20"}], "orderFeeTiers":[{"through":None,"amount":"0"}],
           "minimumFee":"0.40", "calculationInputs":[payout],
           "conditions":"For a standard one-book sale. The buyer's payment for a prepaid label does not go to the seller. "
                        "If the shop offers free shipping, the platform deducts the label price from seller earnings."}


def _current(as_of, review):
    day, reviewed = _date(as_of), _date(review)
    return day is not None and reviewed <= day < reviewed + REVIEW_WINDOW


def observations(as_of, marketplace="ebay-us"):
    """Keep publication observations for seven UTC dates, without redating them."""
    if marketplace == MANA_POOL:
        return list(_mana_pool_records()) if _current(as_of, MANA_POOL_REVIEWED_AT) else []
    if marketplace == PANGO_BOOKS:
        return list(_pango_records()) if _current(as_of, PANGO_REVIEWED_AT) else []
    if not _current(as_of, REVIEWED_AT):
        return []
    if marketplace == "ebay-us":
        shoes = list(_ebay_athletic_shoes_records()) if _current(as_of, EBAY_SNEAKERS_REVIEWED_AT) else []
        return [*_ebay_records(), *shoes]
    return list(_mercari_records()) if marketplace == "mercari-us" else []


def _money(value):
    try:
        amount = Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None
    return amount if amount.is_finite() and 0 <= amount < 1_000_000_000 else None


def mana_pool_single_shipping(as_of, item_amount):
    """Published buyer shipping for one domestic card under the standard method."""
    subtotal = _money(item_amount)
    if not subtotal or not _current(as_of, MANA_POOL_REVIEWED_AT):
        return None
    tracked = subtotal >= Decimal("60")
    amount = "0.00" if tracked else "1.35"
    locator = "In the US > free tracked shipping at USD 60 or more" if tracked else "In the US > packages under USD 60 > 1–14 cards > Letter"
    terms = ("Tracking is required at this subtotal. The seller pays outbound postage." if tracked else
             "One card in a standard untracked letter. Sellers that require tracked shipping and buyers choosing an upgrade follow different charges.")
    return {**_mana_pool_record(MANA_POOL_SHIPPING, locator, "Mana Pool US · buyer shipping charge", f"USD {amount}"),
            "amount":amount, "unit":"USD per one-card package", "quantity":1, "marketplace":MANA_POOL,
            "shippingMethod":"tracked" if tracked else "letter", "conditions":terms}


def pango_buyer_paid_postage(as_of):
    """Seller postage in the standard buyer-paid Media Mail label scenario."""
    if not _current(as_of, PANGO_REVIEWED_AT):
        return None
    rates = _pango_record(PANGO_SHIPPING_RATES, "Current rates by package weight > Who Pays for Shipping?",
                          "PangoBooks · Media Mail rates", "Based on weight and order value")
    return {**_pango_record(PANGO_SHIPPING, "Default buyer pays > prepaid USPS label", "PangoBooks US · seller postage with buyer-paid label", "USD 0.00"),
            "amount":"0.00", "unit":"USD per one-book Media Mail package", "quantity":1, "marketplace":PANGO_BOOKS,
            "shippingMethod":"buyer-paid-label", "calculationInputs":[rates],
            "conditions":"Uses PangoBooks’ standard domestic USPS Media Mail label funded by the buyer. The buyer's charge is paid to the platform. "
                         "No separate seller postage applies for an eligible label. Seller-funded offers, weight corrections and packing costs are outside this scenario."}


def scheduled_fee(record, *, sale_basis, order_total):
    """Compute one item's scheduled fee once the caller verifies the input scope."""
    if (record.get("priceRole") != ROLE or record.get("currency") != "USD" or record.get("status") != "sourced"
            or record.get("generalReference")):
        return None
    basis, total = _money(sale_basis), _money(order_total)
    if not basis or total is None or total < basis:
        return None
    if "orderTotalOverride" in record:
        override = record["orderTotalOverride"]
        if not isinstance(override, dict):
            return None
        threshold, percent, fixed = (_money(override.get(key)) for key in ("minimum", "percent", "orderFee"))
        if not threshold or percent is None or percent > 100 or fixed is None:
            return None
        if total >= threshold:
            return (basis * percent / 100 + fixed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    order_rate = _money(record.get("orderRatePercent", 0))
    minimum = _money(record.get("minimumFee", 0))
    if order_rate is None or order_rate > 100 or minimum is None:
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
                if fixed is not None:
                    return max(minimum, fee + total * order_rate / 100 + fixed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                return None
    except (InvalidOperation, KeyError, TypeError):
        return None
