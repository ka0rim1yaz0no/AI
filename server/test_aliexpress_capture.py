import unittest

from aliexpress_capture import parse_capture, without_capture


STAMP = "2026-12-09T20:10:00Z"
NAME = "FNIRSI HS-02A kit"
ITEM = "https://www.aliexpress.us/item/3256807339236397.html"
CHECKOUT = f"""AliExpress checkout capture
Item URL: {ITEM}?tracking=example
Capture date: 2026-12-09
Seller: Example Tool Store
Variant: {NAME}
Condition: New
Pack quantity: 1
Quantity: 2
Currency: USD
Destination: Portland, OR 97201, USA
Item subtotal: USD 45.00
Shipping: Free shipping
Tax: USD 3.25
Duties: USD 4.30
Checkout total: USD 52.55
end AliExpress checkout capture"""


def parse(text=CHECKOUT, subject=NAME, direction="CN_US", quantity=2, order_text="Ship to Portland, OR 97201", as_of=STAMP):
    return parse_capture(text,subject,direction,as_of=as_of,quantity=quantity,order_text=order_text)


class AliExpressCaptureTests(unittest.TestCase):
    def test_reconciles_captured_amounts_only_for_the_exact_order(self):
        capture = parse()
        self.assertTrue(capture["complete"], capture["issues"])
        self.assertEqual((capture["recordUrl"], capture["destination"], capture["orderTotal"]),(ITEM,"US 97201","52.55"))
        self.assertEqual([row["amount"] for row in capture["records"]],["45.00","0.00","3.25","4.30","52.55"])
        for row in capture["records"]:
            self.assertEqual((row["status"],row["checkedAt"],row["observationDate"]),("user-provided",STAMP,"2026-12-09"))
            self.assertTrue(row["displayOnly"])
            self.assertFalse(row["useForCost"])

    def test_incomplete_fees_currency_and_totals_remain_partial(self):
        changes = (
            ("Duties: USD 4.30\n",""), ("Checkout total: USD 52.55","Checkout total: USD 52.65"),
            ("Tax: USD 3.25","Tax: CAD 3.25"), ("Shipping: Free shipping\n",""),
            ("Tax: USD 3.25","Tax: USD 3.25\nImport tax: USD 3.25"),
            ("Checkout total: USD 52.55","Checkout total: USD 52.55\nTerms: Additional charges may apply"),
            ("Checkout total: USD 52.55","Checkout total: USD 52.55\nDuties due at delivery: USD 2.00"),
        )
        for original,replacement in changes:
            with self.subTest(replacement=replacement):
                capture = parse(CHECKOUT.replace(original, replacement))
                self.assertFalse(capture["complete"])
                self.assertTrue(capture["issues"])
                self.assertTrue(capture["records"])
                self.assertFalse(any(row["priceRole"]=="aliexpress-capture-total" for row in capture["records"]))

    def test_explicitly_included_duty_is_carried_without_an_invented_amount(self):
        text = CHECKOUT.replace("Duties: USD 4.30","Duties: Included in item price").replace("52.55","48.25")
        capture = parse(text)
        self.assertTrue(capture["complete"],capture["issues"])
        duty = next(row for row in capture["records"] if row["priceRole"]=="aliexpress-capture-duty")
        self.assertEqual(duty["value"],"Included in item price")
        self.assertIsNone(duty["amount"])
        self.assertEqual(capture["orderTotal"],"48.25")

    def test_can_reconcile_explicit_separate_tax_and_fees_to_china(self):
        text = (CHECKOUT.replace("Portland, OR 97201, USA","Shanghai, CN 200020").replace("USD","CNY")
                .replace("2026-12-09","2026-12-10")
                .replace("Tax: CNY 3.25","Sales tax: CNY 0\nImport tax: CNY 3.25\nOther fees: CNY 0.45")
                .replace("CNY 52.55","CNY 53.00"))
        capture = parse(text,direction="US_CN",order_text="Import to Shanghai China 200020")
        self.assertTrue(capture["complete"],capture["issues"])
        self.assertEqual((capture["orderTotal"],capture["postalCode"]),("53.00","200020"))

    def test_wrong_product_order_or_destination_cannot_attach(self):
        for request in ({"subject":"AeroPress Original"},{"quantity":1},{"order_text":"Ship to ZIP 10001"},
                        {"order_text":"Ship to Portland, Maine"},{"direction":"US_CN"},
                        {"subject":{"name":NAME,"kind":"photo category"}},
                        {"subject":{"name":NAME,"productUrl":"https://www.aliexpress.us/item/3256807339245959.html"}}):
            with self.subTest(request=request):
                capture = parse(**request)
                self.assertFalse(capture["records"])
                self.assertTrue(capture["issues"])

    def test_stale_future_and_non_listing_inputs_never_show_a_current_total(self):
        old = parse(CHECKOUT.replace("2026-12-09","2026-12-07"))
        self.assertFalse(old["complete"])
        self.assertEqual(old["records"][0]["observationDate"],"2026-12-07")
        self.assertFalse(parse(CHECKOUT.replace("2026-12-09","2026-12-10"))["records"])
        self.assertFalse(parse(CHECKOUT.replace(ITEM,"https://www.aliexpress.us.evidence.example/item/3256807339236397.html"))["records"])
        self.assertIsNone(parse("What is the AliExpress checkout total for this product?"))

    def test_capture_is_separated_from_the_question_for_generic_calculators(self):
        question = "Ship to ZIP 10001.\n" + CHECKOUT + "\nPlease compare the full costs."
        self.assertEqual(without_capture(question),"Ship to ZIP 10001.\n\nPlease compare the full costs.")
        self.assertFalse(parse(question,order_text=question)["records"])
        self.assertFalse(parse(CHECKOUT+"\n"+CHECKOUT)["records"])
        self.assertEqual(without_capture(CHECKOUT+"\n"+CHECKOUT),"")


if __name__ == "__main__":
    unittest.main()
