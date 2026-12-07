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
            self.assertEqual(hashlib.sha256((tools / name).read_bytes()).hexdigest(), meta[key])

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


if __name__ == "__main__":
    unittest.main()
