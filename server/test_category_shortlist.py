import unittest
from unittest.mock import patch

from category_shortlist import ALIASES, BAG_CHECK, analyze, category_for
from product_investment import candidate_rows


class CategoryShortlistTests(unittest.TestCase):
    def test_bags_have_named_choices_and_dated_single_piece_source_asks(self):
        with patch("category_shortlist.now", return_value=BAG_CHECK + "T09:00:00+00:00"):
            result = analyze({"query": "give me the worth it to invest in bag category", "direction": "CN_US"})
        choices = candidate_rows(result)
        self.assertEqual([r["sku"] for r in choices], ["B-455", "B-76", "B-171-WHT"])
        self.assertEqual([r["observedPrice"]["value"] for r in choices], ["USD 18 per piece", "USD 19 per piece", "USD 26 per piece"])
        for row in choices:
            self.assertIn("shop.beelle.cn/products/", row["productUrl"])
            self.assertEqual(row["observedPrice"]["observationDate"], BAG_CHECK)
            self.assertEqual(row["observedPrice"]["country"], "China")
            self.assertTrue(row["reason"])
        self.assertEqual(result["economicInputs"], {})
        self.assertIsNone(result["investmentContext"]["selected"])
        self.assertEqual(result["categoryShortlist"]["recommendedIndex"], 0)
        self.assertTrue(result["answer"].startswith("Start with " + choices[0]["name"]))

    def test_no_price_redating(self):
        with patch("category_shortlist.now", return_value="2026-12-09T09:00:00+00:00"):
            choices = candidate_rows(analyze({"query": "bags", "direction": "CN_US"}))
        self.assertTrue(choices)
        self.assertTrue(all("observedPrice" not in row and row["checkedAt"] == BAG_CHECK for row in choices))

    def test_direction_and_order_fields(self):
        result = analyze({"query": "Recommend bags to import to China, budget USD 500, quantity 12", "direction": "CN_US"})
        state = result["investmentContext"]
        self.assertEqual(result["direction"], "US_CN")
        self.assertEqual((state["destination"], state["chatDirection"]), ("China", "CN_US"))
        self.assertEqual(state["fields"]["quantity"]["amount"], "12")
        self.assertEqual(state["fields"]["budget"]["amount"], "500")
        self.assertTrue(all("beelle.cn" not in row["recordUrl"] for row in candidate_rows(result)))

    def test_specific_subcategory(self):
        choices = candidate_rows(analyze({"query": "which backpacks should I sell?", "direction": "CN_US"}))
        self.assertTrue(choices)
        self.assertTrue(all("backpack" in row["name"] for row in choices))

    def test_non_bag_categories_offer_concrete_source_backed_choices(self):
        for label in ALIASES.keys() - {"bags", "backpacks", "handbags"}:
            with self.subTest(label=label):
                result = analyze({"query": f"recommend products in the {label} category", "direction": "CN_US"})
                choices = candidate_rows(result)
                self.assertGreaterEqual(len(choices), 2)
                for row in choices:
                    self.assertIn("Shopify/product-taxonomy/blob/", row["recordUrl"])
                    self.assertNotIn("observedPrice", row)
                    self.assertEqual(row["kind"], "taxonomy identity")

    def test_intent_boundaries(self):
        self.assertEqual(category_for("请推荐值得投资的箱包产品"), "bags")
        self.assertEqual(category_for("Recommend a bag before the table"), "bags")
        for query in ("how to sew a bag", "what is a bag?", "what are bags?", "What is the duty on a Prada bag?",
                      "Is this Prada bag worth investing in?", "bags trending today", "what is the top seller on ebay in bags?",
                      "tea bags", "Baggu Medium Nylon Crescent Bag", "tote bag product 2", "Pick the first product",
                      "Do not recommend a product", "Translate recommend a product", "Which product did we choose?",
                      "What is an import?", "Show me how to import"):
            with self.subTest(query=query):
                self.assertIsNone(category_for(query))

    def test_open_ended_requests_give_a_concrete_recommendation_and_cross_category_options(self):
        for query in ("Suggest a product to import", "Recommend a product before the table",
                      "Which product should I import from China?", "Give me a product suggestion", "What should I import?",
                      "make it will suggest a product first before giving table"):
            with self.subTest(query=query):
                report = analyze({"query": query, "direction": "CN_US"})
                choices = candidate_rows(report)
                self.assertEqual(choices[report["categoryShortlist"]["recommendedIndex"]]["sku"], "B-455")
                self.assertEqual(len(choices), 3)
                self.assertIn("Measuring Spoons", [row["name"] for row in choices])
                self.assertEqual(report["economicInputs"], {})
