import os
import unittest
from unittest.mock import patch

from conversation import respond
from product_investment import candidate_rows, product_overview, requested_names


PROMPT = "give me the worth it to invest in bag category"
STAMP = "2026-12-08T10:00:00+00:00"


class ProductFirstFlow(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}))

    def test_category_question_has_choices_and_waits_to_calc_until_one_is_selected(self):
        report = respond({"query": PROMPT, "direction": "CN_US"})
        choices = report["productCandidates"]
        self.assertGreaterEqual(len(choices), 2)
        self.assertTrue(all(row["name"] and row["reason"] for row in choices))
        self.assertNotIn("bag category", [row["name"].casefold() for row in choices])
        self.assertTrue(report["categoryShortlist"]["label"])
        self.assertIsNone(report["investmentContext"]["selected"])
        self.assertNotIn("quantity", report.get("economicInputs", {}))

        check = {"query": "Estimate import cost and profit for item 2 from the shortlist to the US.", "direction": "CN_US"}
        chosen = respond(check, report)
        self.assertNotIn("categoryShortlist", chosen)
        self.assertEqual(chosen["productOverview"]["name"], choices[1]["name"])
        self.assertEqual(chosen["marketplaceResearch"]["product"], choices[1]["name"])
        self.assertEqual(chosen["economicInputs"]["quantity"], 1)

    def test_saved_category_placeholder_can_be_rechecked_as_product_options(self):
        previous = {"kind": "trade", "direction": "CN_US", "query": PROMPT,
                    "investmentContext": {"selected": 0, "candidates": [{"name": "bag category"}], "destination": "USA"}}
        self.assertEqual(candidate_rows(previous), [])
        self.assertEqual(requested_names(PROMPT), [])
        report = respond({"query": "Recheck sources", "direction": "CN_US"}, previous)
        self.assertIn("categoryShortlist", report)
        self.assertEqual(report["verification"]["request"], PROMPT)

    def test_exact_product_question_keeps_the_original_name_and_estimate(self):
        report = respond({"query": "How much profit could I make importing Adafruit 4313 display?", "direction": "CN_US"})
        self.assertNotIn("categoryShortlist", report)
        self.assertEqual(report["productOverview"]["name"], "Adafruit 4313 display")
        self.assertEqual(report["economicInputs"]["quantity"], 1)

    def test_unproven_shortlist_keeps_the_featured_candidate_available_for_the_table(self):
        report = respond({"query": "Suggest a product to import", "direction": "CN_US"})
        self.assertIsNone(report["investmentContext"]["selected"])
        self.assertIsNone(report["categoryShortlist"]["recommendedIndex"])
        pick = report["productCandidates"][report["categoryShortlist"]["featuredIndex"]]
        chosen = respond({"query": "Show me the table", "direction": "CN_US"}, report)
        self.assertNotIn("categoryShortlist", chosen)
        self.assertEqual(chosen["productOverview"]["name"], pick["name"])
        unsupported = respond({"query": "Estimate import cost for your recommendation", "direction": "CN_US"}, report)
        self.assertIsNone(unsupported["categoryShortlist"]["recommendedIndex"])
        self.assertNotIn("productOverview", unsupported)

    def test_explicit_one_turn_table_request_keeps_recommendation_as_the_lead(self):
        query = "Recommend a product first and then show me the table"
        report = respond({"query": query, "direction": "CN_US"})
        self.assertEqual(report["query"], query)
        self.assertIn("B-455", report["productOverview"]["name"])
        self.assertIn("laptop sleeve", report["productOverview"]["assessment"])
        self.assertEqual(report["economicInputs"]["quantity"], 1)

    def test_profitability_request_without_prior_products_starts_a_general_shortlist(self):
        for text in ("the suggest product should be profitable as well", "Recommend a profitable one"):
            with self.subTest(text=text):
                report = respond({"query": text, "direction": "CN_US"})
                self.assertEqual(report["categoryShortlist"]["category"], "general")
                self.assertIsNone(report["categoryShortlist"]["recommendedIndex"])
                self.assertIn("No product on this shortlist", report["answer"])

    def test_overview_uses_only_offer_evidence_current_for_the_named_order_size(self):
        offer = {"priceRole": "merchant-delivered-landed-cost", "status": "calculated", "value": "USD 29.00",
                 "recordUrl": "https://example.test/offer", "recordLocator": "Single-item delivery terms", "checkedAt": STAMP}
        report = {"checkedAt": STAMP, "economicInputs": {"quantity": 1}, "sections": [{"items": [offer]}]}
        result = product_overview(report, {"name": "Fixture backpack"}, False)
        self.assertIn("USD 29.00", result["assessment"])
        self.assertEqual(result["recordUrl"], offer["recordUrl"])
        report["economicInputs"]["quantity"] = 2
        self.assertNotIn("USD 29.00", product_overview(report, {"name": "Fixture backpack"}, False)["assessment"])
