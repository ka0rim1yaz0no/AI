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

    def test_unknown_bare_product_uses_local_identity_in_an_existing_chat(self):
        name="Northline Trail Torch PX-38"
        messages=[{"role":"user","content":"I need to compare some examples."}]
        with patch("conversation.known_product_name",return_value=False), \
             patch("conversation.interpret_name",return_value=("product","A portable torch.")) as interpret:
            result=self.ask(name,messages=messages,direction="US_CN")
        interpret.assert_called_once_with(name)
        self.assertEqual(result["productEvidence"]["subject"],name)
        self.assertEqual((result["investmentContext"]["selected"],result["direction"]),(0,"US_CN"))

    def test_direct_sales_count_accepts_an_exact_name(self):
        query="How many units did DeWalt DCD791 sell?"
        result=self.ask(query)
        self.assertEqual(result["productEvidence"]["subject"],"DeWalt DCD791")
        self.assertEqual(result["investmentContext"]["selected"],0)
        self.assertIn("did not establish a dated sales count for DeWalt DCD791",result["answer"])

    def test_dated_sales_keep_their_own_market_and_period(self):
        row={"label":"County cases sold","status":"sourced","priceRole":"county-reported-sold-units",
             "value":"45.33 cases","periodStart":"2026-11-01","periodEnd":"2026-11-30",
             "recordUrl":"https://data.montgomerycountymd.gov/resource/county-sales.json?code=35181",
             "recordLocator":"November cases for 35181"}
        dossier={"observations":[],"facts":[row],"summary":[],"attempts":[]}
        with patch("evidence_prices.product_evidence",return_value=dossier):
            result=self.ask("How many units did Smirnoff Vodka 750ml sell on eBay today?")
        self.assertIn("did not establish a dated sales count",result["answer"])
        self.assertEqual(result["productEvidence"]["facts"],[row])
        self.assertFalse(result["productQueryScope"]["items"])

    def test_direct_sales_followup_refreshes_stale_dossier_and_keeps_the_exact_variant(self):
        from datetime import datetime, timedelta, timezone
        from product_query_scope import market_day
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        day=market_day("CN",None,datetime.fromisoformat(stamp))[0]-timedelta(days=1)
        product={"name":"Northline Trail Torch PX-38","kind":"user-confirmed photo candidate","sku":"PX38-W",
                 "productUrl":"https://torch.example/products/northline-px38-white"}
        row={"label":"Merchant-reported units sold","value":"3","status":"sourced","priceRole":"merchant-reported-sold-units",
             "recordUrl":product["productUrl"],"recordLocator":"Offer.sales","periodStart":day.isoformat(),"periodEnd":day.isoformat(),"country":"CN",
             "checkedAt":stamp}
        dossier={"subject":product["name"],"checkedAt":stamp,"facts":[row],"summary":[],"attempts":[],"observations":[]}
        state={"candidates":[product],"selected":0,"destination":"China","chatDirection":"US_CN",
               "channel":None,"fields":{},"dossier":{**dossier,"checkedAt":"2020-01-01T00:00:00Z"}}
        previous={"investmentContext":state,"kind":"trade","direction":"US_CN"}
        with patch("evidence_prices.product_evidence",return_value=dossier) as lookup:
            refreshed=self.ask("How many units did it sell?",previous,direction="US_CN")
            repeat=self.ask("And what's the sold count?",refreshed,direction="US_CN")
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[1:3],(product,"US_CN"))
        self.assertTrue(lookup.call_args.kwargs["refresh"])
        self.assertIn("published sales figures",repeat["answer"])
        self.assertEqual(repeat["productQueryScope"]["items"],[row])
        self.assertEqual(repeat["productEvidence"]["facts"],[row])

    def test_direct_merchant_listing_runs_the_same_product_evidence_flow(self):
        from test_site_crawl import Publisher, SHOP, html
        import json

        url=SHOP+"/products/pine-lantern"
        sku={"@context":"https://schema.org","@type":"Product","name":"Pine lantern NL-42","sku":"NL-42","url":url}
        publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",
                             url:html(sku["name"],'<script type="application/ld+json">'+json.dumps(sku)+'</script>')})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=publisher), \
             patch("site_crawl.pace"),patch("evidence_prices.product_evidence",return_value={"observations":[],"facts":[]}) as lookup:
            report=self.ask("How many units were sold? "+url)
        product=report["investmentContext"]["candidates"][0]
        self.assertEqual((product["name"],product["sku"]),(sku["name"],sku["sku"]))
        self.assertEqual(lookup.call_args.args[1],product)
