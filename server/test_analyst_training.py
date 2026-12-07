"""Integration checks for the trained selector, arithmetic and research handoffs."""
import hashlib
import unittest
from pathlib import Path

import conversation
import research
from analyst_model import fitted, trained_response


def request(query, **extra):
    return {"direction": "CN_US", "query": query, **extra}


class AnalystIntegrationTests(unittest.TestCase):
    def test_fitted_model_matches_supplied_training_files(self):
        tools = Path(__file__).resolve().parents[1] / "tools"
        meta = fitted()["training"]
        for name, key in (("analyst-training.tsv", "trainingSHA256"),
                          ("analyst-calibration.tsv", "developmentSHA256")):
            canonical = (tools / name).read_text(encoding="utf-8").encode("utf-8")
            self.assertEqual(hashlib.sha256(canonical).hexdigest(), meta[key])

    def test_chat_and_report_share_the_same_cost_basis(self):
        payload = request("My landed cost is USD 9 per unit and my selling price is USD 15. What are my gross margin and markup?")
        initial = conversation.respond(payload)
        self.assertEqual(initial["analysisMethod"]["name"], "margin")
        self.assertIn("40%", initial["answer"])
        self.assertIn("66.67%", initial["answer"])
        report = research.generate(payload)
        self.assertEqual(initial["answer"], report["answer"])
        rows = report["sections"][0]["items"]
        self.assertTrue(all(row["checkedAt"] and row["conditions"] and row["source"] for row in rows))
        self.assertEqual(report["decision"]["verdict"], "Pending verification")

        revision = request("What if the selling price drops to USD 12 instead?")
        revised = conversation.respond(revision, initial)
        self.assertIn("25%", revised["answer"])
        self.assertIn("Retained", revised["answer"])
        self.assertIsNone(trained_response(revision))
        self.assertIsNone(trained_response({**revision, "direction": "US_CN"}, initial))
        self.assertIsNone(trained_response(request("What if the selling price for another product is USD 12 instead?"), initial))

    def test_chinese_advice_and_safe_market_handoffs(self):
        reply = conversation.respond(request("售价12元，单位成本8元，毛利率及加价率是多少？", direction="US_CN"))
        self.assertIn("33.33%", reply["answer"])
        self.assertIn("CNY 4.00", reply["answer"])
        for prompt in ("What will shipping and marketplace fees cost?", "Can you check this supplier?",
                       "What does eBay show as the latest item?", "Find the current tariff rate for mugs.",
                       "请查询今天最热销的商品", "https://example.com/listing", "Explain margin of error"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(trained_response(request(prompt)))
        self.assertIsNone(trained_response(request("What is the margin?", image={"name":"quote.png"})))

    def test_resale_prices_and_supplier_quotes_do_not_set_the_budget(self):
        for prompt in ("I can sell the filter for $34. What about freight?", "Would buyers pay for $15 of accessories?"):
            self.assertNotIn("Budget", conversation.casual_fields(prompt))
        self.assertEqual(conversation.casual_fields("What can I import with $850?")["Budget"], "USD 850")

    def test_names_and_general_questions_stay_in_their_original_workflows(self):
        for prompt in ("Product: Test cable organizer", "Market tote bag", "Product name: Personal cash drawer",
                       "Why does it take longer to cook at high altitude?", "What is a unit vector?",
                       "Can you proofread my letter to the supplier?", "品名：零售版机械键盘", "树叶为什么会变黄？"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(trained_response(request(prompt)))

    def test_a_pair_of_freestanding_quotes_can_span_lines(self):
        reply = conversation.respond(request("Supplier A: MOQ 80 units at USD 5 each.\nSupplier B: MOQ 200 units at USD 3 each. Which minimum requires less cash?"))
        self.assertEqual(reply["analysisMethod"]["name"], "supplier")
        self.assertIn("USD 400.00", reply["answer"])
        self.assertIn("USD 600.00", reply["answer"])

    def test_bilingual_pack_weight_and_checkout_math_reach_the_calculator_before_guidance(self):
        cases=(
            ("Checkout on a USD 45 basket charges a payment fee of 3.2% of the order plus USD 0.19. How much is the fee and payout?",
             ("USD 1.63","USD 43.37"),"per order"),
            ("一袋有12颗相同螺丝，比较每袋12颗要18元与每袋20颗要24元。每颗多少钱？",
             ("CNY 1.50","CNY 1.20"),"per item"),
            ("Normalize the same plain soap per 100 g. One offer holds three 80 g bars for USD 6.00, the other holds two 200 g bars for USD 8.00. Which is cheaper by weight?",
             ("USD 2.50","USD 2.00"),"per 100 g"),
            ("There are eight washers in each box. If I order 15 boxes at USD 6.00 a box, how many washers arrive and what is the cost per washer?",
             ("120 washers","USD 0.75"),"per item"),
            ("My trial had 24 paid orders, and 5 of them were fully refunded. Calculate how many orders remain and what that says about demand.",
             ("19 orders","24 − 5"),"orders"),
        )
        for q,values,unit in cases:
            with self.subTest(query=q):
                r=conversation.respond(request(q))
                for value in values:self.assertIn(value,r["answer"])
                self.assertTrue(any(row.get("status")=="calculated" and row.get("unit")==unit
                                    for section in r["sections"] for row in section["items"]))

    def test_named_shipping_quotes_and_booked_exchange_rate(self):
        freight=conversation.respond(request("For 55 wool dryer balls, Cedar quotes USD 2.80 a piece plus USD 18 freight. "
                                              "Birch offers USD 3.20 a piece delivered. Compare both quotes."))
        for value in ("USD 172.00","USD 176.00","USD 4.00"):
            self.assertIn(value,freight["answer"])
        self.assertIn("same destination",freight["answer"])
        fx=conversation.respond(request("For 60 copper cable guides, Delta quotes USD 3 per unit, Willow quotes CNY 23 per unit. "
                                         "I locked 1 USD = 7.2 CNY. Compare their goods-only totals."))
        self.assertIn("CNY 1,296.00",fx["answer"])
        self.assertIn("CNY 84.00",fx["answer"])
        self.assertFalse(fx["sources"])

    def test_customs_fx_and_accessory_scope_dont_claim_an_opened_price(self):
        for route,expected in (("CN_US","exportation date"),("US_CN","declaration date")):
            r=conversation.respond(request("What official exchange rate should I use for customs today?", direction=route))
            self.assertIn(expected,r["answer"])
            self.assertEqual(r["decision"]["verdict"],"Pending verification")
            self.assertFalse(r["economicInputs"])
            self.assertEqual(r["sources"][0]["evidenceRole"],"guidance")
        r=conversation.respond(request("I need a 750 mL bottle. The other listing is only a replacement cap. Is it a valid price comparable?"))
        self.assertIn("accessory-only",r["answer"])
        self.assertIn("completed sale",r["answer"])
        self.assertFalse(r["sources"])


if __name__ == "__main__":
    unittest.main()
