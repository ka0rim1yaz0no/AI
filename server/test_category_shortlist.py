import unittest
import os
from copy import deepcopy
from unittest.mock import patch

from category_shortlist import ALIASES, BAG_CATEGORIES, BAG_CHECK, analyze, category_for, recommend
from product_investment import analyze as select, candidate_rows


def beelle_prices(subjects, direction, *, as_of, refresh=False):
    assert direction == "CN_US"
    offers = {}
    for subject in subjects:
        _, model, _ = subject.split(" ", 2)
        amount = {"B-455": "18", "B-76": "19", "B-171": "26", "B-440": "15"}[model]
        url = f"https://shop.beelle.cn/products/beelle-{model.lower()}/"
        offers[subject] = {"rows": [{"priceRole": "merchant-retail-ask", "status": "sourced", "currency": "USD",
                                     "amount": amount, "value": f"USD {amount}.00", "country": "CN",
                                     "quantity": 1, "unit": "piece", "variant": model, "recordUrl": url,
                                     "recordLocator": model + " public listing price", "observationDate": as_of[:10], "checkedAt": as_of}]}
    return offers


class CategoryShortlistTests(unittest.TestCase):
    def test_us_electronics_requires_three_board_pack_and_published_delivery(self):
        from oshpark_shipping import PRODUCT, PROJECT, SHIPPING

        base = {"sourceName": "OSH Park", "recordUrl": PRODUCT, "recordLocator": PROJECT, "sku": PROJECT, "quantity": 1,
                "packQuantity": 3, "unit": "USD per set of 3", "checkedAt": "2026-12-08T12:00:00+00:00", "currency": "USD"}
        ask = {**base, "priceRole": "merchant-retail-ask", "status": "sourced", "value": "USD 2.50", "amount": "2.50"}
        freight = {**base, "recordUrl": SHIPPING, "priceRole": "exact-international-freight", "value": "USD 0.00"}
        subtotal = {**base, "priceRole": "merchant-price-and-international-delivery", "value": "USD 2.50", "amount": "2.50"}
        request = {"query": "Recommend electronics under USD 3 per piece", "direction": "US_CN"}
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch("oshpark_shipping.observations", return_value=([ask, freight, subtotal], [])) as read:
            report = analyze(request)
            lead = candidate_rows(report)[report["categoryShortlist"]["featuredIndex"]]
            self.assertEqual(lead["observedPrice"]["value"], "USD 2.50 per set of 3 bare boards")
            self.assertNotIn("deliveredCost", lead)
            self.assertIn("matching single-piece offer", report["categoryShortlist"]["guidance"])
            self.assertIn(SHIPPING, [s["url"] for s in report["sources"]])
            read.return_value = ([ask, freight], [])
            self.assertNotIn(PROJECT, [r.get("sku") for r in candidate_rows(analyze(request))])

    def test_multiple_departments_and_explicit_product_subtypes(self):
        result = analyze({"query": "Please compare kitchen and pet supplies", "direction": "CN_US"})
        self.assertEqual([r["name"] for r in candidate_rows(result)], ["Measuring Spoons", "Pet Bowl Mats"])
        self.assertNotIn("BEELLE", result["answer"])
        result = analyze({"query": "Recommend cookware", "direction": "CN_US"})
        self.assertGreater(len(candidate_rows(result)), 1)
        self.assertTrue(all(r["recordLocator"].startswith("hg-11-2-3-") for r in candidate_rows(result)))
        for question in ("Recommend OXO cookware", "How much would it cost to import cookware?", "cookware",
                         "What is the best-selling cookware on JD today?", "Please compare kitchen and Pfizer"):
            self.assertIsNone(category_for(question), question)

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_unit_price_ceiling_is_separate_from_budget_and_under_is_strict(self, _):
        result = analyze({"query": "Recommend backpacks under USD 16 each with a budget of USD 60", "direction": "CN_US"})
        self.assertEqual(result["investmentContext"]["fields"]["budget"]["amount"], "60")
        self.assertEqual(result["categoryShortlist"]["unitPriceCap"]["amount"], "16")
        index = result["categoryShortlist"]["featuredIndex"]
        self.assertEqual(result["productCandidates"][index]["sku"], "B-440-GRY")
        for phrase, unavailable in (("under USD 15 each", True), ("at most USD 15 per piece", False)):
            result = analyze({"query": "Recommend backpacks " + phrase, "direction": "CN_US"})
            self.assertEqual(result["categoryShortlist"]["overBudget"], unavailable)
            self.assertNotIn("budget", result["investmentContext"]["fields"])

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_cheapest_rechecks_observed_offers_and_preserves_budget(self, _):
        prior = analyze({"query": "Recommend backpacks, budget USD 10", "direction": "CN_US"})
        current = analyze({"query": "Which of these is cheapest?", "direction": "CN_US"}, prior)
        self.assertIn("Lowest of 2", current["categoryShortlist"]["guidance"])
        self.assertEqual(current["productCandidates"][current["categoryShortlist"]["featuredIndex"]]["sku"], "B-440-GRY")
        self.assertTrue(current["categoryShortlist"]["overBudget"])
        self.assertIsNone(analyze({"query": "Which of these is cheapest?", "direction": "US_CN"}, prior))

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_weekly_change_requires_same_record_and_preserves_both_operands(self, _):
        with patch("category_shortlist.now", return_value="2026-12-01T08:00:00+00:00"):
            prior = analyze({"query": "Recommend backpacks", "direction": "CN_US"})
        earlier = prior["productCandidates"][0]["observedPrice"]
        earlier.update(amount="21", value="USD 21.00")
        other = prior["productCandidates"][1]["observedPrice"]
        other["variant"] = "different variant"
        question = {"query": "How have prices changed since last week?", "direction": "CN_US"}
        with patch("category_shortlist.now", return_value="2026-12-08T09:00:00+00:00"):
            current = analyze(question, prior)
            self.assertIn("fell by USD 3.00", current["categoryShortlist"]["guidance"])
            rows = current["sections"][0]["items"]
            self.assertEqual(len(rows), 1)
            self.assertEqual([r["observationDate"] for r in rows[0]["calculationInputs"]], ["2026-12-01", "2026-12-08"])
            missing = deepcopy(prior)
            missing["productCandidates"][0]["observedPrice"]["observationDate"] = "2026-11-30"
            current = analyze(question, missing)
            self.assertEqual(current["sections"], [])
            self.assertIn("do not supply a comparable pair", current["categoryShortlist"]["guidance"])

    def test_bags_have_named_choices_and_dated_single_piece_source_asks(self):
        with patch("category_shortlist.now", return_value="2026-12-14T09:00:00+00:00"), patch(
                "beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices):
            result = analyze({"query": "give me the worth it to invest in bag category", "direction": "CN_US"})
        choices = candidate_rows(result)
        self.assertEqual([r["sku"] for r in choices], ["B-455", "B-76", "B-171-WHT"])
        self.assertEqual([r["observedPrice"]["value"] for r in choices], ["USD 18.00", "USD 19.00", "USD 26.00"])
        for row in choices:
            self.assertIn("shop.beelle.cn/products/", row["productUrl"])
            self.assertEqual(row["observedPrice"]["observationDate"], "2026-12-14")
            self.assertEqual(row["observedPrice"]["country"], "CN")
            self.assertTrue(row["reason"])
        self.assertEqual(result["economicInputs"], {})
        self.assertIsNone(result["investmentContext"]["selected"])
        self.assertEqual(result["categoryShortlist"]["featuredIndex"], 0)
        self.assertIsNone(result["categoryShortlist"]["recommendedIndex"])
        self.assertTrue(result["answer"].startswith("A product to investigate is " + choices[0]["name"]))

    def test_no_price_redating(self):
        with patch("category_shortlist.now", return_value="2026-12-09T09:00:00+00:00"), patch(
                "beelle_offers.lookup_beelle_shortlist", return_value={}):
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
        for query, category, sku in (
            ("Recommend a tote bag to import", "tote bags", "B-171-WHT"),
            ("Recommend a crossbody bag to import", "crossbody bags", "B-76"),
            ("What laptop bag should I import?", "laptop bags", "B-455"),
        ):
            self.assertEqual(category_for(query), category)
            result = analyze({"query": query, "direction": "CN_US"})
            self.assertEqual([row["sku"] for row in candidate_rows(result)], [sku])

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_budget_uses_matching_one_piece_offer_and_keeps_chat_selection(self, _):
        request = {"query": "Recommend backpacks, budget USD 16, quantity 1, target margin 30%", "direction": "CN_US"}
        result = analyze(request)
        self.assertEqual(result["categoryShortlist"]["featuredIndex"], 1)
        self.assertIn("USD 1.00", result["categoryShortlist"]["guidance"])
        for followup in ("Show me the table", "Show the table for item 2"):
            with patch("product_investment.estimate", side_effect=lambda payload, state, product, *args, **kwargs:
                       {"name": product["name"], "fields": state["fields"]}):
                chosen = select({**request, "query": followup}, result)
            self.assertIn("B-440", chosen["name"])
            self.assertEqual(chosen["fields"]["target"]["amount"], "30")
        revised = analyze({**request, "query": "My budget is now $30"}, result)
        self.assertEqual(revised["categoryShortlist"]["featuredIndex"], 0)
        self.assertEqual(revised["investmentContext"]["fields"]["target"]["amount"], "30")

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_budget_scope_does_not_assume_currency_conversion_or_bulk_pricing(self, _):
        for request, message in (("budget USD 10", "exceeds your one-unit budget by USD 5.00"),
                                 ("budget CNY 16", "budget currency"),
                                 ("budget USD 16, quantity 10", "requested quantity")):
            result = analyze({"query": f"Recommend backpacks, {request}", "direction": "CN_US"})
            self.assertIn(message, result["categoryShortlist"]["guidance"])
        self.assertTrue(analyze({"query": "Recommend backpacks, budget USD 10", "direction": "CN_US"})
                        ["categoryShortlist"]["overBudget"])

    def test_budget_screens_delivered_total_when_both_price_and_freight_are_published(self):
        delivered = {"deliveredCost": {"currency": "USD", "amount": "148.75"},
                     "observedPrice": {"currency": "USD", "amount": "140.80", "quantity": 1}}
        goods_only = {"observedPrice": {"currency": "USD", "amount": "18", "quantity": 1}}
        self.assertEqual(recommend([goods_only, delivered], {}, "USA")[0], 1)
        index, guidance, over_budget = recommend([delivered, goods_only], {"budget": {"currency": "USD", "amount": "142"}}, "USA")
        self.assertEqual(index, 1)
        self.assertIn("USD 124.00", guidance)
        self.assertFalse(over_budget)

    def test_non_bag_categories_offer_concrete_source_backed_choices(self):
        for label in ALIASES.keys() - BAG_CATEGORIES.keys():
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
                self.assertEqual(choices[report["categoryShortlist"]["featuredIndex"]]["sku"], "B-455")
                self.assertIsNone(report["categoryShortlist"]["recommendedIndex"])
                self.assertEqual(len(choices), 3)
                self.assertIn("Measuring Spoons", [row["name"] for row in choices])
                self.assertEqual(report["economicInputs"], {})

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_profit_followup_keeps_category_and_rejects_a_low_asking_price_as_a_profit_pick(self, read):
        direction = {"direction": "CN_US"}
        prior = analyze({**direction, "query": "Recommend backpacks with at least 30% net margin on eBay"})
        for text in ("the suggest product should be profitable as well", "Which of these makes the highest profit?",
                     "Can I make a profit selling the one you recommended?"):
            reply = analyze({**direction, "query": text}, prior)
            self.assertEqual([row["name"] for row in reply["productCandidates"]], [row["name"] for row in prior["productCandidates"]])
            self.assertIsNone(reply["categoryShortlist"]["recommendedIndex"])
            self.assertEqual(reply["investmentContext"]["fields"]["target"]["amount"], "30")
            self.assertEqual(reply["investmentContext"]["channel"], "eBay")
            self.assertTrue(read.call_args.kwargs["refresh"])

    @patch("beelle_offers.lookup_beelle_shortlist", side_effect=beelle_prices)
    def test_only_positive_matched_profit_is_recommended_and_minimum_is_respected(self, _):
        def screen_candidates(candidates, *_):
            for candidate, status, amount, margin in zip(candidates, ("supported-positive", "scenario-only"),
                                                         ("8.00", "30.00"), ("25.00", "75.00")):
                candidate["profitScreen"] = {"status": status, "amount": amount, "marginPercent": margin, "currency": "USD"}

        with patch("category_shortlist.check_candidate_profit", side_effect=screen_candidates):
            request = {"query": "Suggest profitable backpacks", "direction": "CN_US"}
            found = analyze(request)
            qualified = found["categoryShortlist"]
            self.assertEqual(qualified["recommendedIndex"], 0)
            self.assertEqual(qualified["qualifiedIndices"], [0])
            screened = analyze({**request, "query": "Only recommend profitable backpacks with at least USD 10 net profit per item"})
            self.assertTrue(screened["categoryShortlist"]["strictProfit"])
            self.assertIsNone(screened["categoryShortlist"]["recommendedIndex"])
            self.assertNotIn("BEELLE", screened["answer"])
