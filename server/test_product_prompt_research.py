import os
import unittest
from unittest.mock import patch

import conversation


class ProductPromptResearch(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}))

    def ask(self, query, previous=None, **extra):
        return conversation.respond({"query":query,"direction":"CN_US",**extra},previous)

    def test_bare_catalog_product_starts_estimate_with_evidence_and_context(self):
        r=self.ask("Folding laptop stand")
        self.assertEqual(r["title"],"Folding laptop stand")
        self.assertEqual(r["productCategory"]["label"],"Laptop Stands")
        self.assertEqual(r["investmentContext"]["selected"],0)
        self.assertEqual(r["investmentContext"]["candidates"][0]["name"],"Folding laptop stand")
        self.assertTrue(any(row.get("recordLocator") for row in r["sections"][0]["items"]))
        follow=self.ask("20 units. Supplier unit price USD 4; freight USD 20.",r)
        self.assertIn("USD 80.00",follow["answer"])
        self.assertIn("Folding laptop stand",follow["title"])

    def test_direct_product_research_and_ebay_price_prompt_select_only_the_product(self):
        for question,label in (
                ("Analyze product DeWalt DCD791 for importing and calculate profit.","DeWalt DCD791"),
                ("Check the latest eBay prices, sold counts and shipping for a Breville Bambino BES450?","Breville Bambino BES450"),
                ("How much does Shimano Stradic FL 3000 sell for on eBay?","Shimano Stradic FL 3000")):
            with self.subTest(question=question):
                r=self.ask(question)
                self.assertEqual(r["productEvidence"]["subject"],label)
                self.assertEqual(r["investmentContext"]["selected"],0)
                self.assertNotIn("sellingPrice",r["economicInputs"])

    def test_structured_report_keeps_existing_comparison_defaults(self):
        r=self.ask("Product: Test bamboo tray")
        self.assertEqual(r["title"],"Test bamboo tray")
        self.assertNotIn("investmentContext",r)

    def test_direct_ebay_offer_import_estimate_keeps_an_unverified_user_link(self):
        url="https://www.ebay.com/itm/New-item/326768847578?var=1234567890&tracking=ignored"
        with patch("site_analysis.analyze",side_effect=AssertionError("eBay HTML was requested")):
            r=self.ask("Estimate cost and profit for "+url+"\n20 units. Supplier unit price USD 4; freight USD 20.")
        candidate=r["investmentContext"]["candidates"][0]
        self.assertEqual(candidate["productUrl"],"https://www.ebay.com/itm/326768847578?var=1234567890")
        self.assertEqual(candidate["itemId"],"326768847578")
        self.assertEqual(candidate["kind"],"user-supplied listing link")
        self.assertNotIn("recordUrl",candidate)
        self.assertIn("USD 80.00",r["answer"])
        self.assertNotIn("sellingPrice",r["economicInputs"])

    def test_pending_intake_preserves_quantity_when_an_ebay_link_arrives(self):
        r=self.ask("Can you estimate my import costs?")
        r=self.ask("Quantity: 16",r)
        r=self.ask("https://www.ebay.com/itm/326768847578",r)
        self.assertEqual(r["investmentContext"]["goal"],"landed-cost")
        self.assertEqual(r["economicInputs"]["quantity"],16)
        self.assertFalse(r["investmentContext"].get("awaitingProduct"))

    def test_non_ebay_product_link_checks_merchant_first_in_the_same_turn(self):
        from test_site_crawl import Publisher, SHOP, html
        import json

        url=SHOP+"/products/olive"
        product={"@context":"https://schema.org","@type":"Product","name":"Olive notebook","sku":"NB-14","url":url,
                 "offers":{"@type":"Offer","url":url,"price":"13.50","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        reader=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",
                         url:html("Olive notebook",'<script type="application/ld+json">'+json.dumps(product)+'</script>')})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=reader),patch("site_crawl.pace"):
            r=self.ask("What would it cost to import this product? "+url)
        self.assertEqual(r["investmentContext"]["candidates"][0]["name"],"Olive notebook")
        self.assertEqual(r["investmentContext"]["candidates"][0]["sku"],"NB-14")
        self.assertTrue(any(row["value"].endswith("13.50") for row in r["productEvidence"]["observations"]))
        self.assertNotIn("unitPrice",r["economicInputs"])

    def test_education_and_named_market_claims_keep_their_existing_routes(self):
        with patch("conversation.interpret_name",return_value=("general","Ada Lovelace was a mathematician.")):
            person=self.ask("Ada Lovelace")
        self.assertEqual(person["kind"],"general")
        rank=self.ask("Is the Breville Bambino the best seller on eBay today?")
        self.assertEqual(rank["marketplace"]["candidate"],"Breville Bambino")
        self.assertNotIn("investmentContext",rank)

    def test_recognized_model_in_an_existing_chat_does_not_require_local_inference(self):
        for name in ("Huawei Mate 60 Pro",):
            with patch("conversation.interpret_name",side_effect=AssertionError("Unexpected model call")):
                result=self.ask(name,messages=[{"role":"user","content":"Think about a product for resale."}])
            self.assertEqual(result["productEvidence"]["subject"],name)
