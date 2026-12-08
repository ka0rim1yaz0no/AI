from datetime import timedelta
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
