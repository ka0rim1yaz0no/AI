from datetime import datetime, timedelta
from decimal import Decimal
import unittest

import marketplace_fee_sources as fees


class ReviewedMarketplaceFees(unittest.TestCase):
    def ebay(self, plan, category):
        rows = fees.observations(fees.REVIEWED_ON)
        row, = [item for item in rows if item["plan"] == plan and item["categoryId"] == category]
        return row

    def test_original_review_date_and_both_fee_records_are_preserved(self):
        row = self.ebay("no-store", "20641")
        self.assertEqual(row["marketplace"], "ebay-us")
        self.assertEqual(row["checkedAt"], fees.REVIEWED_AT)
        self.assertEqual(row["feeBaseComponents"], ["item", "buyerShipping", "buyerTax"])
        self.assertEqual(row["rateTiers"][0], {"through":"7500", "percent":"13.6"})
        self.assertTrue(row["calculationInputs"][0]["recordUrl"].split("/")[5] == "20641")
        self.assertEqual(row["calculationInputs"][1]["recordUrl"], fees.EBAY_STANDARD)
        self.assertIn(row, fees.observations(fees.REVIEWED_ON + timedelta(days=2)))
        self.assertEqual(fees.observations(fees.REVIEWED_ON + fees.REVIEW_WINDOW), [])
        self.assertEqual(fees.observations(fees.REVIEWED_ON - timedelta(days=1)), [])
        generic = [item for item in fees.observations(fees.REVIEWED_ON) if item.get("generalReference")]
        self.assertEqual(len(generic), 2)
        self.assertTrue(all(item["priceRole"] == "marketplace-fee-schedule" and not item.get("categoryId") for item in generic))
        self.assertTrue(all(fees.scheduled_fee(item, sale_basis="120",order_total="120") is None for item in generic))

    def test_ebay_marginal_and_fixed_order_tiers(self):
        row = self.ebay("starter", "20641")
        self.assertEqual(row["recordUrl"], fees.EBAY_STORE)
        for basis, total, amount in (("10", "10", "1.66"), ("10", "10.01", "1.76"), ("424", "424", "58.06"),
                                     ("8000", "8000", "1032.15")):
            with self.subTest(basis=basis, total=total):
                self.assertEqual(fees.scheduled_fee(row, sale_basis=basis, order_total=total), Decimal(amount))

    def test_exact_categories_keep_different_paid_store_rates(self):
        expected = {"183063":"9.35", "183066":"12.7", "9355":"9.35", "20641":"12.7", "36025":"12.7"}
        for plan in fees.STORE:
            for category, amount in expected.items():
                row = self.ebay(plan, category)
                self.assertEqual(row["rateTiers"][0], {"through":"2500", "percent":amount})
        example = self.ebay("basic", "9355")
        self.assertEqual(fees.scheduled_fee(example, sale_basis="3000", order_total="3000"), Decimal("245.90"))

    def test_athletic_shoes_replace_entire_rate_and_waive_order_fee_at_150(self):
        for category in ("15709", "95672"):
            row = self.ebay("no-store", category)
            self.assertEqual(row["checkedAt"], fees.EBAY_SNEAKERS_REVIEWED_AT)
            self.assertEqual(row["recordUrl"], fees.EBAY_STANDARD)
            self.assertIn("Athletic Shoes", row["recordLocator"])
            self.assertEqual(row["calculationInputs"][0]["recordUrl"].split("/")[5], category)
            for total, expected in (("10.00", "1.66"), ("10.01", "1.76"), ("149.99", "20.80"),
                                    ("150.00", "12.00"), ("150.01", "12.00"), ("200.00", "16.00")):
                with self.subTest(category=category, total=total):
                    self.assertEqual(fees.scheduled_fee(row, sale_basis=total, order_total=total), Decimal(expected))
            self.assertIsNone(fees.scheduled_fee({**row, "orderTotalOverride":{"minimum":"150.00","percent":"8"}},
                                                 sale_basis="150", order_total="150"))

    def test_athletic_shoe_break_even_respects_fee_threshold(self):
        from resale_economics import minimum_item_price

        row = self.ebay("no-store", "15709")
        self.assertEqual(minimum_item_price(Decimal("130.00"), row), Decimal("150.00"))
        self.assertEqual(minimum_item_price(Decimal("140.00"), row), Decimal("152.17"))

    def test_documented_sneaker_selling_fee_uses_buyer_tax_and_applicable_shipping(self):
        from resale_economics import published_fee

        as_of = datetime.fromisoformat(fees.EBAY_SNEAKERS_REVIEWED_AT)
        sale = {"marketplace":"ebay-us", "country":"US", "currency":"USD", "categoryId":"15709", "transactionId":"reviewed-sale",
                "sellerPlan":"no-store", "standardFeeScopeConfirmed":True, "otherFeeBaseChargesExcluded":True}
        tax = {**sale, "priceRole":"marketplace-sale-buyer-tax", "status":"sourced", "quantity":1, "checkedAt":as_of.isoformat(),
               "recordUrl":"https://www.ebay.com/itm/123456789123", "recordLocator":"Order tax", "amount":"3.00"}
        schedule = self.ebay("no-store", "15709")
        shipping = Decimal("8.00"), {}
        item = Decimal("139.00")
        result = published_fee([schedule, tax], sale, item, shipping, as_of)
        self.assertEqual(result[0], Decimal("12.00"))
        result = published_fee([schedule, {**tax, "amount":"2.99"}], sale, item, shipping, as_of)
        self.assertEqual(result[0], Decimal("20.80"))
        self.assertIsNone(published_fee([schedule], sale, item, shipping, as_of))

    def test_missing_or_incompatible_inputs_leave_the_fee_unknown(self):
        row = self.ebay("basic", "9355")
        for basis, total in ((None, "100"), ("100", None), ("100", "99"), ("Infinity", "100"), ("-1", "100"), (True, "100")):
            with self.subTest(basis=basis, total=total):
                self.assertIsNone(fees.scheduled_fee(row, sale_basis=basis, order_total=total))
        self.assertEqual(fees.observations(fees.REVIEWED_ON, "tmall-cn"), [])
        self.assertIsNone(fees.scheduled_fee({**row, "orderFeeTiers":[]}, sale_basis="100", order_total="100"))

    def test_mercari_percent_excludes_buyer_tax_and_withdrawal_is_separate(self):
        schedule, withdrawal = fees.observations(fees.REVIEWED_ON, "mercari-us")
        self.assertEqual(schedule["feeBaseComponents"], ["item","buyerShipping"])
        self.assertEqual(fees.scheduled_fee(schedule, sale_basis="34.00", order_total="36.72"), Decimal("3.40"))
        self.assertIsNone(fees.scheduled_fee(withdrawal, sale_basis="34.00", order_total="36.72"))

    def test_mana_pool_caps_only_the_marketplace_fee_and_processes_shipping(self):
        schedule, = fees.observations(fees.MANA_POOL_REVIEWED_AT, fees.MANA_POOL)
        self.assertEqual((schedule["marketplace"], schedule["categoryId"], schedule["plan"]), (fees.MANA_POOL, "mtg-single", "standard"))
        self.assertEqual(schedule["feeBaseComponents"], ["item"])
        self.assertEqual(schedule["calculationInputs"][0]["recordUrl"], fees.MANA_POOL_CAP)
        for price, order_total, amount in (("20", "21.35", "1.92"), ("1000", "1000", "79.30"), ("2000", "2000", "108.30")):
            with self.subTest(price=price, order_total=order_total):
                self.assertEqual(fees.scheduled_fee(schedule, sale_basis=price, order_total=order_total), Decimal(amount))
        self.assertIsNone(fees.scheduled_fee({**schedule, "orderRatePercent":"NaN"}, sale_basis="20", order_total="21.35"))

    def test_mana_pool_domestic_buyer_shipping_uses_the_exact_single_card_band(self):
        when = fees.MANA_POOL_REVIEWED_AT
        for subtotal, method, amount in (("1.00", "letter", "1.35"), ("59.99", "letter", "1.35"), ("60.00", "tracked", "0.00")):
            with self.subTest(subtotal=subtotal):
                row = fees.mana_pool_single_shipping(when, subtotal)
                self.assertEqual((row["shippingMethod"], row["amount"], row["recordUrl"], row["quantity"]),
                                 (method, amount, fees.MANA_POOL_SHIPPING, 1))
        expired = fees.REVIEWED_ON + fees.REVIEW_WINDOW
        self.assertIsNone(fees.mana_pool_single_shipping(expired, "59.99"))
        self.assertIsNone(fees.mana_pool_single_shipping(when, "NaN"))

    def test_pango_default_book_fee_and_buyer_paid_label(self):
        when = fees.PANGO_REVIEWED_AT
        schedule, = fees.observations(when, fees.PANGO_BOOKS)
        self.assertEqual((schedule["categoryId"], schedule["feeBaseComponents"]), ("books", ["item"]))
        for price, amount in (("1.25", "0.40"), ("2.00", "0.40"), ("18.99", "3.80")):
            with self.subTest(price=price):
                self.assertEqual(fees.scheduled_fee(schedule, sale_basis=price, order_total=price), Decimal(amount))
        postage = fees.pango_buyer_paid_postage(when)
        self.assertEqual((postage["amount"], postage["shippingMethod"], postage["recordUrl"]),
                         ("0.00", "buyer-paid-label", fees.PANGO_SHIPPING))
        self.assertEqual(postage["calculationInputs"][0]["recordUrl"], fees.PANGO_SHIPPING_RATES)
        self.assertIsNone(fees.pango_buyer_paid_postage(fees.REVIEWED_ON - timedelta(days=1)))
        self.assertIsNone(fees.scheduled_fee({**schedule, "minimumFee":"-1"}, sale_basis="10", order_total="10"))
